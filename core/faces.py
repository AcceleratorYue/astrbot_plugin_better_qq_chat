"""QQ 小黄脸（face）与商城/动态贴纸（mface）的文字理解。

收录自本地魔改版 astrbot_plugin_qq_face_to_text 并做以下增强：
- 内置映射扩充到 329 项（对齐 NapCat QQNT 表情表 QSid，补全 422-484 新表情，修正 179 为“狗头”）；
- 原位标注：从 OneBot raw.message 按真实顺序重建带 [表情:名字] 的文本，
  不再只是把表情列表丢在句尾（AstrBot aiocqhttp 的 message_str 本身会丢掉 Face 位置）；
- 正确的 mface 字段（emoji_package_id / emoji_id / summary），默认不附加无意义的 pack/sticker 噪音；
- 跨平台不撞键的 LRU 缓存（platform:self_id:message_id），兼容 debounce 重建的无 raw_message 事件；
- 不改动 event.message_obj.message 与 event.message_str，避免干扰 debounce、context_aware、
  LivingMemory、meme_manager 等依赖组件类型的插件。
"""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any

FACE_MAP: dict[int, str] = {
    0: "惊讶", 1: "撇嘴", 2: "色", 3: "发呆", 4: "得意",
    5: "流泪", 6: "害羞", 7: "闭嘴", 8: "睡", 9: "大哭",
    10: "尴尬", 11: "发怒", 12: "调皮", 13: "呲牙", 14: "微笑",
    15: "难过", 16: "酷", 18: "抓狂", 19: "吐", 20: "偷笑",
    21: "可爱", 22: "白眼", 23: "傲慢", 24: "饥饿", 25: "困",
    26: "惊恐", 27: "流汗", 28: "憨笑", 29: "悠闲", 30: "奋斗",
    31: "咒骂", 32: "疑问", 33: "嘘", 34: "晕", 35: "折磨",
    36: "衰", 37: "骷髅", 38: "敲打", 39: "再见", 41: "发抖",
    42: "爱情", 43: "跳跳", 46: "猪头", 49: "拥抱", 53: "蛋糕",
    55: "炸弹", 56: "刀", 59: "便便", 60: "咖啡", 63: "玫瑰",
    64: "凋谢", 66: "爱心", 67: "心碎", 74: "太阳", 75: "月亮",
    76: "赞", 77: "踩", 78: "握手", 79: "胜利", 85: "飞吻",
    86: "怄火", 89: "西瓜", 96: "冷汗", 97: "擦汗", 98: "抠鼻",
    99: "鼓掌", 100: "糗大了", 101: "坏笑", 102: "左哼哼", 103: "右哼哼",
    104: "哈欠", 105: "鄙视", 106: "委屈", 107: "快哭了", 108: "阴险",
    109: "左亲亲", 110: "吓", 111: "可怜", 112: "菜刀", 114: "篮球",
    116: "示爱", 118: "抱拳", 119: "勾引", 120: "拳头", 121: "差劲",
    122: "爱你", 123: "不", 124: "OK", 125: "转圈", 129: "挥手",
    137: "鞭炮", 144: "喝彩", 146: "爆筋", 147: "棒棒糖", 148: "喝奶",
    169: "手枪", 171: "茶", 172: "眨眼睛", 173: "泪奔", 174: "无奈",
    175: "卖萌", 176: "小纠结", 177: "喷血", 178: "斜眼笑", 179: "狗头",
    180: "惊喜", 181: "戳一戳", 182: "笑哭", 183: "我最美", 185: "羊驼",
    187: "幽灵", 193: "大笑", 194: "不开心", 198: "呃", 200: "求求",
    201: "点赞", 202: "无聊", 203: "托脸", 204: "吃", 206: "害怕",
    210: "飙泪", 211: "我不看", 212: "托腮", 214: "啵啵", 215: "糊脸",
    216: "拍头", 217: "扯一扯", 218: "舔一舔", 219: "蹭一蹭", 221: "顶呱呱",
    222: "抱抱", 223: "暴击", 224: "开枪", 225: "撩一撩", 226: "拍桌",
    227: "拍手", 229: "干杯", 230: "嘲讽", 231: "哼", 232: "佛系",
    233: "掐一掐", 235: "颤抖", 237: "偷看", 238: "扇脸", 239: "原谅",
    240: "喷脸", 241: "生日快乐", 243: "甩头", 244: "扔狗", 262: "脑阔疼",
    263: "沧桑", 264: "捂脸", 265: "辣眼睛", 266: "哦哟", 267: "头秃",
    268: "问号脸", 269: "暗中观察", 270: "emm", 271: "吃瓜", 272: "呵呵哒",
    273: "我酸了", 277: "汪汪", 278: "汗", 281: "无眼笑", 282: "敬礼",
    283: "狂笑", 284: "面无表情", 285: "摸鱼", 286: "魔鬼笑", 287: "哦",
    288: "请", 289: "睁眼", 290: "敲开心", 292: "让我康康", 293: "摸锦鲤",
    294: "期待", 295: "拿到红包", 297: "拜谢", 298: "元宝", 299: "牛啊",
    300: "胖三斤", 301: "好闪", 302: "左拜年", 303: "右拜年", 305: "右亲亲",
    306: "牛气冲天", 307: "喵喵", 311: "打call", 312: "变形", 314: "仔细分析",
    317: "菜汪", 318: "崇拜", 319: "比心", 320: "庆祝", 322: "拒绝",
    323: "嫌弃", 324: "吃糖", 325: "惊吓", 326: "生气", 332: "举牌牌",
    333: "烟花", 334: "虎虎生威", 336: "豹富", 337: "花朵脸", 338: "我想开了",
    339: "舔屏", 341: "打招呼", 342: "酸Q", 343: "我方了", 344: "大怨种",
    345: "红包多多", 346: "你真棒棒", 347: "大展宏兔", 348: "福萝卜", 349: "坚强",
    350: "贴贴", 351: "敲敲", 352: "咦", 353: "拜托", 354: "尊嘟假嘟",
    355: "耶", 356: "666", 357: "裂开", 358: "骰子", 359: "包剪锤",
    360: "亲亲", 361: "狗狗笑哭", 362: "好兄弟", 363: "狗狗可怜", 364: "超级赞",
    365: "狗狗生气", 366: "芒狗", 367: "狗狗疑问", 368: "奥特笑哭", 369: "彩虹",
    370: "祝贺", 371: "冒泡", 372: "气呼呼", 373: "忙", 374: "波波流泪",
    375: "超级鼓掌", 376: "跺脚", 377: "嗨", 378: "企鹅笑哭", 379: "企鹅流泪",
    380: "真棒", 381: "路过", 382: "emo", 383: "企鹅爱心", 384: "晚安",
    385: "太气了", 386: "呜呜呜", 387: "太好笑", 388: "太头疼", 389: "太赞了",
    390: "太头秃", 391: "太沧桑", 392: "龙年快乐", 393: "新年中龙", 394: "新年大龙",
    395: "略略略", 396: "狼狗", 397: "抛媚眼", 398: "超级OK", 399: "图伊",
    400: "快乐", 401: "超级转圈", 402: "别说话", 403: "出去玩", 404: "闪亮登场",
    405: "好运来", 406: "姐是女王", 407: "我听听", 408: "臭美", 409: "送你花花",
    410: "么么哒", 411: "一起嗨", 412: "开心", 413: "摇起来", 415: "划龙舟",
    416: "中龙舟", 417: "大龙舟", 419: "火车", 420: "中火车", 421: "大火车",
    422: "粽于等到你", 423: "复兴号", 424: "续标识", 425: "求放过", 426: "玩火",
    427: "偷感", 428: "收到", 429: "蛇年快乐", 430: "蛇身", 431: "蛇尾",
    432: "灵蛇献瑞", 450: "撇嘴", 451: "色", 452: "微笑", 453: "发呆",
    454: "得意", 455: "害羞", 456: "闭嘴", 457: "睡", 458: "我吗",
    459: "优雅", 460: "硬撑", 461: "宕机", 462: "无语", 463: "新年快乐",
    464: "马上到", 465: "拆红包", 466: "羞羞哒", 467: "摇花手", 468: "失眠",
    469: "坚毅", 470: "马到成功", 472: "心动", 474: "给你一拳", 475: "干饭",
    476: "不是吧", 477: "你懂的", 478: "对的对的", 479: "不对不对", 480: "散味儿",
    481: "学习", 482: "热化了", 483: "略", 484: "比爱心",
}


