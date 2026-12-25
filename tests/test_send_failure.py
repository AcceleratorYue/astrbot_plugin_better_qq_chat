from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from astrbot.api.message_components import Plain
from core.sender import classify_send_error

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import astrbot_plugin_better_qq_chat.main as plugin_main


def make_299_err(limit: int) -> RuntimeError:
    return RuntimeError(
        "<ActionFailed status='failed', retcode=1200, data=None, "
        "message='EventChecker Failed: NTEvent serviceAndMethod:NodeIKernelMsgService/sendMsg "
        "EventRet:\\n{\\n    \"result\": 299,\\n    \"errMsg\": \"本群每分钟只能发"
        f"{limit}条消息\\u0000\"\\n}}\\n'>"
    )


def make_120_err() -> RuntimeError:
    return RuntimeError(
        "<ActionFailed status='failed', retcode=1200, data=None, "
        "message='EventChecker Failed: NTEvent EventRet:\\n{\\n    \"result\": 120,\\n"
        '    "errMsg": ""\\n}\\n\'>'
    )


class FakeResult:
    def __init__(self, texts):
        self.chain = [Plain(text=t) for t in texts]


class FakeEvent:
    def __init__(self, *, umo="napcat:GroupMessage:30001", group="30001", sender="20001", self_id="999"):
        self.unified_msg_origin = umo
        self.message_str = "测试"
        self.message_obj = SimpleNamespace(message_id="100", raw_message={}, message=[])
        self._group = group
        self._sender = sender
        self._self = self_id
        self._extras: dict = {}
        self._result = None
        self.sent_ok: list = []
        # plan: list of Exception or None per call index
        self.fail_plan: dict[int, Exception] = {}
        self._send_count = 0
        self.bot = SimpleNamespace(call_action=self._call_action)
        self.history_messages: list[dict] = []

    async def _call_action(self, action, **params):
        if action == "get_group_msg_history":
            return {"messages": self.history_messages}
        if action == "group_poke" or action == "send_poke":
            raise RuntimeError("should not be called during cooldown")
        return {}

    def get_platform_name(self):
        return "aiocqhttp"

    def get_group_id(self):
        return self._group

    def get_sender_id(self):
        return self._sender

    def get_self_id(self):
        return self._self

    def is_admin(self):
        return False

    def get_extra(self, key, default=None):
        return self._extras.get(key, default)

    def set_extra(self, key, value):
        self._extras[key] = value

    def get_result(self):
        return self._result

    async def send(self, chain):
        idx = self._send_count
        self._send_count += 1
        if idx in self.fail_plan:
            raise self.fail_plan[idx]
        self.sent_ok.append(chain)

    def simulate_respond(self):
        """按 AstrBot 分段循环的方式遍历 result.chain（边遍历边允许清空）。"""

        async def _run():
            chain = self._result.chain
            for comp in chain:
                try:
                    await self.send(self._result.derive([comp]) if hasattr(self._result, "derive") else chain_obj(comp))
                except Exception:
                    continue
        return _run()


class ChainObj:
    def __init__(self, comps):
        self.chain = comps

    def get_plain_text(self):
        return "".join(str(getattr(c, "text", "") or "") for c in self.chain)


def chain_obj(comp):
    return ChainObj([comp])


class SendFailureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plugin = object.__new__(plugin_main.BetterQQChatPlugin)
        self.plugin.config = {
            "enable": True,
            "audit_enabled": False,
            "send_failure_notice": True,
            "send_failure_ttl_seconds": 900,
            "send_failure_max_turns": 2,
            "send_failure_stop_remaining": True,
            "send_failure_verify_mute": True,
            "send_rate_limit_cooldown_seconds": 60,
            "poke_tool_enabled": True,
            "poke_allow_private": True,
        }
        self.plugin.data_dir = Path(self.tmp.name)
        self.plugin._ensure_runtime_state()
        # 模拟 result.derive
        def _derive(comps):
            return ChainObj(list(comps))
        FakeResult.derive = staticmethod(_derive)

    def tearDown(self):
        self.tmp.cleanup()

    def _wrap_and_run(self, event, texts):
        result = FakeResult(texts)
        event._result = result
        # 给 FakeResult 实例绑 derive
        result.derive = lambda comps: ChainObj(list(comps))
        asyncio.run(self.plugin.wrap_send_failures(event))
        asyncio.run(event.simulate_respond())
        return result

    def test_classify_299_errmsg_and_other_kinds(self):
        kind, summary = classify_send_error(make_299_err(5))
        self.assertEqual(kind, "rate_limit")
        self.assertIn("5", summary)
        kind10, s10 = classify_send_error(make_299_err(10))
        self.assertIn("10", s10)
        self.assertEqual(classify_send_error(make_120_err())[0], "muted")
        self.assertEqual(classify_send_error(RuntimeError("ApiNotAvailable"))[0], "offline")
        self.assertEqual(classify_send_error(RuntimeError("timeout waiting"))[0], "timeout")
        # 兼容 Python dict repr 单引号形式
        self.assertEqual(classify_send_error(RuntimeError("{'result': 299}"))[0], "rate_limit")

    def test_partial_delivery_and_truncate_remaining(self):
        event = FakeEvent()
        texts = ["第一段已发出", "第二段已发出", "第三段被超频", "第四段本不该尝试", "第五段也不该尝试"]
        event.fail_plan = {2: make_299_err(5)}
        result = self._wrap_and_run(event, texts)

        # 第 3 段失败后截断，剩余第 4、5 段不再尝试
        self.assertEqual(len(event.sent_ok), 2)
        self.assertEqual(len(result.chain), 0)

        key = event.unified_msg_origin
        item = self.plugin._send_notices[key]
        self.assertEqual(item["kind"], "rate_limit")
        self.assertEqual(len(item["sent"]), 2)
        self.assertEqual(len(item["failed"]), 1)
        self.assertIn("5", item["summary"])

        # 注入使用 extra_user_content_parts + mark_as_temp
        req = SimpleNamespace(system_prompt="base", extra_user_content_parts=[])
        asyncio.run(self.plugin.inject_send_failure_notice(event, req))
        self.assertEqual(len(req.extra_user_content_parts), 1)
        part = req.extra_user_content_parts[0]
        self.assertIn("前", part.text)
        self.assertIn("5", part.text)
        self.assertTrue(getattr(part, "_no_save", False))
        # 第一次注入后仍在（按次数淡出，不是一次 pop 丢）
        self.assertIn(key, self.plugin._send_notices)
        req2 = SimpleNamespace(system_prompt="base", extra_user_content_parts=[])
        asyncio.run(self.plugin.inject_send_failure_notice(event, req2))
        req3 = SimpleNamespace(system_prompt="base", extra_user_content_parts=[])
        asyncio.run(self.plugin.inject_send_failure_notice(event, req3))
        self.assertNotIn(key, self.plugin._send_notices)

        # 299 冷却期间 qq_poke 被暂停
        p_res = asyncio.run(self.plugin.qq_poke(event, user="12345"))
        self.assertIn("冷却", p_res)

    def test_auxiliary_forward_failure_ignored(self):
        event = FakeEvent()

        class FakeNode:
            def __init__(self):
                self.type = "Node"

        class ForwardChain:
            chain = [FakeNode()]

            def get_plain_text(self):
                return ""

        orig_send = event.send

        async def wrap_send(chain):
            return await orig_send(chain)

        event._result = FakeResult([])
        event.send = wrap_send
        asyncio.run(self.plugin.wrap_send_failures(event))

        event.fail_plan = {0: RuntimeError("发送伪造合并转发消息失败: TypeError")}
        with self.assertRaises(RuntimeError):
            asyncio.run(event.send(ForwardChain()))
        # 转发卡片失败不进入模型回复状态
        self.assertEqual(self.plugin._send_notices, {})

    def test_mute_120_verified_sent_by_history(self):
        event = FakeEvent()
        texts = ["我这条其实发出去了"]
        event.fail_plan = {0: make_120_err()}
        self._wrap_and_run(event, texts)
        key = event.unified_msg_origin
        self.assertEqual(self.plugin._send_notices[key]["kind"], "muted")

        # 群历史里能找到 Bot 刚发的这条
        event.history_messages = [
            {
                "time": time.time(),
                "user_id": 999,
                "sender": {"user_id": 999},
                "message": [{"type": "text", "data": {"text": "我这条其实发出去了"}}],
            }
        ]
        asyncio.run(self.plugin.verify_send_failures(event))
        item = self.plugin._send_notices[key]
        self.assertEqual(item["kind"], "verified_sent")

        req = SimpleNamespace(system_prompt="base", extra_user_content_parts=[])
        asyncio.run(self.plugin.inject_send_failure_notice(event, req))
        text = req.extra_user_content_parts[0].text
        self.assertIn("回执误报", text)
        self.assertIn("已经", text)

    def test_mute_120_confirmed_not_in_history(self):
        event = FakeEvent()
        texts = ["确实没发出去的话"]
        event.fail_plan = {0: make_120_err()}
        self._wrap_and_run(event, texts)
        event.history_messages = []
        asyncio.run(self.plugin.verify_send_failures(event))
        item = self.plugin._send_notices[event.unified_msg_origin]
        self.assertEqual(item["kind"], "muted")

        req = SimpleNamespace(system_prompt="base", extra_user_content_parts=[])
        asyncio.run(self.plugin.inject_send_failure_notice(event, req))
        self.assertIn("被禁言", req.extra_user_content_parts[0].text)


if __name__ == "__main__":
    unittest.main()
