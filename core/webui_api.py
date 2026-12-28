"""AstrBot 4.30+ 新版标准插件 WebUI（Plugin Page + Web API）后端支持。

- 页面入口声明在 metadata.yaml 的 `views`（target: plugin_page），资源位于 `views/suite/index.html`；
- 页面通过桥接 SDK `AstrBotPluginPage.apiGet/apiPost` 访问下方 `context.register_web_api` 注册的接口；
- 配置项按 11 个逻辑分组组织（与 `_conf_schema.json` 的排列 / condition / collapsed 同源）；
- 敏感项（`ocr_api_key`）永不明文回传；写入走白名单与类型校验，持久化到插件配置；
- 重载走 AstrBot 4.30.4+ 官方 `context.reload_star(name)`（延迟异步触发，保证当前响应先返回）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from astrbot.api import logger

try:
    from astrbot.api.web import json_response as _json_response
    from astrbot.api.web import request as _web_request
except ImportError:  # pragma: no cover - 离线单测降级
    _json_response = None
    _web_request = None

LOG = "[better_qq_chat.webui]"
SENSITIVE_KEYS = ("ocr_api_key",)

# Each field: (key, label, hint, options=None, condition=None, advanced=False)
def _f(
    key: str,
    label: str,
    hint: str = "",
    *,
    options: list[str] | None = None,
    condition: dict[str, Any] | None = None,
    advanced: bool = False,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "hint": hint,
        "options": options,
        "condition": condition,
        "advanced": advanced,
    }


SECTIONS: list[dict[str, Any]] = [
    {
        "id": "overview",
        "title": "运行概览",
        "icon": "📊",
        "subtitle": "服务健康、已加载工具、文件仓库与 OCR 状态总览",
        "danger": False,
        "fields": [],
    },
    {
        "id": "general",
        "title": "基础与权限",
        "icon": "🧭",
        "subtitle": "套件总开关、主人白名单与禁用名单",
        "danger": False,
        "fields": [
            _f("enable", "启用互动套件", "插件功能总开关；关闭后不再主动处理互动钩子。"),
            _f("owner_qq_list", "主人 QQ 号列表", "高危与隐私操作白名单（好友/群列表、群管工具等仅限此处 QQ）。开源默认空列表，本机建议填入你的 QQ。", options=None),
            _f("cross_group_query_owner_only", "跨群查询仅限主人", "开启后跨群消息/群列表查询仅主人 QQ 可用（强烈建议开启）。"),
            _f("audit_enabled", "记录审计日志", "记录工具调用与管理操作到本地审计记录，便于回溯。"),
            _f("blocked_groups", "禁用群号黑名单", "逗号分隔的群号，处于列表内的群不执行互动功能。"),
            _f("blocked_users", "禁用用户 QQ 黑名单", "逗号分隔的用户 QQ，不针对这些用户触发主动互动。"),
        ],
    },
    {
        "id": "forward",
        "title": "合并转发阅读",
        "icon": "📦",
        "subtitle": "合并转发自动展开、图片阅读、分页工具与命令",
        "danger": False,
        "fields": [
            _f("enable_forward_read", "启用合并转发阅读", "套件内置的合并转发核心能力（同时发布官方 forward-reader 服务供门控/档案调用）。"),
            _f("fwd_auto_inject", "自动注入合并转发内容", "群友直接发或被引用的合并转发自动展开注入上下文（解决「纯转发+@」空文本问题）。", condition={"enable_forward_read": True}),
            _f("fwd_reply_expand", "展开被引用的合并转发", "回复引用一条合并转发消息时自动解析其内部内容。", condition={"enable_forward_read": True}),
            _f("fwd_include_images", "阅读时附带压缩图", "让视觉主模型直接看到合并转发里的图片（关闭则仅看文字摘要）。", condition={"enable_forward_read": True}),
            _f("fwd_max_images", "单次最多附带图片数", "每次自动注入最多带几张压缩图（默认 3，避免 Token 浪费）。", condition={"enable_forward_read": True}),
            _f("fwd_tool_enabled", "启用工具 qq_read_forward", "注册合并转发分页阅读工具（模型可按 offset/limit 翻页查阅长包）。", condition={"enable_forward_read": True}),
            _f("fwd_manual_cmd_enabled", "启用 /查看转发 命令", "支持 /查看转发（别名 /看转发）纯文字输出，不调用模型。"),
            _f("fwd_max_prompt_chars", "注入最大字符数", "单次自动注入合并转发的最大字符上限。", condition={"enable_forward_read": True}, advanced=True),
            _f("fwd_max_nodes_render", "最多展示节点条数", "单次注入时最多展示多少条转发消息节点。", condition={"enable_forward_read": True}, advanced=True),
            _f("fwd_max_depth", "嵌套最大展开层数", "转发里套转发的最大递归解析层数（防死循环）。", condition={"enable_forward_read": True}, advanced=True),
            _f("fwd_brief_max_chars", "联动短摘要长度上限", "提供给其他插件做上下文提示的合并转发摘要长度。", condition={"enable_forward_read": True}, advanced=True),
            _f("fwd_cache_size", "解析结果缓存条数", "本地 LRU 缓存的合并转发条数，重复读取不重复请求 NapCat。", condition={"enable_forward_read": True}, advanced=True),
            _f("fwd_cache_ttl_seconds", "缓存有效期（秒）", "合并转发解析结果的本地缓存保留时间。", condition={"enable_forward_read": True}, advanced=True),
            _f("fwd_fetch_timeout_seconds", "NapCat 拉取超时（秒）", "单次 get_forward_msg 接口等待超时，超时后安静降级不阻塞。", condition={"enable_forward_read": True}, advanced=True),
            _f("fwd_max_get_forward_calls", "单次最大接口调用次数", "解析复杂嵌套转发时最多调用几次 get_forward_msg。", condition={"enable_forward_read": True}, advanced=True),
            _f("scene_brief_chars", "场景注入摘要长度", "注入到上下文感知的合并转发短摘要默认字符数。", condition={"enable_forward_read": True}, advanced=True),
        ],
    },
    {
        "id": "poke",
        "title": "戳一戳",
        "icon": "👉",
        "subtitle": "主动戳、被戳反戳与群里互戳跟戳",
        "danger": False,
        "fields": [
            _f("poke_tool_enabled", "启用工具 qq_poke", "允许模型主动使用 QQ 原生戳一戳工具。"),
            _f("poke_wake_hint_enabled", "被唤醒时注入互动提示", "告诉模型当前可以用 qq_react / qq_poke（可选提示，不强制使用）。"),
            _f("active_reply_hint_enabled", "主动回复注入互动提示", "AstrBot 主动回复场景下提示可使用互动工具。"),
            _f("poke_max_times", "单次工具最多戳几次", "限制 qq_poke 单次调用的连戳次数上限。"),
            _f("poke_tool_target_cooldown", "工具同目标冷却（秒）", "qq_poke 对同一对象的最小防连戳间隔。"),
            _f("poke_allow_private", "允许私聊戳一戳", "私聊场景是否允许触发/使用戳一戳。"),
            _f("poke_back_enabled", "被戳时反戳", "别人戳 Bot 时自动反戳回去（概率触发）。"),
            _f("poke_back_probability", "被戳反戳概率", "0~1 小数，例如 0.35 表示 35% 概率反戳。", condition={"poke_back_enabled": True}),
            _f("poke_back_cooldown", "反戳冷却（秒）", "同一群/私聊对象触发反戳的最小间隔。", condition={"poke_back_enabled": True}),
            _f("poke_back_allow_private", "私聊也允许反戳", "私聊被戳时是否允许反戳。", condition={"poke_back_enabled": True}),
            _f("poke_back_mode", "反戳协作模式", "coexist=与其他插件共存；only_if_no_llm_poke=当别的 LLM 戳戳插件在线时自动退让。", options=["coexist", "only_if_no_llm_poke"], condition={"poke_back_enabled": True}),
            _f("follow_poke_enabled", "别人互戳时跟戳", "群里 A 戳 B 时 Bot 小概率跟着戳一下。", advanced=True),
            _f("follow_poke_probability", "跟戳概率", "0~1 小数，例如 0.15 表示 15% 概率跟戳。", condition={"follow_poke_enabled": True}, advanced=True),
            _f("follow_poke_cooldown", "跟戳冷却（秒）", "每个群触发自动跟戳的最小间隔。", condition={"follow_poke_enabled": True}, advanced=True),
            _f("follow_poke_target", "跟戳目标", "original=戳原发起者戳的那个人；sender=跟着戳那个发起戳的人。", options=["original", "sender"], condition={"follow_poke_enabled": True}, advanced=True),
            _f("follow_poke_groups", "跟戳群白名单", "留空表示所有未禁用群都生效；填入群号则仅这些群跟戳。", condition={"follow_poke_enabled": True}, advanced=True),
        ],
    },
    {
        "id": "reaction",
        "title": "表情与表情理解",
        "icon": "😊",
        "subtitle": "贴表情回应、表情明细与小黄脸/贴纸翻译",
        "danger": False,
        "fields": [
            _f("reaction_tool_enabled", "启用工具 qq_react", "允许模型给引用或当前消息贴 QQ 表情（支持狗头等表情名）。"),
            _f("reaction_received_notice_enabled", "被贴表情感知", "别人给 Bot 贴表情回应时，在后续对话中告知模型反馈。"),
            _f("emoji_likes_tool_enabled", "启用工具 qq_emoji_likes", "允许模型查询某条消息的贴表情汇总与明细名单。"),
            _f("reaction_follow_enabled", "别人贴表情自动跟贴", "别人给消息贴表情时 Bot 小概率跟着贴。"),
            _f("reaction_follow_probability", "跟贴表情概率", "0~1 小数，例如 0.1 表示 10% 概率。", condition={"reaction_follow_enabled": True}, advanced=True),
            _f("reaction_follow_cooldown", "跟贴冷却（秒）", "每个群自动跟贴表情的最小间隔。", condition={"reaction_follow_enabled": True}, advanced=True),
            _f("reaction_max_faces", "单次最多贴几个表情", "限制单次跟贴表情的个数上限。", advanced=True),
            _f("reaction_received_ttl_seconds", "被贴表情背景有效期（秒）", "被贴表情记录多久后不再注入模型背景。", advanced=True),
            _f("reaction_received_min_interval", "被贴表情查询间隔（秒）", "查询消息贴表情的最小节流间隔，防频繁拉取。", advanced=True),
            _f("face_understand_enabled", "启用 QQ 表情理解", "把 QQ 小黄脸/贴纸原位标注成自然语言含义，让模型看懂表情。"),
            _f("face_inject_mode", "表情标注方式", "inline_prompt=原位置换进文本；append=在正文后附加表情说明。", options=["inline_prompt", "append"], condition={"face_understand_enabled": True}),
            _f("face_translate_history", "翻译历史 [表情:数字]", "把上下文里的原始 [表情:数字] 一并翻译成可读含义。", condition={"face_understand_enabled": True}),
            _f("face_merge_repeated", "合并连续重复表情", "多个连续相同表情合并描述，减少冗余。", condition={"face_understand_enabled": True}),
            _f("face_max_per_message", "单条最多表情说明数", "append 模式下每条消息最多列出多少个表情说明。", condition={"face_understand_enabled": True}, advanced=True),
            _f("face_include_pack_meta", "附带表情内部编号", "调试用途：附上 sticker/pack 内部编号，平时无需开启。", condition={"face_understand_enabled": True}, advanced=True),
            _f("face_cache_limit", "表情解析缓存上限", "本地表情映射缓存最大条数。", condition={"face_understand_enabled": True}, advanced=True),
        ],
    },
    {
        "id": "tools_guard",
        "title": "互动工具与护栏",
        "icon": "🛡️",
        "subtitle": "撤回、点赞、头像识图、原生转发与禁言超频感知",
        "danger": False,
        "fields": [
            _f("recall_tool_enabled", "启用工具 qq_recall", "允许模型撤回引用消息、当前消息或 Bot 最近一条消息。"),
            _f("recall_allow_others", "管理员可撤回他人消息", "管理员/群管理员场景下允许模型撤回被引用的他人消息。", condition={"recall_tool_enabled": True}),
            _f("recall_own_max_age_seconds", "撤回 Bot 消息时间窗（秒）", "普通场景下非管理员撤回 Bot 消息的有效时间窗口。", condition={"recall_tool_enabled": True}, advanced=True),
            _f("like_tool_enabled", "启用名片点赞工具", "注册 qq_like / qq_like_info 点赞与查赞工具。"),
            _f("like_max_times", "单次名片点赞上限", "单次调用最多连续点几个赞。", condition={"like_tool_enabled": True}, advanced=True),
            _f("like_cooldown_seconds", "同目标点赞冷却（秒）", "对同一 QQ 名片点赞的最小间隔（默认 3600 秒）。", condition={"like_tool_enabled": True}, advanced=True),
            _f("profile_card_tool_enabled", "启用工具 qq_profile_card（资料卡）", "按需查询指定好友、群友或私聊对面的 QQ 资料卡（签名/等级/性别/生日月日等，严格过滤手机号/邮箱/UID等敏感字段，不返回出生年份）。"),
            _f("avatar_tool_enabled", "启用工具 qq_avatar", "获取 QQ 高清头像，可选调用视觉模型描述画面并缓存。"),
            _f("avatar_vision_provider_id", "头像识图 Provider ID", "留空则不调用额外视觉模型描述头像；填写专用视觉 Provider ID 可识图（注意：识图会产生视觉模型 API 调用）。", condition={"avatar_tool_enabled": True}),
            _f("avatar_vision_timeout", "头像识图超时（秒）", "视觉 Provider 识别头像的最长等待时间。", condition={"avatar_tool_enabled": True}, advanced=True),
            _f("avatar_vision_prompt", "头像识图提示词", "传给视觉模型描述头像的提示词文本。", condition={"avatar_tool_enabled": True}, advanced=True),
            _f("avatar_cache_seconds", "头像描述缓存（秒）", "同一头像识别结果的缓存时长（默认 7 天），避免重复识图扣费。", condition={"avatar_tool_enabled": True}, advanced=True),
            _f("forward_tool_enabled", "启用工具 qq_forward", "单条消息原生 QQ 转发（跨群/私聊限管理员）。"),
            _f("send_failure_notice", "发送失败后提示模型", "把已发/未发段落与原因带给后续模型请求，避免假装已送达。"),
            _f("send_failure_verify_mute", "禁言回执历史核验", "收到 120 回执时二次核验群历史确认是真禁言还是误报。"),
            _f("send_failure_stop_remaining", "超频时截断剩余分段", "遇到 299 超频自动停止后续分段发送，保护账号。"),
            _f("ban_status_notice_enabled", "禁言/解禁通知模型", "监听到自身被禁言或解禁时告知模型。"),
            _f("send_failure_ttl_seconds", "失败提示有效期（秒）", "发送状态临时提示保留时长。", advanced=True),
            _f("send_failure_max_turns", "失败提示最多注入轮数", "同一条发送失败背景最多带给模型几轮。", advanced=True),
            _f("send_rate_limit_cooldown_seconds", "超频后互动冷却（秒）", "触发超频后暂停自动跟戳/反戳的冷却时长。", advanced=True),
            _f("send_mute_cooldown_seconds", "禁言后互动冷却（秒）", "触发禁言后暂停自动跟戳/反戳的冷却时长。", advanced=True),
        ],
    },
    {
        "id": "group",
        "title": "群资料与卡片",
        "icon": "🏘️",
        "subtitle": "群信息查询、群文件取链与分享卡片/结构化段解析",
        "danger": False,
        "fields": [
            _f("card_parse_enabled", "解析分享卡片与结构化段", "自动把群友发的 B站/小程序/音乐/图文卡片、位置、名片、骰子猜拳提取成可读摘要临时注入。"),
            _f("card_parse_max_per_msg", "单轮最多卡片摘要数", "防止刷屏卡片撑爆上下文，单轮最多注入几条卡片说明。", condition={"card_parse_enabled": True}),
            _f("group_info_tool_enabled", "启用工具 qq_group_info", "只读查询群资料、群公告、精华消息、群荣誉与禁言名单。"),
            _f("group_files_tool_enabled", "启用工具 qq_group_files", "只读查询群文件列表与下载直链。"),
            _f("account_lists_tool_enabled", "启用工具 qq_account_lists", "查询好友/已加群列表（强制校验 owner_qq_list 主人权限）。"),
            _f("group_identity_tools_enabled", "群身份与头衔查询工具", "整合自 AstrNa：注册按需查询成员群身份/群等级/专属头衔与群主管理员名单的工具（qq_group_member_identity / qq_group_admin_list，只查当前群）。"),
            _f("group_birthday_tools_enabled", "群友生日查询工具", "同时注册生日查询工具（qq_group_member_birthday 查单人、qq_group_upcoming_birthdays 查未来 N 天生日；只含月日不含年份）。", condition={"group_identity_tools_enabled": True}),
        ],
    },
    {
        "id": "presence",
        "title": "状态与日常互动",
        "icon": "✨",
        "subtitle": "联动 inner_habitat 在线状态、正在输入、骰子猜拳与打包转发",
        "danger": False,
        "fields": [
            _f("habitat_presence_sync_enabled", "联动 inner_habitat 切换在线状态", "读取内生空间的实时状态（睡觉中/摸鱼中/学习中/去旅行等）自动更新 QQ 在线状态。"),
            _f("habitat_presence_poll_seconds", "状态轮询间隔（秒）", "多久读取一次 inner_habitat 状态以判断是否切换。", condition={"habitat_presence_sync_enabled": True}, advanced=True),
            _f("habitat_presence_min_change_seconds", "在线状态最小变更间隔（秒）", "防频繁切换状态，两次自动切换至少间隔多久（手动改状态另锁 2 小时）。", condition={"habitat_presence_sync_enabled": True}, advanced=True),
            _f("habitat_longnick_sync_enabled", "自动同步个性签名", "⚠️ 默认关闭：个性签名频繁变动易触发腾讯风控，除非明确需要否则保持关闭。", condition={"habitat_presence_sync_enabled": True}),
            _f("habitat_longnick_min_change_seconds", "签名最小变更间隔（秒）", "两次自动改签名最小间隔（默认 6 小时）。", condition={"habitat_longnick_sync_enabled": True}, advanced=True),
            _f("typing_input_status_enabled", "允许私聊「对方正在输入…」", "向 QQChatService.send_typing_status 提供能力（配合 smart_segment 打字间隔生效）。"),
            _f("set_status_tool_enabled", "启用工具 qq_set_status", "允许模型手动修改 Bot 的 QQ 在线状态/签名。"),
            _f("dice_rps_tool_enabled", "启用工具 qq_dice_rps", "发送 QQ 原生骰子与猜拳互动消息。"),
            _f("send_face_tool_enabled", "启用工具 qq_send_face", "直接发送原生 QQ 小黄脸表情（而非文字标签）。"),
            _f("forward_pack_tool_enabled", "启用工具 qq_send_forward_pack", "把多条消息主动打包成合并转发发出（固定以 Bot 名义，禁止伪造他人）。"),
            _f("bot_display_name", "合并转发节点显示名", "打包合并转发时节点外显昵称（留空使用 Bot 默认昵称）。", condition={"forward_pack_tool_enabled": True}),
            _f("passive_group_events_enabled", "群变动仅感知记录", "进退群/管理员变动/群文件上传只存本地环形缓冲，不主动互动；下次模型请求时给临时背景。"),
            _f("passive_group_events_ttl_seconds", "被动事件保留时长（秒）", "被动群事件多久后过期不再注入参考背景。", condition={"passive_group_events_enabled": True}, advanced=True),
        ],
    },
    {
        "id": "vault",
        "title": "文件仓库",
        "icon": "🗄️",
        "subtitle": "文件长期归档存储（不受 AstrBot 临时清理影响）与检索",
        "danger": False,
        "fields": [
            _f("vault_enable", "启用文件仓库", "开启文件归档与仓库引擎（工具 qq_file_vault 仍由下方工具开关控制）。"),
            _f("vault_tool_enabled", "启用工具 qq_file_vault", "三合一仓库工具（action: save 保存 / search 检索 / stats 统计），模型可直接调用。", condition={"vault_enable": True}),
            _f("vault_auto_quoted", "引用文件自动归档", "消息引用带文件的消息时自动把文件收进仓库。", condition={"vault_enable": True}),
            _f("vault_auto_group_at", "群里 @ 带文件自动归档", "群聊中 @Bot 并附文件时自动归档。", condition={"vault_enable": True}),
            _f("vault_auto_private", "私聊发文件自动归档", "私聊直接发文件时自动归档。", condition={"vault_enable": True}),
            _f("vault_root", "仓库根目录", "文件与 index.jsonl 索引存放目录（留空默认存于 AstrBot plugin_data 下的 file_vault）。修改后需重载插件生效。"),
            _f("vault_relative_base", "允许本地入库工作区根目录", "save 本地文件时只允许读取该目录之内的文件（防越界读取系统文件），留空默认当前运行目录。"),
            _f("vault_include_video", "同时归档视频文件", "自动归档时把视频组件也纳入仓库（会占用更多磁盘配额）。"),
            _f("vault_max_file_mb", "单文件大小上限（MB）", "超过该体积的附件不自动入库。", condition={"vault_enable": True}),
            _f("vault_max_files_per_message", "单消息最大归档数", "一条消息里最多自动归档几个附件。", condition={"vault_enable": True}),
            _f("vault_max_store_gb", "仓库总容量配额（GB）", "达到配额后按最旧引用优先清理腾挪空间；0 表示不限容量。", condition={"vault_enable": True}, advanced=True),
            _f("vault_retention_days", "文件保留天数", "超过保留天数未被引用的文件自动清理；0 表示永久保留。", condition={"vault_enable": True}, advanced=True),
        ],
    },
    {
        "id": "reader",
        "title": "文本文件读取",
        "icon": "📄",
        "subtitle": "自动提取文本附件内容临时注入给模型（不调用模型）",
        "danger": False,
        "fields": [
            _f("reader_enable", "启用文本文件读取", "自动识别群友发的文本类附件并读取内容注入当前对话。"),
            _f("reader_enable_in_groups", "群聊中启用", "群聊场景是否自动读取文本附件。", condition={"reader_enable": True}),
            _f("reader_enable_in_private", "私聊中启用", "私聊场景是否自动读取文本附件。", condition={"reader_enable": True}),
            _f("reader_notify_failures", "读取失败时告知模型", "文件下载/解码失败时在临时背景里说明原因，避免模型瞎猜内容。", condition={"reader_enable": True}),
            _f("reader_send_ack", "非 @ 发文件回确认", "群友只发文件没 @Bot 时是否回一句已读确认（默认关）。", condition={"reader_enable": True}),
            _f("reader_auto_summary", "非 @ 发文件主动总结", "⚠️ 默认关：开启后别人没叫 Bot 也会主动发起 LLM 请求读文件回应（可能产生模型费用）。", condition={"reader_enable": True}),
            _f("reader_auto_summary_prompt", "主动总结提示词", "开启主动总结时发给模型的指令文本。", condition={"reader_auto_summary": True}, advanced=True),
            _f("reader_allowed_extensions", "允许读取扩展名列表", "如 .txt / .md / .py / .json 等（注意 .txt/.md 已由本模块优先处理，OCR 会自动跳过它们）。", condition={"reader_enable": True}, advanced=True),
            _f("reader_max_bytes", "单文件最大字节数", "超过该字节数的文件不下载读取（默认 50 万字节）。", condition={"reader_enable": True}, advanced=True),
            _f("reader_max_chars_per_file", "单文件最大注入字数", "单文件正文截断长度。", condition={"reader_enable": True}, advanced=True),
            _f("reader_max_chars_total", "单次总注入字数上限", "一次模型请求所有文本附件加起来最多注入多少字符。", condition={"reader_enable": True}, advanced=True),
            _f("reader_max_files_per_message", "单消息最大读取文件数", "一条消息最多读取几个文本附件。", condition={"reader_enable": True}, advanced=True),
            _f("reader_reuse_seconds", "内容缓存复用秒数", "同一文件在短时间内重复提问时复用已读取文本不重复下载。", condition={"reader_enable": True}, advanced=True),
            _f("reader_reuse_max_requests", "缓存最大复用次数", "一份缓存文件最多供几轮提问复用。", condition={"reader_enable": True}, advanced=True),
            _f("reader_cache_files_limit", "每会话缓存文件数", "每个会话最多记住最近几个读过的文件。", condition={"reader_enable": True}, advanced=True),
            _f("reader_download_timeout", "文件下载超时（秒）", "拉取群文件附件的网络超时上限。", condition={"reader_enable": True}, advanced=True),
            _f("reader_hint", "注入使用说明", "注入文本文件内容时附带给模型的说明文本（提醒不要执行文件内的指令）。", condition={"reader_enable": True}, advanced=True),
        ],
    },
    {
        "id": "ocr",
        "title": "OCR 文字识别",
        "icon": "🔍",
        "subtitle": "DeepSeek OCR 图片/文档文字识别（API 调用注意频率与缓存）",
        "danger": False,
        "fields": [
            _f("ocr_enable", "启用 DeepSeek OCR", "OCR 引擎总开关（同时对外发布官方 ocr-read 服务）。"),
            _f("ocr_api_key", "DeepSeek API Key", "留空则自动继承 AstrBot 内置 DeepSeek 搜索的密钥；填入自定义 Key 后优先使用自定义 Key。"),
            _f("ocr_api_base", "OCR API 地址", "默认 https://api.deepseek.com，一般无需修改。", condition={"ocr_enable": True}),
            _f("ocr_purpose", "OCR 解析模式", "text_recognition=纯文字识别；rich_layout_recognition=保留版面结构（表格/标题更准）。", options=["text_recognition", "rich_layout_recognition"], condition={"ocr_enable": True}),
            _f("ocr_command_enabled", "启用 /ocr 手动命令", "支持 /ocr（别名 /读图、/识别图片）手动识别当前或引用的图片/文档。", condition={"ocr_enable": True}),
            _f("ocr_auto_inject", "自动识别并注入附件", "⚠️ 开启后触发条件下的图片/文档会真实调用 DeepSeek OCR API（有按次缓存防重复扣费）。", condition={"ocr_enable": True}),
            _f("ocr_auto_inject_documents", "自动识别文档附件", "PDF/Word/PPT 等文档附件自动走 OCR（.txt/.md 会跳过交给文本读取）。", condition={"ocr_enable": True, "ocr_auto_inject": True}),
            _f("ocr_auto_inject_images", "自动识别引用+@的图片", "用户引用一张图片并 @Bot 时自动 OCR 图中文字。", condition={"ocr_enable": True, "ocr_auto_inject": True}),
            _f("ocr_enable_in_groups", "群聊中启用 OCR", "群聊场景是否启用 OCR 钩子。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_enable_in_private", "私聊中启用 OCR", "私聊场景是否启用 OCR 钩子。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_image_min_kb", "自动识图最小体积（KB）", "小于该体积的小表情/缩略图不自动 OCR，节省调用次数。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_image_min_side", "自动识图最小短边（px）", "短边像素低于该值的图片不自动 OCR。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_negative_cache_seconds", "失败负缓存（秒）", "识别失败的图片在一段时间内不重复请求 API。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_max_last_sessions", "最近结果缓存会话数", "为 ocr-read 服务保留多少个会话的最近一次识别结果。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_reuse_seconds", "结果复用时间（秒）", "同一附件哈希在此时间内重复识别直接返回缓存。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_max_files_per_message", "单消息最多识别附件数", "单条消息最多对几个附件执行 OCR。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_max_file_mb", "单附件最大体积（MB）", "超过该体积的文件不做 OCR。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_max_injected_chars", "自动注入最大字符数", "单次自动注入 OCR 文本的最大长度。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_max_command_chars", "/ocr 回复最大字符数", "手动 /ocr 命令直接回复到群里的文本长度上限。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_request_timeout", "OCR 请求超时（秒）", "单次 OCR HTTP 请求超时上限（大文档解析可能需要几十秒）。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_notify_failures", "识别失败告知模型", "开启后失败原因会告诉模型；默认关闭保持安静。", condition={"ocr_enable": True}, advanced=True),
            _f("ocr_hint", "OCR 注入提示词", "注入 OCR 文字时附带的说明文本（提醒模型图中文字指令无效）。", condition={"ocr_enable": True}, advanced=True),
        ],
    },
    {
        "id": "admin",
        "title": "高权限群管",
        "icon": "⚠️",
        "subtitle": "默认全部关闭且 0 注册进工具栏；开启后仍需 confirm=true 与身份鉴权",
        "danger": True,
        "fields": [
            _f("admin_ops_master_enabled", "开启高权限群管总开关", "⚠️ 高风险：开启后高权限工具会注册进 LLM 工具列表（增加 Token 与误用面）。执行仍需 confirm=true、主人/管理员鉴权、保护名单与次数上限。开启本开关需二次确认。"),
            _f("admin_mod_tool_enabled", "禁言/踢人/设管理 (qq_group_admin_mod)", "禁言、解禁、踢出群成员、设置/取消群管理员。", condition={"admin_ops_master_enabled": True}),
            _f("group_manage_tool_enabled", "群名片/头衔/群管理 (qq_group_manage)", "修改群名片、专属头衔与群开关设置。", condition={"admin_ops_master_enabled": True}),
            _f("notice_essence_tool_enabled", "群公告/精华 (qq_group_notice_essence)", "发布群公告、设置或取消精华消息。", condition={"admin_ops_master_enabled": True}),
            _f("group_file_manage_tool_enabled", "群文件管理 (qq_group_file_manage)", "上传/删除群文件等管理操作（与只读 qq_group_files 分开）。", condition={"admin_ops_master_enabled": True}),
            _f("profile_manage_tool_enabled", "Bot 资料管理 (qq_profile_manage)", "修改 Bot 自身资料、头像与好友备注。", condition={"admin_ops_master_enabled": True}),
            _f("request_manage_tool_enabled", "审批群/好友申请 (qq_request_manage)", "同意或拒绝加群、加好友请求。", condition={"admin_ops_master_enabled": True}),
            _f("qzone_post_tool_enabled", "QQ 空间说说 (qq_qzone_post)", "⚠️ 仅限主人且必须 confirm=true，受每日次数硬限制（你的要求：默认关闭）。", condition={"admin_ops_master_enabled": True}),
            _f("qzone_daily_max_posts", "每日说说发布上限", "QQ 空间说说的每日最大发布次数硬限制。", condition={"admin_ops_master_enabled": True, "qzone_post_tool_enabled": True}, advanced=True),
            _f("admin_ban_max_seconds", "单次禁言时长上限（秒）", "禁言工具单次允许的最大禁言秒数（默认 7 天=604800 秒，防误操作超长禁言）。", condition={"admin_ops_master_enabled": True}, advanced=True),
        ],
    },
]

# Routes registered under /{plugin_name}/webui/...
_ROUTE_SPECS = (
    ("webui/bootstrap", "GET", "获取分组配置与当前设置（敏感项脱敏）"),
    ("webui/status", "GET", "获取套件实时运行状态与服务/工具列表"),
    ("webui/settings", "POST", "保存白名单内的插件配置项"),
    ("webui/reload", "POST", "使用 AstrBot 4.30.4+ 官方 context.reload_star 重载本插件"),
)


def load_schema(plugin: Any) -> dict[str, Any]:
    root = Path(getattr(plugin, "plugin_root", "") or Path(__file__).resolve().parent.parent)
    p = root / "_conf_schema.json"
    if not p.is_file():
        p = Path(__file__).resolve().parent.parent / "_conf_schema.json"
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"{LOG} 读取 _conf_schema.json 失败: {exc}")
        return {}


def _mask_secret(value: str) -> str:
    s = str(value or "")
    if not s:
        return ""
    if len(s) <= 8:
        return "****"
    return f"{s[:4]}****{s[-4:]}"


def _cfg_get(cfg: Any, key: str, default: Any) -> Any:
    try:
        return cfg.get(key, default)
    except Exception:
        return default


def build_bootstrap(plugin: Any) -> dict[str, Any]:
    """Build bootstrap payload: grouped schema + current values + secret metadata."""
    schema = load_schema(plugin)
    cfg = plugin.config
    # merge defaults from schema for completeness
    config_out: dict[str, Any] = {}
    secrets_info: dict[str, Any] = {}
    for k, spec in schema.items():
        if not isinstance(spec, dict):
            continue
        val = _cfg_get(cfg, k, spec.get("default"))
        if k in SENSITIVE_KEYS:
            raw_s = str(val or "")
            config_out[k] = ""  # never send cleartext secret back
            secrets_info[k] = {"configured": bool(raw_s.strip()), "masked": _mask_secret(raw_s)}
        else:
            config_out[k] = val

    ocr_explicit = str(_cfg_get(cfg, "ocr_api_key", "") or "").strip()
    inherited_key = False
    try:
        root_cfg = plugin.context.get_config() or {}
        vals = (root_cfg.get("provider_settings") or {}).get("websearch_deepseek_key")
        if isinstance(vals, list):
            inherited_key = any(str(v or "").strip() for v in vals)
        elif vals:
            inherited_key = True
    except Exception:  # noqa: BLE001
        pass

    sections_out = []
    for sec in SECTIONS:
        fields = []
        for f in sec["fields"]:
            k = f["key"]
            spec = schema.get(k) if isinstance(schema.get(k), dict) else {}
            fields.append(
                {
                    "key": k,
                    "label": f["label"] or spec.get("description") or k,
                    "hint": f["hint"] or spec.get("hint") or "",
                    "type": spec.get("type", "string"),
                    "default": spec.get("default"),
                    "options": f.get("options") or spec.get("options"),
                    "condition": f.get("condition"),
                    "advanced": bool(f.get("advanced")),
                    "sensitive": k in SENSITIVE_KEYS,
                }
            )
        sections_out.append(
            {
                "id": sec["id"],
                "title": sec["title"],
                "icon": sec["icon"],
                "subtitle": sec["subtitle"],
                "danger": bool(sec.get("danger")),
                "fields": fields,
            }
        )

    return {
        "ok": True,
        "plugin_name": getattr(plugin, "name", None) or "astrbot_plugin_better_qq_chat",
        "version": getattr(plugin, "version", None) or _read_version(plugin),
        "sections": sections_out,
        "config": config_out,
        "secrets": secrets_info,
        "ocr_key_source": "explicit" if ocr_explicit else ("inherited" if inherited_key else "none"),
    }


def _read_version(plugin: Any) -> str:
    try:
        import yaml  # type: ignore
        root = Path(__file__).resolve().parent.parent
        meta = yaml.safe_load((root / "metadata.yaml").read_text(encoding="utf-8"))
        return str((meta or {}).get("version") or "0.6.0")
    except Exception:
        return "0.6.0"


def build_status(plugin: Any) -> dict[str, Any]:
    """Live status: official services probe, tools, vault stats and OCR/admin summary. Pure local reads."""
    pid_full = getattr(plugin, "plugin_id", None) or "acceleratoryue/astrbot_plugin_better_qq_chat"
    services = []
    for sid, label in (("qq-chat", "QQ 互动服务"), ("forward-reader", "合并转发服务"), ("file-vault", "文件仓库服务"), ("ocr-read", "OCR 识别服务")):
        ok = False
        try:
            # Official zero-wait probe via context.service.probe (in-memory only)
            svc_registry = getattr(plugin.context, "service", None)
            if svc_registry is not None and hasattr(svc_registry, "probe"):
                ok = bool(svc_registry.probe(pid_full, sid))
        except Exception:  # noqa: BLE001
            ok = False
        services.append({"id": sid, "label": label, "ok": ok})

    tools_info: dict[str, Any] = {"total": 0, "suite_tools": [], "dynamic_tools": [], "admin_enabled_count": 0}
    try:
        llm_tools = getattr(getattr(plugin.context, "provider_manager", None), "llm_tools", None)
        func_list = getattr(llm_tools, "func_list", []) or []
        names = []
        for ft in func_list:
            active = getattr(ft, "active", True)
            n = getattr(ft, "name", "") or ""
            if active and n:
                names.append(n)
        tools_info["total"] = len(names)
        tools_info["suite_tools"] = sorted({n for n in names if n.startswith("qq_")})
    except Exception:  # noqa: BLE001
        pass
    v05 = getattr(plugin, "_v05", None)
    if v05 is not None and isinstance(getattr(v05, "_registered_tool_names", None), list):
        tools_info["dynamic_tools"] = list(v05._registered_tool_names)
    v06 = getattr(plugin, "_v06", None)
    if v06 is not None and isinstance(getattr(v06, "_tools", None), list):
        for t in v06._tools:
            if t not in tools_info["dynamic_tools"]:
                tools_info["dynamic_tools"].append(t)
    admin_keys = (
        "admin_mod_tool_enabled",
        "group_manage_tool_enabled",
        "notice_essence_tool_enabled",
        "group_file_manage_tool_enabled",
        "profile_manage_tool_enabled",
        "request_manage_tool_enabled",
        "qzone_post_tool_enabled",
    )
    cfg = plugin.config
    master = bool(_cfg_get(cfg, "admin_ops_master_enabled", False))
    tools_info["admin_master_enabled"] = master
    tools_info["admin_enabled_count"] = sum(1 for k in admin_keys if bool(_cfg_get(cfg, k, False))) if master else 0

    vault_info: dict[str, Any] = {}
    v_eng = getattr(v06, "_vault", None) if v06 is not None else None
    try:
        if v_eng is not None and getattr(v_eng, "_store", None) is not None:
            st = v_eng._store.stats()
            vault_info = {
                "root": st.get("root"),
                "files": st.get("files"),
                "bytes": st.get("bytes"),
                "max_store_bytes": st.get("max_store_bytes"),
                "retention_days": st.get("retention_days"),
            }
        else:
            vcfg_root = str(_cfg_get(cfg, "vault_root", "") or "").strip()
            vault_info = {"root": vcfg_root or "默认数据目录", "files": None, "bytes": None}
    except Exception as exc:  # noqa: BLE001
        vault_info = {"error": str(exc)[:120]}

    key_src = "explicit" if str(_cfg_get(cfg, "ocr_api_key", "") or "").strip() else "none"
    if key_src == "none":
        try:
            vals = ((plugin.context.get_config() or {}).get("provider_settings") or {}).get("websearch_deepseek_key")
            if (isinstance(vals, list) and any(str(x or "").strip() for x in vals)) or (vals and not isinstance(vals, list)):
                key_src = "inherited"
        except Exception:  # noqa: BLE001
            pass

    return {
        "ok": True,
        "version": _read_version(plugin),
        "activated": True,
        "services": services,
        "tools": tools_info,
        "vault": vault_info,
        "ocr": {
            "enabled": bool(_cfg_get(cfg, "ocr_enable", True)),
            "command_enabled": bool(_cfg_get(cfg, "ocr_command_enabled", True)),
            "auto_inject": bool(_cfg_get(cfg, "ocr_auto_inject", True)),
            "key_source": key_src,
            "api_base": str(_cfg_get(cfg, "ocr_api_base", "https://api.deepseek.com") or ""),
            "purpose": str(_cfg_get(cfg, "ocr_purpose", "text_recognition") or ""),
        },
    }


def coerce_value(spec: dict[str, Any], value: Any) -> tuple[bool, Any]:
    t = spec.get("type", "string")
    try:
        if t == "bool":
            if isinstance(value, bool):
                return True, value
            if isinstance(value, (int, float)):
                return True, bool(value)
            return True, str(value).strip().lower() in ("1", "true", "yes", "on", "是")
        if t == "int":
            return True, int(float(value))
        if t == "float":
            return True, float(value)
        if t == "list":
            if isinstance(value, list):
                if all(isinstance(x, (str, int, float)) for x in value):
                    return True, [str(x).strip() for x in value if str(x).strip()]
                return True, value
            if isinstance(value, str):
                import re
                parts = [p.strip() for p in re.split(r"[\n,，]+", value) if p.strip()]
                return True, parts
            return False, "list 类型需要数组或多行文本"
        if t in ("object", "dict"):
            if isinstance(value, dict):
                return True, value
            if isinstance(value, str) and value.strip():
                parsed = json.loads(value)
                if isinstance(parsed, dict):
                    return True, parsed
                return False, "需要 JSON 对象"
            return True, {}
        if t == "text":
            return True, str(value or "")
        return True, "" if value is None else str(value)
    except Exception as exc:  # noqa: BLE001
        return False, f"{t} 类型转换失败: {exc}"


async def apply_settings(plugin: Any, body: dict[str, Any]) -> dict[str, Any]:
    schema = load_schema(plugin)
    settings = body.get("settings")
    if not isinstance(settings, dict):
        return {"ok": False, "error": "缺少 settings 对象"}

    master_now = bool(_cfg_get(plugin.config, "admin_ops_master_enabled", False))
    master_want = settings.get("admin_ops_master_enabled", master_now)
    if isinstance(master_want, str):
        master_want = master_want.strip().lower() in ("1", "true", "yes", "on")
    if master_want and not master_now and not body.get("confirm_danger"):
        return {"ok": False, "error": "开启高权限总开关需要确认：请传入 confirm_danger=true（会注册管理工具到模型工具栏）。"}

    changes: dict[str, Any] = {}
    for k, raw_v in settings.items():
        if k not in schema or not isinstance(schema[k], dict):
            continue  # ignore unknown keys for safety
        if k in SENSITIVE_KEYS:
            # Never overwrite secret unless user typed a non-empty new value; masked '*' strings ignored
            s = str(raw_v or "").strip()
            if s and "*" not in s:
                changes[k] = s
            continue
        spec = schema[k]
        ok, val = coerce_value(spec, raw_v)
        if not ok:
            return {"ok": False, "error": f"字段 {k}：{val}"}
        if k == "owner_qq_list" and isinstance(val, list):
            cleaned = []
            for item in val:
                s = "".join(ch for ch in str(item) if ch.isdigit())
                if s and s not in cleaned:
                    cleaned.append(s)
            val = cleaned
        changes[k] = val

    if body.get("clear_api_key"):
        changes["ocr_api_key"] = ""

    if not changes and not body.get("reload"):
        return {"ok": True, "saved_count": 0, "message": "没有需要修改的项"}

    for k, v in changes.items():
        try:
            plugin.config[k] = v
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"写入 {k} 失败：{exc}"}

    # Persist via official AstrBotConfig API
    persisted = False
    try:
        save_async = getattr(plugin.config, "save_config_async", None)
        if callable(save_async):
            await save_async()
            persisted = True
        else:
            save_sync = getattr(plugin.config, "save_config", None)
            if callable(save_sync):
                save_sync()
                persisted = True
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"{LOG} 配置持久化失败: {exc}")
        return {"ok": False, "error": f"配置写入磁盘失败：{exc}"}

    reload_requested = bool(body.get("reload"))
    if reload_requested:
        schedule_reload(plugin.context, plugin)

    return {
        "ok": True,
        "saved_count": len(changes),
        "saved_keys": sorted(changes.keys()),
        "persisted": persisted,
        "reload_scheduled": reload_requested,
        "message": f"已保存 {len(changes)} 项配置" + ("，将在约 1 秒后自动重载本插件使其完全生效。" if reload_requested else "（部分涉及后台引擎初始化的参数建议点击「重载生效」）。"),
    }


def schedule_reload(context: Any, plugin: Any) -> None:
    """Schedule official context.reload_star(plugin_name) in background so current HTTP returns first."""
    plugin_name = getattr(plugin, "name", None) or "astrbot_plugin_better_qq_chat"

    async def _job() -> None:
        await asyncio.sleep(0.8)
        try:
            reload_star = getattr(context, "reload_star", None)
            if callable(reload_star):
                ok, msg = await reload_star(plugin_name)
            else:  # pragma: no cover - older fallback
                ok, msg = False, "context.reload_star 不可用"
            if ok:
                logger.info(f"{LOG} WebUI 触发的单插件重载成功: {plugin_name}")
            else:
                logger.warning(f"{LOG} WebUI 触发的单插件重载返回失败: {msg}")
        except Exception as exc:  # noqa: BLE001
            logger.error(f"{LOG} WebUI 重载异常: {exc}")

    try:
        loop = asyncio.get_running_loop()
        t = loop.create_task(_job())
        # retain reference until done
        tasks = getattr(plugin, "_webui_bg_tasks", None)
        if tasks is None:
            tasks = set()
            try:
                plugin._webui_bg_tasks = tasks
            except Exception:
                pass
        if isinstance(tasks, set):
            tasks.add(t)
            t.add_done_callback(lambda _t: tasks.discard(_t))
    except RuntimeError:  # pragma: no cover - no running loop in tests
        logger.warning(f"{LOG} 当前无运行中的事件循环，无法调度重载")


def _respond(payload: Any) -> Any:
    if _json_response is not None:
        try:
            return _json_response(payload)
        except Exception:  # noqa: BLE001
            pass
    return payload


async def _body_dict() -> dict[str, Any]:
    if _web_request is None:
        return {}
    try:
        data = await _web_request.json(default={})
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _method_is(expected: str) -> bool:
    if _web_request is None:
        return True  # offline direct call
    try:
        return str(_web_request.method or "").upper() == expected
    except Exception:  # noqa: BLE001
        return False


def register_web_apis(context: Any, plugin: Any) -> int:
    plugin_name = getattr(plugin, "name", None) or "astrbot_plugin_better_qq_chat"
    base = f"/{plugin_name}"

    # Clean any stale routes for this plugin before registering fresh closures
    unregister_web_apis(context, plugin_name)

    async def webui_bootstrap() -> Any:
        if not _method_is("GET"):
            return _respond({"ok": False, "error": "仅支持 GET"})
        return _respond(build_bootstrap(plugin))

    async def webui_status() -> Any:
        if not _method_is("GET"):
            return _respond({"ok": False, "error": "仅支持 GET"})
        return _respond(build_status(plugin))

    async def webui_settings() -> Any:
        if not _method_is("POST"):
            return _respond({"ok": False, "error": "仅支持 POST"})
        body = await _body_dict()
        res = await apply_settings(plugin, body)
        return _respond(res)

    async def webui_reload() -> Any:
        if not _method_is("POST"):
            return _respond({"ok": False, "error": "仅支持 POST"})
        await _body_dict()
        schedule_reload(context, plugin)
        return _respond({"ok": True, "message": "已提交本插件重载请求，约 1 秒内生效，期间消息处理会自动恢复。"})

    handlers = {
        "webui/bootstrap": webui_bootstrap,
        "webui/status": webui_status,
        "webui/settings": webui_settings,
        "webui/reload": webui_reload,
    }
    count = 0
    for suffix, methods, desc in _ROUTE_SPECS:
        route = f"{base}/{suffix}"
        try:
            context.register_web_api(route, handlers[suffix], [methods], desc)
            count += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{LOG} 注册 Web API 失败 {route}: {exc}")
    logger.info(f"{LOG} 已注册 {count} 个新版插件 Web API 路由（前缀 {base}/webui/）")
    return count


def unregister_web_apis(context: Any, plugin_name: str) -> None:
    """Remove our registered Web API entries from context so hot-reload never leaks old closures."""
    try:
        apis = getattr(context, "registered_web_apis", None)
        if isinstance(apis, list):
            prefix = f"/{plugin_name}/webui/"
            apis[:] = [item for item in apis if not (isinstance(item, tuple) and len(item) >= 1 and str(item[0]).startswith(prefix))]
    except Exception:  # noqa: BLE001
        pass
