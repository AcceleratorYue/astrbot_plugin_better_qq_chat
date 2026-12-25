"""发送错误的分类、摘要与文本片段工具（纯函数，便于离线测试）。"""

from __future__ import annotations

import re
from typing import Any

_RESULT_RE = re.compile(r'["\']?result["\']?\s*:\s*(-?\d+)')
_ERRMSG_RE = re.compile(r'["\']?errMsg["\']?\s*:\s*"([^"]*)"')
_RATE_LIMIT_PER_MIN_RE = re.compile(r"每分钟只能发\s*(\d+)\s*条")


def classify_send_error(exc: BaseException) -> tuple[str, str]:
    """返回 (kind, summary)。

    kind 取值：
    - rate_limit：本群发言超频（299）
    - muted：被禁言或发言受限（120）
    - length：消息超长（34 / 10）
    - kicked：已被移出该群（110）
    - not_friend：对方不是好友（16）
    - offline：协议端连接断开 / 登录失效
    - timeout：发送超时（可能已送达也可能未送达）
    - other：其他发送失败
    """

    text = " ".join(
        str(exc or "").replace("\r", " ").replace("\n", " ").split()
    )
    match = _RESULT_RE.search(text)
    code = match.group(1) if match else ""
    err_msg = ""
    msg_match = _ERRMSG_RE.search(text)
    if msg_match:
        err_msg = (
            msg_match.group(1)
            .replace("\\u0000", "")
            .replace("\x00", "")
            .strip()
        )

    if code == "299":
        limit_match = _RATE_LIMIT_PER_MIN_RE.search(err_msg or text)
        if limit_match:
            return (
                "rate_limit",
                f"本群发言超频（每分钟最多 {limit_match.group(1)} 条消息）",
            )
        return "rate_limit", "本群发言超频（QQ result 299）"
    if code == "120":
        return "muted", "被禁言或发言受限（QQ result 120）"
    if code == "34":
        return "length", "消息超长（QQ result 34）"
    if code == "110":
        return "kicked", "已被移出该群（QQ result 110）"
    if code == "10":
        return "length", "私聊消息超长（QQ result 10）"
    if code == "16":
        return "not_friend", "对方不是好友（QQ result 16）"
    if "-10003" in text:
        return "offline", "登录状态失效（QQ -10003）"
    if "ApiNotAvailable" in text or "NotConnected" in text:
        return "offline", "机器人与 QQ 协议端连接断开（ApiNotAvailable）"
    lowered = text.lower()
    if "timeout" in lowered or "timed out" in lowered:
        return "timeout", "发送超时（消息可能已送达也可能未送达）"
    if "retcode=1200" in text or "'retcode': 1200" in text:
        return "other", f"发送失败（retcode 1200）：{text[:100]}"
    return "other", f"发送失败：{text[:140] or type(exc).__name__}"


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def snippet(text: str, max_len: int = 60) -> str:
    clean = " ".join(str(text or "").split())
    return clean[:max_len] + ("…" if len(clean) > max_len else "")


def join_previews(parts: list[str], max_items: int, max_len: int) -> str:
    chosen = [p for p in parts if p][:max_items]
    if not chosen:
        return "（内容较长，未保留文本片段）"
    text = "；".join(f"「{p[:max_len]}」" for p in chosen)
    if len(parts) > max_items:
        text += f" 等 {len(parts)} 段"
    return text


def message_plain(message_field: Any, raw_message: Any = None) -> str:
    """从 OneBot message 数组或 CQ 字符串里提取纯文本。"""

    if isinstance(message_field, list):
        parts = []
        for seg in message_field:
            if isinstance(seg, dict) and seg.get("type") == "text":
                data = seg.get("data")
                if isinstance(data, dict) and data.get("text"):
                    parts.append(str(data["text"]))
        if parts:
            return "".join(parts)
    if isinstance(raw_message, str) and raw_message.strip():
        text = re.sub(r"\[CQ:[^\]]+\]", "[图片/表情]", raw_message)
        return " ".join(text.split())
    return ""
