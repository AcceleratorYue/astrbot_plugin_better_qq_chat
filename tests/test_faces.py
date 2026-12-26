import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.faces import (  # noqa: E402
    FACE_MAP,
    FaceResolver,
    apply_face_injection,
    face_label,
    mface_label,
    replace_numeric_face_tags,
)


def seg_face(fid, face_text=None, extra_raw=None):
    raw = {"faceIndex": fid, "faceText": face_text, "faceType": 2}
    if extra_raw:
        raw.update(extra_raw)
    return {"type": "face", "data": {"id": str(fid), "raw": raw}}


def seg_text(text):
    return {"type": "text", "data": {"text": text}}


def make_fake_part(text, no_save=False):
    try:
        from astrbot.api.agents import TextPart
        part = TextPart(text=text)
        if no_save:
            part = part.mark_as_temp()
        return part
    except Exception:
        obj = SimpleNamespace(text=text, _no_save=no_save)
        obj.model_copy = lambda update=None: SimpleNamespace(
            text=(update or {}).get("text", obj.text), _no_save=obj._no_save
        )
        return obj


class FaceEnv:
    def __init__(
        self,
        segments=None,
        *,
        message_str="",
        message_id="1001",
        group_id="g1",
        self_id="bot1",
        has_raw=True,
    ):
        if has_raw:
            raw_msg = {"post_type": "message", "message": segments or []}
        else:
            raw_msg = None
        chain = []
        for s in segments or []:
            if s["type"] == "text":
                chain.append(SimpleNamespace(text=s["data"]["text"]))
            elif s["type"] == "face":
                f = type("Face", (), {})()
                f.id = s["data"]["id"]
                chain.append(f)
        self.message_obj = SimpleNamespace(
            raw_message=raw_msg,
            message_id=message_id,
            message=chain,
            group_id=group_id,
        )
        self.message_str = message_str
        self.group_id = group_id
        self._extra: dict[str, Any] = {}

    def get_platform_id(self):
        return "aiocqhttp"

    def get_platform_name(self):
        return "napcat"

    def get_self_id(self):
        return self.message_obj and "bot1" or "bot1"

    def get_group_id(self):
        return self.group_id

    def get_extra(self, key, default=None):
        return self._extra.get(key, default)

    def set_extra(self, key, value):
        self._extra[key] = value


def make_req(prompt="", contexts=None, extra_parts=None, system_prompt=""):
    return SimpleNamespace(
        prompt=prompt,
        system_prompt=system_prompt,
        contexts=contexts if contexts is not None else [],
        extra_user_content_parts=extra_parts if extra_parts is not None else [],
    )


class FaceMapAndLabelTests(unittest.TestCase):
    def test_face_map_coverage_and_fixes(self):
        self.assertGreaterEqual(len(FACE_MAP), 329)
        self.assertEqual(FACE_MAP[179], "狗头")
        self.assertEqual(FACE_MAP[422], "粽于等到你")
        self.assertEqual(FACE_MAP[474], "给你一拳")
        self.assertEqual(FACE_MAP[478], "对的对的")

    def test_face_label_priority_and_pack_noise(self):
        self.assertEqual(face_label("317", {"id": "317"}, {"faceText": "/菜汪"}), "菜汪")
        self.assertEqual(face_label("179", {"id": "179"}, {"faceText": "/doge"}), "狗头")
        # faceText 为 null 的老表情回退 FACE_MAP
        self.assertEqual(face_label("5", {"id": "5"}, {"faceText": None, "faceType": 1}), "流泪")
        self.assertEqual(face_label("99999", {"id": "99999"}, {}), "未知表情99999")
        # 有 packId/stickerId 但默认不附加噪音
        noisy = face_label("317", {"id": "317"}, {"faceText": "/菜汪", "packId": "5", "stickerId": "7"})
        self.assertEqual(noisy, "菜汪")
        with_meta = face_label(
            "317", {"id": "317"}, {"faceText": "/菜汪", "packId": "5", "stickerId": "7"}, include_pack_meta=True
        )
        self.assertIn("pack=5", with_meta)

    def test_mface_label_fields(self):
        self.assertEqual(mface_label({"summary": "[打call]", "emoji_package_id": 100}, {}), "打call")
        self.assertEqual(
            mface_label({"emoji_package_id": 123, "emoji_id": "abc"}, {}),
            "商城动态表情123号包",
        )


