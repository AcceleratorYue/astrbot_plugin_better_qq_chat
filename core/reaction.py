"""QQ 表情回应：白名单与事件辅助。

表情 ID 参考 QQNT（NapCat 内置表情表 QSid）与 MIT 许可的
astrbot_plugin_napcat_tools（Dracowyn）。
"""

from __future__ import annotations

from typing import Any

# 规范英文 key -> QQ 贴表情 emoji_id（QSid）
EMOJIS: dict[str, int] = {
    "thumbs_up": 76,
    "heart": 66,
    "ok": 124,
    "laugh_cry": 182,
    "facepalm": 264,
    "celebrate": 320,
    "applause": 99,
    "rose": 63,
    "hug": 49,
    "smile": 14,
    "cute": 21,
    "proud": 4,
    "tears": 5,
    "cry": 9,
    "awkward": 10,
    "sweat": 27,
    "cool": 16,
    "smirk": 101,
    "victory": 79,
    "angry": 326,
    "doge": 179,
    "side_eye": 178,
    "melon": 271,
    "chin_rest": 212,
    "finger_heart": 319,
    "awesome": 299,
    "please": 353,
    "received": 428,
    "cuddle": 350,
    "koi": 293,
    "slack_off": 285,
    "beg": 111,
    "wronged": 106,
    "question": 268,
    "humph": 231,
}

# 中文名 / 常见别名 -> 规范英文 key
ALIASES: dict[str, str] = {
    "赞": "thumbs_up",
    "点赞": "thumbs_up",
    "thumbsup": "thumbs_up",
    "👍": "thumbs_up",
    "爱心": "heart",
    "喜欢": "heart",
    "爱": "heart",
    "❤": "heart",
    "❤️": "heart",
    "收到": "received",
    "ok": "ok",
    "笑哭": "laugh_cry",
    "笑": "laugh_cry",
    "哈哈": "laugh_cry",
    "捂脸": "facepalm",
    "庆祝": "celebrate",
    "鼓掌": "applause",
    "玫瑰": "rose",
    "花": "rose",
    "抱": "hug",
    "抱抱": "hug",
    "拥抱": "hug",
    "微笑": "smile",
    "可爱": "cute",
    "卖萌": "cute",
    "得意": "proud",
    "泪": "tears",
    "流泪": "tears",
    "哭": "cry",
    "大哭": "cry",
    "尴尬": "awkward",
    "汗": "sweat",
    "流汗": "sweat",
    "酷": "cool",
    "坏笑": "smirk",
    "胜利": "victory",
    "耶": "victory",
    "生气": "angry",
    "怒": "angry",
    "狗头": "doge",
    "doge": "doge",
    "斜眼笑": "side_eye",
    "斜眼": "side_eye",
    "吃瓜": "melon",
    "西瓜": "melon",
    "托腮": "chin_rest",
    "比心": "finger_heart",
    "牛啊": "awesome",
    "牛": "awesome",
    "厉害": "awesome",
    "拜托": "please",
    "求求": "please",
    "贴贴": "cuddle",
    "摸锦鲤": "koi",
    "锦鲤": "koi",
    "摸鱼": "slack_off",
    "可怜": "beg",
    "委屈": "wronged",
    "问号": "question",
    "问号脸": "question",
    "疑问": "question",
    "哼": "humph",
}

# emoji_id -> 简短中文标签（用于给模型描述别人贴的表情）
EMOJI_LABELS: dict[str, str] = {
    "76": "点赞",
    "66": "爱心",
    "124": "OK",
    "182": "笑哭",
    "264": "捂脸",
    "320": "庆祝",
    "99": "鼓掌",
    "63": "玫瑰",
    "49": "抱抱",
    "14": "微笑",
    "21": "可爱",
    "4": "得意",
    "5": "流泪",
    "9": "大哭",
    "10": "尴尬",
    "27": "汗",
    "16": "酷",
    "101": "坏笑",
    "79": "胜利",
    "326": "生气",
    "179": "狗头",
    "178": "斜眼笑",
    "271": "吃瓜",
    "212": "托腮",
    "319": "比心",
    "299": "牛啊",
    "353": "拜托",
    "428": "收到",
    "350": "贴贴",
    "293": "摸锦鲤",
    "285": "摸鱼",
    "111": "可怜",
    "106": "委屈",
    "268": "问号脸",
    "231": "哼",
}

EMOJI_NAMES = ", ".join(EMOJIS)


def normalize_emoji_key(value: Any) -> str | None:
    """把英文规范名、中文别名或数字 ID 统一转成 emoji_id 字符串。"""

    text = str(value or "").strip()
    if not text:
        return None
    if text.isdecimal():
        return text
    lowered = text.lower()
    if lowered in EMOJIS:
        return str(EMOJIS[lowered])
    alias_target = ALIASES.get(text) or ALIASES.get(lowered)
    if alias_target and alias_target in EMOJIS:
        return str(EMOJIS[alias_target])
    return None


def emoji_id(value: Any) -> str | None:
    """把语义名（中英文）或数字 ID 转成协议端需要的字符串 ID。"""

    return normalize_emoji_key(value)


def emoji_label(value: Any) -> str:
    """给 emoji_id 转成简短可读标签；未知 ID 返回 '表情ID'。"""

    eid = str(value or "").strip()
    return EMOJI_LABELS.get(eid, f"表情{eid}" if eid else "表情")


def likes_to_emoji_ids(notice: dict[str, Any]) -> list[str]:
    likes = notice.get("likes")
    if not isinstance(likes, list):
        return []
    result: list[str] = []
    for like in likes:
        if not isinstance(like, dict):
            continue
        try:
            count = int(like.get("count", 0))
        except (TypeError, ValueError):
            count = 0
        if count <= 0:
            continue
        emoji = str(like.get("emoji_id") or "").strip()
        if emoji and emoji not in result:
            result.append(emoji)
    return result
