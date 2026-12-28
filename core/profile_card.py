"""QQ 资料卡查询工具 qq_profile_card（支持指定好友、当前群友与私聊对面）。

- 底层调用 NapCat/OneBot v11 `get_stranger_info`（对好友、非好友、私聊对面 QQ 均可查），
  可选昵称/备注在当前群成员或好友列表中模糊解析（带 120 秒好友列表缓存与重名候选返回）；
- 严格白名单字段输出：只返回昵称/备注/个性签名/QQ等级/年龄/性别/生日月日/会员/QID/注册年月，
  绝不输出手机号、邮箱、内部 UID、birthday_year、login_days(失效) 等敏感或无效字段；
- 工具在 `initialize()` 按开关注册，在 `terminate()` 完整注销。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .onebot import OneBotError, call_action, is_aiocqhttp, resolve_user

try:
    from astrbot.api import FunctionTool
except Exception:  # pragma: no cover
    FunctionTool = None  # type: ignore[assignment]

TOOL_PROFILE_CARD = "qq_profile_card"

_MONTH_MAX_DAYS = {1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}
_SEX_MAP = {"male": "男", "female": "女", "男": "男", "女": "女"}
_FRIEND_CACHE: dict[str, Any] = {"ts": 0.0, "items": []}
_FRIEND_CACHE_TTL = 120.0


def _clean_str(value: Any, limit: int = 128) -> str:
    s = "" if value is None else str(value)
    s = " ".join(s.split()).replace("<", "＜").replace(">", "＞")
    return s[:limit]


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return None


def _normalize_birthday(raw: dict[str, Any]) -> dict[str, str] | None:
    m = _to_int(raw.get("birthday_month"))
    d = _to_int(raw.get("birthday_day"))
    if m is None or d is None or not (1 <= m <= 12) or not (1 <= d <= _MONTH_MAX_DAYS[m]):
        return None
    return {"month": str(m), "day": str(d)}


async def _resolve_target_qq(event: Any, user: Any) -> tuple[str, list[dict[str, str]]]:
    """返回 (解析到的 QQ, 重名候选列表)；失败时 QQ 为空。"""
    raw = str(user or "sender").strip()
    low = raw.lower()
    if low in ("self", "bot", "机器人"):
        return str(event.get_self_id() or ""), []
    try:
        qq = resolve_user(event, raw)
        if qq:
            return str(qq), []
    except OneBotError:
        # 非关键字也非 QQ 号时，视为昵称/备注模糊匹配
        pass

    q = _clean_str(raw, 64).strip()
    if not q:
        return "", []
    q_low = q.casefold()

    candidates: list[dict[str, Any]] = []

    # 1) current group members (group chat)
    gid = str(event.get_group_id() or "") if event.get_group_id() else ""
    if gid:
        try:
            members = await call_action(event, "get_group_member_list", group_id=int(gid) if gid.isdigit() else gid, no_cache=False)
            if isinstance(members, list):
                for m in members:
                    if isinstance(m, dict):
                        candidates.append({"id": str(m.get("user_id") or ""), "name": _clean_str(m.get("card") or m.get("nickname")), "nick": _clean_str(m.get("nickname"))})
        except Exception:  # noqa: BLE001
            pass

    # 2) friend list (120s TTL cache)
    now = time.time()
    try:
        if now - _FRIEND_CACHE["ts"] > _FRIEND_CACHE_TTL:
            friends = await call_action(event, "get_friend_list")
            _FRIEND_CACHE["items"] = friends if isinstance(friends, list) else []
            _FRIEND_CACHE["ts"] = now
        for f in _FRIEND_CACHE.get("items", []):
            if isinstance(f, dict):
                candidates.append({"id": str(f.get("user_id") or ""), "name": _clean_str(f.get("remark") or f.get("nickname")), "nick": _clean_str(f.get("nickname"))})
    except Exception:  # noqa: BLE001
        pass

    exact: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    fuzzy: list[dict[str, str]] = []
    for c in candidates:
        cid = c["id"]
        if not cid or cid in seen_ids:
            continue
        names = {str(c.get("name") or "").casefold(), str(c.get("nick") or "").casefold()} - {""}
        item = {"user_id": cid, "name": c.get("name") or c.get("nick") or ""}
        if q_low in names:
            exact.append(item)
            seen_ids.add(cid)
        elif any(q_low in n or n in q_low for n in names):
            fuzzy.append(item)
            seen_ids.add(cid)

    chosen = exact or fuzzy
    if len(chosen) == 1:
        return chosen[0]["user_id"], []
    if len(chosen) > 1:
        return "", chosen[:8]
    return "", []


def build_profile_payload(qq: str, info: dict[str, Any]) -> dict[str, Any]:
    """Whitelist-only profile card fields safe to show the model."""
    out: dict[str, Any] = {"user_id": str(info.get("user_id") or qq or "")}

    nick = _clean_str(info.get("nickname"), 64)
    if nick:
        out["nickname"] = nick
    remark = _clean_str(info.get("remark"), 64)
    if remark and remark != nick:
        out["remark"] = remark
    sign = _clean_str(info.get("long_nick"), 200)
    if sign:
        out["signature"] = sign

    level = _to_int(info.get("qqLevel"))
    if level is not None and level >= 0:
        out["qq_level"] = level

    age = _to_int(info.get("age"))
    if age is not None and age > 0:
        out["age"] = age

    sex = _SEX_MAP.get(str(info.get("sex") or "").strip().lower()) or _SEX_MAP.get(str(info.get("sex") or "").strip())
    if sex:
        out["sex"] = sex
    else:
        out["sex"] = "保密"

    b = _normalize_birthday(info)
    if b:
        out["birthday"] = b

    qid = _clean_str(info.get("qid"), 32)
    if qid:
        out["qid"] = qid

    is_vip = bool(info.get("is_vip"))
    is_years = bool(info.get("is_years_vip"))
    vlevel = _to_int(info.get("vip_level")) or 0
    if is_vip or is_years or vlevel > 0:
        tag = "年费SVIP" if is_years else ("SVIP" if is_vip else "普通VIP")
        out["vip"] = f"{tag}（等级 {vlevel}）" if vlevel > 0 else tag

    reg = _to_int(info.get("reg_time"))
    if reg and reg > 0:
        try:
            out["registered"] = datetime.fromtimestamp(reg).strftime("%Y-%m")
        except Exception:  # noqa: BLE001
            pass

    return out


async def query_profile_card(event: Any, user: Any = "sender") -> str:
    if not is_aiocqhttp(event):
        return json.dumps({"ok": False, "error": "unsupported_platform", "message": "当前平台不是 QQ（aiocqhttp），无法查询 QQ 资料卡。"}, ensure_ascii=False)

    qq, ambiguous = await _resolve_target_qq(event, user)
    if not qq:
        if ambiguous:
            return json.dumps(
                {
                    "ok": False,
                    "error": "ambiguous_user",
                    "message": "找到多个名字相近的用户，请补充 QQ 号确认要查哪一位。",
                    "candidates": ambiguous,
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {"ok": False, "error": "user_not_found", "message": "未能识别目标用户，请提供准确 QQ 号、引用目标消息或 @ 对方后再查。"},
            ensure_ascii=False,
        )

    try:
        raw = await call_action(event, "get_stranger_info", user_id=int(qq) if str(qq).isdigit() else qq, no_cache=False)
    except OneBotError as exc:
        return json.dumps({"ok": False, "error": "query_failed", "message": f"查询资料卡失败：{str(exc)[:100]}"}, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"ok": False, "error": "query_failed", "message": f"查询资料卡异常：{str(exc)[:80]}"}, ensure_ascii=False)

    if not isinstance(raw, dict):
        return json.dumps({"ok": False, "error": "query_failed", "message": "协议端未返回有效资料卡数据（可能该账号不可见或设置了隐私）。"}, ensure_ascii=False)

    payload = build_profile_payload(qq, raw)
    return json.dumps({"ok": True, "user": payload}, ensure_ascii=False, separators=(",", ":"))


if FunctionTool is not None:

    @dataclass
    class ProfileCardTool(FunctionTool):  # type: ignore[misc]
        name: str = TOOL_PROFILE_CARD
        description: str = (
            "查询指定 QQ 用户的资料卡：昵称、好友备注、个性签名、QQ 等级、年龄、性别、生日月日、会员等级、QID、注册年月。"
            "适用场景：用户问「查一下某人的资料」「对面是谁/资料卡什么样」「这个人的 QQ 等级/签名/生日」，"
            "既支持群聊指定群友，也支持私聊查对面资料卡、按 QQ 号查指定好友或陌生人。"
            "target/user 参数说明：sender=当前发言人（私聊即对面，默认），self=机器人自己，quoted_sender=被引用消息的作者，"
            "at 或 at:QQ号=被 @ 的人，也可直接填 QQ 号或好友/群友昵称。"
            "注意：查群头衔/群内身份用 qq_group_member_identity，查名片点赞数用 qq_like_info。"
        )
        parameters: dict[str, Any] = field(default_factory=lambda: {
            "type": "object",
            "properties": {
                "user": {
                    "type": "string",
                    "description": "查询目标：sender（默认当前发言人/私聊对面）、self（Bot 自己）、quoted_sender（被引用消息作者）、at 或 at:QQ号、直接 QQ 号，或好友/群友昵称。",
                },
            },
        })

        async def run(self, event: Any, user: str = "sender") -> str:
            return await query_profile_card(event, user=user)


def install_profile_card_tool(plugin: Any) -> list[str]:
    v = plugin.config.get("profile_card_tool_enabled", True) if hasattr(plugin.config, "get") else True
    enabled = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
    if not enabled:
        plugin._profile_card_tool_names = []
        return []
    plugin.context.add_llm_tools(ProfileCardTool())
    names = [TOOL_PROFILE_CARD]
    plugin._profile_card_tool_names = names
    return names


def uninstall_profile_card_tool(plugin: Any) -> None:
    names = getattr(plugin, "_profile_card_tool_names", None) or [TOOL_PROFILE_CARD]
    for n in names:
        try:
            plugin.context.unregister_llm_tool(n)
        except Exception:  # noqa: BLE001
            pass
    plugin._profile_card_tool_names = []
