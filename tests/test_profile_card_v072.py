"""Offline tests for qq_profile_card tool (mocked OneBot, zero network/model calls)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from astrbot.api.message_components import At, Reply  # noqa: E402

import core.profile_card as pc  # noqa: E402
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))
from astrbot_plugin_better_qq_chat import main as plugin_main  # noqa: E402

RICH_RAW = {
    "user_id": 555666,
    "uid": "u_internal_secret",
    "nickname": "阿明",
    "remark": "小明备注",
    "long_nick": "今天也是元气满满的一天",
    "qqLevel": 68,
    "age": 26,
    "sex": "male",
    "birthday_month": 10,
    "birthday_day": 2,
    "birthday_year": 1999,
    "qid": "aming2026",
    "is_vip": True,
    "is_years_vip": True,
    "vip_level": 8,
    "reg_time": 1441166400,
    "status": 10,
    "login_days": 0,
    "phone_num": "13800138000",
    "email": "secret@example.com",
}


def make_event(*, platform: str = "aiocqhttp", group_id: str | None = "888", sender: str = "555666", comps=None, raw=None):
    calls: list[tuple[str, dict]] = []
    raw_data = dict(RICH_RAW)
    if raw is not None:
        raw_data = raw

    async def fake_call(action, **kw):
        calls.append((action, kw))
        if action == "get_stranger_info":
            return dict(raw_data, user_id=kw.get("user_id"))
        if action == "get_group_member_list":
            return [
                {"user_id": "555666", "card": "阿明", "nickname": "明仔"},
                {"user_id": "777888", "card": "阿红", "nickname": "小红"},
            ]
        if action == "get_friend_list":
            return [{"user_id": "555666", "remark": "阿明", "nickname": "明仔"}, {"user_id": "777888", "remark": "小红", "nickname": "红姐"}]
        return None

    msg = SimpleNamespace(message_id=12345, message=list(comps or []), group_id=group_id)
    ev = SimpleNamespace(
        bot=SimpleNamespace(call_action=fake_call),
        message_obj=msg,
        get_platform_name=lambda: platform,
        get_sender_id=lambda: sender,
        get_group_id=lambda: (group_id or ""),
        get_self_id=lambda: "999999",
        get_messages=lambda: list(comps or []),
        is_admin=lambda: False,
    )
    ev._calls = calls
    return ev


class ProfileCardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        pc._FRIEND_CACHE["ts"] = 0.0
        pc._FRIEND_CACHE["items"] = []

    async def test_private_chat_default_sender_queries_counterpart(self) -> None:
        # Private chat: group_id is None, sender is 555666 (counterpart)
        ev = make_event(group_id=None, sender="555666")
        res = json.loads(await pc.query_profile_card(ev))
        self.assertTrue(res["ok"])
        self.assertEqual(ev._calls[0][0], "get_stranger_info")
        self.assertEqual(ev._calls[0][1]["user_id"], 555666)
        u = res["user"]
        self.assertEqual(u["nickname"], "阿明")
        self.assertEqual(u["remark"], "小明备注")
        self.assertEqual(u["signature"], "今天也是元气满满的一天")
        self.assertEqual(u["qq_level"], 68)
        self.assertEqual(u["sex"], "男")
        self.assertEqual(u["birthday"], {"month": "10", "day": "2"})
        self.assertTrue(u["vip"].startswith("年费SVIP"))
        self.assertEqual(u["registered"], "2015-09")
        self.assertEqual(u["qid"], "aming2026")

    async def test_sensitive_and_invalid_fields_never_leak(self) -> None:
        ev = make_event(group_id=None, raw=dict(RICH_RAW, birthday_month=2, birthday_day=31, sex="unknown"))
        out = await pc.query_profile_card(ev)
        for forbidden in ("phone_num", "13800138000", "email", "secret@", "uid", "u_internal_secret", "birthday_year", "1999", "login_days"):
            self.assertNotIn(forbidden, out, f"sensitive token leaked: {forbidden}")
        res = json.loads(out)
        self.assertNotIn("birthday", res["user"])  # Feb 31 invalid -> omitted
        self.assertEqual(res["user"]["sex"], "保密")

    async def test_explicit_qq_self_quoted_at_resolution(self) -> None:
        ev_num = make_event(group_id=None)
        r1 = json.loads(await pc.query_profile_card(ev_num, user="12345678"))
        self.assertEqual(r1["user"]["user_id"], "12345678")

        ev_self = make_event(group_id=None)
        r2 = json.loads(await pc.query_profile_card(ev_self, user="self"))
        self.assertEqual(r2["user"]["user_id"], "999999")

        # quoted_sender via Reply component
        rep = Reply(id="1")
        rep.sender_id = "333444"
        ev_q = make_event(comps=[rep])
        r3 = json.loads(await pc.query_profile_card(ev_q, user="quoted_sender"))
        self.assertEqual(r3["user"]["user_id"], "333444")

        # at via At component
        at = At(qq=777888)
        ev_a = make_event(comps=[at], sender="111111")
        r4 = json.loads(await pc.query_profile_card(ev_a, user="at"))
        self.assertEqual(r4["user"]["user_id"], "777888")

    async def test_nickname_resolution_unique_and_ambiguous(self) -> None:
        ev = make_event()
        r = json.loads(await pc.query_profile_card(ev, user="阿红"))
        self.assertTrue(r["ok"])
        self.assertEqual(r["user"]["user_id"], "777888")

        # ambiguous nickname "阿" (matches 阿明 & 阿红) -> candidates returned
        ev2 = make_event()
        r2 = json.loads(await pc.query_profile_card(ev2, user="阿"))
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["error"], "ambiguous_user")
        self.assertGreaterEqual(len(r2["candidates"]), 2)

    def test_main_entry_imports_install_functions(self) -> None:
        self.assertTrue(callable(getattr(plugin_main, "install_profile_card_tool", None)))
        self.assertTrue(callable(getattr(plugin_main, "uninstall_profile_card_tool", None)))

    async def test_platform_guard_and_tool_registration_lifecycle(self) -> None:
        ev_bad = make_event(platform="webchat", group_id=None)
        r = json.loads(await pc.query_profile_card(ev_bad))
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "unsupported_platform")

        reg = []
        unreg = []

        class Ctx:
            def add_llm_tools(self, *tools):
                reg.extend(t.name for t in tools)

            def unregister_llm_tool(self, name):
                unreg.append(name)

        p = SimpleNamespace(context=Ctx(), config={"profile_card_tool_enabled": True})
        names = pc.install_profile_card_tool(p)
        self.assertEqual(names, ["qq_profile_card"])
        self.assertEqual(reg, ["qq_profile_card"])
        pc.uninstall_profile_card_tool(p)
        self.assertEqual(unreg, ["qq_profile_card"])

        p_off = SimpleNamespace(context=Ctx(), config={"profile_card_tool_enabled": False})
        reg.clear()
        self.assertEqual(pc.install_profile_card_tool(p_off), [])
        self.assertEqual(reg, [])


if __name__ == "__main__":
    unittest.main()