# 部分 QQNT 英文 QDes 的中文友好展示（raw.faceText 优先；仅归一少量常见英文标签）
_QDES_ALIASES = {
    "doge": "狗头",
}

_TAG_PATTERN = re.compile(r"\[表情:(\d+)\]")


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def normalize_face_name(text: Any) -> str:
    """清理 QQ 返回的 faceText / summary（去 / 前缀、去首尾空格与 [] 包装）。"""

    value = str(text or "").strip()
    if value.startswith("/"):
        value = value[1:].strip()
    # mface summary 常见形如 "[打call]"
    if len(value) >= 2 and value.startswith("[") and value.endswith("]"):
        value = value[1:-1].strip()
    value = " ".join(value.split())
    return _QDES_ALIASES.get(value.casefold(), value)


def face_label(
    face_id: Any,
    data: dict[str, Any] | None = None,
    raw: dict[str, Any] | None = None,
    *,
    include_pack_meta: bool = False,
) -> str:
    """解析普通 face 段的可读中文名。"""

    data = data if isinstance(data, dict) else {}
    raw = raw if isinstance(raw, dict) else {}
    name = normalize_face_name(
        raw.get("faceText")
        or raw.get("face_text")
        or data.get("faceText")
        or data.get("face_text")
    )
    fid_int = _safe_int(face_id, default=_safe_int(data.get("id"), default=-1))
    if not name and fid_int >= 0:
        name = FACE_MAP.get(fid_int, "")
    if not name:
        name = f"未知表情{fid_int}" if fid_int >= 0 else "未知表情"
    if include_pack_meta:
        pack_id = raw.get("packId") or data.get("packId") or data.get("emoji_package_id")
        sticker_id = raw.get("stickerId") or data.get("stickerId") or data.get("emoji_id")
        if pack_id or sticker_id:
            parts = []
            if pack_id:
                parts.append(f"pack={pack_id}")
            if sticker_id:
                parts.append(f"sticker={sticker_id}")
            name = f"{name}（{' '.join(parts)}）"
    return name


