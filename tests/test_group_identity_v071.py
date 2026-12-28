"""Offline tests for group identity tools merged from AstrNa (no model API calls)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.group_identity import (  # noqa: E402
    ALL_GROUP_IDENTITY_TOOLS,
    TOOL_ADMIN_LIST,
    TOOL_MEMBER_BIRTHDAY,
    TOOL_MEMBER_IDENTITY,
    TOOL_UPCOMING_BIRTHDAYS,
    days_until_birthday,
    install_group_identity_tools,
    query_admin_list,
    query_member_birthday,
    query_member_identity,
    query_upcoming_birthdays,
    uninstall_group_identity_tools,
)

MEMBERS = [
    {"user_id": "10001", "card": "张三", "nickname": "三哥", "role": "owner", "level": "50", "title": "镇群之宝"},
    {"user_id": "10002", "card": "李四", "nickname": "阿四", "role": "admin", "level": "40", "title": "气氛组"},
    {"user_id": "10003", "card": "王五", "nickname": "五仔", "role": "member", "level": "12", "title": ""},
    {"user_id": "10004", "card": "张伟", "nickname": "阿伟", "role": "member", "level": "20", "title": ""},
]

BIRTHDAYS = {
    "10001": {"birthday_month": 2, "birthday_day": 14, "age": 24},  # year must never be exposed
    "10002": {"birthday_month": "8", "birthday_day": "15"},
    "10003": {"birthday_month": 2, "birthday_day": 31},  # invalid date -> filtered
    "10004": {"birthday_month": 0, "birthday_day": 1},  # invalid -> filtered
}


def make_event(platform: str = "aiocqhttp", group_id: str | None = "888888", call_action=None):
    async def default_action(action, **kwargs):
        if action == "get_group_member_info":
            uid = str(kwargs.get("user_id"))
            return next((m for m in MEMBERS if m["user_id"] == uid), None)
        if action == "get_group_member_list":
            return MEMBERS
        if action == "get_stranger_info":
            return BIRTHDAYS.get(str(kwargs.get("user_id")))
        return None

    msg = SimpleNamespace(
        group_id=group_id,
        group=SimpleNamespace(group_name="测试群") if group_id else None,
        sender=SimpleNamespace(user_id="10003"),
        self_id="77777",
    )
    return SimpleNamespace(
        get_platform_name=lambda: platform,
        message_obj=msg,
        bot=SimpleNamespace(call_action=call_action or default_action),
    )


class GroupIdentityQueryTests(unittest.IsolatedAsyncioTestCase):
    async def test_member_identity_by_qq_nickname_and_default_sender(self) -> None:
        ev = make_event()
        r1 = json.loads(await query_member_identity(ev, target="10001"))
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["user"]["nickname"], "张三")
        self.assertEqual(r1["group"]["member"]["role_name"], "群主")
        self.assertEqual(r1["group"]["member"]["title"], "镇群之宝")

        # fuzzy by account nickname
        r2 = json.loads(await query_member_identity(ev, target="五仔"))
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["user"]["user_id"], "10003")

        # empty target = current speaker (10003)
        r3 = json.loads(await query_member_identity(ev, target=""))
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["user"]["user_id"], "10003")

        # "@10002" text extraction
        r4 = json.loads(await query_member_identity(ev, target="[At:10002]"))
        self.assertTrue(r4["ok"])
        self.assertEqual(r4["user"]["user_id"], "10002")

    async def test_member_identity_ambiguity_returns_candidates_and_sanitizes(self) -> None:
        ev = make_event()
        # "张" fuzzy matches 张三 and 张伟 -> ambiguous with candidates
        res = json.loads(await query_member_identity(ev, target="张"))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "ambiguous_member")
        self.assertEqual(len(res["candidates"]), 2)

        # angle brackets sanitized into fullwidth so no HTML/mention injection
        res2 = json.loads(await query_member_identity(ev, target="<script>"))
        self.assertIn(res2.get("error"), ("member_not_found",))

    async def test_admin_list_scopes(self) -> None:
        ev = make_event()
        r_all = json.loads(await query_admin_list(ev, "all"))
        self.assertEqual(r_all["owner"]["user"]["nickname"], "张三")
        self.assertEqual(len(r_all["admins"]), 1)
        r_admin = json.loads(await query_admin_list(ev, "admin"))
        self.assertNotIn("owner", r_admin)
        self.assertEqual(r_admin["admins"][0]["user"]["nickname"], "李四")

    async def test_birthday_queries_only_month_day_no_year_and_filters_invalid(self) -> None:
        ev = make_event()
        b1 = json.loads(await query_member_birthday(ev, target="10001"))
        self.assertTrue(b1["ok"])
        self.assertEqual(b1["birthday"], {"month": "2", "day": "14"})
        self.assertNotIn("24", json.dumps(b1["birthday"]))  # age/year excluded
        self.assertNotIn("year", json.dumps(b1["birthday"]).lower())

        # invalid Feb 31 must return birthday_not_found
        b2 = json.loads(await query_member_birthday(ev, target="10003"))
        self.assertFalse(b2["ok"])
        self.assertEqual(b2["error"], "birthday_not_found")

        # non-public birthday returns birthday_not_found
        async def none_bday(action, **kw):
            if action == "get_group_member_info":
                return MEMBERS[0]
            return None
        b3 = json.loads(await query_member_birthday(make_event(call_action=none_bday), target="10001"))
        self.assertFalse(b3["ok"])

    async def test_upcoming_birthdays_and_days_normalization(self) -> None:
        ev = make_event()
        res = json.loads(await query_upcoming_birthdays(ev, days=366))
        self.assertTrue(res["ok"])
        self.assertEqual(res["days"], 366)
        # only valid birthdays from 10001 (2/14) and 10002 (8/15) appear
        ids = {item["user"]["user_id"] for item in res["birthdays"]}
        self.assertEqual(ids, {"10001", "10002"})
        # sorted by days_until ascending
        dus = [item["days_until"] for item in res["birthdays"]]
        self.assertEqual(dus, sorted(dus))

        # invalid days falls back to 7
        res7 = json.loads(await query_upcoming_birthdays(ev, days=99999))
        self.assertEqual(res7["days"], 7)

        self.assertEqual(days_until_birthday({"month": "2", "day": "29"}, __import__("datetime").date(2023, 2, 28)), 366 if __import__("datetime").date(2024, 2, 29) else 0)

    async def test_platform_and_private_guards(self) -> None:
        r1 = json.loads(await query_member_identity(make_event(platform="webchat"), "10001"))
        self.assertEqual(r1["error"], "unsupported_platform")
        r2 = json.loads(await query_member_identity(make_event(group_id=None), "10001"))
        self.assertEqual(r2["error"], "not_group_chat")


class InstallToggleTests(unittest.TestCase):
    def test_install_and_uninstall_respect_switches_and_no_leak(self) -> None:
        registered = []
        unregistered = []

        class Ctx:
            def add_llm_tools(self, *tools):
                registered.extend(t.name for t in tools)

            def unregister_llm_tool(self, name):
                unregistered.append(name)

        p = SimpleNamespace(context=Ctx(), config={"group_identity_tools_enabled": True, "group_birthday_tools_enabled": True})
        names = install_group_identity_tools(p)
        p._group_identity_tool_names = names
        self.assertEqual(set(names), set(ALL_GROUP_IDENTITY_TOOLS))
        self.assertEqual(len(registered), 4)
        uninstall_group_identity_tools(p)
        self.assertEqual(set(unregistered), set(ALL_GROUP_IDENTITY_TOOLS))

        # master off -> 0 registered
        registered.clear()
        p_off = SimpleNamespace(context=Ctx(), config={"group_identity_tools_enabled": False})
        self.assertEqual(install_group_identity_tools(p_off), [])
        self.assertEqual(registered, [])

        # birthday off -> only 2 identity role tools
        registered.clear()
        p_boff = SimpleNamespace(context=Ctx(), config={"group_identity_tools_enabled": True, "group_birthday_tools_enabled": False})
        names_b = install_group_identity_tools(p_boff)
        self.assertEqual(set(names_b), {TOOL_MEMBER_IDENTITY, TOOL_ADMIN_LIST})
        self.assertEqual(set(registered), {TOOL_MEMBER_IDENTITY, TOOL_ADMIN_LIST})
        self.assertNotIn(TOOL_MEMBER_BIRTHDAY, registered)
        self.assertNotIn(TOOL_UPCOMING_BIRTHDAYS, registered)


if __name__ == "__main__":
    unittest.main()
