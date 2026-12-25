from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from astrbot.api.message_components import Reply
from core.reaction import emoji_id, emoji_label

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import astrbot_plugin_better_qq_chat.main as plugin_main
from core.rules import Cooldown


class FakeBot:
    def __init__(self, handler=None, fail_poke=False):
        self.calls: list[tuple[str, dict]] = []
        self.handler = handler
        self.fail_poke = fail_poke

    async def call_action(self, action, **params):
        self.calls.append((action, params))
        if action in ("group_poke", "send_poke") and self.fail_poke:
            raise RuntimeError('{"result": 299, "errMsg": "本群每分钟只能发5条消息"}')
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
        umo=None,
        raw_message=None,
        is_admin=False,
    ):
        self._group = group
        self._sender = sender
        self._self = self_id
        self._messages = messages if messages is not None else []
        self._admin = is_admin
        self.unified_msg_origin = umo or (
            f"napcat:GroupMessage:{group}" if group else f"napcat:FriendMessage:{sender}"
        )
        self.message_str = ""
        self.message_obj = SimpleNamespace(
            message_id="100", raw_message=raw_message or {}, message=[]
        )
        self.bot = FakeBot(self._handle)
        self._extras = {}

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


class OldImprovementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plugin = object.__new__(plugin_main.BetterQQChatPlugin)
        self.plugin.config = {
            "enable": True,
            "audit_enabled": False,
            "poke_back_enabled": True,
            "poke_back_probability": 1.0,
            "poke_back_cooldown": 0,
            "poke_back_allow_private": True,
            "poke_back_mode": "coexist",
            "follow_poke_enabled": True,
            "follow_poke_probability": 1.0,
            "follow_poke_cooldown": 0,
            "follow_poke_groups": "11111",
            "blocked_groups": "22222",
            "reaction_tool_enabled": True,
            "reaction_follow_enabled": True,
            "reaction_follow_probability": 1.0,
            "reaction_follow_cooldown": 0,
            "reaction_max_faces": 1,
            "reaction_received_notice_enabled": False,
            "recall_tool_enabled": True,
            "recall_allow_others": True,
            "recall_own_max_age_seconds": 300,
            "avatar_tool_enabled": True,
            "avatar_cache_seconds": 604800,
            "ban_status_notice_enabled": True,
        }
        self.plugin.data_dir = Path(self.tmp.name)
        self.plugin.follow_cd = Cooldown(0)
        self.plugin.poke_back_cd = Cooldown(0)
        self.plugin.react_cd = Cooldown(0)
        self.plugin._reacted = {}
        self.plugin._last_poked = {}
        self.plugin._ensure_runtime_state()

    def tearDown(self):
        self.tmp.cleanup()

    # 1) follow_poke_groups 只约束跟戳，不影响反戳与跟贴

    def test_follow_whitelist_does_not_restrict_poke_back_or_react_follow(self):
        # 当前群 30001 不在 follow_poke_groups(11111) 中，但未进 blocked_groups
        ev = FakeEvent(group="30001")
        # 反戳应执行
        poke = plugin_main.PokeNotice(
            user_id="20001", target_id="999", group_id="30001", self_id="999"
        )
        asyncio.run(self.plugin._handle_poke_notice(ev, poke))
        actions = [c[0] for c in ev.bot.calls]
        self.assertIn("group_poke", actions)

        # 跟贴也不受 follow_poke_groups 限制（另起一个没冷却的 event 避免 poke 影响判断）
        ev2 = FakeEvent(
            group="30001",
            raw_message={
                "post_type": "notice",
                "notice_type": "group_msg_emoji_like",
                "group_id": 30001,
                "user_id": 123,
                "message_id": 456,
                "is_add": True,
                "likes": [{"emoji_id": "76", "count": 1}],
                "self_id": 999,
            },
        )
        asyncio.run(self.plugin.on_notice(ev2))
        self.assertIn("set_msg_emoji_like", [c[0] for c in ev2.bot.calls])

        # 黑名单 blocked_groups=22222 则跟戳/反戳都拦
        ev3 = FakeEvent(group="22222")
        poke3 = plugin_main.PokeNotice(
            user_id="20001", target_id="999", group_id="22222", self_id="999"
        )
        asyncio.run(self.plugin._handle_poke_notice(ev3, poke3))
        self.assertEqual(ev3.bot.calls, [])

    def test_cooldown_hot_reload_from_config(self):
        self.plugin.follow_cd = Cooldown(30)
        self.plugin.config["follow_poke_groups"] = ""
        self.plugin.config["follow_poke_cooldown"] = 5
        # 冷却秒数在每次处理时从配置读取
        self.assertEqual(self.plugin.follow_cd.seconds, 30)
        ev = FakeEvent(group="30001")
        poke = plugin_main.PokeNotice(
            user_id="20001", target_id="20002", group_id="30001", self_id="999"
        )
        asyncio.run(self.plugin._handle_poke_notice(ev, poke))
        self.assertEqual(self.plugin.follow_cd.seconds, 5)

    # 2) emoji 名称与 qq_react auto

    def test_emoji_chinese_and_doge(self):
        self.assertEqual(emoji_id("狗头"), "179")
        self.assertEqual(emoji_id("doge"), "179")
        self.assertEqual(emoji_id("爱心"), "66")
        self.assertEqual(emoji_id("点赞"), "76")
        self.assertEqual(emoji_label("179"), "狗头")

    def test_qq_react_auto(self):
        ev = FakeEvent()
        r = asyncio.run(self.plugin.qq_react(ev, emoji="狗头", message="auto"))
        self.assertIn("狗头", r)
        self.assertEqual(ev.bot.calls[-1][1]["message_id"], 100)

        ev2 = FakeEvent(messages=[Reply(id="888", sender_id=123)])
        asyncio.run(self.plugin.qq_react(ev2, emoji="heart", message="auto"))
        self.assertEqual(ev2.bot.calls[-1][1]["message_id"], 888)

    # 3) qq_recall last & 时间窗

    def test_recall_last_bot_message(self):
        async def handler(action, **params):
            if action == "get_group_msg_history":
                return {
                    "messages": [
                        {"message_id": 50, "user_id": "999", "sender": {"user_id": "999"}, "time": time.time() - 10, "message": [{"type": "text", "data": {"text": "用户1"}}]},
                        {"message_id": 60, "user_id": "123", "sender": {"user_id": "123"}, "time": time.time() - 5, "message": [{"type": "text", "data": {"text": "群友说话"}}]},
                        {"message_id": 61, "user_id": "999", "sender": {"user_id": "999"}, "time": time.time() - 3, "message": [{"type": "text", "data": {"text": "这是我的最后一句话"}}]},
                    ]
                }
            return {}

        ev = FakeEvent()
        ev.bot = FakeBot(handler)
        r = asyncio.run(self.plugin.qq_recall(ev, message="last"))
        self.assertIn("已撤回", r)
        self.assertIn("最后一句话", r)
        self.assertEqual(ev.bot.calls[-1], ("delete_msg", {"message_id": 61, "self_id": "999"}))

    def test_recall_own_old_message_window_for_non_admin(self):
        async def handler(action, **params):
            if action == "get_msg":
                return {"time": time.time() - 3600}
            return {}

        ev = FakeEvent(messages=[Reply(id="77", sender_id=999)], is_admin=False)
        ev.bot = FakeBot(handler)
        r = asyncio.run(self.plugin.qq_recall(ev, message="quoted"))
        self.assertIn("超过", r)
        self.assertNotIn("delete_msg", [c[0] for c in ev.bot.calls])

    # 4) qq_avatar 缓存与发送失败透传

    def test_avatar_cache_and_send_failure(self):
        self.plugin._avatar_desc_cache["12345"] = (time.time(), "一只蓝色鲸鱼")

        async def _should_not_call(url):
            raise AssertionError("命中缓存时不应再调用视觉模型")

        self.plugin._describe_avatar = _should_not_call

        class SendFailEvent(FakeEvent):
            async def send(self, chain):
                raise RuntimeError("send failed")

        ev = SendFailEvent()
        r = asyncio.run(self.plugin.qq_avatar(ev, user="12345", send_to_chat=True))
        self.assertIn("头像图片发送失败", r)
        self.assertIn("一只蓝色鲸鱼", r)

    # 5) 私聊 last_poked 分开存 & 禁言/解禁 notice

    def test_last_poked_private_separate(self):
        ev1 = FakeEvent(group=None, sender="1001")
        ev2 = FakeEvent(group=None, sender="1002")
        self.plugin.config["poke_back_enabled"] = False
        asyncio.run(self.plugin._handle_poke_notice(ev1, plugin_main.PokeNotice("1001", "999", "", "999")))
        asyncio.run(self.plugin._handle_poke_notice(ev2, plugin_main.PokeNotice("1002", "999", "", "999")))
        self.assertIn("private:1001", self.plugin._last_poked)
        self.assertIn("private:1002", self.plugin._last_poked)
        self.assertNotIn("_private", self.plugin._last_poked)

    def test_ban_and_lift_notice_updates_model_context(self):
        ban_ev = FakeEvent(group="30001", raw_message={
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 30001,
            "user_id": 999,
            "operator_id": 111,
            "duration": 600,
            "self_id": 999,
        })
        asyncio.run(self.plugin.on_notice(ban_ev))
        req = SimpleNamespace(system_prompt="base", extra_user_content_parts=[])
        asyncio.run(self.plugin.inject_reaction_and_ban_notes(ban_ev, req))
        self.assertEqual(len(req.extra_user_content_parts), 1)
        self.assertIn("禁言", req.extra_user_content_parts[0].text)
        self.assertTrue(self.plugin._auto_action_blocked("30001"))

        lift_ev = FakeEvent(group="30001", raw_message={
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "lift_ban",
            "group_id": 30001,
            "user_id": 999,
            "operator_id": 111,
            "duration": 0,
            "self_id": 999,
        })
        asyncio.run(self.plugin.on_notice(lift_ev))
        self.assertFalse(self.plugin._auto_action_blocked("30001"))

    def test_poke_299_no_fallback_to_send_poke(self):
        self.plugin.config["follow_poke_groups"] = ""
        ev = FakeEvent(group="30001")
        ev.bot = FakeBot(fail_poke=True)
        poke = plugin_main.PokeNotice("20001", "20002", "30001", "999")
        asyncio.run(self.plugin._handle_poke_notice(ev, poke))
        # 只调用一次 group_poke，未回退 send_poke
        actions = [c[0] for c in ev.bot.calls]
        self.assertEqual(actions, ["group_poke"])
        self.assertTrue(self.plugin._auto_action_blocked("30001"))


if __name__ == "__main__":
    unittest.main()
