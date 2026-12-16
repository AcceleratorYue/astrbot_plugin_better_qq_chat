"""更好的QQ聊天交互：戳一戳、表情回应、撤回与头像。

只支持 aiocqhttp（OneBot v11 / NapCat / Lagrange）。
所有主动互动都由 LLM 工具或可配置的事件规则触发，不修改消息链。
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
    from .service_compat import (
        ServiceRequirement,
        attach_component,
        probe_service,
        provide_services,
        require_service,
        requires_services,
    )
    from .service_protocol import QQChatService
except ImportError:  # pragma: no cover
    from service_compat import (  # type: ignore[no-redef]
        ServiceRequirement,
        attach_component,
        probe_service,
        provide_services,
        require_service,
        requires_services,
    )
    from service_protocol import QQChatService  # type: ignore[no-redef]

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


@requires_services([ServiceRequirement("poke", POKE_LLM_PLUGIN_ID, POKE_LLM_SERVICE_ID)])
class _PokeResponderBridge:
    def __init__(self) -> None:
        self.poke: Any = None
        self.ready = False

    async def on_services_ready(self) -> None:
        self.ready = True

    async def on_services_lost(self) -> None:
        self.ready = False

from .core.avatar import avatar_url
from .core.events import (
    PokeNotice,
    ReactionNotice,
    parse_poke_notice,
    parse_reaction_notice,
)
from .core.onebot import (
    OneBotError,
    call_action,
    is_aiocqhttp,
    is_group_manager,
    resolve_message,
    resolve_user,
)
from .core.reaction import EMOJI_NAMES, emoji_id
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

PLUGIN_NAME = "astrbot_plugin_better_qq_chat"
DISPLAY_NAME = "更好的QQ聊天交互"
VERSION = "0.2.1"
LOG = f"[{PLUGIN_NAME}]"
SEND_FAILURE_TTL = 900
WAKE_HINT = (
    "[互动提示] 如果当前语气和氛围合适，可以考虑用 qq_poke 戳一下唤醒你的人；"
    "不要强行使用，也不要连续戳。"
)
ACTIVE_REPLY_HINT = (
    "[互动提示] 这是一次群聊主动回复。如果当前语气和氛围合适，"
    "可以考虑用 qq_poke 戳一下发言人，或用 qq_react 给当前消息贴一个小表情；"
    "不要强行使用，也不要连续互动。"
)
DEDUP_LIMIT = 2000


class BetterQQChatPlugin(Star):
    """QQ 互动工具与事件响应。"""

    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.config = config or {}
        self.data_dir = Path(StarTools.get_data_dir(PLUGIN_NAME))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.follow_cd = Cooldown(as_float(self._cfg("follow_poke_cooldown", 30), 30))
        self.poke_back_cd = Cooldown(
            as_float(self._cfg("poke_back_cooldown", 30), 30)
        )
        self.react_cd = Cooldown(
            as_float(self._cfg("reaction_follow_cooldown", 30), 30)
        )
        self._reacted: OrderedDict[tuple[str, str, str], float] = OrderedDict()
        self._last_poked: dict[str, float] = {}
        self._send_failures: dict[str, dict[str, Any]] = {}
        self._poke_bridge = _PokeResponderBridge()
        logger.info(
            "%s v%s 已加载 | 群跟戳概率 %.2f | 被戳反戳 %s | 表情跟贴 %s",
            LOG,
            VERSION,
            self._follow_probability(),
            "开" if self._bool("poke_back_enabled", True) else "关",
            "开" if self._bool("reaction_follow_enabled", False) else "关",
        )

    async def initialize(self) -> None:
        """发布 qq-chat 官方服务并挂载 poke-responder 协作组件。"""
        provide_services(self.context, (QQChatService, _QQChatServiceImpl(self)))
        attach_component(self.context, self._poke_bridge)

    # ------------------------------------------------------------------ #
    # LLM 工具
    # ------------------------------------------------------------------ #

    @filter.llm_tool(name="qq_poke")
    async def qq_poke(
        self,
        event: AstrMessageEvent,
        user: str = "sender",
        times: int = 1,
    ) -> str:
        """戳一戳 QQ 用户。

        只在当前对话氛围合适时调用；不要连续、频繁地戳同一个人。
        群聊默认戳当前发言人，也可以先让用户 @ 或引用目标。

        Args:
            user(string): 目标，支持 sender、quoted_sender、at、at:1、QQ 号。
            times(int): 次数，1 到插件配置的上限。
        """
        if not self._enabled() or not self._bool("poke_tool_enabled", True):
            return "戳一戳工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法戳一戳。"
        try:
            qq = resolve_user(event, user)
        except OneBotError as exc:
            return f"戳一戳失败：{exc}"
        if not qq or qq == str(event.get_self_id() or ""):
            return "不能戳机器人自己。"
        group_id = str(event.get_group_id() or "")
        if not group_id and not self._bool("poke_allow_private", True):
            return "当前配置只在群聊中允许戳一戳。"
        count = as_int(times, 1, 1, self._int("poke_max_times", 2, 1, 3))
        last_error = ""
        for _ in range(count):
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
            except OneBotError as first:
                last_error = str(first)
                try:
                    params = {"user_id": int(qq)}
                    if group_id:
                        params["group_id"] = int(group_id)
                    await call_action(event, "send_poke", **params)
                except OneBotError as second:
                    return f"戳一戳失败：{last_error}；send_poke：{second}"
        self._audit("poke", {"target": qq, "times": count, "group": group_id})
        return f"已戳 {qq}{' ' + str(count) + ' 次' if count > 1 else ''}。"

    @filter.llm_tool(name="qq_react")
    async def qq_react(
        self,
        event: AstrMessageEvent,
        emoji: str,
        message: str = "quoted",
    ) -> str:
        """给 QQ 消息贴一个小表情回应。

        适合“看到了、笑死、点赞、抱抱”等不需要文字回复的场景。
        一次只贴一个表情；不要对同一条消息反复贴。

        Args:
            emoji(string): 表情名，例如 heart、thumbs_up、laugh_cry、rose；也可传数字 ID。
            message(string): quoted 表示被引用的消息，current 表示当前消息。
        """
        if not self._enabled() or not self._bool("reaction_tool_enabled", True):
            return "表情回应工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法贴表情。"
        target_emoji = emoji_id(emoji)
        if target_emoji is None:
            return f"不认识这个表情。可选：{EMOJI_NAMES}，或数字 ID。"
        try:
            message_id, _ = resolve_message(event, message)
        except OneBotError as exc:
            return f"贴表情失败：{exc}"
        try:
            await call_action(
                event,
                "set_msg_emoji_like",
                message_id=message_id,
                emoji_id=target_emoji,
            )
        except OneBotError as exc:
            return f"贴表情失败：{exc}"
        self._audit("react", {"emoji": target_emoji, "message_id": str(message_id)})
        return "已贴上表情。"

    @filter.llm_tool(name="qq_recall")
    async def qq_recall(
        self,
        event: AstrMessageEvent,
        message: str = "quoted",
    ) -> str:
        """撤回一条被引用的 QQ 消息。

        只支持 quoted：需要用户先引用目标消息。
        撤回机器人自己的消息任何人都可以请求；撤回他人消息需要管理员或群管理员。

        Args:
            message(string): 目前只支持 quoted，必须引用目标消息。
        """
        if not self._enabled() or not self._bool("recall_tool_enabled", True):
            return "撤回工具当前已关闭。"
        if not is_aiocqhttp(event):
            return "当前平台不是 aiocqhttp，无法撤回。"
        if str(message or "").strip().lower() != "quoted":
            return "目前只支持撤回被引用的消息，请让用户先引用目标消息。"
        try:
            message_id, sender_id = resolve_message(event, "quoted")
        except OneBotError as exc:
            return f"撤回失败：{exc}"
        manager = False
        if sender_id != str(event.get_self_id() or ""):
            manager = await is_group_manager(event)
        allowed, reason = can_recall_quoted(
            quoted_sender_id=sender_id,
            self_id=str(event.get_self_id() or ""),
            allow_others=self._bool("recall_allow_others", True),
            requester_is_manager=manager,
        )
        if not allowed:
            return f"撤回失败：{reason}"
        try:
            await call_action(event, "delete_msg", message_id=message_id)
        except OneBotError as exc:
            return f"撤回失败：{exc}"
        self._audit("recall", {"message_id": str(message_id), "sender": sender_id})
        return "已撤回被引用的消息。"

    @filter.llm_tool(name="qq_avatar")
    async def qq_avatar(
        self,
        event: AstrMessageEvent,
        user: str = "sender",
        send_to_chat: bool = False,
    ) -> str:
        """获取 QQ 用户头像并识别头像画面。

        默认返回高清头像 URL 和头像画面描述；send_to_chat=true 时还会把头像图片发到当前会话。

        Args:
            user(string): 目标，支持 sender、quoted_sender、at、at:1、QQ 号；at 会跳过 Bot 自己。
            send_to_chat(bool): 是否把头像图片直接发到聊天。
        """
        if not self._enabled() or not self._bool("avatar_tool_enabled", True):
            return "头像工具当前已关闭。"
        try:
            qq = resolve_user(event, user)
        except OneBotError as exc:
            return f"获取头像失败：{exc}"
        url = avatar_url(qq)
        if not url:
            return "获取头像失败：目标不是有效 QQ 号。"
        if send_to_chat:
            try:
                await event.send(MessageChain([Image.fromURL(url)]))
            except Exception as exc:  # noqa: BLE001
                logger.warning("%s 发送头像失败: %s", LOG, exc)
        description = await self._describe_avatar(url)
        self._audit(
            "avatar",
            {
                "target": qq,
                "sent": bool(send_to_chat),
                "described": bool(description),
            },
        )
        if description:
            return f"头像画面：{description}\n头像链接：{url}"
        return f"头像链接：{url}（未能获取头像画面描述）"

    async def _describe_avatar(self, url: str) -> str:
        """用独立的功能 Provider 识图，避免主聊天模型没有图像能力。"""

        provider_id = self._str(
            "avatar_vision_provider_id", "gemini_relay_source/cc-gemini-3.7-flash"
        )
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
    # 唤醒提示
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
        except Exception:
            pass
        wake_allowed = wake and self._bool("poke_wake_hint_enabled", True)
        active_allowed = active_reply and self._bool(
            "active_reply_hint_enabled", True
        )
        if not wake_allowed and not active_allowed:
            return
        prompt = str(getattr(req, "system_prompt", "") or "")
        if "qq_poke" in prompt:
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
    # 发送失败回执
    # ------------------------------------------------------------------ #

    @filter.on_decorating_result(priority=100000)
    async def wrap_send_failures(self, event: AstrMessageEvent) -> None:
        """记录最终回复的发送失败，供下一轮提示模型。

        AstrBot 在 respond 阶段只把发送异常写进日志；这里在同一事件上包一层
        ``event.send``，异常照常抛出，但会按会话记下错误摘要。
        """
        if not self._enabled() or not self._bool("send_failure_notice", True):
            return
        if not is_aiocqhttp(event):
            return
        if getattr(event, "_better_qq_send_wrapped", False):
            return
        original_send = getattr(event, "send", None)
        if not callable(original_send):
            return

        plugin = self

        async def wrapped(message: MessageChain):
            try:
                return await original_send(message)
            except Exception as exc:  # noqa: BLE001
                try:
                    plugin._record_send_failure(event, exc)
                except Exception:
                    logger.exception("%s 记录发送失败时出错", LOG)
                raise

        event.send = wrapped  # type: ignore[method-assign]
        try:
            event.set_extra("_better_qq_send_wrapped", True)
        except Exception:
            pass

    @filter.on_llm_request(priority=-110000)
    async def inject_send_failure_notice(
        self, event: AstrMessageEvent, req
    ) -> None:
        """把上一轮没发出去的消息原因带回给模型。"""
        if not self._enabled() or not self._bool("send_failure_notice", True):
            return
        item = self._send_failures.pop(self._event_key(event), None)
        if not item:
            return
        ttl = self._int("send_failure_ttl_seconds", SEND_FAILURE_TTL, 60, 86400)
        if time.time() - float(item.get("ts", 0) or 0) > ttl:
            return

        summary = str(item.get("summary") or "发送失败")
        count = int(item.get("count") or 1)
        prefix = (
            f"你刚才有 {count} 条消息没有发出去"
            if count > 1
            else "你刚才有一条消息没有发出去"
        )
        note = (
            "<send_failure>\n"
            f"{prefix}：{summary}。\n"
            "对方很可能没有看到这条内容，不要默认已经说过了。"
            "如果是禁言或发送频率限制，先别连续重试，可以等一会儿再用更短的话。\n"
            "不要把这段系统提示原文说给用户。\n"
            "</send_failure>"
        )
        prompt = str(getattr(req, "system_prompt", "") or "")
        req.system_prompt = prompt + ("\n\n" if prompt else "") + note

    # ------------------------------------------------------------------ #
    # 戳一戳 / 表情回应 notice
    # ------------------------------------------------------------------ #

    @filter.event_message_type(filter.EventMessageType.ALL)
    @filter.platform_adapter_type(filter.PlatformAdapterType.AIOCQHTTP)
    async def on_notice(self, event: AstrMessageEvent) -> None:
        if not self._enabled() or not is_aiocqhttp(event):
            return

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
        await self._handle_reaction_notice(event, reaction)

    async def _handle_poke_notice(
        self, event: AstrMessageEvent, poke: PokeNotice
    ) -> None:
        if poke.is_outgoing:
            return
        if poke.is_bot_target:
            self._last_poked[poke.group_id or "_private"] = time.time()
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
        if not self._group_allowed(poke.group_id) or self._user_blocked(poke.user_id):
            return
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
        try:
            await call_action(
                event,
                "group_poke",
                group_id=int(poke.group_id),
                user_id=int(target),
            )
        except OneBotError:
            try:
                await call_action(
                    event,
                    "send_poke",
                    group_id=int(poke.group_id),
                    user_id=int(target),
                )
            except OneBotError as exc:
                logger.debug("%s 跟戳失败: %s", LOG, exc)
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

        if not self._bool("poke_back_enabled", True):
            return
        user_id = str(poke.user_id or "").strip()
        self_id = str(event.get_self_id() or "")
        if not user_id or user_id == "0" or user_id == self_id:
            return
        if self._user_blocked(user_id):
            return
        if poke.group_id:
            if not self._group_allowed(poke.group_id):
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

        probability = as_float(self._cfg("poke_back_probability", 0.35), 0.35)
        if not should_follow(probability, self.poke_back_cd, scope):
            return

        try:
            if poke.group_id:
                await call_action(
                    event,
                    "group_poke",
                    group_id=int(poke.group_id),
                    user_id=int(user_id),
                )
            else:
                await call_action(event, "friend_poke", user_id=int(user_id))
        except OneBotError:
            try:
                params = {"user_id": int(user_id)}
                if poke.group_id:
                    params["group_id"] = int(poke.group_id)
                await call_action(event, "send_poke", **params)
            except OneBotError as exc:
                logger.debug("%s 被戳反戳失败: %s", LOG, exc)
                self._audit(
                    "poke_back_failed",
                    {"user": user_id, "group": poke.group_id},
                )
                return

        self.poke_back_cd.mark(scope)
        self._audit(
            "poke_back",
            {"user": user_id, "group": poke.group_id, "mode": mode},
        )
        logger.debug("%s 被戳反戳 | user=%s | group=%s", LOG, user_id, poke.group_id or "私聊")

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

    async def _handle_reaction_notice(
        self, event: AstrMessageEvent, reaction: ReactionNotice
    ) -> None:
        if reaction.is_outgoing or not self._bool("reaction_follow_enabled", False):
            return
        if not reaction.group_id or not self._group_allowed(reaction.group_id):
            return
        key = (reaction.group_id, reaction.message_id)
        if not self.react_cd.ready(reaction.group_id):
            return
        probability = as_float(self._cfg("reaction_follow_probability", 0.1), 0.1)
        if not should_follow(probability, self.react_cd, reaction.group_id):
            return
        emoji = reaction.emoji_ids[0]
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

    # ------------------------------------------------------------------ #
    # 帮助与配置
    # ------------------------------------------------------------------ #

    @filter.command("qq交互", alias=["betterqq", "qqchat"])
    async def help_command(self, event: AstrMessageEvent):
        event.should_call_llm(False)
        yield event.plain_result(
            "更好的QQ聊天交互\n"
            "工具：qq_poke / qq_react / qq_recall / qq_avatar\n"
            "撤回：先引用目标消息，再让 Bot 撤回。\n"
            "仅支持 aiocqhttp（NapCat / Lagrange）。"
        )

    def _enabled(self) -> bool:
        return self._bool("enable", True)

    def _event_key(self, event: AstrMessageEvent) -> str:
        try:
            return str(event.unified_msg_origin)
        except Exception:
            pass
        try:
            session = str(event.get_group_id() or "") or str(
                event.get_sender_id() or ""
            )
            return f"{event.get_platform_name()}:{session}"
        except Exception:
            return "unknown"

    @staticmethod
    def _summarize_send_error(exc: BaseException) -> str:
        text = " ".join(
            str(exc or "").replace("\r", " ").replace("\n", " ").split()
        )
        match = re.search(r'"result"\s*:\s*(-?\d+)', text)
        code = match.group(1) if match else ""
        if code == "120":
            return "被禁言（QQ result 120）"
        if code == "299":
            return "本群发言超频（QQ result 299）"
        if code == "34":
            return "消息超长（QQ result 34）"
        if code == "110":
            return "已被移出该群（QQ result 110）"
        if code == "10":
            return "私聊消息超长（QQ result 10）"
        if code == "16":
            return "对方不是好友（QQ result 16）"
        if "-10003" in text:
            return "登录状态失效（QQ -10003）"
        lowered = text.lower()
        if "timeout" in lowered or "timed out" in lowered:
            return "发送超时"
        if "retcode=1200" in text or "'retcode': 1200" in text:
            return f"发送失败（retcode 1200）：{text[:120]}"
        return f"发送失败：{text[:160] or type(exc).__name__}"

    def _record_send_failure(
        self, event: AstrMessageEvent, exc: BaseException
    ) -> None:
        if not self._bool("send_failure_notice", True):
            return
        key = self._event_key(event)
        now = time.time()
        summary = self._summarize_send_error(exc)
        previous = self._send_failures.get(key)
        count = 1
        if previous and now - float(previous.get("ts", 0) or 0) <= 120:
            count = int(previous.get("count", 1) or 1) + 1
        self._send_failures[key] = {
            "summary": summary,
            "ts": now,
            "count": count,
        }
        if len(self._send_failures) > 200:
            oldest = min(
                self._send_failures,
                key=lambda item: self._send_failures[item].get("ts", 0),
            )
            self._send_failures.pop(oldest, None)
        logger.warning("%s 发送失败：%s", LOG, summary)
        self._audit("send_failure", {"summary": summary, "count": count})

    def _cfg(self, key: str, default: Any = None) -> Any:
        try:
            value = self.config.get(key, default)
        except Exception:
            return default
        return default if value is None else value

    def _bool(self, key: str, default: bool) -> bool:
        return as_bool(self._cfg(key, default), default)

    def _int(self, key: str, default: int, minimum: int, maximum: int) -> int:
        return as_int(self._cfg(key, default), default, minimum, maximum)

    def _str(self, key: str, default: str) -> str:
        return str(self._cfg(key, default) or default).strip()

    def _follow_probability(self) -> float:
        return as_float(self._cfg("follow_poke_probability", 0.15), 0.15)

    def _group_allowed(self, group_id: str) -> bool:
        if str(group_id) in split_set(self._cfg("blocked_groups", "")):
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
