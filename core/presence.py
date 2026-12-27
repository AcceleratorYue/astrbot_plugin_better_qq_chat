"""Online status / DIY status / longnick / input status + inner_habitat state sync."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from astrbot.api import logger

try:
    from .onebot import call_action
except ImportError:  # pragma: no cover
    from core.onebot import call_action  # type: ignore

LOG = "[better_qq_chat.presence]"

# Preset name -> (status, ext_status, battery_status)
PRESETS: dict[str, tuple[int, int, int]] = {
    "在线": (10, 0, 0),
    "q我吧": (60, 0, 0),
    "离开": (30, 0, 0),
    "忙碌": (50, 0, 0),
    "请勿打扰": (70, 0, 0),
    "隐身": (40, 0, 0),
    "听歌中": (10, 1028, 0),
    "摸鱼中": (10, 1300, 0),
    "睡觉中": (10, 1016, 0),
    "学习中": (10, 1018, 0),
    "去旅行": (10, 2015, 0),
    "被掏空": (10, 2014, 0),
    "想静静": (10, 1061, 0),
    "emo中": (10, 2032, 0),
    "熬夜中": (10, 2030, 0),
}

HABITAT_SERVICE_ID = "habitat-state"
HABITAT_PLUGIN_ID = "acceleratoryue/astrbot_plugin_inner_habitat"


def map_habitat_status(status: dict[str, Any] | None, default_online: str = "摸鱼中") -> tuple[int, int, int]:
    """Map inner_habitat status fields to (status, ext_status, battery_status) using pure local rules."""
    if not isinstance(status, dict):
        return PRESETS.get(default_online, PRESETS["摸鱼中"])
    curfew = bool(status.get("curfew_active"))
    phase = str(status.get("bio_phase") or "").lower()
    corner = str(status.get("corner") or "").lower()
    try:
        load = float(status.get("allostatic_load") or 0.0)
    except Exception:  # noqa: BLE001
        load = 0.0

    if curfew or "sleep" in phase:
        return PRESETS["睡觉中"]
    if "drowsy" in phase or "rest" in phase or "疲惫" in phase or "restless" in phase:
        return PRESETS["离开"]
    if load >= 0.75:
        return PRESETS["被掏空"]
    if any(k in corner for k in ("explore", "town", "trip", "travel", "outdoor", "park")):
        return PRESETS["去旅行"]
    if any(k in corner for k in ("desk", "study", "room", "studio", "work")):
        return PRESETS["学习中"]
    return PRESETS.get(default_online, PRESETS["摸鱼中"])


def build_local_longnick(status: dict[str, Any] | None) -> str:
    """Build a short signature line from habitat signals without calling any LLM."""
    if not isinstance(status, dict):
        return ""
    mood = str(status.get("mood") or "").strip()
    corner = str(status.get("corner") or "").strip()
    weather = str(status.get("weather") or "").strip()
    bits = []
    if corner:
        bits.append(f"在{corner}")
    if weather:
        bits.append(weather)
    text = " · ".join(bits[:2])
    if mood:
        text = f"{mood}｜{text}" if text else mood
    return text[:50]


async def get_habitat_status(context: Any) -> dict[str, Any] | None:
    """Zero-wait official service lookup to inner_habitat HabitatStateService."""
    try:
        reg = getattr(context, "service", None)
        req = getattr(reg, "require", None)
        if not callable(req):
            return None
        svc = await req(HABITAT_PLUGIN_ID, HABITAT_SERVICE_ID, timeout=0)
        fn = getattr(svc, "status", None)
        if callable(fn):
            data = await fn()
            if isinstance(data, dict):
                return data
            if hasattr(data, "__dict__"):
                return vars(data)
            if hasattr(data, "model_dump"):
                return data.model_dump()
    except Exception:  # noqa: BLE001
        pass
    return None


class PresenceManager:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin
        self.last_tuple: tuple[int, int, int] | None = None
        self.last_change_at = 0.0
        self.manual_lock_until = 0.0
        self.last_longnick = ""
        self.last_longnick_at = 0.0
        self.typing_cd: dict[str, float] = {}
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start_background(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001 - child task's CancelledError must never cancel parent terminate
                pass

    async def _poll_loop(self) -> None:
        await asyncio.sleep(15)  # let NapCat finish session init after plugin start
        while not self._stop_event.is_set():
            try:
                if self.plugin._bool("habitat_presence_sync_enabled", True):
                    await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"{LOG} habitat 状态联动异常（忽略）: {exc}")
            interval = max(120, self.plugin._seconds("habitat_presence_poll_seconds", 300))
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue

    async def poll_once(self, now: float | None = None, event_for_actions: Any = None) -> bool:
        ts = now if now is not None else time.time()
        if ts < self.manual_lock_until:
            return False
        status = await get_habitat_status(self.plugin.context)
        target = map_habitat_status(status)
        min_change = max(60, self.plugin._seconds("habitat_presence_min_change_seconds", 600))
        changed_online = False
        if (self.last_tuple is None or target != self.last_tuple) and (ts - self.last_change_at >= min_change):
            if event_for_actions is not None:
                try:
                    await call_action(
                        event_for_actions,
                        "set_online_status",
                        status=target[0],
                        ext_status=target[1],
                        battery_status=target[2],
                    )
                    self.last_tuple = target
                    self.last_change_at = ts
                    changed_online = True
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"{LOG} set_online_status 失败: {exc}")
            else:
                # Record desired tuple but mark as last only on successful apply by caller
                pass

        if self.plugin._bool("habitat_longnick_sync_enabled", False) and event_for_actions is not None:
            long_interval = max(3600, self.plugin._seconds("habitat_longnick_min_change_seconds", 21600))
            if ts - self.last_longnick_at >= long_interval:
                nick = build_local_longnick(status)
                if nick and nick != self.last_longnick:
                    try:
                        await call_action(event_for_actions, "set_self_longnick", longNick=nick)
                        self.last_longnick = nick
                        self.last_longnick_at = ts
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"{LOG} set_self_longnick 失败: {exc}")
        return changed_online

    async def send_typing_status(self, user_id: str, event_type: int = 1, event: Any = None) -> bool:
        """Called by QQChatService or internal hooks: private-chat typing indicator with 5s throttle."""
        if not self.plugin._bool("typing_input_status_enabled", True):
            return False
        uid = str(user_id or "").strip()
        if not uid:
            return False
        ts = time.time()
        if ts - float(self.typing_cd.get(uid, 0.0)) < 5.0:
            return False
        if event is None:
            # Resolve an eventless direct bot call via active aiocqhttp platform client if available
            event = self._synthetic_event()
            if event is None:
                return False
        try:
            await call_action(event, "set_input_status", user_id=uid, event_type=int(event_type))
            self.typing_cd[uid] = ts
            return True
        except Exception:  # noqa: BLE001
            return False

    def _synthetic_event(self) -> Any:
        try:
            platforms = self.plugin.context.platform_manager.get_insts()
            for p in platforms or []:
                if getattr(p, "meta", None) and p.meta().name == "aiocqhttp":
                    bot = getattr(p, "bot", None)
                    if bot is not None:
                        class _E:
                            def get_platform_name(self) -> str: return "aiocqhttp"
                            def get_self_id(self) -> str: return str(getattr(bot, "self_id", "") or "")
                        e = _E()
                        e.bot = bot
                        return e
        except Exception:  # noqa: BLE001
            pass
        return None


async def tool_set_status_handler(plugin: Any, manager: PresenceManager, event: Any, mode: str = "preset", value: str = "", face_name_or_id: str = "") -> str:
    if not plugin._bool("set_status_tool_enabled", True):
        return "在线状态修改工具未开启。"
    # permission: owner QQ list or AstrBot admin
    owners = {str(x).strip() for x in (plugin._cfg("owner_qq_list", []) or []) if str(x).strip()}
    is_admin = False
    try:
        is_admin = bool(event.is_admin())
    except Exception:  # noqa: BLE001
        is_admin = False
    is_owner = str(event.get_sender_id() or "") in owners if owners else False
    if not (is_admin or is_owner):
        return "权限不足：修改 Bot 在线状态/个性签名仅允许管理员或主人操作。"

    m = str(mode or "preset").strip().lower()
    ts = time.time()

    if m == "preset":
        key = str(value or "").strip()
        # case-insensitive fallback
        t = PRESETS.get(key) or next((v for k, v in PRESETS.items() if k.lower() == key.lower()), None)
        if t is None:
            return f"不认识的预设状态「{key}」，可用：{'、'.join(PRESETS.keys())}"
        if ts - manager.last_change_at < 60:
            return "状态切换冷却中（需间隔至少 60 秒），请稍后再试。"
        try:
            await call_action(event, "set_online_status", status=t[0], ext_status=t[1], battery_status=t[2])
            manager.last_tuple = t
            manager.last_change_at = ts
            manager.manual_lock_until = ts + 2 * 3600  # manual override locks habitat sync for 2h
            return f"已将在线状态设置为「{key}」，并锁定自动作息联动 2 小时。"
        except Exception as exc:  # noqa: BLE001
            return f"设置在线状态失败：{exc}"

    if m == "diy":
        wording = str(value or "").strip()[:30] or " "
        fid = str(face_name_or_id or "0").strip()
        if fid.isdigit() is False and plugin._face_label_lookup:
            found = plugin._face_label_lookup(fid)
            if found is not None:
                fid = str(found)
        try:
            res = await call_action(event, "set_diy_online_status", face_id=fid, face_type="1", wording=wording)
            if isinstance(res, str) and res.strip():
                return f"设置自定义状态返回提示：{res}"
            manager.manual_lock_until = ts + 2 * 3600
            return f"已设置自定义在线状态「{wording}」（图标 {fid}）。"
        except Exception as exc:  # noqa: BLE001
            return f"设置自定义状态失败：{exc}"

    if m == "longnick":
        if ts - manager.last_longnick_at < 1800:
            return "个性签名修改冷却中（最小间隔 30 分钟）。"
        nick = str(value or "").strip()[:50]
        if not nick:
            return "签名内容不能为空。"
        try:
            await call_action(event, "set_self_longnick", longNick=nick)
            manager.last_longnick = nick
            manager.last_longnick_at = ts
            return f"已修改个性签名为：{nick}"
        except Exception as exc:  # noqa: BLE001
            return f"修改个性签名失败：{exc}"

    return "未知 mode，可选：preset（预设名如 摸鱼中/睡觉中/在线）、diy（face_name_or_id + value 文案）、longnick（value 签名文字）。"
