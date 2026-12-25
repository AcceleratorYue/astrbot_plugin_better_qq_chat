from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from astrbot.api.message_components import Reply

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import astrbot_plugin_better_qq_chat.main as plugin_main


class FakeBot:
    def __init__(self, handler=None):
        self.calls: list[tuple[str, dict]] = []
        self.handler = handler

    async def call_action(self, action, **params):
        self.calls.append((action, params))
        if self.handler:
            return await self.handler(action, **params)
        return {}


class FakeEvent:
    def __init__(
        self,
        *,
        group="30001",
        sender="20001",
        self_id="999",
        messages=None,
        is_admin=False,
        umo="napcat:GroupMessage:30001",
        raw_message=None,
    ):
        self._group = group
        self._sender = sender
        self._self = self_id
        self._messages = messages if messages is not None else []
        self._admin = is_admin
        self.unified_msg_origin = umo
        self.message_str = ""
        self.message_obj = SimpleNamespace(
            message_id="100", raw_message=raw_message or {}, message=[]
        )
        self.bot = FakeBot(self._handle)
        self._extras = {}
        self._send_raises = False
        self.sent = []

    async def _handle(self, action, **params):
        return {}

    def get_platform_name(self):
        return "aiocqhttp"

    def get_group_id(self):
        return self._group

    def get_sender_id(self):
        return self._sender

    def get_self_id(self):
        return self._self

    def get_messages(self):
        return self._messages

    def is_admin(self):
        return self._admin

    def set_extra(self, key, value):
        self._extras[key] = value

    def get_extra(self, key, default=None):
        return self._extras.get(key, default)

    async def send(self, chain):
        self.sent.append(chain)


class NewToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plugin = object.__new__(plugin_main.BetterQQChatPlugin)
        self.plugin.config = {
            "enable": True,
            "audit_enabled": False,
            "like_tool_enabled": True,
            "like_max_times": 5,
            "like_cooldown_seconds": 3600,
            "emoji_likes_tool_enabled": True,
            "forward_tool_enabled": True,
            "reaction_received_notice_enabled": True,
            "reaction_received_min_interval": 0,
            "reaction_follow_enabled": False,
            "send_failure_notice": False,
            "poke_tool_enabled": True,
        }
        self.plugin.data_dir = Path(self.tmp.name)
        self.plugin._ensure_runtime_state()

    def tearDown(self):
        self.tmp.cleanup()

    # ---- qq_like / qq_like_info ---- #

    def test_qq_like_success_and_cooldown(self):
        ev = FakeEvent()
        r1 = asyncio.run(self.plugin.qq_like(ev, user="sender", times=3))
        self.assertIn("3", r1)
        self.assertNotIn("20001", r1)  # 结果提示不带 QQ 号
        self.assertEqual(ev.bot.calls[0][0], "send_like")
        self.assertEqual(ev.bot.calls[0][1]["user_id"], "20001")
        self.assertEqual(ev.bot.calls[0][1]["times"], 3)

        r2 = asyncio.run(self.plugin.qq_like(ev, user="20001", times=1))
        self.assertIn("冷却", r2)
        self.assertEqual(len(ev.bot.calls), 1)

    def test_qq_like_self_rejected(self):
        ev = FakeEvent(self_id="999001")
        r = asyncio.run(self.plugin.qq_like(ev, user="999001"))
        self.assertIn("不能给机器人自己", r)
        self.assertEqual(ev.bot.calls, [])

    def test_qq_like_info_self_and_other(self):
        async def handler(action, **params):
            if action == "get_profile_like":
                return {
                    "favoriteInfo": {"total_count": 321, "today_count": 7},
                    "voteInfo": {"new_count": 2},
                }
            return {}

        ev = FakeEvent()
        ev.bot = FakeBot(handler)
        r_self = asyncio.run(self.plugin.qq_like_info(ev, user="self"))
        self.assertIn("321", r_self)
        self.assertIn("机器人自己", r_self)
        self.assertNotIn("user_id", ev.bot.calls[0][1])

        r_other = asyncio.run(self.plugin.qq_like_info(ev, user="12345"))
        self.assertIn("321", r_other)
        self.assertEqual(ev.bot.calls[1][1]["user_id"], "12345")

    # ---- qq_emoji_likes ---- #

    def test_emoji_likes_summary(self):
        async def handler(action, **params):
            if action == "get_msg":
                return {
                    "emoji_likes_list": [
                        {"emoji_id": "179", "likes_cnt": 3},
                        {"emoji_id": "66", "likes_cnt": 2},
                    ]
                }
            return {}

        ev = FakeEvent(messages=[Reply(id="55", sender_id=123)])
        ev.bot = FakeBot(handler)
        r = asyncio.run(self.plugin.qq_emoji_likes(ev))
        self.assertIn("狗头×3", r)
        self.assertIn("爱心×2", r)

    def test_emoji_likes_users_list(self):
        async def handler(action, **params):
            self.assertEqual(action, "get_emoji_likes")
            self.assertEqual(params["emoji_id"], "179")
            self.assertEqual(params["group_id"], "30001")
            return {
                "emoji_like_list": [
                    {"user_id": "111", "nick_name": "小明"},
                    {"user_id": "222", "nick_name": "小红"},
                ]
            }

        ev = FakeEvent(messages=[Reply(id="55", sender_id=123)])
        ev.bot = FakeBot(handler)
        r = asyncio.run(self.plugin.qq_emoji_likes(ev, emoji="狗头"))
        self.assertIn("小明", r)
        self.assertIn("小红", r)
        self.assertIn("2 人", r)

    # ---- qq_forward ---- #

    def test_forward_to_current_group_allowed_for_member(self):
        ev = FakeEvent(messages=[Reply(id="88", sender_id=123)])
        r = asyncio.run(self.plugin.qq_forward(ev))
        self.assertIn("原生转发", r)
        action, params = ev.bot.calls[0]
        self.assertEqual(action, "forward_group_single_msg")
        self.assertEqual(params["message_id"], 88)
        self.assertEqual(params["group_id"], "30001")

    def test_forward_cross_group_requires_admin(self):
        ev = FakeEvent(messages=[Reply(id="88", sender_id=123)])
        r = asyncio.run(self.plugin.qq_forward(ev, target_type="group", target_id="99999"))
        self.assertIn("权限", r)
        self.assertEqual(ev.bot.calls, [])

        # 管理员跨群转发走原生接口
        ev_admin = FakeEvent(messages=[Reply(id="88", sender_id=123)], is_admin=True)
        r2 = asyncio.run(self.plugin.qq_forward(ev_admin, target_type="group", target_id="99999"))
        self.assertIn("原生转发", r2)
        self.assertEqual(ev_admin.bot.calls[0][1]["group_id"], "99999")

    def test_forward_private_admin_and_stale_cache_error(self):
        async def handler(action, **params):
            if action == "forward_friend_single_msg":
                raise RuntimeError("Error: 无法找到消息12345")
            return {}

        ev = FakeEvent(messages=[Reply(id="12345", sender_id=123)], is_admin=True)
        ev.bot = FakeBot(handler)
        r = asyncio.run(
            self.plugin.qq_forward(ev, target_type="private", target_id="123456")
        )
        self.assertIn("缓存", r)
        action, params = ev.bot.calls[0]
        self.assertEqual(action, "forward_friend_single_msg")
        self.assertEqual(params["user_id"], "123456")

    # ---- Bot 被贴表情感知 ---- #

    def test_reaction_received_on_bot_message_recorded_and_injected_once(self):
        async def handler(action, **params):
            if action == "get_msg":
                return {
                    "user_id": 999,
                    "sender": {"user_id": 999},
                    "message": [{"type": "text", "data": {"text": "今天的瓜真甜"}}],
                }
            if action == "get_group_member_info":
                return {"card": "吃瓜小王", "nickname": "小王"}
            return {}

        ev = FakeEvent(raw_message={
            "post_type": "notice",
            "notice_type": "group_msg_emoji_like",
            "group_id": 30001,
            "user_id": 12345,
            "message_id": 777,
            "is_add": True,
            "likes": [{"emoji_id": "179", "count": 1}],
            "self_id": 999,
        })
        ev.bot = FakeBot(handler)
        asyncio.run(self.plugin.on_notice(ev))

        # 即使 reaction_follow_enabled=False，被贴表情感知也生效
        rec = self.plugin._received_reactions[ev.unified_msg_origin]
        self.assertEqual(len(rec), 1)
        self.assertEqual(rec[0]["user_name"], "吃瓜小王")
        self.assertEqual(rec[0]["emoji"], "狗头")

        req = SimpleNamespace(system_prompt="base", extra_user_content_parts=[])
        asyncio.run(self.plugin.inject_reaction_and_ban_notes(ev, req))
        self.assertEqual(len(req.extra_user_content_parts), 1)
        txt = req.extra_user_content_parts[0].text
        self.assertIn("吃瓜小王", txt)
        self.assertIn("狗头", txt)
        self.assertIn("今天的瓜真甜", txt)

        # 第二次请求不重复注入
        req2 = SimpleNamespace(system_prompt="base", extra_user_content_parts=[])
        asyncio.run(self.plugin.inject_reaction_and_ban_notes(ev, req2))
        self.assertEqual(req2.extra_user_content_parts, [])

    def test_reaction_on_other_user_message_ignored(self):
        async def handler(action, **params):
            if action == "get_msg":
                return {"user_id": 55555, "message": [{"type": "text", "data": {"text": "群友发言"}}]}
            return {}

        ev = FakeEvent(raw_message={
            "post_type": "notice",
            "notice_type": "group_msg_emoji_like",
            "group_id": 30001,
            "user_id": 12345,
            "message_id": 778,
            "is_add": True,
            "likes": [{"emoji_id": "179", "count": 1}],
            "self_id": 999,
        })
        ev.bot = FakeBot(handler)
        asyncio.run(self.plugin.on_notice(ev))
        self.assertEqual(self.plugin._received_reactions.get(ev.unified_msg_origin, []), [])

    def test_reaction_cancel_notice_ignored(self):
        ev = FakeEvent(raw_message={
            "post_type": "notice",
            "notice_type": "group_msg_emoji_like",
            "group_id": 30001,
            "user_id": 12345,
            "message_id": 777,
            "is_add": False,
            "likes": [{"emoji_id": "179", "count": 1}],
            "self_id": 999,
        })
        asyncio.run(self.plugin.on_notice(ev))
        self.assertEqual(self.plugin._received_reactions.get(ev.unified_msg_origin, []), [])


if __name__ == "__main__":
    unittest.main()