def mface_label(
    data: dict[str, Any] | None = None,
    raw: dict[str, Any] | None = None,
    *,
    include_pack_meta: bool = False,
) -> str:
    """解析商城/动态贴纸 mface 段名称（真实字段为 summary / emoji_package_id / emoji_id）。"""

    data = data if isinstance(data, dict) else {}
    raw = raw if isinstance(raw, dict) else {}
    name = normalize_face_name(
        data.get("summary")
        or data.get("faceText")
        or data.get("face_text")
        or raw.get("faceText")
        or raw.get("face_text")
        or data.get("name")
    )
    pkg_id = data.get("emoji_package_id") or data.get("packId") or raw.get("packId") or raw.get("emoji_package_id")
    emoji_id = data.get("emoji_id") or data.get("stickerId") or raw.get("stickerId") or raw.get("emoji_id")
    if not name:
        name = "商城动态表情" + (f"{pkg_id}号包" if pkg_id else "")
    if include_pack_meta and (pkg_id or emoji_id):
        extra = []
        if pkg_id:
            extra.append(f"pkg={pkg_id}")
        if emoji_id:
            extra.append(f"id={emoji_id}")
        name = f"{name}（{' '.join(extra)}）"
    return name


def _safe_int(value: Any, default: int = -1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _onebot_segments(event: Any) -> list[dict[str, Any]]:
    """读取 OneBot 原始消息段列表（兼容 dict / 对象 raw_message）。"""

    msg_obj = _field(event, "message_obj", None)
    raw = _field(msg_obj, "raw_message", None)
    segs: Any = None
    if isinstance(raw, dict):
        segs = raw.get("message")
    elif raw is not None:
        segs = getattr(raw, "message", None)
    if isinstance(segs, list) and any(isinstance(s, dict) and "type" in s for s in segs):
        return [s for s in segs if isinstance(s, dict)]
    return []


def _segment_face_items(
    segments: list[dict[str, Any]],
    *,
    include_pack_meta: bool = False,
) -> list[tuple[str, str]]:
    """把原始段序列解析成有序 tokens：('text'|'face'|'mface', value)。"""

    tokens: list[tuple[str, str]] = []
    for seg in segments:
        stype = str(seg.get("type") or "").lower()
        data = seg.get("data") if isinstance(seg.get("data"), dict) else {}
        raw = data.get("raw") if isinstance(data.get("raw"), dict) else {}
        if stype == "text":
            text = str(data.get("text") or "")
            if text:
                tokens.append(("text", text))
        elif stype == "face":
            tokens.append(("face", face_label(data.get("id"), data, raw, include_pack_meta=include_pack_meta)))
        elif stype == "mface":
            tokens.append(("mface", mface_label(data, raw, include_pack_meta=include_pack_meta)))
        elif stype == "at":
            qq = str(data.get("qq") or "").strip()
            if qq == "all":
                tokens.append(("text", " @全体成员 "))
            elif qq:
                name = str(data.get("name") or "").strip()
                tokens.append(("text", f" @{name or qq}({qq}) "))
    return tokens


def _component_face_tokens(
    event: Any,
    *,
    include_pack_meta: bool = False,
) -> list[tuple[str, str]]:
    """raw_message 不可用时的兜底：读取 AstrBot 组件链中的 Plain / Face。"""

    chain = _field(_field(event, "message_obj", None), "message", [])
    if not isinstance(chain, list):
        return []
    tokens: list[tuple[str, str]] = []
    for comp in chain:
        cls_name = type(comp).__name__
        if cls_name == "Plain" or cls_name == "Face":
            if cls_name == "Plain":
                text = str(_field(comp, "text", "") or "")
                if text:
                    tokens.append(("text", text))
            else:
                tokens.append(("face", face_label(_field(comp, "id", None), include_pack_meta=include_pack_meta)))
    return tokens


def render_tokens(
    tokens: list[tuple[str, str]],
    *,
    merge_threshold: int = 3,
) -> tuple[str, list[str]]:
    """渲染为原位标注文本与按出现顺序的表情标签列表。

    连续 >= merge_threshold 个相同表情合并为 [表情:名字×N]，避免刷屏撑爆上下文。
    """
    labels: list[str] = []
    for kind, value in tokens:
        if kind in ("face", "mface"):
            labels.append(value)

    chunks: list[str] = []
    text_buf: list[str] = []
    i = 0
    n = len(tokens)

    def flush_text() -> None:
        if text_buf:
            chunks.append("".join(text_buf))
            text_buf.clear()

    while i < n:
        kind, value = tokens[i]
        if kind == "text":
            text_buf.append(value)
            i += 1
            continue
        flush_text()
        j = i + 1
        while j < n and tokens[j] == (kind, value):
            j += 1
        count = j - i
        tag = "表情" if kind == "face" else "动态表情"
        if count >= merge_threshold:
            chunks.append(f"[{tag}:{value}×{count}]")
        else:
            chunks.append(f"[{tag}:{value}]" * count)
        i = j

    flush_text()
    inline = "".join(chunks).strip()
    return inline, labels


def merge_labels_summary(labels: list[str], max_faces: int = 20, merge_repeated: bool = True) -> list[str]:
    """生成末尾附加模式使用的简短摘要列表（连续相同合并、超长截断）。"""

    if max_faces > 0 and len(labels) > max_faces:
        kept = labels[:max_faces]
        summary = _compress_consecutive(kept, merge_repeated)
        summary.append(f"等共{len(labels)}个")
        return summary
    return _compress_consecutive(labels, merge_repeated)


def _compress_consecutive(labels: list[str], merge_repeated: bool) -> list[str]:
    if not merge_repeated:
        return list(labels)
    out: list[str] = []
    i = 0
    n = len(labels)
    while i < n:
        j = i + 1
        while j < n and labels[j] == labels[i]:
            j += 1
        count = j - i
        out.append(f"{labels[i]}×{count}" if count >= 2 else labels[i])
        i = j
    return out


def has_raw_segments(event: Any) -> bool:
    """事件是否带有 OneBot 原始消息段（debounce 假事件通常没有）。"""

    return bool(_onebot_segments(event))


def replace_numeric_face_tags(text: str) -> str:
    """把上下文/引用/其他插件文本中的 [表情:123] 替换为可读中文标签。"""

    if not text or "[表情:" not in text:
        return text

    def repl(m: re.Match[str]) -> str:
        fid = int(m.group(1))
        return f"[表情:{FACE_MAP.get(fid, f'未知表情{fid}')}]"

    return _TAG_PATTERN.sub(repl, text)


class FaceResolver:
    """带 LRU 缓存的事件表情解析器（不修改 event 消息链）。"""

    def __init__(self) -> None:
        self._cache: OrderedDict[str, dict[str, Any]] = OrderedDict()

    @staticmethod
    def event_cache_key(event: Any) -> str:
        msg_obj = _field(event, "message_obj", None)
        mid = str(_field(msg_obj, "message_id", "") or "").strip()
        if not mid:
            return ""
        platform = str(_field(event, "get_platform_id", lambda: "")() or "")
        if not platform:
            get_pname = getattr(event, "get_platform_name", None)
            platform = str(get_pname() if callable(get_pname) else "aiocqhttp")
        self_id = str(_field(event, "get_self_id", lambda: "")() or "")
        return f"{platform}:{self_id}:{mid}"

    @staticmethod
    def is_notice_event(event: Any) -> bool:
        msg_obj = _field(event, "message_obj", None)
        raw = _field(msg_obj, "raw_message", None)
        if isinstance(raw, dict) and str(raw.get("post_type") or "") in ("notice", "request", "meta_event"):
            return True
        msg_type = str(_field(raw, "post_type", "") or "")
        return msg_type in ("notice", "request", "meta_event")

    def _store(self, key: str, entry: dict[str, Any], cache_limit: int) -> None:
        if not key:
            return
        limit = max(100, int(cache_limit or 2000))
        if key in self._cache:
            return  # 不覆盖第一次从完整 raw 解析出的结果
        self._cache[key] = entry
        while len(self._cache) > limit:
            self._cache.popitem(last=False)

    def remember(
        self,
        event: Any,
        *,
        cache_limit: int = 2000,
        include_pack_meta: bool = False,
        merge_threshold: int = 3,
    ) -> None:
        """在消息到达阶段缓存原始解析结果（仅缓存，不改事件）。"""

        try:
            if self.is_notice_event(event):
                return
            key = self.event_cache_key(event)
            if not key or key in self._cache:
                return
            segs = _onebot_segments(event)
            if not segs:
                return
            tokens = _segment_face_items(segs, include_pack_meta=include_pack_meta)
            if not any(k in ("face", "mface") for k, _ in tokens):
                return
            inline, labels = render_tokens(tokens, merge_threshold=merge_threshold)
            self._store(key, {"tokens": tokens, "inline": inline, "labels": labels}, cache_limit)
        except Exception:
            return

    def resolve(
        self,
        event: Any,
        *,
        cache_limit: int = 2000,
        include_pack_meta: bool = False,
        merge_threshold: int = 3,
    ) -> tuple[str, list[str]]:
        """返回 (当前消息原位重建文本, 表情标签顺序列表)；无表情返回 ("", [])。"""

        if self.is_notice_event(event):
            return "", []
        key = self.event_cache_key(event)
        if key and key in self._cache:
            entry = self._cache[key]
            self._cache.move_to_end(key)
            labels = list(entry.get("labels") or [])
            if labels:
                # 若缓存与本次参数一致直接复用，否则按当前参数重渲染
                cached_tokens = entry.get("tokens") or []
                inline, _ = render_tokens(cached_tokens, merge_threshold=merge_threshold)
                return inline, labels

        segs = _onebot_segments(event)
        tokens = (
            _segment_face_items(segs, include_pack_meta=include_pack_meta)
            if segs
            else []
        )
        has_face = any(k in ("face", "mface") for k, _ in tokens)
        if has_face:
            inline, labels = render_tokens(tokens, merge_threshold=merge_threshold)
            self._store(key, {"tokens": tokens, "inline": inline, "labels": labels}, cache_limit)
            return inline, labels

        if key and key in self._cache:
            self._cache.move_to_end(key)
            cached = self._cache[key]
            labels = list(cached.get("labels") or [])
            inline, _ = render_tokens(cached.get("tokens") or [], merge_threshold=merge_threshold)
            return inline, labels

        # 无 raw 且未命中缓存：退回 AstrBot Face 组件（按序）生成列表文本
        comp_tokens = _component_face_tokens(event, include_pack_meta=include_pack_meta)
        if comp_tokens:
            inline, labels = render_tokens(comp_tokens, merge_threshold=merge_threshold)
            # 注意：没有 raw 的重建文本可能丢失 event.message_str 里其他非 Plain 片段，调用方需判断
            return inline, labels
        return "", []


try:  # 运行时为 AstrBot TextPart；纯离线单测环境可能缺失
    from astrbot.api.agents import TextPart as _AstrTextPart
except Exception:  # pragma: no cover
    _AstrTextPart = None  # type: ignore[assignment]


def apply_face_injection(
    event: Any,
    req: Any,
    resolver: FaceResolver,
    *,
    mode: str = "inline_prompt",
    translate_history: bool = True,
    include_pack_meta: bool = False,
    merge_threshold: int = 3,
    max_faces: int = 20,
    merge_repeated: bool = True,
    cache_limit: int = 2000,
    text_part_cls: Any = _AstrTextPart,
) -> str:
    """对 ProviderRequest 执行表情原位标注/附加说明与历史数字标签替换。

    返回执行方式标记（"inline" / "append_temp" / "append_prompt" / "history_only" / "none"），
    便于日志记录与单元测试断言。全程不修改 event 消息链与共享对话历史对象。
    """
    mode_norm = str(mode or "inline_prompt").strip().lower()
    inline, labels = resolver.resolve(
        event,
        cache_limit=cache_limit,
        include_pack_meta=include_pack_meta,
        merge_threshold=merge_threshold,
    )
    result = "none"
    used_inline = False

    if labels:
        if mode_norm == "inline_prompt" and has_raw_segments(event):
            orig_prompt = str(_field(req, "prompt", "") or "")
            event_msg_str = str(_field(event, "message_str", "") or "")
            compatible = (
                not orig_prompt.strip()
                or orig_prompt.strip() == "<attachment>"
                or orig_prompt.strip() in event_msg_str
                or event_msg_str.strip() == orig_prompt.strip()
            )
            if compatible and inline:
                req.prompt = inline
                used_inline = True
                result = "inline"

        if not used_inline:
            summary = merge_labels_summary(
                labels, max_faces=max_faces, merge_repeated=merge_repeated
            )
            block = "[当前消息里的QQ表情，按出现顺序：" + "、".join(summary) + "]"
            extra = _field(req, "extra_user_content_parts", None)
            if text_part_cls is not None and isinstance(extra, list):
                part = text_part_cls(text=block)
                marker = getattr(part, "mark_as_temp", None)
                if callable(marker):
                    part = marker()
                extra.append(part)
                result = "append_temp"
            else:
                cur = str(_field(req, "prompt", "") or "")
                req.prompt = f"{cur}\n{block}" if cur.strip() else block
                result = "append_prompt"

    if translate_history:
        _translate_request_containers(req)

    if result == "none" and translate_history:
        return "history_only"
    return result


def _translate_request_containers(req: Any) -> None:
    """替换 req 中各文本容器里的 [表情:数字]；复制后修改，避免改到共享历史。"""

    if hasattr(req, "prompt") and isinstance(req.prompt, str):
        req.prompt = replace_numeric_face_tags(req.prompt)
    if hasattr(req, "system_prompt") and isinstance(req.system_prompt, str):
        req.system_prompt = replace_numeric_face_tags(req.system_prompt)

    contexts = _field(req, "contexts", None)
    if isinstance(contexts, list):
        new_contexts: list[Any] = []
        for msg in contexts:
            if not isinstance(msg, dict):
                new_contexts.append(msg)
                continue
            content = msg.get("content")
            if isinstance(content, str):
                replaced = replace_numeric_face_tags(content)
                new_contexts.append({**msg, "content": replaced} if replaced != content else msg)
            elif isinstance(content, list):
                new_parts: list[Any] = []
                changed = False
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        new_text = replace_numeric_face_tags(part["text"])
                        if new_text != part["text"]:
                            new_parts.append({**part, "text": new_text})
                            changed = True
                            continue
                    new_parts.append(part)
                new_contexts.append({**msg, "content": new_parts} if changed else msg)
            else:
                new_contexts.append(msg)
        req.contexts = new_contexts

    extra = _field(req, "extra_user_content_parts", None)
    if isinstance(extra, list):
        new_extra: list[Any] = []
        for part in extra:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                new_text = replace_numeric_face_tags(part["text"])
                new_extra.append({**part, "text": new_text} if new_text != part["text"] else part)
            elif hasattr(part, "text") and isinstance(getattr(part, "text", None), str):
                new_text = replace_numeric_face_tags(part.text)
                if new_text != part.text:
                    copier = getattr(part, "model_copy", None)
                    if callable(copier):
                        try:
                            new_extra.append(copier(update={"text": new_text}))
                            continue
                        except Exception:
                            pass
                    try:
                        part.text = new_text
                    except Exception:
                        pass
                new_extra.append(part)
            else:
                new_extra.append(part)
        req.extra_user_content_parts = new_extra
