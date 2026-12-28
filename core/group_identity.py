"""QQ 群成员身份、头衔、等级、群主管理员与生日按需查询工具（自 AstrNa 整合并入套件）。

- 仅在当前群会话内通过 OneBot v11（aiocqhttp）查询，不支持跨群查询（与既有群资料工具互补）；
- 生日仅返回月日、不返回年份，保护隐私；昵称/卡片名做控制符清洗并支持歧义候选返回；
- 支持总开关 `group_identity_tools_enabled` 与生日子开关 `group_birthday_tools_enabled`（均默认开启）。
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

try:
    from astrbot.api import FunctionTool
except Exception:  # pragma: no cover
    FunctionTool = None  # type: ignore[assignment]

TOOL_MEMBER_IDENTITY = "qq_group_member_identity"
TOOL_ADMIN_LIST = "qq_group_admin_list"
TOOL_MEMBER_BIRTHDAY = "qq_group_member_birthday"
TOOL_UPCOMING_BIRTHDAYS = "qq_group_upcoming_birthdays"

IDENTITY_ROLE_TOOLS = (TOOL_MEMBER_IDENTITY, TOOL_ADMIN_LIST)
IDENTITY_BIRTHDAY_TOOLS = (TOOL_MEMBER_BIRTHDAY, TOOL_UPCOMING_BIRTHDAYS)
ALL_GROUP_IDENTITY_TOOLS = (*IDENTITY_ROLE_TOOLS, *IDENTITY_BIRTHDAY_TOOLS)

ROLE_NAME_MAP = {
    "owner": "群主",
    "admin": "管理员",
    "member": "群成员",
}
GROUP_MANAGEMENT_SCOPES = {"all", "owner", "admin"}
GROUP_MEMBER_CANDIDATE_LIMIT = 8
BIRTHDAY_LOOKUP_CONCURRENCY = 5
UPCOMING_BIRTHDAY_DEFAULT_DAYS = 7
UPCOMING_BIRTHDAY_MAX_DAYS = 366
QQ_ID_PATTERN = re.compile(r"\d{5,12}")

_METADATA_MAX_LEN = 128
_CONTROL_CHARS = dict.fromkeys(range(32), " ")
_CONTROL_CHARS[127] = " "
_CONTROL_CHARS.update(dict.fromkeys(range(128, 160), " "))
_ZERO_WIDTH = "​‌‍⁠﻿"
_BIRTHDAY_MONTH_MAX_DAYS = {1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}


def sanitize_text(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.translate(_CONTROL_CHARS)
    for ch in _ZERO_WIDTH:
        text = text.replace(ch, "")
    text = text.replace("<", "＜").replace(">", "＞")
    text = " ".join(text.split())
    return text[:_METADATA_MAX_LEN]


def sanitize_opt(value: Any) -> str | None:
    s = sanitize_text(value)
    return s or None


def put_opt(target: dict[str, str], key: str, value: Any) -> None:
    s = sanitize_opt(value)
    if s is not None:
        target[key] = s


def get_platform_name(event: Any) -> str:
    fn = getattr(event, "get_platform_name", None)
    if callable(fn):
        try:
            return str(fn())
        except Exception:  # noqa: BLE001
            return ""
    return str(getattr(getattr(event, "platform_meta", None), "name", "") or "")


@dataclass(frozen=True)
class GroupQueryContext:
    event: Any
    group_id: Any | None = None
    group_name: Any | None = None
    sender_user_id: Any | None = None
    self_id: Any | None = None
    call_action: Any | None = None
    error: str | None = None


@dataclass(frozen=True)
class MemberResolution:
    member: dict[str, Any] | None = None
    error: str | None = None
    candidates: list[dict[str, Any]] | None = None


def get_group_query_context(event: Any) -> GroupQueryContext:
    if get_platform_name(event) != "aiocqhttp":
        return GroupQueryContext(event=event, error="unsupported_platform")
    message_obj = getattr(event, "message_obj", None)
    group_id = getattr(message_obj, "group_id", None)
    if not group_id:
        return GroupQueryContext(event=event, error="not_group_chat")
    bot = getattr(event, "bot", None)
    call_action = getattr(bot, "call_action", None)
    if not callable(call_action):
        return GroupQueryContext(event=event, error="query_failed")
    sender = getattr(message_obj, "sender", None)
    group = getattr(message_obj, "group", None)
    return GroupQueryContext(
        event=event,
        group_id=group_id,
        group_name=getattr(group, "group_name", None),
        sender_user_id=getattr(sender, "user_id", None),
        self_id=getattr(message_obj, "self_id", None),
        call_action=call_action,
    )


async def fetch_group_member_info(context: GroupQueryContext, user_id: Any) -> dict[str, Any] | None:
    if not user_id or context.call_action is None:
        return None
    params: dict[str, Any] = {"group_id": context.group_id, "user_id": user_id, "no_cache": False}
    if context.self_id:
        params["self_id"] = context.self_id
    member = await context.call_action("get_group_member_info", **params)
    return member if isinstance(member, dict) else None


async def fetch_group_member_list(context: GroupQueryContext) -> list[dict[str, Any]]:
    if context.call_action is None:
        return []
    params: dict[str, Any] = {"group_id": context.group_id, "no_cache": False}
    if context.self_id:
        params["self_id"] = context.self_id
    members = await context.call_action("get_group_member_list", **params)
    if not isinstance(members, list):
        return []
    return [m for m in members if isinstance(m, dict)]


def extract_user_id(target: str) -> str | None:
    m = QQ_ID_PATTERN.search(target)
    return m.group(0) if m else None


def normalize_lookup_text(value: Any) -> str:
    return sanitize_text(value).casefold()


def _lookup_names(member: dict[str, Any]) -> set[str]:
    names = {normalize_lookup_text(member.get("card")), normalize_lookup_text(member.get("nickname"))}
    return {n for n in names if n}


def resolve_member_by_name(members: list[dict[str, Any]], target: str) -> MemberResolution:
    key = normalize_lookup_text(target)
    if not key:
        return MemberResolution(error="member_not_found")
    exact = [m for m in members if key in _lookup_names(m)]
    if len(exact) == 1:
        return MemberResolution(member=exact[0])
    if len(exact) > 1:
        return MemberResolution(error="ambiguous_member", candidates=exact)
    fuzzy = [m for m in members if any(key in n or n in key for n in _lookup_names(m))]
    if len(fuzzy) == 1:
        return MemberResolution(member=fuzzy[0])
    if len(fuzzy) > 1:
        return MemberResolution(error="ambiguous_member", candidates=fuzzy)
    return MemberResolution(error="member_not_found")


async def resolve_member_for_query(context: GroupQueryContext, target: Any) -> MemberResolution:
    target_text = sanitize_text(target).strip()
    if not target_text:
        member = await fetch_group_member_info(context, context.sender_user_id)
        return MemberResolution(member=member) if member is not None else MemberResolution(error="member_not_found")
    uid = extract_user_id(target_text)
    if uid:
        member = await fetch_group_member_info(context, uid)
        return MemberResolution(member=member) if member is not None else MemberResolution(error="member_not_found")
    members = await fetch_group_member_list(context)
    return resolve_member_by_name(members, target_text)


def normalize_birthday_number(value: Any, minimum: int, maximum: int) -> int | None:
    if isinstance(value, bool):
        return None
    s = sanitize_opt(value)
    if s is None:
        return None
    try:
        n = int(s)
    except ValueError:
        return None
    return n if minimum <= n <= maximum else None


def normalize_user_birthday(user_info: Any) -> dict[str, str] | None:
    if not isinstance(user_info, dict):
        return None
    m = normalize_birthday_number(user_info.get("birthday_month"), 1, 12)
    d = normalize_birthday_number(user_info.get("birthday_day"), 1, 31)
    if m is None or d is None or d > _BIRTHDAY_MONTH_MAX_DAYS[m]:
        return None
    return {"month": str(m), "day": str(d)}


async def fetch_member_birthday(context: GroupQueryContext, member: dict[str, Any]) -> dict[str, str] | None:
    user_id = member.get("user_id") if isinstance(member, dict) else None
    if not user_id or context.call_action is None:
        return None
    params: dict[str, Any] = {"user_id": user_id, "no_cache": False}
    if context.self_id:
        params["self_id"] = context.self_id
    try:
        info = await context.call_action("get_stranger_info", **params)
    except Exception:  # noqa: BLE001
        return None
    return normalize_user_birthday(info)


def normalize_upcoming_days(days: Any) -> int:
    if isinstance(days, bool):
        return UPCOMING_BIRTHDAY_DEFAULT_DAYS
    try:
        n = int(days)
    except (TypeError, ValueError):
        return UPCOMING_BIRTHDAY_DEFAULT_DAYS
    return n if 1 <= n <= UPCOMING_BIRTHDAY_MAX_DAYS else UPCOMING_BIRTHDAY_DEFAULT_DAYS


def days_until_birthday(birthday: dict[str, str], today: date) -> int | None:
    try:
        m = int(birthday["month"])
        d = int(birthday["day"])
    except (KeyError, TypeError, ValueError):
        return None
    for year in range(today.year, today.year + 5):
        try:
            bd = date(year, m, d)
        except ValueError:
            continue
        if bd >= today:
            return (bd - today).days
    return None


async def collect_upcoming_birthdays(
    context: GroupQueryContext,
    members: list[dict[str, Any]],
    days: int,
    today: date,
) -> list[dict[str, Any]]:
    sem = asyncio.Semaphore(BIRTHDAY_LOOKUP_CONCURRENCY)

    async def collect_one(member: dict[str, Any]) -> dict[str, Any] | None:
        user = build_user_payload(member)
        if user is None:
            return None
        async with sem:
            b = await fetch_member_birthday(context, member)
        if b is None:
            return None
        du = days_until_birthday(b, today)
        if du is None or du >= days:
            return None
        return {"user": user, "birthday": b, "days_until": du}

    collected = await asyncio.gather(*(collect_one(m) for m in members), return_exceptions=True)
    out: list[dict[str, Any]] = []
    for item in collected:
        if isinstance(item, dict):
            out.append(item)
    out.sort(
        key=lambda it: (
            int(it.get("days_until", 999)),
            int(it.get("birthday", {}).get("month", "0") or 0),
            int(it.get("birthday", {}).get("day", "0") or 0),
            str(it.get("user", {}).get("nickname", "")),
        )
    )
    return out


def build_user_payload(member: dict[str, Any] | None) -> dict[str, str] | None:
    if not isinstance(member, dict):
        return None
    uid = sanitize_text(member.get("user_id"))
    if not uid:
        return None
    nick = sanitize_opt(member.get("card")) or sanitize_text(member.get("nickname"))
    user: dict[str, str] = {"user_id": uid, "nickname": nick}
    acc = sanitize_opt(member.get("nickname"))
    if acc and acc != nick:
        user["account_nickname"] = acc
    return user


def build_member_identity(member: dict[str, Any]) -> dict[str, str] | None:
    role = sanitize_opt(member.get("role"))
    if role not in ROLE_NAME_MAP:
        return None
    out: dict[str, str] = {"role": role, "role_name": ROLE_NAME_MAP[role]}
    put_opt(out, "level", member.get("level"))
    put_opt(out, "title", member.get("title"))
    return out


def build_member_payload(member: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(member, dict):
        return None
    user = build_user_payload(member)
    ident = build_member_identity(member)
    if user is None or ident is None:
        return None
    return {"user": user, "member": ident}


def build_group_meta(context: GroupQueryContext, include_name: bool = True) -> dict[str, Any]:
    g: dict[str, Any] = {"group_id": str(context.group_id or "")}
    if include_name and context.group_name:
        put_opt(g, "name", context.group_name)
    return g


def build_candidate(member: dict[str, Any]) -> dict[str, str]:
    c: dict[str, str] = {"user_id": sanitize_text(member.get("user_id"))}
    put_opt(c, "nickname", member.get("card") or member.get("nickname"))
    put_opt(c, "role", member.get("role"))
    put_opt(c, "role_name", ROLE_NAME_MAP.get(str(member.get("role", ""))))
    return c


def format_result(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Core query functions (also used directly by FunctionTool wrappers)
# ---------------------------------------------------------------------------


async def query_member_identity(event: Any, target: Any = "") -> str:
    ctx = get_group_query_context(event)
    if ctx.error:
        return format_result({"ok": False, "error": ctx.error})
    try:
        res = await resolve_member_for_query(ctx, target)
    except Exception:  # noqa: BLE001
        return format_result({"ok": False, "error": "query_failed"})
    if res.error:
        out: dict[str, Any] = {"ok": False, "error": res.error}
        if res.candidates:
            out["candidates"] = [build_candidate(c) for c in res.candidates[:GROUP_MEMBER_CANDIDATE_LIMIT]]
        return format_result(out)
    mp = build_member_payload(res.member)
    if mp is None:
        return format_result({"ok": False, "error": "member_not_found"})
    g = build_group_meta(ctx)
    g["member"] = mp["member"]
    return format_result({"ok": True, "user": mp["user"], "group": g})


async def query_admin_list(event: Any, scope: Any = "all") -> str:
    ctx = get_group_query_context(event)
    if ctx.error:
        return format_result({"ok": False, "error": ctx.error})
    st = sanitize_text(scope or "all").strip().lower() or "all"
    if st not in GROUP_MANAGEMENT_SCOPES:
        st = "all"
    try:
        members = await fetch_group_member_list(ctx)
    except Exception:  # noqa: BLE001
        return format_result({"ok": False, "error": "query_failed"})
    owner = next((m for m in members if m.get("role") == "owner"), None)
    admins = [m for m in members if m.get("role") == "admin"]
    out: dict[str, Any] = {"ok": True, "group": build_group_meta(ctx)}
    if st in ("all", "owner"):
        out["owner"] = build_member_payload(owner) if owner else None
    if st in ("all", "admin"):
        out["admins"] = [p for m in admins if (p := build_member_payload(m))]
    return format_result(out)


async def query_member_birthday(event: Any, target: Any = "") -> str:
    ctx = get_group_query_context(event)
    if ctx.error:
        return format_result({"ok": False, "error": ctx.error})
    try:
        res = await resolve_member_for_query(ctx, target)
    except Exception:  # noqa: BLE001
        return format_result({"ok": False, "error": "query_failed"})
    if res.error:
        out: dict[str, Any] = {"ok": False, "error": res.error}
        if res.candidates:
            out["candidates"] = [build_candidate(c) for c in res.candidates[:GROUP_MEMBER_CANDIDATE_LIMIT]]
        return format_result(out)
    user = build_user_payload(res.member)
    if user is None:
        return format_result({"ok": False, "error": "member_not_found"})
    b = await fetch_member_birthday(ctx, res.member or {})
    if b is None:
        return format_result({"ok": False, "error": "birthday_not_found"})
    return format_result({"ok": True, "user": user, "group": build_group_meta(ctx), "birthday": b})


async def query_upcoming_birthdays(event: Any, days: Any = UPCOMING_BIRTHDAY_DEFAULT_DAYS) -> str:
    ctx = get_group_query_context(event)
    if ctx.error:
        return format_result({"ok": False, "error": ctx.error})
    nd = normalize_upcoming_days(days)
    try:
        members = await fetch_group_member_list(ctx)
    except Exception:  # noqa: BLE001
        return format_result({"ok": False, "error": "query_failed"})
    bs = await collect_upcoming_birthdays(ctx, members, nd, date.today())
    return format_result({"ok": True, "group": build_group_meta(ctx), "days": nd, "birthdays": bs})


# ---------------------------------------------------------------------------
# FunctionTool declarations for official context.add_llm_tools()
# ---------------------------------------------------------------------------

if FunctionTool is not None:

    @dataclass
    class GroupMemberIdentityTool(FunctionTool):  # type: ignore[misc]
        name: str = TOOL_MEMBER_IDENTITY
        description: str = (
            "查询当前群内某个成员的群身份（群主/管理员/成员）、群等级、专属头衔和群名片昵称。"
            "用户询问某人的群头衔、群等级、群身份或是不是管理时调用。"
            "只能查当前群，target 支持 QQ号、@文本、群昵称或账号昵称，留空查当前发言人。"
        )
        parameters: dict[str, Any] = field(default_factory=lambda: {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "要查询的成员（QQ号、@文本、群昵称或账号昵称），留空查本轮发言人。"},
            },
        })

        async def run(self, event: Any, target: str = "") -> str:
            return await query_member_identity(event, target=target)

    @dataclass
    class GroupAdminListTool(FunctionTool):  # type: ignore[misc]
        name: str = TOOL_ADMIN_LIST
        description: str = (
            "查询当前群的群主和管理员名单。"
            "只有用户询问群主是谁、群管理员有哪些或群管理身份时才调用；只能查当前群。"
        )
        parameters: dict[str, Any] = field(default_factory=lambda: {
            "type": "object",
            "properties": {
                "scope": {"type": "string", "enum": ["all", "owner", "admin"], "description": "查询范围：all（默认，群主+管理员）、owner（仅群主）、admin（仅管理员）。"},
            },
        })

        async def run(self, event: Any, scope: str = "all") -> str:
            return await query_admin_list(event, scope=scope)

    @dataclass
    class GroupMemberBirthdayTool(FunctionTool):  # type: ignore[misc]
        name: str = TOOL_MEMBER_BIRTHDAY
        description: str = (
            "查询当前群内某个成员的生日月日（只含月和日，不含年份）。"
            "只有用户询问群友生日、某个人生日时才调用；只能查当前群。"
        )
        parameters: dict[str, Any] = field(default_factory=lambda: {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "要查询的成员（QQ号、@文本、群昵称或账号昵称），留空查本轮发言人。"},
            },
        })

        async def run(self, event: Any, target: str = "") -> str:
            return await query_member_birthday(event, target=target)

    @dataclass
    class GroupUpcomingBirthdaysTool(FunctionTool):  # type: ignore[misc]
        name: str = TOOL_UPCOMING_BIRTHDAYS
        description: str = (
            "查询当前群未来一段时间内过生日的成员（只含生日月日，不含年份）。"
            "用户询问最近、未来或接下来多少天内有没有群友生日时调用；只能查当前群。"
        )
        parameters: dict[str, Any] = field(default_factory=lambda: {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "向后查询天数（含今天），默认 7，范围 1~366。"},
            },
        })

        async def run(self, event: Any, days: int = UPCOMING_BIRTHDAY_DEFAULT_DAYS) -> str:
            return await query_upcoming_birthdays(event, days=days)


def install_group_identity_tools(plugin: Any) -> list[str]:
    """Register enabled group identity tools onto context, returning registered tool names."""
    cfg = plugin.config
    master = _bool_cfg(cfg, "group_identity_tools_enabled", True)
    birthday_on = _bool_cfg(cfg, "group_birthday_tools_enabled", True)
    names: list[str] = []
    tools: list[Any] = []

    if master:
        tools.append(GroupMemberIdentityTool())
        tools.append(GroupAdminListTool())
        names.extend(IDENTITY_ROLE_TOOLS)
        if birthday_on:
            tools.append(GroupMemberBirthdayTool())
            tools.append(GroupUpcomingBirthdaysTool())
            names.extend(IDENTITY_BIRTHDAY_TOOLS)

    if not tools:
        return []
    plugin.context.add_llm_tools(*tools)
    return names


def uninstall_group_identity_tools(plugin: Any) -> None:
    names = getattr(plugin, "_group_identity_tool_names", None) or list(ALL_GROUP_IDENTITY_TOOLS)
    for n in names:
        try:
            plugin.context.unregister_llm_tool(n)
        except Exception:  # noqa: BLE001
            pass
    plugin._group_identity_tool_names = []


def _bool_cfg(cfg: Any, key: str, default: bool) -> bool:
    try:
        v = cfg.get(key, default)
    except Exception:  # noqa: BLE001
        return default
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v) if v is not None else default
