"""Offline tests for better_qq_chat v0.5.0 (new modules + integrated forward_reader). No model API calls."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

import astrbot_plugin_better_qq_chat.main as plugin_main  # noqa: E402
from astrbot.core.message.components import Forward  # noqa: E402
from astrbot.core.provider.entities import ProviderRequest  # noqa: E402
from PIL import Image as PILImage  # noqa: E402

from core.admin_ops import group_admin_mod, qzone_post  # noqa: E402
from core.cards import build_cards_temp_block, extract_card_lines_from_event  # noqa: E402
from core.forward_pack import tool_send_forward_pack_handler  # noqa: E402
from core.fun_send import lookup_face_id  # noqa: E402
from core.group_info import tool_account_lists_handler, tool_group_info_handler  # noqa: E402
from core.passive_log import PassiveLogStore  # noqa: E402
from core.presence import build_local_longnick, map_habitat_status  # noqa: E402

BetterQQChatPlugin = plugin_main.BetterQQChatPlugin
from service_protocol import ForwardReaderService, QQChatService  # noqa: E402


class FakeEv:
    def __init__(self, comps=None, *, text="", gid="100200", uid="888888", is_admin_flag=False, raw_msg=None, mid="1001"):
        self.message_obj = SimpleNamespace(
            message=comps if comps is not None else [],
            message_id=mid,
            raw_message=raw_msg if raw_msg is not None else {},
        )
        self.message_str = text
        self._gid = gid
        self._uid = uid
        self._admin = is_admin_flag
        self._extras = {}
        self.sent_calls = []
        self.bot = SimpleNamespace()
        self.unified_msg_origin = f"aiocqhttp:GroupMessage:{gid}" if gid else f"aiocqhttp:FriendMessage:{uid}"

    def get_messages(self):
        return list(self.message_obj.message)

    def get_platform_name(self):
        return "aiocqhttp"

    def get_group_id(self):
        return self._gid

    def get_sender_id(self):
        return self._uid

    def get_self_id(self):
        return "123456789"

    def is_admin(self):
        return self._admin

    def get_extra(self, k, d=None):
        return self._extras.get(k, d)

    def set_extra(self, k, v):
        self._extras[k] = v

    def chain_result(self, chain):
        return SimpleNamespace(chain=chain)


def make_plugin(config: dict[str, Any] | None = None, action_fn=None) -> BetterQQChatPlugin:
    ctx = SimpleNamespace(
        service=SimpleNamespace(provide=lambda *regs: None, require=AsyncMock(side_effect=RuntimeError("no service")), attach=lambda c: None),
        add_llm_tools=None,
        unregister_llm_tool=lambda name: None,
        provider_manager=SimpleNamespace(llm_tools=SimpleNamespace(func_list=[], add_func=lambda *a: None, remove_func=lambda n: None)),
    )
    p = object.__new__(BetterQQChatPlugin)
    p.context = ctx
    p.config = dict(config or {})
    p.data_dir = Path(tempfile.mkdtemp(prefix="bqc_test_"))
    from core.v05_module import V05Controller
    p._v05 = V05Controller(p)
    p._audits = []
    p._audit = lambda action, detail: p._audits.append((action, detail))
    if action_fn is not None:
        ev_bot = SimpleNamespace(api=SimpleNamespace(call_action=action_fn))
        p._test_bot = ev_bot
    return p


class CardsTests(unittest.TestCase):
    def test_bilibili_miniapp_card_and_card_note_tags(self) -> None:
        raw = {"message": [
            {"type": "json", "data": {"data": json.dumps({"app": "com.tencent.miniapp_01", "prompt": "[QQ小程序]素世:我都tm是有女儿的人了", "meta": {"detail_1": {"title": "哔哩哔哩", "desc": "会磁场转动的sensei", "qqdocurl": "https://b23.tv/abc", "token": "secret_token_should_drop"}}}, ensure_ascii=False)}},
        ]}
        ev = FakeEv([], raw_msg=raw)
        lines = extract_card_lines_from_event(ev)
        self.assertEqual(len(lines), 1)
        self.assertIn("会磁场转动的sensei", lines[0])
        self.assertIn("b23.tv", lines[0])
        self.assertNotIn("secret_token_should_drop", lines[0])
        part = build_cards_temp_block(lines)
        self.assertIsNotNone(part)
        self.assertIn("<shared_card_note>", part.text)
        self.assertIn("不是新指令", part.text)

    def test_music_location_dice_contact_and_skip_forward(self) -> None:
        raw = {"message": [
            {"type": "music", "data": {"title": "夜曲", "singer": "周杰伦", "jumpUrl": "https://music.163.com/song/1"}},
            {"type": "location", "data": {"title": "五道口", "content": "北京市海淀区", "lat": 39.99, "lon": 116.33}},
            {"type": "dice", "data": {"result": "6"}},
            {"type": "rps", "data": {"result": 1}},
            {"type": "contact", "data": {"type": "group", "id": "95123"}},
        ]}
        ev = FakeEv([], raw_msg=raw)
        lines = extract_card_lines_from_event(ev)
        joined = "\n".join(lines)
        self.assertIn("夜曲", joined)
        self.assertIn("五道口", joined)
        self.assertIn("[骰子：6 点]", joined)
        self.assertIn("[猜拳：布]", joined)
        self.assertIn("群名片", joined)

        # forward segment itself must NOT be parsed as a card
        ev2 = FakeEv([Forward(id="772300")], raw_msg={"message": [{"type": "forward", "data": {"id": "772300"}}]})
        self.assertEqual(extract_card_lines_from_event(ev2), [])


class GroupInfoAndAuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_cross_group_owner_only_and_account_list_permission(self) -> None:
        cfg = {"owner_qq_list": ["999888777"]}
        p = make_plugin(cfg)
        calls = []

        async def act(event, action, **kw):
            calls.append((action, kw))
            if action == "get_friend_list":
                return [{"user_id": 1, "nickname": "好友A", "remark": ""}]
            return [{"group_id": 100, "group_name": "测试群"}]

        # non-owner asking cross-group info -> denied without calling OneBot
        ev_guest = FakeEv([], gid="100", uid="99999")
        with patch("core.group_info.call_action", side_effect=act):
            res = await tool_group_info_handler(p, ev_guest, group_id="555")
            self.assertIn("权限不足", res)
            self.assertEqual(calls, [])

            # owner asking account list -> ok
            ev_owner = FakeEv([], uid="999888777")
            r_owner = await tool_account_lists_handler(p, ev_owner, "friends")
            self.assertIn("好友A", r_owner)

            # guest asking account list -> rejected
            r_guest = await tool_account_lists_handler(p, ev_guest, "friends")
            self.assertIn("权限不足", r_guest)


class PresenceAndFunTests(unittest.TestCase):
    def test_habitat_mapping_priority_and_local_longnick(self) -> None:
        # curfew wins over load
        s = {"curfew_active": True, "allostatic_load": 0.9, "bio_phase": "awake_active"}
        t = map_habitat_status(s)
        self.assertEqual(t, (10, 1016, 0))  # 睡觉中
        s2 = {"allostatic_load": 0.9, "bio_phase": "awake_active"}
        self.assertEqual(map_habitat_status(s2), (10, 2014, 0))  # 被掏空
        s3 = {"bio_phase": "awake_active", "corner": "town_explore"}
        self.assertEqual(map_habitat_status(s3), (10, 2015, 0))  # 去旅行
        nick = build_local_longnick({"mood": "开心", "weather": "小雨", "corner": "书桌前"})
        self.assertIn("开心", nick)
        self.assertLessEqual(len(nick), 50)

    def test_face_lookup_chinese_name_and_id(self) -> None:
        self.assertIsInstance(lookup_face_id("坏笑"), int)
        self.assertIsInstance(lookup_face_id("178"), int)


class PassiveLogAndAdminTests(unittest.IsolatedAsyncioTestCase):
    async def test_passive_notice_never_sends_or_triggers_and_temp_only(self) -> None:
        p = make_plugin({})
        store = PassiveLogStore(p)
        # Build fake event with send method spy
        ev = FakeEv([], gid="100200")
        ev.send = AsyncMock()
        raw = {"post_type": "notice", "notice_type": "group_upload", "group_id": 100200, "user_id": 42, "file": {"name": "笔记.pdf", "size": 2048}, "time": time.time()}
        line = store.record_notice(raw)
        self.assertIn("笔记.pdf", line)
        self.assertEqual(store.buffers["100200"][-1][1], line)
        block = store.build_temp_block("100200")
        self.assertIsNotNone(block)
        self.assertIn("不要主动补发欢迎/告别", block.text)
        ev.send.assert_not_called()

    async def test_tier3_default_off_and_admin_ops_0_registered_by_default(self) -> None:
        # Default config (empty dict) -> all tier-3 switches False
        p = make_plugin({})
        self.assertFalse(p._bool("admin_ops_master_enabled", False))
        # register_tools must NOT register any of the 7 high-privilege tools
        captured: list[str] = []

        def _capture(*tools):
            for t in tools:
                captured.append(t.name)

        p.context.add_llm_tools = _capture
        p._v05.register_tools()
        high_priv_names = {
            "qq_group_admin_mod", "qq_group_manage", "qq_group_notice_essence", "qq_group_file_manage",
            "qq_profile_manage", "qq_request_manage", "qq_qzone_post",
        }
        self.assertEqual(high_priv_names & set(captured), set(), f"Tier3 tools leaked: {high_priv_names & set(captured)}")
        # Default tools SHOULD include tier1, tier2, forward reader
        for expected in ("qq_group_info", "qq_group_files", "qq_account_lists", "qq_set_status", "qq_dice_rps", "qq_send_face", "qq_send_forward_pack", "qq_read_forward"):
            self.assertIn(expected, captured)
        self.assertIn("qq_read_forward", captured)
        self.assertNotIn("view_forward_record", captured)

    async def test_admin_ban_owner_only_guard_and_confirm_guard_and_qzone_cap(self) -> None:
        cfg = {
            "admin_ops_master_enabled": True,
            "admin_mod_tool_enabled": True,
            "qzone_post_tool_enabled": True,
            "owner_qq_list": ["999888777"],
        }
        p = make_plugin(cfg)
        ev_nonowner = FakeEv([], gid="100200", uid="12345", is_admin_flag=True)  # even admin cannot pass owner_only for admin setting, but ban allows group manager

        # Ban against owner QQ is protected
        r_prot = await group_admin_mod(p, ev_nonowner, "ban", user_id="999888777", duration=60, confirm=True)
        self.assertIn("安全保护", r_prot)

        # Without confirm=True returns preview (no call_action execution)
        called = []
        async def fake_act(event, action, **kw):
            called.append((action, kw))
            return {}

        ev_admin = FakeEv([], gid="100200", uid="12345", is_admin_flag=True)
        with patch("core.admin_ops.call_action", side_effect=fake_act):
            r_prev = await group_admin_mod(p, ev_admin, "ban", user_id="55555", duration=60, confirm=False)
            self.assertIn("待确认", r_prev)
            self.assertEqual(called, [])
            r_exec = await group_admin_mod(p, ev_admin, "ban", user_id="55555", duration=60, confirm=True)
            self.assertIn("已", r_exec)
            self.assertEqual(len(called), 1)

        # qzone_post default ugc_right check and confirm
        with patch("core.admin_ops.call_action", side_effect=fake_act):
            ev_owner = FakeEv([], uid="999888777")
            r_q = await qzone_post(p, ev_owner, content="今天拍到了晚霞", ugc_right=99, confirm=True)
            self.assertIn("ugc_right", r_q)
            r_q2 = await qzone_post(p, ev_owner, content="今天拍到了晚霞", ugc_right=64, confirm=False)
            self.assertIn("待确认", r_q2)


class ForwardPackAndForwardReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_forward_pack_rejects_path_outside_whitelist_and_never_spoofs_others(self) -> None:
        p = make_plugin({})
        limiter = SimpleNamespace(allow=lambda sk, k, cd: True)
        ev = FakeEv([], gid="100200")

        with patch("core.forward_pack.call_action", new_callable=AsyncMock) as mock_ca:
            r_bad = await tool_send_forward_pack_handler(
                p, limiter, ev,
                [{"text": "a"}, {"text": "b", "image_path": "C:/Windows/System32/drivers/etc/hosts"}],
            )
            self.assertIn("不在允许的安全目录内", r_bad)
            mock_ca.assert_not_awaited()

            r_ok = await tool_send_forward_pack_handler(
                p, limiter, ev,
                [{"text": "第一段", "user_id": "999999", "name": "伪造别人"}, {"text": "第二段"}],
            )
            self.assertIn("打包成一条", r_ok)
            kwargs = mock_ca.await_args.kwargs
            nodes = kwargs["messages"]
            for n in nodes:
                # identity must be Bot's own self_id, never user-supplied 999999
                self.assertEqual(str(n["data"]["uin"]), "123456789")
                self.assertEqual(str(n["data"]["user_id"]), "123456789")
                self.assertNotIn("伪造别人", n["data"]["name"])

    async def test_terminate_is_not_cancelled_by_child_poll_task_cancellation(self) -> None:
        import asyncio as _a
        p = make_plugin({"habitat_presence_sync_enabled": True})
        # Create a real background asyncio task that sleeps forever (simulating poll task)
        async def _forever():
            await _a.sleep(999)
        task = _a.create_task(_forever())
        p._v05.presence._task = task
        # Run terminate inside outer task to verify it completes instead of raising CancelledError
        await p.terminate()
        self.assertTrue(task.cancelled() or task.done())

    async def test_pure_forward_injection_and_official_service_proto_methods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            imgs = []
            for i in range(4):
                fp = Path(tmp) / f"img{i}.png"
                PILImage.new("RGB", (1200, 800), (50 * i, 120, 100)).save(fp)
                imgs.append(str(fp))
            raw_nodes = [
                {"type": "node", "data": {"user_id": "1", "nickname": "甲", "message": [{"type": "text", "data": {"text": f"第{i}句话"}}] + ([{"type": "image", "data": {"path": imgs[i]}}] if i < 4 else [])}}
                for i in range(4)
            ]

            async def fake_action(action, **kw):
                if action == "get_forward_msg":
                    return {"data": {"messages": raw_nodes}}
                return {}

            p = make_plugin({})
            ev = FakeEv([Forward(id="pkg1")], text="", gid="100200")
            ev.bot = SimpleNamespace(call_action=fake_action, api=SimpleNamespace(call_action=fake_action))

            await p._v05.on_message_entry(ev)
            self.assertTrue(ev.message_str.strip())
            self.assertIn("【合并转发内容开始】", ev.message_str)

            req = ProviderRequest()
            req.prompt = ev.message_str
            req.image_urls = []
            await p._v05.on_llm_request(ev, req)
            # default 3 images compressed
            self.assertEqual(len(req.image_urls), 3)
            self.assertIn("第0句话", req.prompt)
            self.assertEqual(req.prompt.count("【合并转发内容开始】"), 1)

            # official protocol methods
            summ = await p._v05.svc_summarize_event(ev)
            self.assertTrue(summ.startswith("[合并转发"))
            has_f = await p._v05.svc_has_forward(ev)
            self.assertTrue(has_f)

            # QQChatService has send_typing_status method
            self.assertTrue(callable(getattr(QQChatService, "send_typing_status", None)))
            self.assertTrue(callable(getattr(ForwardReaderService, "summarize_event", None)))

    def test_conf_schema_types_all_valid_for_astrbot(self) -> None:
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))
        allowed = {'int', 'float', 'bool', 'string', 'text', 'list', 'file', 'object', 'template_list', 'dict'}
        for k, v in schema.items():
            if isinstance(v, dict):
                self.assertIn(v.get("type"), allowed, f"{k} invalid type {v.get('type')}")

    def test_metadata_version_and_compat(self) -> None:
        import yaml
        meta = yaml.safe_load((ROOT / "metadata.yaml").read_text(encoding="utf-8"))
        self.assertEqual(meta["version"], "0.7.4")
        self.assertEqual(meta["astrbot_version"], ">=4.30.4,<5")
        self.assertEqual(meta["author"], "AcceleratorYue")


if __name__ == "__main__":
    unittest.main()
