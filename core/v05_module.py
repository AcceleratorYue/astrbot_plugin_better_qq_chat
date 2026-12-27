"""V0.5 module controller: manages dynamic tools, cards, group info, presence, passive logs, and forward reading."""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any

from astrbot.api import logger

try:
    from . import admin_ops as _adm
    from .cards import (
        CardSummaryCache,
        build_cards_temp_block,
        extract_card_lines_from_event,
    )
    from .dynamic_tools import (
        build_function_tool,
        register_dynamic_tools,
        unregister_dynamic_tools,
    )
    from .forward_pack import tool_send_forward_pack_handler
    from .forward_reader.fetcher import ForwardFetcher
    from .forward_reader.renderer import (
        collect_forward_ids_from_event,
        collect_images,
        prepare_images,
        render_brief,
        render_full_page,
        render_standard,
    )
    from .forward_reader.resolver import resolve_event_forwards
    from .fun_send import FunSendLimiter, tool_dice_rps_handler, tool_send_face_handler
    from .group_info import (
        tool_account_lists_handler,
        tool_group_files_handler,
        tool_group_info_handler,
    )
    from .passive_log import PassiveLogStore
    from .presence import PresenceManager, tool_set_status_handler
except ImportError:  # pragma: no cover
    from core import admin_ops as _adm  # type: ignore
    from core.cards import (  # type: ignore
        CardSummaryCache,
        build_cards_temp_block,
        extract_card_lines_from_event,
    )
    from core.dynamic_tools import (  # type: ignore
        build_function_tool,
        register_dynamic_tools,
        unregister_dynamic_tools,
    )
    from core.forward_pack import tool_send_forward_pack_handler  # type: ignore
    from core.forward_reader.fetcher import ForwardFetcher  # type: ignore
    from core.forward_reader.renderer import (  # type: ignore
        collect_forward_ids_from_event,
        collect_images,
        prepare_images,
        render_brief,
        render_full_page,
        render_standard,
    )
    from core.forward_reader.resolver import resolve_event_forwards  # type: ignore
    from core.fun_send import (  # type: ignore
        FunSendLimiter,
        tool_dice_rps_handler,
        tool_send_face_handler,
    )
    from core.group_info import (  # type: ignore
        tool_account_lists_handler,
        tool_group_files_handler,
        tool_group_info_handler,
    )
    from core.passive_log import PassiveLogStore  # type: ignore
    from core.presence import PresenceManager, tool_set_status_handler  # type: ignore

LOG = "[better_qq_chat.v05]"
INJECT_MARK = "【合并转发内容开始】"
EXTRA_FWD_BRIEF_KEY = "_bqc_fwd_brief_block"


