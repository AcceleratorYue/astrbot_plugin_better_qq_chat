"""Dice, rock-paper-scissors and native QQ face sending tools."""

from __future__ import annotations

import time
from typing import Any

try:
    from .onebot import call_action
except ImportError:  # pragma: no cover
    from core.onebot import call_action  # type: ignore

try:
    from .faces import FACE_MAP, normalize_face_name
except ImportError:  # pragma: no cover
    from core.faces import FACE_MAP, normalize_face_name  # type: ignore


def lookup_face_id(name_or_id: Any) -> int | None:
    """Resolve a face name (Chinese/alias) or numeric ID string to integer QQ face id."""
    s = str(name_or_id or "").strip().lstrip("[").rstrip("]")
    s = s.replace("表情:", "").replace("表情：", "").strip()
    if s.isdigit():
        v = int(s)
        if v in FACE_MAP or 0 <= v <= 350:
            return v
    norm = normalize_face_name(s)
    # exact match on name or normalized alias
    for fid, fname in FACE_MAP.items():
        if fname == s or normalize_face_name(fname) == norm:
            return fid
    # contains match
    for fid, fname in FACE_MAP.items():
        if s and (s in fname or fname in s):
            return fid
    return None


class FunSendLimiter:
    def __init__(self) -> None:
        self._last: dict[tuple[str, str], float] = {}

    def allow(self, session_key: str, kind: str, cooldown: float) -> bool:
        now = time.time()
        k = (session_key, kind)
        if now - self._last.get(k, 0.0) < cooldown:
            return False
        self._last[k] = now
        return True


async def _send_segment(event: Any, seg: dict[str, Any]) -> Any:
    gid = str(event.get_group_id() or "")
    if gid:
        return await call_action(event, "send_group_msg", group_id=int(gid) if gid.isdigit() else gid, message=[seg])
    uid = str(event.get_sender_id() or "")
    return await call_action(event, "send_private_msg", user_id=int(uid) if uid.isdigit() else uid, message=[seg])


async def tool_dice_rps_handler(plugin: Any, limiter: FunSendLimiter, event: Any, kind: str = "dice") -> str:
    if not plugin._bool("dice_rps_tool_enabled", True):
        return "骰子/猜拳工具未开启。"
    k = str(kind or "dice").strip().lower()
    if k not in ("dice", "rps"):
        return "kind 只能是 dice（骰子）或 rps（猜拳）。"
    session_key = str(event.get_group_id() or event.get_sender_id() or "")
    if hasattr(plugin, "_group_blacklisted") and plugin._group_blacklisted(session_key):
        return "当前群处于禁用互动黑名单，不能发送骰子/猜拳。"
    if not limiter.allow(session_key, "dice_rps", 3.0):
        return "骰子/猜拳冷却中（3 秒内只能发一次）。"
    try:
        ret = await _send_segment(event, {"type": k, "data": {}})
        # try read back message to get real rolled result
        result_label = ""
        mid = ""
        if isinstance(ret, dict):
            mid = str(ret.get("message_id") or "")
        if mid:
            try:
                m = await call_action(event, "get_msg", message_id=int(mid) if mid.isdigit() else mid)
                chain = (m or {}).get("message") if isinstance(m, dict) else []
                for s in chain or []:
                    if isinstance(s, dict) and str(s.get("type")) == k:
                        result_label = str((s.get("data") or {}).get("result") or "")
            except Exception:  # noqa: BLE001
                pass
        name = "骰子" if k == "dice" else "猜拳"
        extra = f"（结果：{result_label}）" if result_label else "（已发出）"
        return f"已发送一个 QQ 原生{name}{extra}，请勿再重复发送。"
    except Exception as exc:  # noqa: BLE001
        return f"发送{name}失败：{exc}"


async def tool_send_face_handler(plugin: Any, event: Any, face: str, text: str = "") -> str:
    if not plugin._bool("send_face_tool_enabled", True):
        return "QQ 小黄脸发送工具未开启。"
    raw = str(face or "").strip()
    tokens = [t for t in raw.replace("，", " ").replace(",", " ").split() if t][:3] if " " in raw else [raw]
    ids: list[int] = []
    missing: list[str] = []
    for t in tokens[:3]:
        fid = lookup_face_id(t)
        if fid is not None:
            ids.append(fid)
        else:
            missing.append(t)
    if missing:
        examples = "、".join(list(FACE_MAP.values())[:15])
        return f"不认识这些表情名：{'、'.join(missing)}。常见可用名示例：{examples}（也可直接传数字 ID）。"

    segments: list[dict[str, Any]] = []
    t_clean = str(text or "").strip()[:200]
    if t_clean:
        segments.append({"type": "text", "data": {"text": t_clean + " "}})
    for fid in ids:
        segments.append({"type": "face", "data": {"id": fid}})

    try:
        gid = str(event.get_group_id() or "")
        if gid:
            await call_action(event, "send_group_msg", group_id=int(gid) if gid.isdigit() else gid, message=segments)
        else:
            uid = str(event.get_sender_id() or "")
            await call_action(event, "send_private_msg", user_id=int(uid) if uid.isdigit() else uid, message=segments)
        names = "、".join(FACE_MAP.get(i, str(i)) for i in ids)
        return f"已发送原生 QQ 小黄脸：{names}（不要再复述或重发这段内容）。"
    except Exception as exc:  # noqa: BLE001
        return f"发送小黄脸失败：{exc}"
