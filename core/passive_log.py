"""Passive group event ring buffer (group_increase/decrease/admin/upload + request cache).

IRON RULE: never calls event.send(), never triggers LLM, never sends greetings.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime
from typing import Any

try:
    from astrbot.api.agents import TextPart as _TextPart
except Exception:  # pragma: no cover
    _TextPart = None  # type: ignore[assignment]


def _fmt_hm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


class PassiveLogStore:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin
        self.buffers: dict[str, deque[tuple[float, str]]] = defaultdict(lambda: deque(maxlen=20))
        self.requests: deque[dict[str, Any]] = deque(maxlen=50)

    def record_notice(self, raw: dict[str, Any], now: float | None = None) -> str | None:
        """Record passive notice into ring buffer; returns formatted line or None."""
        if not self.plugin._bool("passive_group_events_enabled", True):
            return None
        if not isinstance(raw, dict):
            return None
        nt = str(raw.get("notice_type") or "")
        ts = float(raw.get("time") or now or time.time())
        gid = str(raw.get("group_id") or "")

        line = ""
        if nt == "group_increase" and gid:
            uid = str(raw.get("user_id") or "")
            op = str(raw.get("operator_id") or "")
            sub = str(raw.get("sub_type") or "")
            how = "被邀请加入本群" if sub == "invite" else "加入本群"
            extra = f"（管理员 {op} 邀请）" if op and op != uid and sub == "invite" else ""
            line = f"{_fmt_hm(ts)} 用户 {uid} {how}{extra}"
        elif nt == "group_decrease" and gid:
            uid = str(raw.get("user_id") or "")
            op = str(raw.get("operator_id") or "")
            sub = str(raw.get("sub_type") or "")
            if sub == "leave":
                line = f"{_fmt_hm(ts)} 用户 {uid} 退出本群"
            elif sub == "kick_me":
                line = f"{_fmt_hm(ts)} 本 Bot 被管理员 {op} 移出了本群"
            else:
                line = f"{_fmt_hm(ts)} 管理员 {op} 将成员 {uid} 移出了本群"
        elif nt == "group_admin" and gid:
            uid = str(raw.get("user_id") or "")
            sub = str(raw.get("sub_type") or "")
            line = f"{_fmt_hm(ts)} 用户 {uid} 的群管理员身份：{'设为管理' if sub == 'set' else '取消管理'}"
        elif nt == "group_upload" and gid:
            uid = str(raw.get("user_id") or "")
            f = raw.get("file") or {}
            fname = str(f.get("name") or "未命名文件")[:60]
            fsize = int(f.get("size") or 0)
            fkb = f"{fsize / 1024:.0f}KB" if fsize >= 1024 else f"{fsize}B"
            line = f"{_fmt_hm(ts)} 用户 {uid} 上传了群文件 {fname}（{fkb}）"

        if line and gid:
            self.buffers[gid].append((ts, line[:120]))
            self._audit(nt, line)
        return line or None

    def record_request(self, raw: dict[str, Any]) -> None:
        """Cache friend/group add request for manual review (never auto-approves)."""
        if not isinstance(raw, dict):
            return
        self.requests.append(
            {
                "ts": time.time(),
                "request_type": str(raw.get("request_type") or ""),
                "sub_type": str(raw.get("sub_type") or ""),
                "group_id": str(raw.get("group_id") or ""),
                "user_id": str(raw.get("user_id") or ""),
                "comment": str(raw.get("comment") or "")[:120],
                "flag": str(raw.get("flag") or ""),
            }
        )
        self._audit("request", f"{raw.get('request_type')} from {raw.get('user_id')}")

    def _audit(self, kind: str, detail: str) -> None:
        try:
            self.plugin._audit("passive_event", {"kind": kind, "detail": detail[:160]})
        except Exception:  # noqa: BLE001
            pass

    def recent_lines(self, group_id: str, limit: int = 8, ttl_seconds: float = 21600.0) -> list[str]:
        gid = str(group_id or "")
        if not gid or not self.plugin._bool("passive_group_events_enabled", True):
            return []
        now = time.time()
        items = [(ts, txt) for ts, txt in self.buffers.get(gid, ()) if now - ts <= ttl_seconds]
        return [txt for _, txt in items[-limit:]]

    def build_temp_block(self, group_id: str) -> Any:
        if _TextPart is None:
            return None
        lines = self.recent_lines(group_id)
        if not lines:
            return None
        txt = (
            "<group_events_note>近期群变动（仅供知情参考，不要主动补发欢迎/告别或特意提起，仅在对方问起或话题相关时引用）：\n"
            + "\n".join(lines)
            + "\n</group_events_note>"
        )
        part = _TextPart(text=txt[:500])
        mark = getattr(part, "mark_as_temp", None)
        if callable(mark):
            try:
                part = mark() or part
            except Exception:  # noqa: BLE001
                pass
        return part