class V05Controller:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin
        self.card_cache = CardSummaryCache(size=500)
        self.passive_store = PassiveLogStore(plugin)
        self.presence = PresenceManager(plugin)
        self.fun_limiter = FunSendLimiter()
        self._pack_cd: OrderedDict[str, float] = OrderedDict()
        self.forward_fetcher = ForwardFetcher(
            cache_size=plugin._int("fwd_cache_size", 300, 20, 5000),
            cache_ttl=plugin._seconds("fwd_cache_ttl_seconds", 7200, 86400 * 7) or 7200.0,
            timeout_seconds=max(1.0, plugin._seconds("fwd_fetch_timeout_seconds", 4.0, 30) or 4.0),
            max_network_calls=plugin._int("fwd_max_get_forward_calls", 6, 1, 20),
        )
        self._registered_tool_names: list[str] = []
        self._last_request_event_by_group: dict[str, Any] = {}
        self._request_cooldown_map: dict[str, float] = {}

    # ------------------------------------------------------------------
    # Lifecycle & dynamic tools
    # ------------------------------------------------------------------
    async def start(self) -> None:
        self.register_tools()
        if self.plugin._bool("habitat_presence_sync_enabled", True):
            self.presence.start_background()

    async def stop(self) -> None:
        await self.presence.stop()
        unregister_dynamic_tools(self.plugin.context, self._registered_tool_names)
        self._registered_tool_names = []
        self.forward_fetcher.clear_cache()

    def register_tools(self) -> None:
        p = self.plugin
        tools: list[Any] = []

        # --- Tier 1 (default on) ---
        if p._bool("group_info_tool_enabled", True):
            tools.append(
                build_function_tool(
                    "qq_group_info",
                    [
                        {"name": "section", "type": "string", "description": "查询范围：overview(默认概览)/notices(群公告)/essence(精华)/honor(荣誉)/shut_list(禁言名单)/all"},
                        {"name": "group_id", "type": "string", "description": "目标群号，留空为当前群（跨群仅限主人 QQ）"},
                        {"name": "limit", "type": "number", "description": "返回列表条数上限（1-30，默认 10）"},
                    ],
                    "查询 QQ 群资料卡片、群公告、精华消息、群荣誉或当前被禁言成员名单（只读操作）。",
                    self.tool_group_info,
                )
            )
        if p._bool("group_files_tool_enabled", True):
            tools.append(
                build_function_tool(
                    "qq_group_files",
                    [
                        {"name": "action", "type": "string", "description": "root(默认根目录)/folder(子文件夹，需传 folder_id)/url(取文件下载链接，需传 file_id)"},
                        {"name": "folder_id", "type": "string", "description": "子文件夹 ID"},
                        {"name": "file_id", "type": "string", "description": "目标文件 ID"},
                        {"name": "group_id", "type": "string", "description": "目标群号，留空为当前群"},
                    ],
                    "查询 QQ 群文件根目录、指定子文件夹内容或获取群文件临时下载链接（只读操作）。",
                    self.tool_group_files,
                )
            )
        if p._bool("account_lists_tool_enabled", True):
            tools.append(
                build_function_tool(
                    "qq_account_lists",
                    [
                        {"name": "kind", "type": "string", "description": "groups(已加群列表，默认) 或 friends(好友列表)"},
                        {"name": "keyword", "type": "string", "description": "可选过滤关键词（匹配群名/群号或昵称/备注）"},
                    ],
                    "查询当前 QQ 账号的好友列表或已加入群聊列表（仅限主人 QQ 调用，隐私保护）。",
                    self.tool_account_lists,
                )
            )

        # --- Tier 2 (default on) ---
        if p._bool("set_status_tool_enabled", True):
            tools.append(
                build_function_tool(
                    "qq_set_status",
                    [
                        {"name": "mode", "type": "string", "description": "preset(预设状态如摸鱼中/睡觉中/学习中/在线)/diy(自定义状态文字与图标)/longnick(修改个性签名)"},
                        {"name": "value", "type": "string", "description": "预设中文名（如 摸鱼中、睡觉中）或自定义文案/签名文字"},
                        {"name": "face_name_or_id", "type": "string", "description": "diy 模式下的图标名或图标 ID"},
                    ],
                    "修改 Bot 自己的 QQ 在线状态、自定义状态或个性签名（仅管理员/主人可调；手动设置后自动作息联动暂停 2 小时）。",
                    self.tool_set_status,
                )
            )
        if p._bool("dice_rps_tool_enabled", True):
            tools.append(
                build_function_tool(
                    "qq_dice_rps",
                    [{"name": "kind", "type": "string", "description": "dice（骰子）或 rps（猜拳）"}],
                    "在当前会话发送一个 QQ 原生骰子或猜拳消息（3 秒冷却，不会伪造结果）。",
                    self.tool_dice_rps,
                )
            )
        if p._bool("send_face_tool_enabled", True):
            tools.append(
                build_function_tool(
                    "qq_send_face",
                    [
                        {"name": "face", "type": "string", "description": "QQ 小黄脸中文名（如 可怜/doge/斜眼笑/坏笑，或数字 ID）"},
                        {"name": "text", "type": "string", "description": "可选附带的短句文字，放在表情前面"},
                    ],
                    "在当前会话发送 1-3 个原生 QQ 小黄脸表情（不是表情包图片，也不是贴表情回应）。",
                    self.tool_send_face,
                )
            )
        if p._bool("forward_pack_tool_enabled", True):
            tools.append(
                build_function_tool(
                    "qq_send_forward_pack",
                    [
                        {"name": "items", "type": "string", "description": 'JSON 数组字符串（2-20 项），每项 {"text":"正文", "image_path":"可选安全目录图片路径", "label":"可选署名后缀"}'},
                        {"name": "summary", "type": "string", "description": "可选的摘要说明"},
                    ],
                    "将多段内容/图片打包成一条原生 QQ 合并转发卡片发送，避免刷屏（固定以 Bot 自己的名义署名）。",
                    self.tool_send_forward_pack,
                )
            )

        # --- Tier 3 (all OFF by default -> zero registration) ---
        if p._bool("admin_ops_master_enabled", False):
            tier3_specs = [
                ("admin_mod_tool_enabled", "qq_group_admin_mod", "禁言/踢人/群管理员设置（高权限，危险操作需 confirm=true）。",
                 [("action", "string", "ban/whole_ban/kick/admin"), ("user_id", "string", "目标 QQ 号"), ("duration", "number", "禁言秒数"), ("enable", "boolean", "开关"), ("group_id", "string", "群号"), ("confirm", "boolean", "确认执行")], self.tool_admin_group_admin_mod),
                ("group_manage_tool_enabled", "qq_group_manage", "修改群名/群头像/群名片/专属头衔（需管理员权限）。",
                 [("action", "string", "name/portrait/card/title"), ("value", "string", "新名称或名片/头衔"), ("user_id", "string", "目标用户 QQ"), ("file", "string", "头像文件安全路径"), ("group_id", "string", "群号")], self.tool_admin_group_manage),
                ("notice_essence_tool_enabled", "qq_group_notice_essence", "发布/删除群公告、设/取消精华、设群待办（公告需 confirm=true）。",
                 [("action", "string", "notice_send/notice_del/essence_set/essence_del/todo"), ("content", "string", "公告正文"), ("notice_id", "string", "公告 ID"), ("message_id", "string", "消息 ID"), ("message_seq", "string", "消息 Seq"), ("group_id", "string", "群号"), ("confirm", "boolean", "确认执行")], self.tool_admin_notice_essence),
                ("group_file_manage_tool_enabled", "qq_group_file_manage", "上传/删除群文件或新建群文件夹（仅主人 QQ，删除需 confirm=true）。",
                 [("action", "string", "upload/folder/delete"), ("file", "string", "本地安全路径文件"), ("name", "string", "文件名或文件夹名"), ("file_id", "string", "文件 ID"), ("folder_id", "string", "目录 ID"), ("group_id", "string", "群号"), ("confirm", "boolean", "确认执行")], self.tool_admin_group_file_manage),
                ("profile_manage_tool_enabled", "qq_profile_manage", "修改 Bot 昵称/头像或好友备注（仅主人 QQ，1 小时冷却）。",
                 [("action", "string", "nickname/avatar/remark"), ("value", "string", "新昵称或备注"), ("user_id", "string", "好友 QQ"), ("file", "string", "头像本地安全路径")], self.tool_admin_profile_manage),
                ("request_manage_tool_enabled", "qq_request_manage", "查看并处理加群/加好友申请（仅主人 QQ，绝不自动同意，需 confirm=true）。",
                 [("action", "string", "list/friend/group"), ("flag", "string", "申请 flag 凭证"), ("approve", "boolean", "是否同意"), ("reason", "string", "拒绝理由"), ("confirm", "boolean", "确认执行")], self.tool_admin_request_manage),
                ("qzone_post_tool_enabled", "qq_qzone_post", "发布 QQ 空间说说（默认关闭；仅主人 QQ、每日限次、必须 confirm=true）。",
                 [("content", "string", "说说文字内容"), ("image_paths", "string", "图片路径（可 JSON 数组字符串，限 data 目录）"), ("ugc_right", "number", "权限：1公开/4好友/64仅自己"), ("confirm", "boolean", "确认发布")], self.tool_admin_qzone_post),
            ]
            for sw, tname, tdesc, params, method in tier3_specs:
                if p._bool(sw, False):
                    fargs = [{"name": n, "type": t, "description": d} for (n, t, d) in params]
                    tools.append(build_function_tool(tname, fargs, tdesc, method))

        # --- Integrated forward reader tool (single consolidated tool) ---
        if p._bool("fwd_tool_enabled", True):
            tools.append(
                build_function_tool(
                    "qq_read_forward",
                    [
                        {"name": "offset", "type": "number", "description": "从第几条记录开始读（从 0 开始，默认 0）"},
                        {"name": "limit", "type": "number", "description": "本次读取多少条（默认 25，最大 60）"},
                        {"name": "forward_id", "type": "string", "description": "可选指定 forward_id；留空则自动读取当前消息引用或群内最近的合并转发"},
                    ],
                    "分页读取合并转发记录的文字原文，适合合并转发被截断时继续查看后面内容（纯文字查询，不注入图片）。",
                    self.tool_read_forward,
                )
            )

        names = register_dynamic_tools(self.plugin.context, tools)
        self._registered_tool_names = names
        logger.info(f"{LOG} 已动态注册 {len(names)} 个 v0.5 工具: {names}")

    # ------------------------------------------------------------------
    # Message observation (priority >500k so forward summary lands before context_aware & gate)
    # ------------------------------------------------------------------
    async def on_message_entry(self, event: Any) -> None:
        if not self.plugin._enabled() or not is_aiocq_for_v05(event):
            return
        # 1) Cache structured card summaries for current message
        if self.plugin._bool("card_parse_enabled", True):
            lines = extract_card_lines_from_event(event, max_cards=5)
            if lines:
                mid = str(getattr(getattr(event, "message_obj", None), "message_id", "") or "")
                self.card_cache.put(mid or str(id(event)), lines)

        # 2) Direct forward brief injection (rescues empty message_str and populates context)
        if self.plugin._bool("enable_forward_read", True) and self.plugin._bool("fwd_auto_inject", True):
            direct_fids = collect_forward_ids_from_event(event)
            if direct_fids:
                try:
                    direct, _ = await resolve_event_forwards(self.forward_fetcher, event, include_reply=False)
                    if direct:
                        bchars = self.plugin._int("fwd_brief_max_chars", 500, 100, 2000)
                        blocks = [
                            render_standard(p, label="合并转发", max_chars=bchars, max_nodes=20, max_depth=self._fwd_depth())
                            for p in direct[:2]
                        ]
                        btext = "\n\n".join(blocks)
                        event.set_extra(EXTRA_FWD_BRIEF_KEY, btext)
                        cur = str(getattr(event, "message_str", "") or "").strip()
                        if INJECT_MARK not in cur:
                            try:
                                event.message_str = f"{cur}\n\n{btext}".strip() if cur else btext
                            except Exception:  # noqa: BLE001
                                pass
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"{LOG} 合并转发预读失败（忽略）: {exc}")

    # ------------------------------------------------------------------
    # Notices (called from main.py on_notice)
    # ------------------------------------------------------------------
    def on_notice_raw(self, event: Any, raw: dict[str, Any]) -> None:
        try:
            post_type = str(raw.get("post_type") or "")
            if post_type == "request":
                self.passive_store.record_request(raw)
            elif post_type == "notice" or raw.get("notice_type"):
                self.passive_store.record_notice(raw)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # LLM request injection
    # ------------------------------------------------------------------
    async def on_llm_request(self, event: Any, req: Any) -> None:
        if not self.plugin._enabled() or not is_aiocq_for_v05(event):
            return
        # Track current event for tools that don't have direct bot actions (passive/status)
        gid = str(event.get_group_id() or "")
        if gid:
            self._last_request_event_by_group[gid] = event

        # A. Card summaries via temporary TextPart (never persisted to history)
        if self.plugin._bool("card_parse_enabled", True):
            try:
                max_c = self.plugin._int("card_parse_max_per_msg", 5, 1, 10)
                mid = str(getattr(getattr(event, "message_obj", None), "message_id", "") or "")
                lines = self.card_cache.get(mid or str(id(event)))
                if lines is None:
                    lines = extract_card_lines_from_event(event, max_cards=max_c)
                    if mid:
                        self.card_cache.put(mid, lines)
                # Also pull card summaries from replied message's cached summary or raw embedded segments
                parts = getattr(req, "extra_user_content_parts", None)
                if parts is None:
                    req.extra_user_content_parts = []
                block = build_cards_temp_block((lines or [])[:max_c])
                if block is not None:
                    req.extra_user_content_parts.append(block)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"{LOG} 卡片摘要注入失败（忽略）: {exc}")

        # B. Passive group events note (temporary, non-triggering)
        if self.plugin._bool("passive_group_events_enabled", True) and gid:
            try:
                pb = self.passive_store.build_temp_block(gid)
                if pb is not None:
                    parts = getattr(req, "extra_user_content_parts", None)
                    if parts is None:
                        req.extra_user_content_parts = []
                        parts = req.extra_user_content_parts
                    parts.append(pb)
            except Exception:  # noqa: BLE001
                pass

        # C. Merge forward full expansion + images
        if self.plugin._bool("enable_forward_read", True) and self.plugin._bool("fwd_auto_inject", True):
            await self._inject_forward_for_llm(event, req)

    async def _inject_forward_for_llm(self, event: Any, req: Any) -> None:
        try:
            include_reply = self.plugin._bool("fwd_reply_expand", True)
            direct, quoted = await resolve_event_forwards(self.forward_fetcher, event, include_reply=include_reply)
            all_p = list(direct) + list(quoted)
            if not all_p:
                return
            prompt = str(getattr(req, "prompt", "") or "")
            saved_brief = str(event.get_extra(EXTRA_FWD_BRIEF_KEY) or "")
            if saved_brief and saved_brief in prompt:
                prompt = prompt.replace(saved_brief, "", 1).strip()

            mc = self.plugin._int("fwd_max_prompt_chars", 1600, 300, 8000)
            mn = self.plugin._int("fwd_max_nodes_render", 40, 5, 150)
            append_blocks: list[str] = []
            for p in direct:
                if not self._already_in_kernel_quoted(p, prompt):
                    append_blocks.append(render_standard(p, max_chars=mc, max_nodes=mn, max_depth=self._fwd_depth()))
            for p in quoted if include_reply else []:
                if not self._already_in_kernel_quoted(p, prompt):
                    append_blocks.append(render_standard(p, label="被引用的合并转发", max_chars=mc, max_nodes=mn, max_depth=self._fwd_depth()))

            req.prompt = (prompt.rstrip() + "\n\n" + "\n\n".join(append_blocks)).strip() if append_blocks else prompt

            if self.plugin._bool("fwd_include_images", True):
                max_imgs = max(0, self.plugin._int("fwd_max_images", 3, 0, 10))
                if max_imgs > 0 and self._model_supports_image(event, req):
                    srcs: list[str] = []
                    for p in all_p:
                        for s in collect_images(p.nodes, max_imgs):
                            if s not in srcs:
                                srcs.append(s)
                    uris = await prepare_images(srcs[:max_imgs], event)
                    if uris:
                        existing = [str(u) for u in (getattr(req, "image_urls", None) or []) if str(u)]
                        merged = list(existing)
                        for u in uris:
                            if u not in merged:
                                merged.append(u)
                        req.image_urls = merged[:12]
                        note = f"[提示：图片列表后部额外附带了合并转发中的 {len(uris)} 张图片供查看。]\n"
                        if note not in req.prompt:
                            req.prompt = note + req.prompt
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{LOG} 合并转发 LLM 注入失败（不影响主请求）: {exc}")

    def _fwd_depth(self) -> int:
        return max(1, self.plugin._int("fwd_max_depth", 4, 1, 10))

    def _model_supports_image(self, event: Any, req: Any) -> bool:
        try:
            provider = None
            req_model = getattr(req, "model", None)
            if req_model and callable(getattr(self.plugin.context, "get_provider_by_id", None)):
                provider = self.plugin.context.get_provider_by_id(req_model)
            pcfg = getattr(provider, "provider_config", None) if provider is not None else None
            if isinstance(pcfg, dict):
                mods = pcfg.get("modalities")
                if isinstance(mods, list) and mods:
                    return "image" in mods
        except Exception:  # noqa: BLE001
            pass
        return True

    @staticmethod
    def _already_in_kernel_quoted(p: Any, text: str) -> bool:
        if "<Quoted Message>" not in text or not p.ok or not p.nodes:
            return False
        bits: list[str] = []
        for nd in p.nodes[:4]:
            body = "".join(nd.segments).replace("\n", " ").strip()[:25]
            if len(body) >= 5 and not body.startswith("["):
                bits.append(body)
        if len(bits) < 2:
            return False
        qpart = text.split("<Quoted Message>")[1]
        if "</Quoted Message>" in qpart:
            qpart = qpart.split("</Quoted Message>")[0]
        hits = sum(1 for b in bits if b in qpart)
        return hits >= max(2, len(bits) - 1)

    # ------------------------------------------------------------------
    # ForwardReaderService protocol implementation
    # ------------------------------------------------------------------
    async def svc_summarize_event(self, event: object, max_chars: int | None = None) -> str:
        try:
            direct, quoted = await resolve_event_forwards(self.forward_fetcher, event, include_reply=True)
            items = direct or quoted
            if not items:
                return ""
            mc = max_chars or self.plugin._int("scene_brief_chars", 200, 60, 1000)
            return " ".join(render_brief(p, max_chars=mc, max_depth=self._fwd_depth()) for p in items[:2])
        except Exception:  # noqa: BLE001
            return ""

    async def svc_expand_event(self, event: object, max_chars: int | None = None, max_nodes: int | None = None) -> str:
        try:
            direct, quoted = await resolve_event_forwards(self.forward_fetcher, event, include_reply=True)
            all_p = direct + quoted
            if not all_p:
                return ""
            mc = max_chars or self.plugin._int("fwd_max_prompt_chars", 1600, 300, 8000)
            mn = max_nodes or self.plugin._int("fwd_max_nodes_render", 40, 5, 150)
            return "\n\n".join(render_standard(p, max_chars=mc, max_nodes=mn, max_depth=self._fwd_depth()) for p in all_p[:4])
        except Exception:  # noqa: BLE001
            return ""

    async def svc_summarize_forward_id(self, forward_id: str, max_chars: int | None = None) -> str:
        p = await self.forward_fetcher.fetch_forward(forward_id)
        return render_brief(p, max_chars=max_chars or self.plugin._int("scene_brief_chars", 200, 60, 1000))

    async def svc_expand_forward_id(self, forward_id: str, offset: int = 0, limit: int | None = None, max_chars: int | None = None) -> str:
        p = await self.forward_fetcher.fetch_forward(forward_id)
        if offset > 0 or limit is not None:
            return render_full_page(p, offset=offset, limit=limit or 25, max_chars=max_chars or 4000)
        return render_standard(p, max_chars=max_chars or self.plugin._int("fwd_max_prompt_chars", 1600, 300, 8000), max_nodes=self.plugin._int("fwd_max_nodes_render", 40, 5, 150))

    async def svc_has_forward(self, event: object) -> bool:
        return bool(collect_forward_ids_from_event(event))

    # ------------------------------------------------------------------
    # Dynamic tool handlers (thin wrappers with clean signatures)
    # ------------------------------------------------------------------
    async def tool_group_info(self, event: Any, section: str = "overview", group_id: str = "", limit: int = 10) -> str:
        return await tool_group_info_handler(self.plugin, event, section, group_id, limit)

    async def tool_group_files(self, event: Any, action: str = "root", folder_id: str = "", file_id: str = "", group_id: str = "") -> str:
        return await tool_group_files_handler(self.plugin, event, action, folder_id, file_id, None, group_id)

    async def tool_account_lists(self, event: Any, kind: str = "groups", keyword: str = "") -> str:
        return await tool_account_lists_handler(self.plugin, event, kind, keyword)

    async def tool_set_status(self, event: Any, mode: str = "preset", value: str = "", face_name_or_id: str = "") -> str:
        self.presence.plugin._face_label_lookup = None
        try:
            from .fun_send import lookup_face_id
            self.presence.plugin._face_label_lookup = lookup_face_id
        except Exception:  # noqa: BLE001
            pass
        return await tool_set_status_handler(self.plugin, self.presence, event, mode, value, face_name_or_id)

    async def tool_dice_rps(self, event: Any, kind: str = "dice") -> str:
        return await tool_dice_rps_handler(self.plugin, self.fun_limiter, event, kind)

    async def tool_send_face(self, event: Any, face: str, text: str = "") -> str:
        return await tool_send_face_handler(self.plugin, event, face, text)

    async def tool_send_forward_pack(self, event: Any, items: str = "[]", summary: str = "") -> str:
        limiter = _PackLimiterAdapter(self)
        return await tool_send_forward_pack_handler(self.plugin, limiter, event, items, summary)

    # --- Tier 3 handlers ---
    async def tool_admin_group_admin_mod(self, event: Any, action: str = "ban", user_id: str = "", duration: int = 60, enable: bool = False, group_id: str = "", confirm: bool = False) -> str:
        return await _adm.group_admin_mod(self.plugin, event, action, user_id, duration, group_id, enable, confirm)

    async def tool_admin_group_manage(self, event: Any, action: str = "card", value: str = "", user_id: str = "", file: str = "", group_id: str = "") -> str:
        return await _adm.group_manage(self.plugin, event, action, value, user_id, file, group_id)

    async def tool_admin_notice_essence(self, event: Any, action: str = "notice_send", content: str = "", notice_id: str = "", message_id: str = "", message_seq: str = "", group_id: str = "", confirm: bool = False) -> str:
        return await _adm.notice_essence(self.plugin, event, action, content, notice_id, message_id, message_seq, group_id, confirm)

    async def tool_admin_group_file_manage(self, event: Any, action: str = "folder", file: str = "", name: str = "", file_id: str = "", folder_id: str = "", group_id: str = "", confirm: bool = False) -> str:
        return await _adm.group_file_manage(self.plugin, event, action, file, name, file_id, folder_id, None, group_id, confirm)

    async def tool_admin_profile_manage(self, event: Any, action: str = "nickname", value: str = "", user_id: str = "", file: str = "") -> str:
        return await _adm.profile_manage(self.plugin, event, action, value, user_id, file)

    async def tool_admin_request_manage(self, event: Any, action: str = "list", flag: str = "", approve: bool = True, reason: str = "", confirm: bool = False) -> str:
        return await _adm.request_manage(self.plugin, event, action, flag, approve, reason, confirm)

    async def tool_admin_qzone_post(self, event: Any, content: str = "", image_paths: str = "", ugc_right: int = 1, confirm: bool = False) -> str:
        return await _adm.qzone_post(self.plugin, event, content, image_paths, ugc_right, confirm)

    # --- Forward reader tool & command ---
    async def _target_forward_payload(self, event: Any, forward_id: str = ""):
        fid = str(forward_id or "").strip()
        if fid:
            return await self.forward_fetcher.fetch_forward(fid, event=event)
        _d, quoted = await resolve_event_forwards(self.forward_fetcher, event, include_reply=True)
        if _d:
            return _d[0]
        if quoted:
            return quoted[0]
        # search recent group history for most recent forward
        try:
            from .onebot import call_action
            gid = str(event.get_group_id() or "")
            if gid:
                ret = await call_action(event, "get_group_msg_history", group_id=int(gid) if gid.isdigit() else gid, count=40, parse_mult_msg=False)
                msgs = (ret or {}).get("messages") if isinstance(ret, dict) else []
                for m in reversed(msgs or []):
                    chain = m.get("message") or [] if isinstance(m, dict) else []
                    if isinstance(chain, str):
                        mm = re.search(r"\[CQ:forward,id=([^\]]+)\]", chain)
                        if mm:
                            return await self.forward_fetcher.fetch_forward(mm.group(1).strip(), event=event)
                    elif isinstance(chain, list):
                        for seg in chain:
                            if isinstance(seg, dict) and str(seg.get("type") or "").lower() == "forward":
                                s_fid = str((seg.get("data") or {}).get("id") or "")
                                if s_fid:
                                    return await self.forward_fetcher.fetch_forward(s_fid, event=event)
        except Exception:  # noqa: BLE001
            pass
        return None

    async def tool_read_forward(self, event: Any, offset: int = 0, limit: int = 25, forward_id: str = "") -> str:
        if not self.plugin._bool("fwd_tool_enabled", True):
            return "合并转发读取工具未开启。"
        try:
            off = max(0, int(offset or 0))
            lim = max(1, min(60, int(limit or 25)))
        except Exception:  # noqa: BLE001
            off, lim = 0, 25
        p = await self._target_forward_payload(event, forward_id=forward_id)
        if p is None or not p.ok or not p.nodes:
            return "未能获取到合并转发内容（可能无合并转发，或该转发已过期不可读取）。"
        return render_full_page(p, offset=off, limit=lim, max_chars=4500)

    async def cmd_view_forward(self, event: Any, offset: int = 0, limit: int = 30):
        if not self.plugin._bool("fwd_manual_cmd_enabled", True):
            return
        try:
            off = max(0, int(offset or 0))
            lim = max(1, min(100, int(limit or 30)))
        except Exception:  # noqa: BLE001
            off, lim = 0, 30
        p = await self._target_forward_payload(event)
        from astrbot.core.message.components import Plain
        if p is None or not p.ok or not p.nodes:
            yield event.chain_result([Plain("没有读到可展开的合并转发（未找到转发包，或转发已过期）。")])
            return
        text = render_full_page(p, offset=off, limit=lim, max_chars=3000)
        chunks: list[str] = []
        cur = ""
        for line in text.splitlines():
            if len(cur) + len(line) + 1 > 1400 and cur:
                chunks.append(cur)
                cur = line
            else:
                cur = f"{cur}\n{line}" if cur else line
        if cur:
            chunks.append(cur)
        for ch in chunks[:4]:
            yield event.chain_result([Plain(ch)])


class _PackLimiterAdapter:
    """Adapter exposing .allow() for forward_pack using controller's timestamp map."""

    def __init__(self, ctrl: V05Controller) -> None:
        self.ctrl = ctrl

    def allow(self, session_key: str, kind: str, cooldown: float) -> bool:
        import time
        now = time.time()
        k = f"{kind}:{session_key}"
        if now - self.ctrl._pack_cd.get(k, 0.0) < cooldown:
            return False
        self.ctrl._pack_cd[k] = now
        return True


def is_aiocq_for_v05(event: Any) -> bool:
    try:
        return event.get_platform_name() == "aiocqhttp"
    except Exception:  # noqa: BLE001
        return False
