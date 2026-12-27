"""Parse OneBot / NapCat forward payloads and component chains into a unified tree."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

# Common QQ small emoji IDs -> readable labels (only covers common ones; fallback [表情:id]).
FACE_NAMES: dict[str, str] = {
    "0": "惊讶", "1": "撇嘴", "2": "色", "3": "发呆", "4": "得意", "5": "流泪", "6": "害羞",
    "7": "闭嘴", "8": "睡", "9": "大哭", "10": "尴尬", "11": "发怒", "12": "调皮", "13": "呲牙",
    "14": "微笑", "15": "难过", "16": "酷", "18": "抓狂", "19": "吐", "20": "偷笑", "21": "可爱",
    "22": "白眼", "23": "傲慢", "24": "饥饿", "25": "困", "26": "惊恐", "27": "流汗", "28": "憨笑",
    "29": "悠闲", "30": "奋斗", "31": "咒骂", "32": "疑问", "33": "嘘", "34": "晕", "35": "折磨",
    "36": "衰", "37": "骷髅", "38": "敲打", "39": "再见", "41": "发抖", "42": "爱情", "43": "跳跳",
    "46": "猪头", "49": "拥抱", "53": "蛋糕", "54": "闪电", "55": "炸弹", "56": "刀", "57": "足球",
    "59": "便便", "60": "咖啡", "61": "饭", "63": "玫瑰", "64": "凋谢", "66": "爱心", "67": "心碎",
    "69": "礼物", "74": "太阳", "75": "月亮", "76": "强", "77": "弱", "78": "握手", "79": "胜利",
    "85": "飞吻", "89": "西瓜", "96": "冷汗", "97": "擦汗", "98": "抠鼻", "99": "鼓掌", "100": "糗大了",
    "104": "坏笑", "106": "右哼哼", "109": "左哼哼", "111": "鄙视", "116": "可怜", "118": "阴险",
    "120": "笑哭", "173": "斜眼笑", "174": "doge", "175": "惊喜", "176": "折磨", "178": "滑稽",
    "179": "大笑", "182": "呵呵", "183": "沧桑", "201": "点赞", "203": "托腮", "212": "点赞",
    "264": "爱心", "282": "菜狗", "319": "摸头", "320": "惊喜", "325": "doge", "337": "哇",
}

MARKER_SANITIZE = {
    "【合并转发内容开始】": "〔合并转发开始标记〕",
    "【合并转发内容结束】": "〔合并转发结束标记〕",
    "<合并转发内容>": "〔合并转发开始标记〕",
    "</合并转发内容>": "〔合并转发结束标记〕",
    "<Quoted Message>": "〔引用开始标记〕",
    "</Quoted Message>": "〔引用结束标记〕",
}


def _sanitize_text(text: str) -> str:
    t = str(text or "")
    for k, v in MARKER_SANITIZE.items():
        t = t.replace(k, v)
    return t.strip()


def _card_text(raw: Any) -> str:
    """Extract readable title/prompt/desc from QQ json card data (no network calls)."""
    try:
        d = raw
        if isinstance(d, str):
            d = json.loads(d)
        if not isinstance(d, dict):
            return ""
        app = str(d.get("app") or "").lower()
        prompt = str(d.get("prompt") or "").strip()
        meta = d.get("meta") or {}
        detail = meta.get("detail_1") or {} if isinstance(meta, dict) else {}
        title = str(detail.get("title") or "").strip() if isinstance(detail, dict) else ""
        desc = str(detail.get("desc") or "").strip() if isinstance(detail, dict) else ""
        is_miniapp = "miniapp" in app or "小程序" in prompt
        label = "分享卡片"
        if "bilibili" in str(detail.get("appid") or "") or "bilibili" in json.dumps(detail, ensure_ascii=False).lower() or "哔哩" in (title + desc):
            label = "B站卡片"
        elif "tencent.miniapp" in app or is_miniapp:
            label = "小程序卡片"
        bits: list[str] = []
        for cand in (desc, title):
            if cand and cand not in bits and not (prompt and cand in prompt and cand == prompt):
                bits.append(cand)
        if not bits and prompt and not is_miniapp:
            bits.append(prompt.replace("[", "").replace("]", " ", 1).strip())
        if bits:
            return f"[{label}: {' - '.join(bits[:2])[:120]}]"
        if prompt:
            return f"[{label}: {prompt[:120]}]"
        return f"[{label}]"
    except Exception:  # noqa: BLE001
        return "[分享卡片]"


@dataclass
class ParsedNode:
    sender_name: str = ""
    user_id: str = ""
    segments: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    nested: list[ParsedNode] = field(default_factory=list)


@dataclass
class ForwardPayload:
    forward_id: str = ""
    ok: bool = False
    error: str = ""
    nodes: list[ParsedNode] = field(default_factory=list)


def _seg_type(seg: Any) -> str:
    if isinstance(seg, dict):
        return str(seg.get("type") or "").lower()
    t = getattr(seg, "type", "") or seg.__class__.__name__
    t = getattr(t, "value", t)
    return str(t or "").lower()


def _seg_data(seg: Any) -> dict[str, Any]:
    if isinstance(seg, dict):
        d = seg.get("data")
        return d if isinstance(d, dict) else {}
    return {}


def _attr(seg: Any, key: str, default: Any = None) -> Any:
    if isinstance(seg, dict):
        d = _seg_data(seg)
        return d.get(key, default)
    return getattr(seg, key, default)


def parse_component_segments(chain: Any) -> tuple[list[str], list[str], list[ParsedNode]]:
    """Convert a list of message segments into (text segments, image refs, nested forwards)."""
    texts: list[str] = []
    images: list[str] = []
    nested: list[ParsedNode] = []
    if not isinstance(chain, list):
        if chain:
            s = _sanitize_text(str(chain))
            if s:
                texts.append(s)
        return texts, images, nested

    for seg in chain:
        if isinstance(seg, str):
            s = _sanitize_text(seg)
            if s:
                texts.append(s)
            continue
        st = _seg_type(seg)
        data = _seg_data(seg)
        if st == "plain" or st == "text":
            txt = seg.text if not isinstance(seg, dict) else str(data.get("text") or seg.get("text") or "")
            s = _sanitize_text(txt)
            if s:
                texts.append(s)
        elif st == "at":
            qq = _attr(seg, "qq", "") or data.get("user_id") or ""
            name = _attr(seg, "name", "") or (data.get("nickname") or "")
            if str(qq) == "all":
                texts.append("@全体成员")
            elif name and str(name) != str(qq):
                # render as plain text nickname reference; NEVER emit an At object
                texts.append(f"@{name}({qq})" if len(str(qq)) >= 5 else f"@{name}")
            elif qq:
                texts.append(f"@{qq}")
        elif st == "atall":
            texts.append("@全体成员")
        elif st == "face":
            fid = str(_attr(seg, "id", ""))
            texts.append(f"[表情:{FACE_NAMES.get(fid, fid or '?')}]")
        elif st == "image":
            src = ""
            if isinstance(seg, dict):
                src = str(data.get("path") or data.get("file") or data.get("url") or "")
            else:
                src = str(
                    getattr(seg, "file", None)
                    or getattr(seg, "url", None)
                    or getattr(seg, "path", None)
                    or ""
                )
            images.append(src) if src else None
            texts.append("[图片]")
        elif st == "forward":
            # NapCat inline nested forward: data.content is a list of node dicts
            content = data.get("content")
            if isinstance(content, list) and content:
                sub = parse_nodes_from_forward_list(content)
                nested.extend(sub)
                texts.append(f"[嵌套转发·{len(sub)}条]")
            else:
                fid = str(data.get("id") or (seg.get("id") if isinstance(seg, dict) else "") or "")
                texts.append(f"[嵌套转发 id={fid}]" if fid else "[嵌套转发]")
        elif st == "json":
            texts.append(_card_text(data.get("data") or seg.get("data") if isinstance(seg, dict) else ""))
        elif st == "reply":
            inner = getattr(seg, "message_str", None) or (seg.get("message_str") if isinstance(seg, dict) else "") or ""
            inner_s = _sanitize_text(str(inner))
            texts.append(f"(回{inner_s[:40]})" if inner_s else "(回复)")
        elif st == "video":
            texts.append("[视频]")
        elif st in ("record", "audio", "voice"):
            texts.append("[语音]")
        elif st == "file":
            name = _attr(seg, "name", "") or "未命名"
            texts.append(f"[文件:{name}]")
        elif st in ("node", "nodes"):
            # Node wrapper used directly in a chain (AstrBot Node component)
            for nd in _unwrap_nodes_from_segment(seg):
                nested.append(nd)
    return texts, images, nested


def _node_sender_and_chain(item: dict[str, Any] | Any) -> tuple[str, str, list[Any]]:
    if isinstance(item, dict):
        d = item.get("data") if isinstance(item.get("data"), dict) else item
        sender = d.get("sender") if isinstance(d.get("sender"), dict) else {}
        name = str(
            d.get("nickname")
            or sender.get("card")
            or sender.get("nickname")
            or item.get("name")
            or ""
        ).strip()
        uid = str(d.get("user_id") or sender.get("user_id") or d.get("uin") or item.get("uin") or "").strip()
        chain = d.get("message") if isinstance(d.get("message"), list) and d.get("message") else (d.get("content") if isinstance(d.get("content"), list) else [])
        return name, uid, chain
    name = str(getattr(item, "name", "") or "").strip()
    uid = str(getattr(item, "uin", "") or "").strip()
    content = getattr(item, "content", [])
    chain = content if isinstance(content, list) else []
    return name, uid, chain


def _unwrap_nodes_from_segment(seg: Any) -> list[ParsedNode]:
    if isinstance(seg, dict):
        d = _seg_data(seg)
        raw_list = d.get("nodes") if isinstance(d.get("nodes"), list) else ([seg] if str(seg.get("type")) == "node" else [])
    elif seg.__class__.__name__.lower() == "nodes":
        raw_list = list(getattr(seg, "nodes", None) or [])
    else:
        raw_list = [seg]
    out: list[ParsedNode] = []
    for it in raw_list:
        if not isinstance(it, dict):
            it = {
                "data": {
                    "user_id": getattr(it, "uin", ""),
                    "nickname": getattr(it, "name", ""),
                    "message": getattr(it, "content", []),
                }
            }
        name, uid, chain = _node_sender_and_chain(it)
        texts, images, nested = parse_component_segments(chain)
        out.append(ParsedNode(sender_name=name or uid or "未知用户", user_id=uid, segments=texts, images=images, nested=nested))
    return out


def parse_nodes_from_forward_list(raw_nodes: list[Any]) -> list[ParsedNode]:
    result: list[ParsedNode] = []
    for item in raw_nodes or []:
        if isinstance(item, dict) and str(item.get("type") or "").lower() == "forward":
            inner = _seg_data(item).get("content")
            if isinstance(inner, list):
                result.extend(parse_nodes_from_forward_list(inner))
            continue
        name, uid, chain = _node_sender_and_chain(item)
        texts, images, nested = parse_component_segments(chain)
        result.append(
            ParsedNode(
                sender_name=_sanitize_text(name)[:40] or (uid if uid else "未知用户"),
                user_id=uid,
                segments=texts,
                images=images,
                nested=nested,
            )
        )
    return result


def parse_get_forward_response(payload: dict[str, Any] | None, forward_id: str) -> ForwardPayload:
    """Parse NapCat get_forward_msg return value (may be wrapped in data or direct dict)."""
    if not isinstance(payload, dict):
        return ForwardPayload(forward_id=forward_id, ok=False, error="empty_response")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    raw_nodes = data.get("messages") or data.get("nodes") or data.get("message")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        msg = str(payload.get("message") or payload.get("wording") or data.get("message") if isinstance(data.get("message"), str) else "empty_nodes")
        return ForwardPayload(forward_id=forward_id, ok=False, error=msg[:120] or "empty_nodes")
    nodes = parse_nodes_from_forward_list(raw_nodes)
    return ForwardPayload(forward_id=forward_id, ok=True, nodes=nodes)


def parse_message_response_forward_ids(payload: dict[str, Any] | None) -> tuple[list[str], list[ParsedNode]]:
    """Inspect a get_msg return value for embedded Forward segments and inline content."""
    ids: list[str] = []
    inline_nodes: list[ParsedNode] = []
    if not isinstance(payload, dict):
        return ids, inline_nodes
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    chain = data.get("message")
    if isinstance(chain, str):
        return ids, inline_nodes
    if not isinstance(chain, list):
        return ids, inline_nodes
    for seg in chain:
        if _seg_type(seg) == "forward":
            d = _seg_data(seg)
            fid = str(d.get("id") or "")
            if fid:
                ids.append(fid)
            content = d.get("content")
            if isinstance(content, list) and content:
                inline_nodes.extend(parse_nodes_from_forward_list(content))
    return ids, inline_nodes
