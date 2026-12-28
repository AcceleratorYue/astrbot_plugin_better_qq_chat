"""更好的QQ聊天交互：戳一戳、表情回应、撤回、头像、点赞、转发与发送状态感知。

只支持 aiocqhttp（OneBot v11 / NapCat / Lagrange）。
所有主动互动都由 LLM 工具或可配置的事件规则触发，不修改已生成的回复文本。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import At, Image
from astrbot.api.star import Context, Star, StarTools

try:
    from astrbot.api.agents import TextPart
except Exception:  # pragma: no cover - 兼容更旧 AstrBot 或无 agents 模块环境
    TextPart = None  # type: ignore[assignment]

try:
    from .service_compat import (
        ServiceRequirement,
        attach_component,
        probe_service,
        provide_services,
        require_service,
        requires_services,
    )
    from .service_protocol import (
        FileVaultService,
        ForwardReaderService,
        OcrReadService,
        QQChatService,
    )
except ImportError:  # pragma: no cover
    from service_compat import (  # type: ignore[no-redef]
        ServiceRequirement,
        attach_component,
        probe_service,
        provide_services,
        require_service,
        requires_services,
    )
    from service_protocol import (  # type: ignore[no-redef]
        FileVaultService,
        ForwardReaderService,
        OcrReadService,
        QQChatService,
    )

from .core.avatar import avatar_url
from .core.events import (
    BanNotice,
    PokeNotice,
    ReactionNotice,
    parse_ban_notice,
    parse_poke_notice,
    parse_reaction_notice,
)
from .core.faces import FaceResolver, apply_face_injection
from .core.group_identity import (
    install_group_identity_tools,
    uninstall_group_identity_tools,
)
from .core.onebot import (
    OneBotError,
    call_action,
    is_aiocqhttp,
    is_group_manager,
    resolve_message,
    resolve_user,
)
from .core.profile_card import (
    install_profile_card_tool,
    uninstall_profile_card_tool,
)
from .core.reaction import emoji_id, emoji_label
from .core.recall import can_recall_quoted
from .core.rules import (
    Cooldown,
    as_bool,
    as_float,
    as_int,
    follow_target,
    should_follow,
    split_set,
)
from .core.sender import (
    classify_send_error,
    join_previews,
    message_plain,
    normalize_text,
)
from .core.sender import (
    snippet as _snippet_fn,
)
from .core.v05_module import V05Controller
from .core.v06_attachments import AttachmentIntegration
from .core.webui_api import register_web_apis, unregister_web_apis

POKE_LLM_PLUGIN_ID = "木有知/astrbot_plugin_poke_to_llm"
POKE_LLM_SERVICE_ID = "poke-responder"


class _QQChatServiceImpl:
    def __init__(self, plugin: "BetterQQChatPlugin") -> None:
        self._plugin = plugin

    async def is_poke_back_enabled(self) -> bool:
        return self._plugin._bool("poke_back_enabled", True)

    async def last_poked_at(self, group_id: str = "") -> float:
        key = str(group_id or "").strip() or "_private"
        return float(self._plugin._last_poked.get(key, 0.0) or 0.0)

    async def send_typing_status(self, user_id: str, event_type: int = 1) -> bool:
        v05 = getattr(self._plugin, "_v05", None)
        if v05 is None:
            return False
        return await v05.presence.send_typing_status(user_id, event_type)


class _ForwardReaderServiceImpl:
    """Implements the integrated forward-reader service protocol."""

    def __init__(self, plugin: "BetterQQChatPlugin") -> None:
        self._plugin = plugin

    async def summarize_event(self, event: object, max_chars: int | None = None) -> str:
        return await self._plugin._v05.svc_summarize_event(event, max_chars=max_chars)

    async def expand_event(self, event: object, max_chars: int | None = None, max_nodes: int | None = None) -> str:
        return await self._plugin._v05.svc_expand_event(event, max_chars=max_chars, max_nodes=max_nodes)

    async def summarize_forward_id(self, forward_id: str, max_chars: int | None = None) -> str:
        return await self._plugin._v05.svc_summarize_forward_id(forward_id, max_chars=max_chars)

    async def expand_forward_id(self, forward_id: str, offset: int = 0, limit: int | None = None, max_chars: int | None = None) -> str:
        return await self._plugin._v05.svc_expand_forward_id(forward_id, offset=offset, limit=limit, max_chars=max_chars)

    async def has_forward(self, event: object) -> bool:
        return await self._plugin._v05.svc_has_forward(event)


@requires_services([ServiceRequirement("poke", POKE_LLM_PLUGIN_ID, POKE_LLM_SERVICE_ID)])
class _PokeResponderBridge:
    def __init__(self) -> None:
        self.poke: Any = None
        self.ready = False

    async def on_services_ready(self) -> None:
        self.ready = True

    async def on_services_lost(self) -> None:
        self.ready = False


PLUGIN_NAME = "astrbot_plugin_better_qq_chat"
DISPLAY_NAME = "更好的QQ聊天交互"
VERSION = "0.7.4"
LOG = f"[{PLUGIN_NAME}]"
SEND_FAILURE_TTL = 900
SEND_FAILURE_MAX_TURNS = 3
DEDUP_LIMIT = 2000
AVATAR_CACHE_LIMIT = 500

WAKE_HINT = (
    "[互动提示] 如果当前语气和氛围合适，可以考虑用 qq_react 给当前消息贴个小表情、"
    "用 qq_poke 轻戳一下对方，或直接用文字接话；三者任选，也可以都不用，"
    "不要强行每次都用互动工具，更不要连续戳。"
)
ACTIVE_REPLY_HINT = (
    "[互动提示] 这是一次群聊主动回复。如果当前语气和氛围合适，"
    "可以考虑用 qq_react 给当前消息贴个小表情、用 qq_poke 轻互动一下，或正常文字接话；"
    "不要强行使用，也不要连续互动。"
)


class _FileVaultServiceImpl:
    def __init__(self, plugin: "BetterQQChatPlugin") -> None:
        self._plugin = plugin

    async def search(self, keyword: str = "", *, session: str = "", day: str = "", limit: int = 20) -> list[dict[str, Any]]:
        v6 = getattr(self._plugin, "_v06", None)
        if v6 is None:
            return []
        return await v6.vault_search_service(keyword, session=session, day=day, limit=limit)

    async def stats(self) -> dict[str, Any]:
        v6 = getattr(self._plugin, "_v06", None)
        return await v6.vault_stats_service() if v6 is not None else {}


class _OcrReadServiceImpl:
    def __init__(self, plugin: "BetterQQChatPlugin") -> None:
        self._plugin = plugin

    async def last_ocr(self, umo: str) -> list[dict[str, Any]]:
        v6 = getattr(self._plugin, "_v06", None)
        return await v6.ocr_last_service(umo) if v6 is not None else []

    async def recognize_file(self, file_path: str, *, purpose: str = "") -> dict[str, Any]:
        v6 = getattr(self._plugin, "_v06", None)
        if v6 is None:
            return {"ok": False, "error": "OCR 服务未初始化", "text": ""}
        return await v6.ocr_recognize_service(file_path, purpose=purpose)


class BetterQQChatPlugin(Star):
    """QQ 互动工具与事件响应。"""

    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.config = config or {}
        self.data_dir = Path(StarTools.get_data_dir(PLUGIN_NAME))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.follow_cd = Cooldown(self._seconds("follow_poke_cooldown", 30))
        self.poke_back_cd = Cooldown(self._seconds("poke_back_cooldown", 30))
        self.react_cd = Cooldown(self._seconds("reaction_follow_cooldown", 30))
        self._reacted: OrderedDict[tuple[str, str, str], float] = OrderedDict()
        self._last_poked: dict[str, float] = {}
        self._poke_bridge = _PokeResponderBridge()
        self._ensure_runtime_state()
        self._v05 = V05Controller(self)
        self._v06 = AttachmentIntegration(self)
        self._group_identity_tool_names: list[str] = []
        self._profile_card_tool_names: list[str] = []
        logger.info(
            "%s v%s 已加载 | 群跟戳概率 %.2f | 被戳反戳 %s | 表情跟贴 %s",
            LOG,
            VERSION,
            self._follow_probability(),
            "开" if self._bool("poke_back_enabled", True) else "关",
            "开" if self._bool("reaction_follow_enabled", False) else "关",
        )

    def _ensure_runtime_state(self) -> None:
        """惰性初始化状态字典（兼容测试直接 object.__new__ 的场景）。"""

        defaults: dict[str, Any] = {
            "_send_notices": {},
            "_rate_limits": {},
            "_mute_blocks": {},
            "_ban_notes": {},
            "_received_reactions": {},
            "_reaction_lookup_cd": {},
            "_reaction_msg_cache": OrderedDict(),
            "_avatar_desc_cache": OrderedDict(),
            "_poke_tool_targets": {},
            "_like_targets": {},
        }
        for name, value in defaults.items():
            if not hasattr(self, name) or getattr(self, name) is None:
                setattr(self, name, value)
        if not hasattr(self, "_send_failures"):
            # 兼容旧字段名引用
            self._send_failures = self._send_notices

    async def initialize(self) -> None:
        """发布官方服务（qq-chat 与集成后的 forward-reader），挂载协作组件并按开关动态注册工具。"""
        provide_services(
            self.context,
            (QQChatService, _QQChatServiceImpl(self)),
            (ForwardReaderService, _ForwardReaderServiceImpl(self)),
            (FileVaultService, _FileVaultServiceImpl(self)),
            (OcrReadService, _OcrReadServiceImpl(self)),
        )
        attach_component(self.context, self._poke_bridge)
        await self._v05.start()
        await self._v06.start()
        try:
            self._group_identity_tool_names = install_group_identity_tools(self)
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s 注册群身份查询工具失败（不影响核心功能）: %s", LOG, exc)
        try:
            self._profile_card_tool_names = install_profile_card_tool(self)
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s 注册资料卡工具失败（不影响核心功能）: %s", LOG, exc)
        try:
            register_web_apis(self.context, self)
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s 注册新版插件 WebUI API 失败（不影响核心功能）: %s", LOG, exc)

    async def terminate(self) -> None:
        """清理动态注册的 LLM 工具与后台状态任务，避免重载残留（子任务取消异常绝不外泄阻断卸载）。"""
        try:
            await self._v05.stop()
        except BaseException as exc:  # noqa: BLE001 - 防止子任务 CancelledError 传播中断卸载流程
            logger.debug("%s terminate 清理 v0.5 资源异常（忽略）: %r", LOG, exc)
        try:
            v06 = getattr(self, "_v06", None)
            if v06 is not None:
                await v06.stop()
        except BaseException as exc:  # noqa: BLE001
            logger.debug("%s terminate 清理 v0.6 资源异常（忽略）: %r", LOG, exc)
        try:
            unregister_web_apis(self.context, self.name or "astrbot_plugin_better_qq_chat")
        except Exception:  # noqa: BLE001
            pass
        try:
            uninstall_group_identity_tools(self)
        except Exception:  # noqa: BLE001
            pass
        try:
            uninstall_profile_card_tool(self)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ #
    # LLM 工具（工具 docstring 即模型可见契约，修改参数/行为时同步更新 README）
    # ------------------------------------------------------------------ #

    @filter.llm_tool(name="qq_poke")
    async def qq_poke(
        self,
        event: AstrMessageEvent,
        user: str = "sender",
        times: int = 1,
    ) -> str:
        """在 QQ 里戳一戳对方。

        使用契约：
        - 适用：轻松闲聊、打招呼、撒娇回应、互动气氛合适时；不要在严肃话题、用户要求纯文字或连续互戳已发生时反复调用。
        - 目标 user：sender=当前发言人（默认）；quoted_sender=被引用消息的作者；at=消息里 @ 的非 Bot 第 1 人；at:N=第 N 人；也可直接填 QQ 号。
        - 次数 times：1 到配置上限（默认最多 2 次，范围 1~3），一次互动通常 1 次即可。
        - 限制：不能戳机器人自己；同一目标短时间内（默认 8 秒）重复调用会被拒绝；本群处于超频/禁言冷却期时会暂停戳一戳。
        - 返回值：中文简短结果说明。成功后可在正文自然接一句话，不要在正文里念出对方 QQ 号，也不要说“我调用了工具”。
        """
        if not self._enabled() or not self._bool("poke_tool_enabled", True):
            return "戳一戳工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法戳一戳。"
        self._ensure_runtime_state()
        try:
            qq = resolve_user(event, user)
        except OneBotError as exc:
            return f"戳一戳失败：{exc}"
        if not qq or qq == str(event.get_self_id() or ""):
            return "不能戳机器人自己。"
        group_id = str(event.get_group_id() or "")
        if not group_id and not self._bool("poke_allow_private", True):
            return "当前配置只在群聊中允许戳一戳。"

        if group_id and self._auto_action_blocked(group_id):
            remaining = self._auto_block_remaining(group_id)
            return f"本群当前处于发言超频/禁言冷却（还剩约 {remaining} 秒），现在戳人可能发不出去，建议稍后再试。"

        target_cd = self._int("poke_tool_target_cooldown", 8, 0, 120)
        now = time.time()
        last_ts = float(self._poke_tool_targets.get(qq, 0.0) or 0.0)
        if target_cd > 0 and now - last_ts < target_cd:
            wait = max(1, int(target_cd - (now - last_ts)))
            return f"刚刚已经戳过对方了（约 {wait} 秒内无需重复），别连着戳同一个人。"

        count = as_int(times, 1, 1, self._int("poke_max_times", 2, 1, 3))
        for _ in range(count):
            ok, err = await self._do_poke(event, group_id, qq)
            if not ok:
                return f"戳一戳失败：{err}"
        self._poke_tool_targets[qq] = now
        self._audit("poke", {"target": qq, "times": count, "group": group_id})
        return (
            f"已戳了对方{f' {count} 下' if count > 1 else '一下'}。"
            "可以在正文里自然接一句话，不要提及对方 QQ 号或工具名。"
        )

    @filter.llm_tool(name="qq_react")
    async def qq_react(
        self,
        event: AstrMessageEvent,
        emoji: str,
        message: str = "auto",
    ) -> str:
        """给 QQ 消息贴一个小表情回应（不需要发文字，适合点赞、觉得好笑、赞同、安慰等场景）。

        使用契约：
        - emoji：支持英文规范名、中文表情名或数字 ID。
          常用英文规范名：doge(狗头)、thumbs_up(点赞)、heart(爱心)、laugh_cry(笑哭)、facepalm(捂脸)、ok(OK)、smirk(坏笑)、side_eye(斜眼笑)、melon(吃瓜)、chin_rest(托腮)、finger_heart(比心)、awesome(牛啊)、applause(鼓掌)、cute(可爱)、proud(得意)、cry(大哭)、tears(流泪)、hug(抱抱)、cuddle(贴贴)、rose(玫瑰)、celebrate(庆祝)、victory(胜利/耶)、angry(生气)、sweat(汗)、awkward(尴尬)、question(问号脸)、received(收到)、please(拜托)、koi(摸锦鲤)、slack_off(摸鱼)、smile(微笑)、cool(酷)、beg(可怜)、wronged(委屈)、humph(哼)。
          也可直接传中文名，例如 "狗头"、"爱心"、"点赞"、"笑哭"、"捂脸"、"吃瓜"、"比心"、"贴贴"、"摸鱼"、"抱抱"、"生气"。
        - message：auto（默认：有引用消息就贴被引用那条，没有就贴当前这条）/ quoted（仅贴被引用消息，无引用时报错）/ current（固定贴当前触发这条）。
        - 频率：每条回复最多调用一次，不要对同一条消息反复贴不同表情。
        - 返回值：中文结果说明（如“已贴上表情：狗头”）。贴完后不需要再特意说明“我给你贴了表情”，可直接沉默或自然接一句短话。
        """
        if not self._enabled() or not self._bool("reaction_tool_enabled", True):
            return "表情回应工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法贴表情。"
        target_emoji = emoji_id(emoji)
        if target_emoji is None:
            return (
                f"不认识这个表情“{emoji}”。可用英文规范名（如 doge、thumbs_up、heart、laugh_cry），"
                "中文名（如 狗头、爱心、点赞、笑哭、吃瓜、比心），或直接传数字 ID。"
            )
        try:
            message_id, _ = resolve_message(event, message)
        except OneBotError as exc:
            return f"贴表情失败：{exc}（可改用 message=\"auto\" 或 \"current\"）"
        try:
            await call_action(
                event,
                "set_msg_emoji_like",
                message_id=message_id,
                emoji_id=target_emoji,
            )
        except OneBotError as exc:
            return f"贴表情失败：{self._summarize_send_error(exc)}"
        label = emoji_label(target_emoji)
        self._audit("react", {"emoji": target_emoji, "message_id": str(message_id)})
        return f"已贴上表情：{label}（ID {target_emoji}）。不需要再特意向用户解释这个动作。"

    @filter.llm_tool(name="qq_recall")
    async def qq_recall(
        self,
        event: AstrMessageEvent,
        message: str = "quoted",
    ) -> str:
        """撤回一条 QQ 消息。

        使用契约：
        - message 取值：
          - "quoted"（默认）：撤回用户当前消息所引用的目标消息（群友引用某句话让你撤回时用这个）；
          - "current"：撤回当前触发本次回复的那条用户消息；
          - "last"：撤回 Bot 自己在当前会话最近发出的一条消息（用户说“撤回你刚才那句”“把你自己刚发的撤了”且没有引用时用）。
        - 权限：撤回 Bot 自己发的消息，群友也可请求，但非管理员默认只允许撤回最近 5 分钟内发出的（可调 recall_own_max_age_seconds，0 为不限）；撤回他人的消息需要 AstrBot 管理员或群管理员，且受 recall_allow_others 开关限制。
        - 定位限制："last" 通过 OneBot 会话历史查找最近 20 条里 Bot 发的最后一条；找不到时会说明原因，不要编造已撤回。
        - 返回值：中文结果说明（成功时附撤回内容开头片段，方便确认撤回对象是否正确）；失败时说明权限、时间窗或定位原因。
        """
        if not self._enabled() or not self._bool("recall_tool_enabled", True):
            return "撤回工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法撤回。"
        mode = str(message or "quoted").strip().lower() or "quoted"
        if mode not in ("quoted", "current", "last"):
            return "message 参数只支持 quoted（被引用消息）、current（当前消息）或 last（Bot 最近发出的一条）。"

        self_id = str(event.get_self_id() or "")
        is_admin_req = False
        snippet = ""
        age_seconds: float | None = None

        if mode == "last":
            found = await self._find_last_bot_message(event)
            if found is None:
                return "撤回失败：在最近聊天记录里没找到机器人自己发出的消息；如果是撤回更早的内容，请让用户引用那条消息后再试。"
            message_id, ts, snippet = found
            sender_id = self_id
            if ts:
                age_seconds = max(0.0, time.time() - ts)
        else:
            try:
                message_id, sender_id = resolve_message(event, mode)
            except OneBotError as exc:
                return f"撤回失败：{exc}"

        if sender_id != self_id:
            is_admin_req = await is_group_manager(event)
        allowed, reason = can_recall_quoted(
            quoted_sender_id=sender_id,
            self_id=self_id,
            allow_others=self._bool("recall_allow_others", True),
            requester_is_manager=is_admin_req,
        )
        if not allowed:
            return f"撤回失败：{reason}"

        max_age = self._int("recall_own_max_age_seconds", 300, 0, 86400)
        if sender_id == self_id and not is_admin_req and max_age > 0:
            if age_seconds is None:
                age_seconds = await self._get_message_age_seconds(event, message_id)
            if age_seconds is not None and age_seconds > max_age:
                mins = max(1, int(max_age // 60))
                return f"撤回失败：这条机器人消息发出已超过 {mins} 分钟，非管理员只能撤回近期的消息；可请管理员协助撤回。"

        try:
            await call_action(event, "delete_msg", message_id=message_id)
        except OneBotError as exc:
            return f"撤回失败：{self._summarize_send_error(exc)}"
        self._audit("recall", {"message_id": str(message_id), "sender": sender_id})
        if snippet:
            return f"已撤回这条消息（原内容开头：「{snippet}」）。无需再向用户复述撤回过程。"
        return "已撤回目标消息。"

    @filter.llm_tool(name="qq_avatar")
    async def qq_avatar(
        self,
        event: AstrMessageEvent,
        user: str = "sender",
        send_to_chat: bool = False,
        refresh: bool = False,
    ) -> str:
        """获取 QQ 用户头像并识别头像画面。

        使用契约：
        - 适用：用户想看某人头像或问头像上画的是什么；群友问被 @ 的人头像时 user 传 "at"。
        - user：sender（默认当前发言人）/ quoted_sender / at（消息里第一个非 Bot 的被 @ 人）/ at:N / QQ 号。
        - send_to_chat：true 时把头像图片直接发到当前聊天；false（默认）只返回头像链接与画面描述。若发送失败会在返回值里明确说明，请如实告诉用户没发出去。
        - refresh：false（默认，同一 QQ 7 天内的头像描述走本地缓存，节省模型开销）；true 强制重新识别（仅在用户说刚换了头像时用）。
        - 返回值：头像画面描述和 URL（或仅 URL）；未配置视觉模型时只有链接。
        """
        if not self._enabled() or not self._bool("avatar_tool_enabled", True):
            return "头像工具当前已关闭。"
        self._ensure_runtime_state()
        try:
            qq = resolve_user(event, user)
        except OneBotError as exc:
            return f"获取头像失败：{exc}"
        url = avatar_url(qq)
        if not url:
            return "获取头像失败：目标不是有效 QQ 号。"

        sent_ok: bool | None = None
        if send_to_chat:
            try:
                await event.send(MessageChain([Image.fromURL(url)]))
                sent_ok = True
            except Exception as exc:  # noqa: BLE001
                sent_ok = False
                logger.warning("%s 发送头像失败: %s", LOG, exc)

        cache_ttl = self._int("avatar_cache_seconds", 7 * 86400, 60, 30 * 86400)
        now = time.time()
        cached = self._avatar_desc_cache.get(qq)
        description = ""
        if (
            not refresh
            and cached
            and now - float(cached[0]) <= cache_ttl
        ):
            description = cached[1]
        else:
            description = await self._describe_avatar(url)
            if description:
                self._avatar_desc_cache[qq] = (now, description)
                self._avatar_desc_cache.move_to_end(qq)
                while len(self._avatar_desc_cache) > AVATAR_CACHE_LIMIT:
                    self._avatar_desc_cache.popitem(last=False)

        self._audit(
            "avatar",
            {
                "target": qq,
                "sent": bool(send_to_chat and sent_ok),
                "described": bool(description),
            },
        )
        prefix = ""
        if send_to_chat and not sent_ok:
            prefix = "【注意：头像图片发送失败，对方暂未收到图片】\n"
        elif send_to_chat and sent_ok:
            prefix = "（头像图片已发到当前聊天，正文不要重复发送图片链接）\n"

        body = (
            f"头像画面：{description}\n头像链接：{url}"
            if description
            else f"头像链接：{url}（未能获取头像画面描述）"
        )
        return prefix + body

    @filter.llm_tool(name="qq_like")
    async def qq_like(
        self,
        event: AstrMessageEvent,
        user: str = "sender",
        times: int = 1,
    ) -> str:
        """给 QQ 用户的名片点赞（QQ 资料卡上的赞，不是给消息贴表情）。

        使用契约：
        - 适用：用户明确说“给我点个赞”“帮我点下名片赞”“互赞”等请求，或轻松互动氛围下偶尔使用；不要主动给每个发言者刷赞。
        - user：sender（默认当前发言人）/ quoted_sender（被引用消息作者）/ at（第一个非 Bot 的 @ 目标）/ at:N / 具体 QQ 号。
        - times：点赞次数，1 到配置上限（默认最多 5 次，硬上限 10 次）；通常 1 次即可。
        - 限制：不能给机器人自己点名片赞（查赞请用 qq_like_info）；同一目标有冷却（默认 1 小时），防止频繁点赞被 QQ 限制。
        - 返回值：成功或失败的中文说明（失败原因如非好友、已达今日上限、操作频繁）。成功后正文用昵称称呼对方即可，不要念出 QQ 号或说“调用了工具”。
        """
        if not self._enabled() or not self._bool("like_tool_enabled", True):
            return "名片点赞工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法名片点赞。"
        self._ensure_runtime_state()
        if str(user or "").strip().lower() in ("self", "me", "bot"):
            return "不能给机器人自己的名片点赞；想查看自己的名片赞请使用 qq_like_info。"
        try:
            qq = resolve_user(event, user)
        except OneBotError as exc:
            return f"点赞失败：{exc}"
        if not qq or qq == str(event.get_self_id() or ""):
            return "不能给机器人自己的名片点赞；想查看自己的名片赞请使用 qq_like_info。"

        cooldown = self._int("like_cooldown_seconds", 3600, 60, 86400)
        now = time.time()
        last_ts = float(self._like_targets.get(qq, 0.0) or 0.0)
        if cooldown > 0 and now - last_ts < cooldown:
            mins = max(1, int((cooldown - (now - last_ts)) // 60))
            return f"最近已经给对方点过赞了（还需约 {mins} 分钟冷却），频繁点赞容易被 QQ 限制，建议晚点再点。"

        max_times = min(10, self._int("like_max_times", 5, 1, 10))
        count = as_int(times, 1, 1, max_times)
        try:
            await call_action(
                event,
                "send_like",
                user_id=str(qq),
                times=count,
            )
        except OneBotError as exc:
            summary = self._summarize_send_error(exc)
            return f"名片点赞失败：{summary}（对方可能不是好友、今日点赞已达上限，或操作过于频繁）"
        self._like_targets[qq] = now
        self._audit("like", {"target": qq, "times": count})
        return (
            f"已成功给对方的 QQ 名片点了 {count} 个赞。"
            "请用一句自然短话回应（可用昵称，不要念 QQ 号，也不要说“调用了工具”）。"
        )

    @filter.llm_tool(name="qq_like_info")
    async def qq_like_info(
        self,
        event: AstrMessageEvent,
        user: str = "sender",
    ) -> str:
        """查询某个 QQ 用户的名片点赞数据（总赞数、今日新增赞数等）。

        使用契约：
        - 适用：用户问“我有多少赞”“查查我的名片赞”“机器人你有多少赞”“看看他的资料卡赞数”。
        - user：sender（默认当前发言人）/ self（查机器人自己的名片赞）/ quoted_sender / at / at:N / 具体 QQ 号。
        - 返回值：总赞数、今日点赞数与近期新增赞数的中文文本；部分协议端字段缺失时会返回能查到的部分。
        """
        if not self._enabled() or not self._bool("like_tool_enabled", True):
            return "名片点赞工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法查询名片赞。"
        raw_user = str(user or "sender").strip().lower()
        params: dict[str, Any] = {"start": 0, "count": 10}
        who_label = "对方"
        if raw_user in ("self", "bot", "机器人"):
            # NapCat 对空 user_id 自动使用本机 QQ 查询自己名片（走 self 口径）
            who_label = "机器人自己"
        else:
            try:
                qq = resolve_user(event, user)
            except OneBotError as exc:
                return f"查询点赞失败：{exc}"
            params["user_id"] = str(qq)
            who_label = "对方" if qq != str(event.get_self_id() or "") else "机器人自己"

        try:
            info = await call_action(event, "get_profile_like", **params)
        except OneBotError as exc:
            return f"查询名片点赞失败：{self._summarize_send_error(exc)}"
        if not isinstance(info, dict):
            return "查询名片点赞失败：协议端返回了空数据。"

        fav = info.get("favoriteInfo") if isinstance(info.get("favoriteInfo"), dict) else {}
        vote = info.get("voteInfo") if isinstance(info.get("voteInfo"), dict) else {}
        total = fav.get("total_count", vote.get("total_count"))
        today = fav.get("today_count")
        new_cnt = vote.get("new_count")

        parts: list[str] = []
        if total is not None:
            parts.append(f"总赞数 {total}")
        if today is not None:
            parts.append(f"今日收到 {today} 个赞")
        if new_cnt is not None:
            parts.append(f"近期新增 {new_cnt} 个赞")
        if not parts:
            return f"已查到{who_label}的名片点赞资料，但协议端未返回具体数字。"
        return f"{who_label}的名片点赞数据：" + "，".join(parts) + "。请用自然口吻转述，不要念 QQ 号。"

    @filter.llm_tool(name="qq_emoji_likes")
    async def qq_emoji_likes(
        self,
        event: AstrMessageEvent,
        emoji: str = "",
        message: str = "auto",
        limit: int = 20,
    ) -> str:
        """查询一条 QQ 消息上的表情回应明细（与 qq_react 贴表情互补，只读不修改）。

        使用契约：
        - 适用：用户问“谁给我点了个爱心/赞”“刚才谁给我贴了狗头”“这条消息有几个表情回应”。
        - emoji：留空 ""（默认）= 查询这条消息所有表情种类的数量汇总（例如“狗头×3、点赞×1”）；填具体表情名（中英文如 doge、狗头、heart、爱心）或数字 ID = 查询贴这个表情的具体人名单。
        - message：auto（默认，有引用取被引用消息，没有取当前消息）/ quoted（仅被引用）/ current（仅当前消息）。如果用户说的“那条消息”既不是当前也不是引用，请让用户先引用目标消息后重试。
        - limit：查询具体表情名单时最多列出多少人（默认 20，范围 1~50）。
        - 返回值：汇总文字或昵称列表。回复用户时直接用人名/昵称即可，不需要把 QQ 号全部念出来。
        """
        if not self._enabled() or not self._bool("emoji_likes_tool_enabled", True):
            return "表情明细查询工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法查询表情回应。"
        try:
            message_id, _ = resolve_message(event, message)
        except OneBotError as exc:
            return f"查询失败：{exc}"

        raw_emoji = str(emoji or "").strip()
        if not raw_emoji:
            try:
                data = await call_action(event, "get_msg", message_id=message_id)
            except OneBotError as exc:
                return f"查询消息表情回应失败：{self._summarize_send_error(exc)}"
            likes_list = (data or {}).get("emoji_likes_list") if isinstance(data, dict) else []
            if not isinstance(likes_list, list) or not likes_list:
                return "这条消息目前没有任何表情回应。"
            summary_parts: list[str] = []
            for item in likes_list[:20]:
                if not isinstance(item, dict):
                    continue
                label = emoji_label(item.get("emoji_id"))
                cnt = item.get("likes_cnt", item.get("count", 1))
                summary_parts.append(f"{label}×{cnt}")
            if not summary_parts:
                return "这条消息目前没有任何表情回应。"
            return "这条消息收到的表情回应汇总：" + "、".join(summary_parts) + "。如需知道某类表情具体是谁贴的，带 emoji 参数再查一次。"

        target_emoji = emoji_id(raw_emoji)
        if target_emoji is None:
            return f"不认识表情“{raw_emoji}”，可传 doge、heart 等英文名，或 狗头、爱心 等中文名，或数字 ID。"
        count_limit = as_int(limit, 20, 1, 50)
        params: dict[str, Any] = {
            "message_id": str(message_id),
            "emoji_id": str(target_emoji),
            "count": count_limit,
        }
        group_id = str(event.get_group_id() or "")
        if group_id:
            params["group_id"] = group_id
        try:
            res = await call_action(event, "get_emoji_likes", **params)
        except OneBotError as exc:
            return f"查询表情名单失败：{self._summarize_send_error(exc)}"
        items = (res or {}).get("emoji_like_list") if isinstance(res, dict) else []
        if not isinstance(items, list) or not items:
            return f"这条消息上暂时没有贴「{emoji_label(target_emoji)}」表情的人。"
        names: list[str] = []
        for it in items[:count_limit]:
            if isinstance(it, dict):
                name = str(it.get("nick_name") or it.get("user_id") or "").strip()
                if name:
                    names.append(name)
        label = emoji_label(target_emoji)
        return f"贴「{label}」的有 {len(items)} 人：" + "、".join(names) + "。请用昵称自然回答，不要逐条念 QQ 号。"

    @filter.llm_tool(name="qq_forward")
    async def qq_forward(
        self,
        event: AstrMessageEvent,
        message: str = "quoted",
        target_type: str = "group",
        target_id: str = "",
    ) -> str:
        """用 QQ 原生转发把一条消息原样转发到指定群或私聊（保留原图、动图、表情，不重新上传图片）。

        使用契约：
        - 适用：用户说“把这条转发到 xx 群”“把这条转给小张”等明确转发请求；最好让用户先引用要转发的消息（message 用默认 quoted）。
        - message：quoted（默认，取用户引用的消息）/ current（取当前触发消息）。
        - target_type：group（转发到群，默认）/ private（转发到私聊）。
        - target_id：目标群号（group）或目标 QQ 号（private）；留空 "" 时默认当前群（group）或当前发言人私聊（private）。
        - 权限：转发到“当前群”任何用户都可以；转发到其他群或任何私聊仅限 AstrBot 管理员，普通用户调用会被拒绝。
        - 限制：协议端通过本地缓存定位原消息（覆盖最近数千条），消息过久或 QQ 刚重启找不到缓存时会失败并说明。
        - 返回值：成功或失败的中文结果。成功后不要在正文里把原消息再完整复述一遍。
        """
        if not self._enabled() or not self._bool("forward_tool_enabled", True):
            return "原生转发工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法转发。"
        ttype = str(target_type or "group").strip().lower()
        if ttype not in ("group", "private"):
            return "target_type 只能是 group（群）或 private（私聊）。"

        current_gid = str(event.get_group_id() or "").strip()
        sender_id = str(event.get_sender_id() or "").strip()
        target_text = str(target_id or "").strip()
        if ttype == "group":
            target_val = target_text or current_gid
            if not target_val or not target_val.isdecimal():
                return "请提供有效的目标群号（target_type=\"group\" 时 target_id 填群号）。"
            is_local = bool(current_gid and target_val == current_gid)
            if not is_local and not self._event_is_admin(event):
                return "转发到其他群需要管理员权限（普通用户仅支持转发到当前群）。"
            dest_desc = "当前群" if is_local else "目标群"
        else:
            target_val = target_text or (sender_id if not current_gid else "")
            if not target_val or not target_val.isdecimal():
                return "请提供目标 QQ 号（target_type=\"private\" 时 target_id 填 QQ 号，或把目标 id 留空）。"
            is_local_private = bool(sender_id and target_val == sender_id and not current_gid)
            if not is_local_private and not self._event_is_admin(event):
                return "转发到私聊需要管理员权限（避免机器人频繁主动私聊触发风控）。"
            dest_desc = "当前私聊" if is_local_private else "对方私聊"

        try:
            message_id, _ = resolve_message(event, message)
        except OneBotError as exc:
            return f"转发失败：{exc}（请提醒用户先引用要转发的消息，或传 message=\"current\"）"
        mid_param: int | str = (
            int(message_id) if str(message_id).isdecimal() else str(message_id)
        )
        try:
            if ttype == "group":
                await call_action(
                    event,
                    "forward_group_single_msg",
                    message_id=mid_param,
                    group_id=str(target_val),
                )
            else:
                await call_action(
                    event,
                    "forward_friend_single_msg",
                    message_id=mid_param,
                    user_id=str(target_val),
                )
        except OneBotError as exc:
            err_text = str(exc)
            if "无法找到消息" in err_text or "消息不存在" in err_text:
                return "转发失败：协议端本地缓存里找不到这条消息（可能太久远或 QQ 刚重启过），请让用户引用一条较新的消息再试。"
            return f"转发失败：{self._summarize_send_error(exc)}"

        self._audit(
            "forward",
            {
                "target_type": ttype,
                "target_id": target_val,
                "message_id": str(message_id),
            },
        )
        return f"已通过 QQ 原生转发把这条消息发到{dest_desc}。正文只需简短确认（如“转过去啦”），不要重复复述原消息内容。"

    async def _describe_avatar(self, url: str) -> str:
        """用独立的功能 Provider 识图，避免主聊天模型没有图像能力。"""

        provider_id = self._str("avatar_vision_provider_id", "").strip()
        if not provider_id:
            return ""
        timeout = self._int("avatar_vision_timeout", 30, 5, 120)
        prompt = self._str(
            "avatar_vision_prompt",
            "请客观描述这张 QQ 头像的画面内容：主体、颜色、风格、表情和可见文字。"
            "不要猜测身份，不要输出思考过程，80 字以内。",
        )
        try:
            response = await asyncio.wait_for(
                self.context.llm_generate(
                    chat_provider_id=provider_id,
                    prompt=prompt,
                    image_urls=[url],
                ),
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s 头像识图失败（%s）: %s", LOG, provider_id, exc)
            return ""
        text = str(getattr(response, "completion_text", "") or "").strip()
        return " ".join(text.split())[:500]

    # ------------------------------------------------------------------ #
    # QQ 表情文字理解（收录自 qq_face_to_text 并增强，不改动事件消息链）
    # ------------------------------------------------------------------ #

    def _get_face_resolver(self) -> FaceResolver:
        resolver = getattr(self, "_face_resolver_obj", None)
        if resolver is None:
            resolver = FaceResolver()
            self._face_resolver_obj = resolver
        return resolver

    @filter.event_message_type(filter.EventMessageType.ALL, priority=510000)
    async def on_message_v05_entry(self, event: AstrMessageEvent) -> None:
        """v0.5 入口：缓存结构化卡片摘要并在顶层有合并转发时写入摘要，避免纯转发被内核丢弃。"""
        v05 = getattr(self, "_v05", None)
        if v05 is not None:
            await v05.on_message_entry(event)

    @filter.event_message_type(filter.EventMessageType.ALL, priority=1000)
    async def cache_face_descriptions(self, event: AstrMessageEvent) -> None:
        """被动缓存含 QQ 表情的原始消息段（供 debounce 重建的假事件找回表情名）。"""
        if not self._enabled() or not self._bool("face_understand_enabled", True):
            return
        if not is_aiocqhttp(event):
            return
        merge_threshold = 3 if self._bool("face_merge_repeated", True) else 999999
        self._get_face_resolver().remember(
            event,
            cache_limit=self._int("face_cache_limit", 2000, 100, 50000),
            include_pack_meta=self._bool("face_include_pack_meta", False),
            merge_threshold=merge_threshold,
        )

    @filter.event_message_type(filter.EventMessageType.ALL, priority=-1000)
    async def on_message_v06_attachments(self, event: AstrMessageEvent) -> None:
        """v0.6 附件预缓存：文本文件内容预读 + 文件仓库自动归档（互不冲突）。"""
        v06 = getattr(self, "_v06", None)
        if v06 is not None:
            async for out in v06.on_message_attachments(event):
                yield out

    @filter.on_llm_request(priority=-1205)
    async def inject_text_file_contents(self, event: AstrMessageEvent, req) -> None:
        """v0.6 文本附件内容注入（在图片 OCR 与卡片/转发注入之前处理文本文件）。"""
        v06 = getattr(self, "_v06", None)
        if v06 is not None:
            await v06.inject_text_reader(event, req)

    @filter.on_llm_request(priority=-1255)
    async def inject_ocr_contents(self, event: AstrMessageEvent, req) -> None:
        """v0.6 OCR 识别结果注入（优先于文本读取写入以保留顺序）。"""
        v06 = getattr(self, "_v06", None)
        if v06 is not None:
            await v06.inject_ocr(event, req)

    @filter.command("ocr", alias=["读图", "识别图片"], priority=100)
    async def cmd_ocr_manual(self, event: AstrMessageEvent):
        """手动执行一次 OCR 识别当前或引用的图片/文档。"""
        v06 = getattr(self, "_v06", None)
        if v06 is None:
            return
        async for out in v06.cmd_ocr_manual(event):
            yield out

    @filter.on_llm_request(priority=-121)
    async def inject_v05_context_and_forwards(self, event: AstrMessageEvent, req) -> None:
        """v0.5 注入：分享卡片临时 TextPart、仅感知群事件提示、合并转发完整正文与图片。"""
        v05 = getattr(self, "_v05", None)
        if v05 is not None:
            await v05.on_llm_request(event, req)

    @filter.on_llm_request(priority=-120)
    async def inject_face_understanding(self, event: AstrMessageEvent, req) -> None:
        """把 QQ 小黄脸/贴纸按真实位置带给模型，并替换历史中的 [表情:数字]。

        priority=-120：晚于 context_aware(-10)、special_days(-100) 等上下文插件，
        因此能顺带翻译它们刚注入的文本；只修改本次请求 req，不动 event 消息链。
        """
        if not self._enabled() or not self._bool("face_understand_enabled", True):
            return
        if not is_aiocqhttp(event):
            return
        if self._event_extra_get(event, "_bqc_face_done", False):
            return
        self._event_extra_set(event, "_bqc_face_done", True)
        merge_repeated = self._bool("face_merge_repeated", True)
        merge_threshold = 3 if merge_repeated else 999999
        mode = self._str("face_inject_mode", "inline_prompt")
        result = apply_face_injection(
            event,
            req,
            self._get_face_resolver(),
            mode=mode,
            translate_history=self._bool("face_translate_history", True),
            include_pack_meta=self._bool("face_include_pack_meta", False),
            merge_threshold=merge_threshold,
            max_faces=self._int("face_max_per_message", 20, 1, 100),
            merge_repeated=merge_repeated,
            cache_limit=self._int("face_cache_limit", 2000, 100, 50000),
        )
        if result not in ("none", "history_only"):
            logger.debug("%s 表情理解已注入（%s）", LOG, result)

    # ------------------------------------------------------------------ #
    # 唤醒与发送状态提示
    # ------------------------------------------------------------------ #

    @filter.on_llm_request(priority=-50)
    async def inject_poke_hint(self, event: AstrMessageEvent, req) -> None:
        if not self._enabled() or not is_aiocqhttp(event):
            return
        wake = False
        try:
            wake = bool(event.is_at_or_wake_command)
        except Exception:
            pass
        active_reply = False
        try:
            active_reply = bool(event.get_extra("active_reply_triggered", False))
            # 统一回复契约：Planner 已在 req.prompt 写好完整的触发意图与目标上下文时，不再向 system_prompt 叠加第二份通用主动提示
            if event.get_extra("reply_context_injected", False) or str(event.get_extra("reply_turn_mode", "") or "") in ("proactive_allowed", "followup_allowed"):
                active_reply = False
        except Exception:
            pass
        wake_allowed = wake and self._bool("poke_wake_hint_enabled", True)
        active_allowed = active_reply and self._bool(
            "active_reply_hint_enabled", True
        )
        if not wake_allowed and not active_allowed:
            return
        prompt = str(getattr(req, "system_prompt", "") or "")
        if "[互动提示]" in prompt:
            return
        hint = WAKE_HINT if wake_allowed else ACTIVE_REPLY_HINT
        req.system_prompt = prompt + ("\n\n" if prompt else "") + hint

    @filter.on_llm_request(priority=-49)
    async def inject_avatar_hint(self, event: AstrMessageEvent, req) -> None:
        """群友问头像时明确引导模型用头像工具，而不是拿群图片当头像。"""

        if not self._enabled() or not is_aiocqhttp(event):
            return
        message = str(getattr(event, "message_str", "") or "")
        if "头像" not in message:
            return
        try:
            self_id = str(event.get_self_id() or "")
            mentions = [
                c
                for c in event.get_messages()
                if isinstance(c, At)
                and str(getattr(c, "qq", "") or "") != self_id
            ]
        except Exception:
            mentions = []
        if not mentions:
            return
        prompt = str(getattr(req, "system_prompt", "") or "")
        if "[头像提示]" in prompt:
            return
        hint = (
            "[头像提示] 用户在当前消息里想查看被艾特群成员的 QQ 头像。"
            "请调用 qq_avatar 工具（user 用 \"at\"），不要把群聊里的图片当成头像；"
            "工具会返回头像画面描述和链接。"
        )
        req.system_prompt = prompt + ("\n\n" if prompt else "") + hint

    # ------------------------------------------------------------------ #
    # 发送状态感知：包装 event.send 抓异常、截断撞墙分段、多轮临时提示
    # ------------------------------------------------------------------ #

    @filter.on_decorating_result(priority=500)
    async def wrap_send_failures(self, event: AstrMessageEvent) -> None:
        """包装最终回复阶段的 event.send，按“本轮回复”记录真实送达情况。

        优先级 500：在 smart_reply_tag(100000)、meme_manager(99999) 处理完文本之后、
        smart_segment(80) 分段之前快照回复纯文本，保证分段后每段都能匹配本轮回复。

        - 只统计属于本轮回复文本的段落；其他插件额外发的合并转发（Node/Nodes）或
          纯图片消息失败不污染模型的“我说的话有没有发出去”判断。
        - 遇到超频（299）或禁言（120）默认截断 result.chain 里剩余未发分段，避免
          AstrBot respond 循环每 5 秒继续撞墙、把超频窗口越拖越久。
        - 异常照常抛出，不改变 AstrBot 原有日志和流程。
        """
        if not self._enabled() or not self._bool("send_failure_notice", True):
            return
        if not is_aiocqhttp(event):
            return
        self._ensure_runtime_state()
        if self._event_extra_get(event, "_better_qq_send_wrapped", False):
            return
        original_send = getattr(event, "send", None)
        if not callable(original_send):
            return

        expected_text = self._result_plain_text(event)
        track: dict[str, Any] = {
            "expected_text": self._normalize_text(expected_text),
            "sent": [],
            "failed": [],
        }
        self._event_extra_set(event, "_better_qq_track", track)
        plugin = self

        async def wrapped(message: MessageChain):
            main_reply = plugin._is_main_reply_chain(message, track["expected_text"])
            plain = plugin._chain_plain_text(message)
            snippet = plugin._snippet(plain, 70)
            try:
                result = await original_send(message)
            except Exception as exc:  # noqa: BLE001
                kind, summary = plugin._classify_send_error(exc)
                if main_reply:
                    track["failed"].append(
                        {"kind": kind, "summary": summary, "snippet": snippet}
                    )
                    plugin._store_send_notice(event, track)
                    plugin._record_limit_cooldown(event, kind, summary)
                    if (
                        kind in ("rate_limit", "muted")
                        and plugin._bool("send_failure_stop_remaining", True)
                    ):
                        plugin._truncate_remaining_segments(event, track)
                    plugin._audit(
                        "send_failure",
                        {"summary": summary, "kind": kind, "scope": "main_reply"},
                    )
                else:
                    plugin._audit(
                        "send_failure",
                        {"summary": summary, "kind": kind, "scope": "auxiliary"},
                    )
                    logger.debug("%s 非主回复内容发送失败：%s", LOG, summary)
                raise
            else:
                if main_reply and snippet:
                    track["sent"].append(snippet)
                    plugin._clear_limit_cooldown(event)
                return result

        event.send = wrapped  # type: ignore[method-assign]
        self._event_extra_set(event, "_better_qq_send_wrapped", True)

    @filter.after_message_sent()
    async def verify_send_failures(self, event: AstrMessageEvent) -> None:
        """对疑似禁言（120）做一次轻量群历史核验，避免回执误判导致模型重复刷屏。"""

        if not self._enabled() or not self._bool("send_failure_notice", True):
            return
        if not is_aiocqhttp(event) or not self._bool("send_failure_verify_mute", True):
            return
        self._ensure_runtime_state()
        key = self._event_key(event)
        item = self._send_notices.get(key)
        if not item or item.get("kind") != "muted" or item.get("verified"):
            return
        if time.time() - float(item.get("ts", 0) or 0) > 60:
            return
        group_id = str(event.get_group_id() or "")
        if not group_id or not group_id.isdecimal():
            return

        self_id = str(event.get_self_id() or "")
        try:
            hist = await asyncio.wait_for(
                call_action(
                    event,
                    "get_group_msg_history",
                    group_id=int(group_id),
                    count=8,
                ),
                timeout=3.0,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("%s 禁言状态历史核验失败（忽略）：%s", LOG, exc)
            item["verified"] = True
            return
        item["verified"] = True

        failed_snippets = [str(s or "") for s in item.get("failed", [])]
        messages = (hist or {}).get("messages") if isinstance(hist, dict) else []
        if not isinstance(messages, list) or not self_id:
            return
        now = time.time()
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            sender = msg.get("sender") if isinstance(msg.get("sender"), dict) else {}
            uid = str(msg.get("user_id") or sender.get("user_id") or "")
            if uid != self_id:
                continue
            try:
                mtime = float(msg.get("time") or 0)
            except (TypeError, ValueError):
                mtime = 0.0
            if mtime and now - mtime > 180:
                continue
            body = self._normalize_text(self._message_plain(msg.get("message"), msg.get("raw_message")))
            if not body:
                continue
            for snippet in failed_snippets:
                probe = self._normalize_text(snippet)[:15]
                if probe and probe in body:
                    item["kind"] = "verified_sent"
                    item["summary"] = "协议回执误报（核对群记录后确认消息实际已发出）"
                    self._audit(
                        "send_failure_verified_sent",
                        {"group": group_id, "snippet": snippet[:40]},
                    )
                    logger.info(
                        "%s result 120 核验：消息实际已在群记录中，判定为回执误报",
                        LOG,
                    )
                    return

    @filter.on_llm_request(priority=-110000)
    async def inject_send_failure_notice(
        self, event: AstrMessageEvent, req
    ) -> None:
        """把上一轮回复的送达情况（部分未发/全部未发/误报已发）临时注入模型。

        不 pop 一次就丢：在 TTL 内按次数注入（默认最多 3 次），并在文案里点明
        “对话历史里有完整文本不代表对方收到了”，避免后续轮次模型误以为对方装没看见。
        """
        if not self._enabled() or not self._bool("send_failure_notice", True):
            return
        self._ensure_runtime_state()
        key = self._event_key(event)
        item = self._send_notices.get(key)
        if not item:
            return
        ttl = self._int("send_failure_ttl_seconds", SEND_FAILURE_TTL, 60, 86400)
        max_turns = self._int("send_failure_max_turns", SEND_FAILURE_MAX_TURNS, 1, 20)
        now = time.time()
        if (
            now - float(item.get("ts", 0) or 0) > ttl
            or int(item.get("injections", 0) or 0) >= max_turns
        ):
            self._send_notices.pop(key, None)
            return

        kind = str(item.get("kind") or "other")
        summary = str(item.get("summary") or "发送失败")
        sent_parts: list[str] = list(item.get("sent") or [])
        failed_parts: list[str] = list(item.get("failed") or [])

        if kind == "verified_sent":
            body = (
                "协议端上一轮回报了一条发送错误，但事后核对群消息记录，确认你的内容已经在群里了（属于回执误报）。"
                "请不要重复发送同样的话，也不要说“刚才没发出去”，当成已经正常说过即可。"
            )
        else:
            failed_preview = self._join_previews(failed_parts, 3, 60)
            if sent_parts and failed_parts:
                last_sent = self._snippet(sent_parts[-1], 50)
                prefix = (
                    f"你上一轮回复有一部分没有发出去：前面约 {len(sent_parts)} 段已经发到当前会话"
                    f"（最后成功发出的片段是「{last_sent}」），后面约 {len(failed_parts)} 段未能送达。"
                )
                body = (
                    f"{prefix}\n"
                    f"原因：{summary}。\n"
                    f"未发出的内容：{failed_preview}\n"
                    "对方只看到了前半部分。你的对话历史里虽然保存了完整文本，但上面这些内容对方没有收到。"
                    "如果对方问起或当前话题合适，可以用一条简短消息把后半部分补上，不要拆成很多段重发。"
                )
            else:
                # 区分超时/断线与禁言/超频建议
                if kind == "timeout":
                    advice = (
                        "超时有可能对方其实已经收到了，不要盲目重发长文；可以等对方反应，"
                        "或对方追问时用一句短话确认。"
                    )
                elif kind == "offline":
                    advice = (
                        "这是机器人与 QQ 的连接状态问题，不是被禁言，也不是群友故意不理你；"
                        "连接恢复前不要反复尝试发送。"
                    )
                elif kind == "rate_limit":
                    advice = (
                        "这是短时发言超频，通常一分钟窗口过后就能恢复；恢复后如需补发，"
                        "请合并成一条简短的句子，不要一次拆很多段。"
                    )
                else:
                    advice = (
                        "如果是禁言或发言限制，先别连续重试；等限制解除、对方追问或合适时机再用简短的话说。"
                    )
                prefix = (
                    f"你上一轮回复没有发出去（共 {len(failed_parts)} 段未送达），对方没有看到这条内容。"
                )
                body = (
                    f"{prefix}\n"
                    f"原因：{summary}。\n"
                    f"未发出的内容：{failed_preview}\n"
                    f"注意：你的对话历史里虽然记录了这段回复文本，但它实际没发到聊天里。{advice}"
                )

        note = f"<send_status>\n{body}\n</send_status>"
        self._append_temp_note(req, note)
        item["injections"] = int(item.get("injections", 0) or 0) + 1

    # ------------------------------------------------------------------ #
    # 戳一戳 / 表情回应 / 禁言 notice
    # ------------------------------------------------------------------ #

    @filter.event_message_type(filter.EventMessageType.ALL)
    @filter.platform_adapter_type(filter.PlatformAdapterType.AIOCQHTTP)
    async def on_notice(self, event: AstrMessageEvent) -> None:
        if not self._enabled() or not is_aiocqhttp(event):
            return
        self._ensure_runtime_state()
        v05 = getattr(self, "_v05", None)
        if v05 is not None:
            raw_notice = getattr(getattr(event, "message_obj", None), "raw_message", None)
            if isinstance(raw_notice, dict):
                try:
                    raw_dict = dict(raw_notice)
                except Exception:  # noqa: BLE001
                    raw_dict = {}
                v05.on_notice_raw(event, raw_dict)

        ban = parse_ban_notice(event)
        if ban is not None:
            self._handle_ban_notice(event, ban)

        poke = parse_poke_notice(event)
        if poke is not None:
            await self._handle_poke_notice(event, poke)

        # 不再单独用 GROUP_MESSAGE 过滤表情回应：
        # AstrBot 升级或重启后，notice 的 message_type 可能是 OTHER_MESSAGE，
        # 之前挂在 GROUP_MESSAGE 上的监听会静默失效。
        reaction = parse_reaction_notice(event)
        if reaction is None:
            return
        raw = getattr(getattr(event, "message_obj", None), "raw_message", {}) or {}
        user_id = raw.get("user_id", "") if isinstance(raw, dict) else ""
        logger.debug(
            "%s 收到表情回应 | user=%s | outgoing=%s | group=%s | msg=%s",
            LOG,
            user_id,
            reaction.is_outgoing,
            reaction.group_id,
            reaction.message_id,
        )
        self._audit(
            "reaction_seen",
            {
                "group": reaction.group_id,
                "user": user_id,
                "message_id": reaction.message_id,
            },
        )
        # 被贴表情感知独立于“自动跟贴”开关，先处理收到别人给 Bot 的回应
        await self._handle_reaction_received(event, reaction)
        await self._handle_reaction_notice(event, reaction)

    @filter.on_llm_request(priority=-108000)
    async def inject_reaction_and_ban_notes(
        self, event: AstrMessageEvent, req
    ) -> None:
        """把“别人给 Bot 的消息贴了表情”与“刚被禁言/解禁”作为一次性轻量背景带给模型。"""

        if not self._enabled() or not is_aiocqhttp(event):
            return
        self._ensure_runtime_state()
        key = self._event_key(event)
        blocks: list[str] = []

        # 1) 禁言/解禁状态变化（一次性）
        ban_notes = self._ban_notes.pop(key, None) or []
        if ban_notes and self._bool("ban_status_notice_enabled", True):
            lines = "\n".join(f"- {n}" for n in ban_notes[-3:])
            blocks.append(
                "<chat_status>\n"
                f"你的 QQ 发言权限刚发生了如下变化：\n{lines}\n"
                "背景仅供你判断当前能否发言、如何回应别人；不要主动向群友复述系统提示。\n"
                "</chat_status>"
            )

        # 2) 别人给 Bot 消息贴表情（默认开启、一次性消费、短时效）
        if self._bool("reaction_received_notice_enabled", True):
            ttl = self._int("reaction_received_ttl_seconds", 1800, 60, 86400)
            now = time.time()
            items = [
                it
                for it in (self._received_reactions.get(key) or [])
                if now - float(it.get("ts", 0) or 0) <= ttl
            ]
            self._received_reactions[key] = []
            if items:
                lines = []
                for it in items[-4:]:
                    who = str(it.get("user_name") or "群友")
                    emo = str(it.get("emoji") or "表情")
                    snip = str(it.get("snippet") or "")
                    target_txt = f"你发的「{snip}」" if snip else "你发的一条消息"
                    lines.append(f"- {who} 给{target_txt}贴了「{emo}」表情")
                blocks.append(
                    "<reaction_feedback>\n"
                    "刚才有人给你的消息贴了表情回应（这是轻量反馈，不是新的文字消息）：\n"
                    + "\n".join(lines)
                    + "\n不要把它当成必须回复的提问；只有当当前对话气氛自然衔接时才顺带接一句，"
                    "也可以完全不提、继续当前话题。不要在回复里提及“系统提示”。\n"
                    "</reaction_feedback>"
                )

        for block in blocks:
            self._append_temp_note(req, block)

    def _handle_ban_notice(self, event: AstrMessageEvent, ban: BanNotice) -> None:
        if not ban.is_bot_target or not ban.group_id:
            return
        now = time.time()
        gid = ban.group_id
        session_key = self._event_key(event)
        whole = ban.user_id in ("0", "")
        if ban.sub_type == "lift_ban":
            was_muted = self._mute_blocks.pop(gid, 0.0) > now
            self._rate_limits.pop(gid, None)
            self._ban_notes.setdefault(session_key, []).append(
                "你在本群的禁言已解除，现在可以正常发言。"
                if not whole
                else "本群的全员禁言已解除，现在可以正常发言。"
            )
            self._audit("ban_lift", {"group": gid, "whole": whole})
            logger.info("%s 禁言解除：group=%s was_muted=%s", LOG, gid, was_muted)
            return

        if ban.sub_type != "ban":
            return
        duration = ban.duration
        if duration <= 0:
            duration = 3600 if whole else 600
        duration = min(duration, 30 * 86400)
        if not whole:
            self._mute_blocks[gid] = max(
                float(self._mute_blocks.get(gid, 0.0) or 0.0), now + duration
            )
        mins_text = (
            f"{duration // 3600} 小时" if duration % 3600 == 0 else f"{max(1, duration // 60)} 分钟"
        )
        if whole:
            note = (
                f"本群刚刚开启了全员禁言（预计持续约 {mins_text}）；"
                "如果你不是群主或群管理员，期间发言也会发不出去。"
            )
        else:
            note = (
                f"你刚刚在本群被管理员禁言了 {mins_text}，期间发言会被 QQ 拒绝。"
                "如果有人追问你为什么没回复，可以如实说明被禁言了，不要编造“网卡了”。"
            )
        self._ban_notes.setdefault(session_key, []).append(note)
        self._audit("ban", {"group": gid, "whole": whole, "duration": duration})

    async def _handle_reaction_received(
        self, event: AstrMessageEvent, reaction: ReactionNotice
    ) -> None:
        """记录“别人给 Bot 自己消息贴的表情”，供下一轮模型请求参考。"""

        if not self._bool("reaction_received_notice_enabled", True):
            return
        if reaction.is_outgoing or not reaction.is_add:
            return
        if not reaction.group_id or self._group_blacklisted(reaction.group_id):
            return
        if self._user_blocked(reaction.user_id):
            return

        now = time.time()
        min_interval = self._seconds("reaction_received_min_interval", 3.0)
        last_lookup = float(self._reaction_lookup_cd.get(reaction.group_id, 0.0) or 0.0)
        cache_key = f"{reaction.group_id}:{reaction.message_id}"
        cached = self._reaction_msg_cache.get(cache_key)
        if cached and now - float(cached.get("ts", 0)) < 3600:
            self._reaction_msg_cache.move_to_end(cache_key)
            info = cached
        else:
            if now - last_lookup < min_interval:
                return
            self._reaction_lookup_cd[reaction.group_id] = now
            mid_param: int | str = (
                int(reaction.message_id)
                if reaction.message_id.isdecimal()
                else reaction.message_id
            )
            try:
                data = await asyncio.wait_for(
                    call_action(event, "get_msg", message_id=mid_param),
                    timeout=3.0,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("%s 查询被贴表情原消息失败（忽略）：%s", LOG, exc)
                return
            if not isinstance(data, dict):
                return
            sender = data.get("sender") if isinstance(data.get("sender"), dict) else {}
            author_id = str(data.get("user_id") or sender.get("user_id") or "")
            snippet = self._snippet(
                self._message_plain(data.get("message"), data.get("raw_message")),
                40,
            )
            info = {"sender_id": author_id, "snippet": snippet, "ts": now}
            self._reaction_msg_cache[cache_key] = info
            self._reaction_msg_cache.move_to_end(cache_key)
            while len(self._reaction_msg_cache) > 1000:
                self._reaction_msg_cache.popitem(last=False)

        self_id = str(reaction.self_id or event.get_self_id() or "")
        if not self_id or str(info.get("sender_id") or "") != self_id:
            return  # 不是贴给 Bot 自己消息的，忽略

        dedupe_set = (reaction.message_id, reaction.user_id, reaction.emoji_ids[0])
        items = self._received_reactions.setdefault(self._event_key(event), [])
        for it in items:
            if it.get("dedupe") == dedupe_set and now - float(it.get("ts", 0)) < 1800:
                return

        user_name = await self._lookup_member_display(event, reaction.user_id)
        emo_names = "、".join(emoji_label(e) for e in reaction.emoji_ids[:2])
        items.append(
            {
                "ts": now,
                "user_name": user_name,
                "emoji": emo_names,
                "snippet": str(info.get("snippet") or ""),
                "dedupe": dedupe_set,
            }
        )
        self._received_reactions[self._event_key(event)] = items[-10:]
        self._audit(
            "reaction_received",
            {
                "group": reaction.group_id,
                "from": reaction.user_id,
                "emoji": list(reaction.emoji_ids[:2]),
            },
        )

    async def _lookup_member_display(self, event: AstrMessageEvent, user_id: str) -> str:
        """读群成员昵称（不强制刷新缓存）；失败返回通用称呼，避免模型念 QQ 号。"""

        gid = str(event.get_group_id() or "")
        if not gid or not gid.isdecimal() or not user_id.isdecimal():
            return "有群友"
        try:
            data = await asyncio.wait_for(
                call_action(
                    event,
                    "get_group_member_info",
                    group_id=int(gid),
                    user_id=int(user_id),
                    no_cache=False,
                ),
                timeout=2.0,
            )
        except Exception:  # noqa: BLE001
            return "有群友"
        if isinstance(data, dict):
            name = str(data.get("card") or data.get("nickname") or "").strip()
            if name:
                return name
        return "有群友"

    async def _handle_poke_notice(
        self, event: AstrMessageEvent, poke: PokeNotice
    ) -> None:
        if poke.is_outgoing:
            return
        if poke.is_bot_target:
            # 私聊按发起人区分 key，避免不同私聊互相覆盖；群聊仍按群号存供服务查询
            store_key = poke.group_id or f"private:{poke.user_id}"
            self._last_poked[store_key] = time.time()
            logger.info(
                "%s 被戳 | user=%s | group=%s",
                LOG,
                poke.user_id,
                poke.group_id or "私聊",
            )
            self._audit("poked", {"user": poke.user_id, "group": poke.group_id})
            await self._handle_poke_back(event, poke)
            return
        if not poke.is_other_poke or not poke.group_id:
            return
        if not self._bool("follow_poke_enabled", True):
            return
        # 跟戳白名单 follow_poke_groups 只作用于跟戳；反戳/跟贴不受它限制
        if not self._group_allowed(poke.group_id) or self._user_blocked(poke.user_id):
            return
        if self._auto_action_blocked(poke.group_id):
            return
        self.follow_cd.seconds = self._seconds("follow_poke_cooldown", 30)
        probability = self._follow_probability()
        if not should_follow(probability, self.follow_cd, poke.group_id):
            return
        target = follow_target(
            poke.user_id,
            poke.target_id,
            self._str("follow_poke_target", "original"),
        )
        if not target or target == str(event.get_self_id() or ""):
            return
        ok, err = await self._do_poke(event, poke.group_id, str(target))
        if not ok:
            logger.debug("%s 跟戳失败: %s", LOG, err)
            self._note_action_error(poke.group_id, err)
            return
        self.follow_cd.mark(poke.group_id)
        self._audit(
            "follow_poke",
            {"group": poke.group_id, "sender": poke.user_id, "target": target},
        )
        logger.debug(
            "%s 跟戳 group=%s target=%s", LOG, poke.group_id, target
        )

    async def _handle_poke_back(
        self, event: AstrMessageEvent, poke: PokeNotice
    ) -> None:
        """被戳后按配置反戳发起者，与 poke_to_llm 的文本响应保持可区分。"""

        self._ensure_runtime_state()
        if not self._bool("poke_back_enabled", True):
            return
        user_id = str(poke.user_id or "").strip()
        self_id = str(event.get_self_id() or "")
        if not user_id or user_id == "0" or user_id == self_id:
            return
        if self._user_blocked(user_id):
            return
        if poke.group_id:
            if self._group_blacklisted(poke.group_id):
                return
            if self._auto_action_blocked(poke.group_id):
                return
            scope = poke.group_id
        else:
            if not self._bool("poke_back_allow_private", True):
                return
            scope = f"private:{user_id}"

        mode = self._str("poke_back_mode", "coexist").lower()
        if mode == "only_if_no_llm_poke" and await self._other_poke_responder_active_async():
            self._audit(
                "poke_back_skipped",
                {"user": user_id, "group": poke.group_id, "reason": "other_poke_responder"},
            )
            return

        self.poke_back_cd.seconds = self._seconds("poke_back_cooldown", 30)
        probability = as_float(self._cfg("poke_back_probability", 0.35), 0.35)
        if not should_follow(probability, self.poke_back_cd, scope):
            return

        ok, err = await self._do_poke(event, poke.group_id, user_id)
        if not ok:
            logger.debug("%s 被戳反戳失败: %s", LOG, err)
            self._note_action_error(poke.group_id, err)
            self._audit(
                "poke_back_failed",
                {"user": user_id, "group": poke.group_id, "reason": err[:120]},
            )
            return

        self.poke_back_cd.mark(scope)
        self._audit(
            "poke_back",
            {"user": user_id, "group": poke.group_id, "mode": mode},
        )
        logger.debug("%s 被戳反戳 | user=%s | group=%s", LOG, user_id, poke.group_id or "私聊")

    async def _handle_reaction_notice(
        self, event: AstrMessageEvent, reaction: ReactionNotice
    ) -> None:
        self._ensure_runtime_state()
        if reaction.is_outgoing or not reaction.is_add or not self._bool("reaction_follow_enabled", False):
            return
        if not reaction.group_id or self._group_blacklisted(reaction.group_id):
            return
        self.react_cd.seconds = self._seconds("reaction_follow_cooldown", 30)
        if not self.react_cd.ready(reaction.group_id):
            return
        probability = as_float(self._cfg("reaction_follow_probability", 0.1), 0.1)
        if not should_follow(probability, self.react_cd, reaction.group_id):
            return
        applied = False
        for emoji in reaction.emoji_ids[: self._int("reaction_max_faces", 1, 1, 3)]:
            dedupe = (reaction.group_id, reaction.message_id, emoji)
            if dedupe in self._reacted:
                continue
            try:
                await call_action(
                    event,
                    "set_msg_emoji_like",
                    message_id=int(reaction.message_id)
                    if reaction.message_id.isdecimal()
                    else reaction.message_id,
                    emoji_id=emoji,
                )
            except OneBotError as exc:
                logger.debug("%s 跟贴表情失败: %s", LOG, exc)
                continue
            self._reacted[dedupe] = time.time()
            applied = True
        if applied:
            self.react_cd.mark(reaction.group_id)
            self._audit(
                "follow_reaction",
                {"group": reaction.group_id, "message_id": reaction.message_id},
            )
            self._prune_reacted()

    async def _other_poke_responder_active_async(self) -> bool:
        """优先经官方 poke-responder 服务检查 poke_to_llm 是否启用；旧宿主兜底查注册表。"""
        ctx = getattr(self, "context", None)
        bridge = getattr(self, "_poke_bridge", None)
        handle = getattr(bridge, "poke", None) if (bridge is not None and bridge.ready) else None
        if handle is None and probe_service(ctx, POKE_LLM_PLUGIN_ID, POKE_LLM_SERVICE_ID):
            handle = await require_service(ctx, POKE_LLM_PLUGIN_ID, POKE_LLM_SERVICE_ID, timeout=0)
        if handle is not None:
            try:
                return bool(await handle.is_active())
            except Exception:
                pass
        return self._other_poke_responder_active()

    def _other_poke_responder_active(self) -> bool:
        """检测 poke_to_llm 是否已启用，用于避免双重响应。"""

        try:
            star = self.context.get_registered_star("astrbot_plugin_poke_to_llm")
        except Exception:
            star = None
        if not star or not getattr(star, "activated", False):
            return False
        config = getattr(star, "config", None)
        try:
            if config is not None and config.get("enable", True) is False:
                return False
        except Exception:
            pass
        return True

    # ------------------------------------------------------------------ #
    # 帮助与内部工具方法
    # ------------------------------------------------------------------ #

    @filter.command("查看转发", alias=["看转发"], priority=100)
    async def cmd_view_forward(self, event: AstrMessageEvent, offset: int = 0, limit: int = 30):
        """查看合并转发的纯文字内容（回复合并转发使用，或 /查看转发 起始序号 条数）。"""
        v05 = getattr(self, "_v05", None)
        if v05 is None:
            return
        async for out in v05.cmd_view_forward(event, offset, limit):
            yield out

    @filter.command("qq交互", alias=["betterqq", "qqchat"])
    async def help_command(self, event: AstrMessageEvent):
        event.should_call_llm(False)
        yield event.plain_result(
            "更好的QQ聊天交互\n"
            "工具：qq_poke / qq_react / qq_recall / qq_avatar / qq_like / qq_like_info / qq_emoji_likes / qq_forward\n"
            "撤回：引用目标消息让 Bot 撤回，或让 Bot 撤回它自己刚发的那句。\n"
            "转发：引用消息让 Bot 用原生转发发到群里（跨群/私聊需管理员）。\n"
            "表情理解：自动把 QQ 小黄脸/贴纸转成文字（可在配置开启/关闭）。\n"
            "仅支持 aiocqhttp（NapCat / Lagrange）。"
        )

    def _enabled(self) -> bool:
        return self._bool("enable", True)

    # -- 事件辅助 -- #

    def _event_is_admin(self, event: AstrMessageEvent) -> bool:
        try:
            return bool(event.is_admin())
        except Exception:
            return False

    def _event_key(self, event: AstrMessageEvent) -> str:
        try:
            value = str(event.unified_msg_origin or "").strip()
            if value:
                return value
        except Exception:
            pass
        try:
            session = str(event.get_group_id() or "") or str(
                event.get_sender_id() or ""
            )
            platform = str(event.get_platform_name() or "napcat")
            if session:
                return f"{platform}:GroupMessage:{session}" if event.get_group_id() else f"{platform}:FriendMessage:{session}"
        except Exception:
            pass
        return "unknown"

    @staticmethod
    def _event_extra_get(event: Any, key: str, default: Any = None) -> Any:
        getter = getattr(event, "get_extra", None)
        if callable(getter):
            try:
                return getter(key, default)
            except Exception:
                pass
        return getattr(event, key, default)

    @staticmethod
    def _event_extra_set(event: Any, key: str, value: Any) -> None:
        setter = getattr(event, "set_extra", None)
        if callable(setter):
            try:
                setter(key, value)
                return
            except Exception:
                pass
        try:
            setattr(event, key, value)
        except Exception:
            pass

    # -- 文本与消息链解析 -- #

    @staticmethod
    def _normalize_text(text: str) -> str:
        return normalize_text(text)

    @staticmethod
    def _snippet(text: str, max_len: int = 60) -> str:
        return _snippet_fn(text, max_len)

    @staticmethod
    def _join_previews(parts: list[str], max_items: int, max_len: int) -> str:
        return join_previews(parts, max_items, max_len)

    @staticmethod
    def _chain_plain_text(message: Any) -> str:
        chain = getattr(message, "chain", None)
        if isinstance(chain, list):
            texts = [
                str(getattr(c, "text", "") or "")
                for c in chain
                if type(c).__name__ == "Plain"
            ]
            if texts:
                return "".join(texts)
        getter = getattr(message, "get_plain_text", None)
        if callable(getter):
            try:
                return str(getter() or "")
            except Exception:
                pass
        return ""

    def _result_plain_text(self, event: AstrMessageEvent) -> str:
        getter = getattr(event, "get_result", None)
        if not callable(getter):
            return ""
        try:
            res = getter()
        except Exception:
            return ""
        chain = getattr(res, "chain", None) if res is not None else None
        if not isinstance(chain, list):
            return ""
        return "".join(
            str(getattr(c, "text", "") or "")
            for c in chain
            if type(c).__name__ == "Plain"
        )

    def _is_main_reply_chain(self, message: Any, expected_norm: str) -> bool:
        """判断本次 event.send 是否属于本轮模型回复文本（排除转发卡片/独立图片/插件附加文案）。"""

        chain = getattr(message, "chain", None)
        if isinstance(chain, list):
            for comp in chain:
                cname = type(comp).__name__
                ctype = str(getattr(comp, "type", "") or "").lower()
                if cname in ("Node", "Nodes", "File", "Video", "Record") or ctype in (
                    "node", "nodes", "file", "video", "record"
                ):
                    return False
        plain = self._chain_plain_text(message)
        if not plain.strip():
            return False
        norm_plain = self._normalize_text(plain)
        if expected_norm and norm_plain not in expected_norm:
            return False
        return True

    @staticmethod
    def _message_plain(message_field: Any, raw_message: Any = None) -> str:
        return message_plain(message_field, raw_message)

    def _truncate_remaining_segments(
        self, event: AstrMessageEvent, track: dict[str, Any]
    ) -> None:
        """清空 result.chain 中剩余未发段落，让 AstrBot 分段循环自然停止，不再撞 299 墙。"""

        getter = getattr(event, "get_result", None)
        if not callable(getter):
            return
        try:
            res = getter()
        except Exception:
            return
        chain = getattr(res, "chain", None) if res is not None else None
        if isinstance(chain, list) and len(chain) > 0:
            track["truncated"] = True
            track["remaining_count"] = len(chain)
            chain.clear()
            logger.warning("%s 检测到超频/禁言，已截断本轮剩余待发送分段，避免连续撞墙", LOG)

    # -- 错误解析与限流冷却 -- #

    @staticmethod
    def _classify_send_error(exc: BaseException) -> tuple[str, str]:
        return classify_send_error(exc)

    @staticmethod
    def _summarize_send_error(exc: BaseException) -> str:
        return classify_send_error(exc)[1]

    def _store_send_notice(
        self, event: AstrMessageEvent, track: dict[str, Any]
    ) -> None:
        failed: list[dict[str, Any]] = track.get("failed") or []
        if not failed:
            return
        last = failed[-1]
        prev = self._send_notices.get(self._event_key(event)) or {}
        same_kind = prev.get("kind") == last["kind"]
        self._send_notices[self._event_key(event)] = {
            "kind": last["kind"],
            "summary": last["summary"],
            "ts": time.time(),
            "sent": list(track.get("sent") or []),
            "failed": [str(x.get("snippet") or "") for x in failed if x.get("snippet")],
            # 同类错误持续时保留已累计的注入次数？新一轮失败应重置注入次数让模型一定能收到最新结果
            "injections": 0,
            "verified": bool(prev.get("verified")) if same_kind else False,
        }
        logger.warning(
            "%s 主回复发送未送达：%s（本轮已发 %d 段，未发 %d 段）",
            LOG,
            last["summary"],
            len(track.get("sent") or []),
            len(failed),
        )

    def _record_limit_cooldown(
        self, event: AstrMessageEvent, kind: str, summary: str
    ) -> None:
        gid = str(event.get_group_id() or "")
        if not gid or kind not in ("rate_limit", "muted"):
            return
        now = time.time()
        if kind == "rate_limit":
            seconds = self._int("send_rate_limit_cooldown_seconds", 60, 10, 600)
            self._rate_limits[gid] = now + seconds
        else:
            seconds = self._int("send_mute_cooldown_seconds", 600, 60, 86400)
            self._mute_blocks[gid] = max(
                float(self._mute_blocks.get(gid, 0.0) or 0.0), now + seconds
            )

    def _clear_limit_cooldown(self, event: AstrMessageEvent) -> None:
        gid = str(event.get_group_id() or "")
        if gid:
            self._rate_limits.pop(gid, None)
            # 禁言锁只在到点或解禁通知时解除，避免误判立刻放行动作；超频冷却成功即清

    def _note_action_error(self, group_id: str, err: str) -> None:
        if "299" in err or "超频" in err:
            self._rate_limits[group_id] = time.time() + self._int(
                "send_rate_limit_cooldown_seconds", 60, 10, 600
            )
        elif "120" in err or "禁言" in err:
            self._mute_blocks[group_id] = time.time() + self._int(
                "send_mute_cooldown_seconds", 600, 60, 86400
            )

    def _auto_action_blocked(self, group_id: str) -> bool:
        return self._auto_block_remaining(group_id) > 0

    def _auto_block_remaining(self, group_id: str) -> int:
        self._ensure_runtime_state()
        now = time.time()
        until = max(
            float(self._rate_limits.get(group_id, 0.0) or 0.0),
            float(self._mute_blocks.get(group_id, 0.0) or 0.0),
        )
        return max(0, int(until - now))

    async def _do_poke(
        self, event: AstrMessageEvent, group_id: str, qq: str
    ) -> tuple[bool, str]:
        """执行一次戳一戳；仅在非禁言/超频/超时/断线类错误时回退 send_poke。"""

        try:
            if group_id:
                await call_action(
                    event,
                    "group_poke",
                    group_id=int(group_id),
                    user_id=int(qq),
                )
            else:
                await call_action(event, "friend_poke", user_id=int(qq))
            return True, ""
        except OneBotError as first:
            if not self._should_fallback_action(first):
                return False, self._summarize_send_error(first)
            try:
                params: dict[str, Any] = {"user_id": int(qq)}
                if group_id:
                    params["group_id"] = int(group_id)
                await call_action(event, "send_poke", **params)
                return True, ""
            except OneBotError as second:
                return False, self._summarize_send_error(second)

    @staticmethod
    def _should_fallback_action(exc: BaseException) -> bool:
        text = str(exc or "")
        # 明确的发言限制/连接/超时问题，换 send_poke 只会多撞一次墙
        if re.search(r'["\']?result["\']?\s*:\s*(299|120)\b', text):
            return False
        if (
            "ApiNotAvailable" in text
            or "timeout" in text.lower()
            or "timed out" in text.lower()
        ):
            return False
        return True

    # -- 撤回辅助 -- #

    async def _get_message_age_seconds(
        self, event: AstrMessageEvent, message_id: Any
    ) -> float | None:
        try:
            data = await asyncio.wait_for(
                call_action(event, "get_msg", message_id=message_id),
                timeout=2.5,
            )
        except Exception:  # noqa: BLE001
            return None
        if isinstance(data, dict) and data.get("time") is not None:
            try:
                return max(0.0, time.time() - float(data["time"]))
            except (TypeError, ValueError):
                return None
        return None

    async def _find_last_bot_message(
        self, event: AstrMessageEvent
    ) -> tuple[Any, float, str] | None:
        """通过 OneBot 只读历史接口找 Bot 最近一条发出的消息。"""

        self_id = str(event.get_self_id() or "")
        gid = str(event.get_group_id() or "")
        try:
            if gid:
                res = await asyncio.wait_for(
                    call_action(
                        event,
                        "get_group_msg_history",
                        group_id=int(gid),
                        count=20,
                    ),
                    timeout=4.0,
                )
            else:
                target_user = str(event.get_sender_id() or "")
                if not target_user:
                    return None
                res = await asyncio.wait_for(
                    call_action(
                        event,
                        "get_friend_msg_history",
                        user_id=target_user,
                        count=20,
                    ),
                    timeout=4.0,
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("%s 查询历史定位 last 消息失败: %s", LOG, exc)
            return None
        messages = (res or {}).get("messages") if isinstance(res, dict) else []
        if not isinstance(messages, list):
            return None
        for msg in reversed(messages):
            if not isinstance(msg, dict):
                continue
            sender = msg.get("sender") if isinstance(msg.get("sender"), dict) else {}
            uid = str(msg.get("user_id") or sender.get("user_id") or "")
            if uid != self_id:
                continue
            mid = msg.get("message_id") or msg.get("real_id")
            if not mid:
                continue
            try:
                ts = float(msg.get("time") or 0)
            except (TypeError, ValueError):
                ts = 0.0
            snippet = self._snippet(
                self._message_plain(msg.get("message"), msg.get("raw_message")),
                60,
            )
            mid_param: Any = int(mid) if str(mid).isdecimal() else str(mid)
            return mid_param, ts, snippet
        return None

    # -- 提示注入辅助 -- #

    def _append_temp_note(self, req: Any, text: str) -> None:
        """优先用官方 mark_as_temp 附加到本轮用户消息（不落历史、不污染长期 system prompt）。"""

        extra = getattr(req, "extra_user_content_parts", None)
        if TextPart is not None and isinstance(extra, list):
            try:
                part = TextPart(text=text)
                marker = getattr(part, "mark_as_temp", None)
                if callable(marker):
                    part = marker()
                extra.append(part)
                return
            except Exception:
                pass
        prompt = str(getattr(req, "system_prompt", "") or "")
        req.system_prompt = prompt + ("\n\n" if prompt else "") + text

    # -- 配置与群用户过滤 -- #

    def _bool(self, key: str, default: bool) -> bool:
        return as_bool(self._cfg(key, default), default)

    def _int(self, key: str, default: int, minimum: int, maximum: int) -> int:
        return as_int(self._cfg(key, default), default, minimum, maximum)

    def _seconds(self, key: str, default: float, maximum: float = 86400.0) -> float:
        """读取秒数配置；不能使用概率专用的 as_float（它会把数值钳制到 1 秒）。"""

        try:
            val = float(self._cfg(key, default))
        except (TypeError, ValueError):
            val = float(default)
        return max(0.0, min(maximum, val))

    def _str(self, key: str, default: str) -> str:
        return str(self._cfg(key, default) or default).strip()

    def _cfg(self, key: str, default: Any = None) -> Any:
        try:
            value = self.config.get(key, default)
        except Exception:
            return default
        return default if value is None else value

    def _follow_probability(self) -> float:
        return as_float(self._cfg("follow_poke_probability", 0.15), 0.15)

    def _group_blacklisted(self, group_id: str) -> bool:
        """全局群黑名单；反戳、跟贴、被贴表情感知只看黑名单。"""

        return str(group_id) in split_set(self._cfg("blocked_groups", ""))

    def _group_allowed(self, group_id: str) -> bool:
        """跟戳专用范围：黑名单 + follow_poke_groups 白名单（仅影响跟戳）。"""

        if self._group_blacklisted(group_id):
            return False
        groups = split_set(self._cfg("follow_poke_groups", ""))
        return not groups or str(group_id) in groups

    def _user_blocked(self, user_id: str) -> bool:
        return str(user_id) in split_set(self._cfg("blocked_users", ""))

    def _prune_reacted(self) -> None:
        while len(self._reacted) > DEDUP_LIMIT:
            self._reacted.popitem(last=False)

    def _audit(self, action: str, detail: dict[str, Any]) -> None:
        if not self._bool("audit_enabled", True):
            return
        try:
            record = {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "action": action,
                "detail": detail,
            }
            with (self.data_dir / "audit.log").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            logger.debug("%s 审计日志写入失败: %s", LOG, exc)
