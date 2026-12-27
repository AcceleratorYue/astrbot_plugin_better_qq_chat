"""Pack multiple messages into a native QQ forward card (send_group_forward_msg / send_private_forward_msg).

Strictly uses Bot's own identity for all nodes (never impersonates real users).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    from .onebot import call_action
except ImportError:  # pragma: no cover
    from core.onebot import call_action  # type: ignore

ALLOWED_LOCAL_ROOTS = ("data/temp", "data/plugin_data", "data/temp", "temp")


def _is_safe_local_image(path_str: str, plugin: Any = None) -> str | None:
    """Validate local image path is inside AstrBot temp / plugin_data or configured data_dir."""
    p = Path(str(path_str or "").strip())
    if not p.is_absolute():
        # resolve relative to astrbot root (cwd)
        p = Path.cwd() / p
    try:
        resolved = p.resolve()
    except Exception:  # noqa: BLE001
        return None
    if not resolved.is_file():
        return None

    # allowed roots: AstrBot data/temp, data/plugin_data, and plugin.data_dir
    bases: list[Path] = []
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_path
        base = Path(get_astrbot_path())
        bases.extend([base / "temp", base / "data" / "temp", base / "data" / "plugin_data"])
    except Exception:  # noqa: BLE001
        cwd = Path.cwd()
        bases.extend([cwd / "data" / "temp", cwd / "data" / "plugin_data", cwd / "temp"])
    data_dir = getattr(plugin, "data_dir", None)
    if data_dir:
        bases.append(Path(data_dir))

    for b in bases:
        try:
            resolved.relative_to(b.resolve())
            return str(resolved)
        except Exception:  # noqa: BLE001
            continue
    return None


async def tool_send_forward_pack_handler(plugin: Any, limiter: Any, event: Any, items: list[dict[str, Any]] | str, summary: str = "") -> str:
    if not plugin._bool("forward_pack_tool_enabled", True):
        return "主动打包合并转发工具未开启。"

    session_key = str(event.get_group_id() or event.get_sender_id() or "")
    if hasattr(plugin, "_group_blacklisted") and plugin._group_blacklisted(session_key):
        return "当前群处于黑名单，不能发送合并转发。"
    if not limiter.allow(session_key, "forward_pack", 10.0):
        return "合并转发打包冷却中（10 秒），请勿频繁发送。"

    parsed: list[dict[str, Any]] = []
    if isinstance(items, str):
        try:
            parsed = json.loads(items)
        except Exception:  # noqa: BLE001
            return "items 参数为字符串时必须是可以解析的 JSON 数组。"
    elif isinstance(items, list):
        parsed = items
    if not isinstance(parsed, list) or len(parsed) < 2:
        return "items 至少需要 2 条内容（2–20 条）才能组成合并转发。"
    if len(parsed) > 20:
        parsed = parsed[:20]

    self_id = str(event.get_self_id() or "")
    bot_name = str(plugin._cfg("bot_display_name", "") or "Bot").strip() or "Bot"
    nodes: list[dict[str, Any]] = []

    for i, it in enumerate(parsed, start=1):
        if not isinstance(it, dict):
            continue
        text = str(it.get("text") or "").strip()[:2000]
        img_raw = str(it.get("image_path") or "").strip()
        label = str(it.get("label") or "").strip()[:20]

        segs: list[dict[str, Any]] = []
        if text:
            segs.append({"type": "text", "data": {"text": text}})
        if img_raw:
            safe_p = _is_safe_local_image(img_raw, plugin)
            if not safe_p:
                return f"第 {i} 条图片路径不在允许的安全目录内（仅允许 AstrBot 的 data/temp 或 data/plugin_data 目录）：{img_raw[:80]}"
            segs.append({"type": "image", "data": {"file": safe_p}})
        if not segs:
            continue

        node_name = bot_name if not label else f"{bot_name}·{label}"
        nodes.append(
            {
                "type": "node",
                "data": {
                    "name": node_name[:40],
                    "uin": self_id,
                    "user_id": self_id,
                    "content": segs,
                    "message": segs,
                },
            }
        )

    if len(nodes) < 2:
        return "有效内容不足 2 条，无法打包成合并转发。"

    gid = str(event.get_group_id() or "")
    try:
        if gid:
            await call_action(
                event,
                "send_group_forward_msg",
                group_id=int(gid) if gid.isdigit() else gid,
                messages=nodes,
            )
        else:
            uid = str(event.get_sender_id() or "")
            await call_action(
                event,
                "send_private_forward_msg",
                user_id=int(uid) if uid.isdigit() else uid,
                messages=nodes,
            )
        return f"已将 {len(nodes)} 段内容打包成一条 QQ 合并转发消息发出。请勿再把全文复述发送一遍。"
    except Exception as exc:  # noqa: BLE001
        return f"发送合并转发失败：{exc}"