class InlineAndInjectionTests(unittest.TestCase):
    def test_inline_prompt_preserves_positions(self):
        segs = [
            seg_text("今天真"),
            seg_face(111, "/可怜"),
            seg_text("开心，哈哈哈"),
            seg_face(182, "/笑哭"),
        ]
        ev = FaceEnv(segs, message_str="今天真开心，哈哈哈", message_id="m1")
        req = make_req(prompt="今天真开心，哈哈哈")
        resolver = FaceResolver()
        mode = apply_face_injection(ev, req, resolver, mode="inline_prompt", text_part_cls=make_fake_part_cls())
        self.assertEqual(mode, "inline")
        self.assertEqual(req.prompt, "今天真[表情:可怜]开心，哈哈哈[表情:笑哭]")
        self.assertEqual(req.extra_user_content_parts, [])
        # 事件原始消息链不被修改
        self.assertEqual(ev.message_str, "今天真开心，哈哈哈")

    def test_pure_emoji_message_not_empty(self):
        segs = [seg_face(111, "/可怜"), seg_face(14, "/微笑")]
        ev = FaceEnv(segs, message_str="", message_id="m2")
        req = make_req(prompt="<attachment>")
        resolver = FaceResolver()
        mode = apply_face_injection(ev, req, resolver, mode="inline_prompt", text_part_cls=make_fake_part_cls())
        self.assertEqual(mode, "inline")
        self.assertEqual(req.prompt, "[表情:可怜][表情:微笑]")

    def test_repeated_faces_merged_and_can_disable(self):
        segs = [seg_face(179, "/doge") for _ in range(8)]
        ev = FaceEnv(segs, message_str="", message_id="m3")
        req = make_req(prompt="")
        mode = apply_face_injection(ev, make_req(prompt=""), resolver := FaceResolver(), mode="inline_prompt", merge_threshold=3, text_part_cls=make_fake_part_cls())
        self.assertEqual(mode, "inline")
        ev2 = FaceEnv(segs, message_str="", message_id="m3b")
        r2 = make_req(prompt="")
        apply_face_injection(ev2, r2, resolver, mode="inline_prompt", merge_threshold=3, text_part_cls=make_fake_part_cls())
        self.assertEqual(r2.prompt, "[表情:狗头×8]")
        r3 = make_req(prompt="")
        apply_face_injection(ev, r3, FaceResolver(), mode="inline_prompt", merge_threshold=999999, text_part_cls=make_fake_part_cls())
        self.assertEqual(r3.prompt.count("[表情:狗头]"), 8)

    def test_append_mode_uses_temp_mark_and_cap(self):
        segs = [seg_face(111, "/可怜"), seg_face(14, "/微笑"), seg_face(14, "/微笑"), seg_face(179, "/狗头")]
        ev = FaceEnv(segs, message_str="", message_id="m4")
        req = make_req(prompt="原文不变")
        mode = apply_face_injection(
            ev, req, FaceResolver(), mode="append", max_faces=2, merge_repeated=True, text_part_cls=make_fake_part_cls()
        )
        self.assertEqual(mode, "append_temp")
        self.assertEqual(req.prompt, "原文不变")
        self.assertEqual(len(req.extra_user_content_parts), 1)
        part = req.extra_user_content_parts[0]
        self.assertTrue(getattr(part, "_no_save", False), "临时 TextPart 必须带 _no_save 标记")
        self.assertIn("可怜", part.text)
        self.assertIn("等共4个", part.text)

    def test_fallback_to_append_when_prompt_modified_by_other_plugin(self):
        segs = [seg_text("今天真"), seg_face(111, "/可怜")]
        ev = FaceEnv(segs, message_str="今天真", message_id="m5")
        req = make_req(prompt="【特殊改写文本】\n完全不同的内容")
        mode = apply_face_injection(ev, req, FaceResolver(), mode="inline_prompt", text_part_cls=make_fake_part_cls())
        self.assertEqual(mode, "append_temp")
        self.assertIn("特殊改写文本", req.prompt)
        self.assertEqual(len(req.extra_user_content_parts), 1)

    def test_cache_survives_debounce_fake_event_and_no_key_collision(self):
        resolver = FaceResolver()
        segs = [seg_text("看看"), seg_face(344, "/大怨种")]
        ev1 = FaceEnv(segs, message_str="看看", message_id="777", self_id="bot1")
        # get_self_id 在 FaceEnv 固定返回 bot1，手动构造区分 self_id 的事件
        ev2 = FaceEnv(segs, message_str="看看", message_id="777", self_id="bot1", has_raw=False)
        ev_other_bot = FaceEnv(segs, message_str="看看", message_id="777", has_raw=False)
        ev_other_bot.get_self_id = lambda: "bot2"

        resolver.remember(ev1, cache_limit=500)
        # 无 raw 的假事件命中缓存
        labels = resolver.resolve(ev2, cache_limit=500)[1]
        self.assertEqual(labels, ["大怨种"])
        # 不同机器人 self_id 的相同 message_id 不串缓存（落到组件兜底显示“大怨种”也是 344，换一个无组件事件验证）
        ev_other_bot.message_obj.message = []
        labels_other = resolver.resolve(ev_other_bot, cache_limit=500)[1]
        self.assertEqual(labels_other, [])


class HistoryTranslateTests(unittest.TestCase):
    def test_translates_even_without_current_faces_and_copies_contexts(self):
        ev = FaceEnv([seg_text("没有表情的一条消息")], message_str="没有表情的一条消息", message_id="h1")
        shared_content = "上一条发言：[表情:111]"
        contexts = [
            {"role": "user", "content": shared_content},
            {"role": "user", "content": [{"type": "text", "text": "多模态里的[表情:264]"}]},
        ]
        quoted = make_fake_part("<Quoted Message>\n被引用的话[表情:179]", no_save=True)
        req = make_req(
            prompt="没有表情的一条消息",
            contexts=contexts,
            extra_parts=[quoted],
            system_prompt="上下文：[表情:182]",
        )
        mode = apply_face_injection(ev, req, FaceResolver(), translate_history=True)
        self.assertEqual(mode, "history_only")
        self.assertEqual(req.contexts[0]["content"], "上一条发言：[表情:可怜]")
        self.assertEqual(req.contexts[1]["content"][0]["text"], "多模态里的[表情:捂脸]")
        self.assertEqual(req.system_prompt, "上下文：[表情:笑哭]")
        self.assertIn("[表情:狗头]", req.extra_user_content_parts[0].text)
        self.assertTrue(getattr(req.extra_user_content_parts[0], "_no_save", False))
        # 原始共享对象不被原地修改
        self.assertEqual(contexts[0]["content"], shared_content)
        self.assertEqual(contexts[1]["content"][0]["text"], "多模态里的[表情:264]")


def make_fake_part_cls():
    from astrbot.api.agents import TextPart

    return TextPart


if __name__ == "__main__":
    unittest.main()
