## 0.7.4 (2026-12-28) — 回复契约下不重复叠加主动提示

- 当门控 Planner 已注入触发目标与上下文（`reply_context_injected=True` 或 `reply_turn_mode` 为门控放行模式）时，`active_reply_hint` 不再额外往 `system_prompt` 追加 `ACTIVE_REPLY_HINT` 通用主动提示，消除两套主动提示打架。
- 戳一戳（`poke_wake_hint`）与普通主动回复提示逻辑保持兼容。

## 0.7.3 (2026-12-28)

文档与开源打包清理（无功能性变更）：

- 全面重写 `README.md`：清理多版本堆叠的更新块与重复标题，按最新 v0.7 系列功能重组为概览、工具总表（默认 22 个 + 高权限 7 个）、指令表、11 组配置与 WebUI 说明、4 个官方服务、安全设计与目录结构；版本与兼容性说明修正为真实值。
- 开源默认配置去个人化修正：`_conf_schema.json` 中 `avatar_vision_provider_id` 默认值改为空字符串（默认只返回头像链接、不调用额外视觉模型；已安装用户原有配置中的值不受影响）。
- 修复 `scripts/package_plugin.py` 打包结构：zip 内现在带顶层目录 `astrbot_plugin_better_qq_chat/`（此前文件平铺在 zip 根目录，不符合官方上传 zip 目录规范），并补充排除 `docs/`、`.ruff_cache/`。

## 0.7.2 (2026-12-28)

新增 QQ 资料卡查询工具 `qq_profile_card`（支持指定好友、群友、陌生人及私聊对面）。

### 新增 `core/profile_card.py`
- 工具 `qq_profile_card`（参数 `user`）支持：
  - `sender`（默认：当前发言人；**私聊环境下即为聊天对面 QQ**）、`self`（Bot 自己）、`quoted_sender`（引用消息作者）、`at` 或 `at:N`（被 @ 的人）、直接 QQ 号；
  - 额外支持直接输入**昵称、群名片或好友备注关键词**（自动在当前群成员与好友列表中匹配，好友列表带 120 秒内存缓存；重名时返回候选列表提示补充 QQ 号）。
- 通过 OneBot `get_stranger_info` 查询，**不要求目标必须在群里、也不要求对方是好友**，群聊和私聊环境均可用。
- 返回字段（白名单组装）：QQ 号、昵称、好友备注（若有）、个性签名、QQ 等级、年龄、性别（男/女/保密）、生日月日（只月日不含年份）、会员标识与等级、QID、注册年月。
- 隐私与安全：严格过滤手机号、邮箱、内部 UID、注册登录天数（协议端已失效）、生日年份等敏感或无效字段；参数异常/重名/网络失败均优雅返回可读提示。
- 配置开关 `profile_card_tool_enabled`（默认开启），已同步加入 WebUI「互动工具与护栏」分组与原生配置页；在 `initialize()` 注册、`terminate()` 完整注销。

## 0.7.1 (2026-12-28)

整合 AstrNa 的「提供群身份查询工具」功能到套件（并将 AstrNa 侧对应开关关闭，避免重复注册）。

### 新增功能（`core/group_identity.py`）
- 提供 4 个按需查询当前群成员信息的工具（统一采用套件 `qq_` 命名风格）：
  - `qq_group_member_identity`：查询某个成员的群身份（群主/管理员/成员）、群等级、专属头衔、群名片与账号昵称；`target` 支持 QQ 号、`@` 文本、群昵称或账号昵称（留空查本轮发言人），支持精确/模糊匹配与重名候选返回。
  - `qq_group_admin_list`：查询当前群的群主与管理员名单（`scope` 可选 `all` / `owner` / `admin`）。
  - `qq_group_member_birthday`：查询某成员生日月日（**只含月和日，不含年份**，保护隐私）。
  - `qq_group_upcoming_birthdays`：查询未来 N 天过生日的群友（`days` 默认 7，范围 1~366，并发上限 5）。
- 仅支持当前群会话（aiocqhttp / OneBot v11），不做跨群查询；昵称内容做控制字符清洗，昵称解析支持 `@` 引用提取 QQ 号。
- 新增配置开关（均默认开启，已同步加入 WebUI「群资料与卡片」分组与原生配置 `condition` 显隐）：
  - `group_identity_tools_enabled`：身份/头衔/等级与群主管理员查询工具开关；
  - `group_birthday_tools_enabled`：生日查询工具子开关（关闭时仍保留身份查询，仅不注册两个生日工具）。
- 工具在插件 `initialize()` 按开关注册，在 `terminate()` 完整注销，热重载无残留。

## 0.7.0 (2026-12-28)

整理插件配置界面，并按 AstrBot 4.30 新版标准新增官方插件 WebUI「套件配置与状态中心」（`plugin_page` 视图）。

### 1. 原生配置项界面整理（`_conf_schema.json`）
- **保持全部 153 个配置键名、类型与默认值不变**，不影响任何现有配置读取。
- 按功能逻辑重新排列字段顺序（基础与权限 → 合并转发 → 戳一戳 → 表情理解 → 互动护栏 → 群资料卡片 → 状态互动 → 文件仓库 → 文本读取 → OCR → 高权限群管）。
- 增加 `condition` 条件显隐：未开启父功能时隐藏对应子选项（例如高权限总开关关闭时隐藏全部高权限子项，OCR 自动注入关闭时隐藏细分项）；高级/冷僻参数标记 `collapsed: true` 折叠收纳；为有固定取值的选项补充 `options` 下拉与更清晰的 `hint` 说明。

### 2. 新版标准 WebUI「套件配置与状态中心」
- **视图声明**：`metadata.yaml` 新增 `views`（`name: suite`、`target: plugin_page`），入口文件 `views/suite/index.html`，满足官方 `ViewSpec` 校验（独立页面不声明聊天交互 `actions`）。
- **官方桥接通信**：前端通过官方注入的桥接 SDK `window.AstrBotPluginPage`（`ready()` / `apiGet` / `apiPost`）通信，由宿主代签鉴权，无需页面自行处理 Token；样式绑定 `--astrbot-color-*` 主题变量并跟随 `onContext` 自动适配明暗模式。
- **后端 Web API**：通过 `context.register_web_api` 挂载于插件路由前缀下（`webui/bootstrap`、`webui/status`、`webui/settings`、`webui/reload`）；插件 `terminate()` 主动注销这些路由，热重载不会残留旧实例闭包。
- **功能特性**：
  - 左侧 11 个分组导航 + 跨分组关键词搜索；条件联动实时显隐；每组高级参数独立折叠；未保存修改计数与边框高亮；
  - 运行概览页实时展示 4 个官方插件服务在线状态、LLM 工具与套件工具清单、文件仓库容量/目录、OCR 密钥来源，以及高权限工具开启警示；
  - **密钥安全**：`ocr_api_key` 永不明文回传，只显示脱敏掩码，支持「输入新 Key 覆盖」或「清空自定义」；
  - **安全写入**：仅接受 `_conf_schema.json` 白名单键，进行类型转换与 `owner_qq_list` 数字清洗；开启高权限总开关强制二次确认；
  - **一键重载生效**：通过 AstrBot 4.30.4+ 官方 `context.reload_star()` 延迟异步重载本插件（保证保存响应先返回）。

## 0.6.0 (2026-12-27)

「QQ 交互与信息套件」第二步整合：并入文件仓库（file_vault）、文本文件读取（text_file_reader）与 DeepSeek OCR（deepseek_ocr），三个独立轻量插件的能力统一收进套件。

### 1. 文件仓库并入（`core/vault_module.py` + `core/vault_storage.py`）
- 保留原有自动归档策略（引用附件、群聊/私聊被 @ 文件、工作区路径白名单与下载安全校验）、外部 `index.jsonl` 索引兼容、保留期清理与配额清理；
- 工具整合：原 3 个工具 `vault_save` / `vault_search` / `vault_stats` 合并为一个动态工具 **`qq_file_vault`**（`action: save | search | stats`），开关 `vault_tool_enabled`（默认开启）；
- 配置前缀：`vault_*`（如 `vault_root`、`vault_enable`、`vault_max_file_mb`）。开源默认路径去个人化（留空时默认存到 AstrBot 插件数据目录下的 `file_vault`），本机旧配置中的 `vault_root` 会自动迁移保留。

### 2. 文本文件读取并入（`core/text_reader_module.py`）
- 原 `on_message` 预读缓存 + `on_llm_request` 文本附件内容注入逻辑原样内置（支持 `.txt/.md` 等扩展名、编码自动识别、大小与字数上限、引用文件标注来源、防指令注入提示）；
- 配置前缀：`reader_*`（如 `reader_enable`、`reader_enable_in_groups`、`reader_max_chars_total`）；纯提示词注入，不新增任何 LLM 工具。

### 3. DeepSeek OCR 并入（`core/ocr_module.py`）
- 原 OCR 识别、文档/图片选择、尺寸过滤、SHA256 正缓存与负缓存、上下文临时注入、`/ocr` 指令全部原样内置（保留 `SKIP_EXTENSIONS` 纯文本格式交给文本读取模块，职责互补不重叠）；
- 配置前缀：`ocr_*`（如 `ocr_api_key`、`ocr_api_base`、`ocr_enable`、`ocr_auto_inject`）；密钥默认留空时可继续复用 AstrBot 内置 DeepSeek 配置；
- 不新增任何 LLM 工具；继续提供 `/ocr`（别名 `/读图`、`/识别图片`）手动命令与官方服务。

### 4. 官方插件服务扩展与配置无缝迁移
- 通过官方 `context.service` 同时发布 4 个服务：`qq-chat`、`forward-reader`、**`file-vault`**（`search`/`stats`）、**`ocr-read`**（`last_ocr`/`recognize_file`），协议方法签名与旧独立插件完全兼容。
- 首次启动自动执行一次性旧配置迁移（`migrate_legacy_configs`）：从 `data/config/` 下原三个插件的 JSON 配置中读取 `api_key`、`vault_root`、`relative_base`、各类开关与上限，按前缀映射写入套件配置并持久化（不覆盖套件中已显式修改的非空值）。外部文件存储目录 `file_vault` 中的全部文件与 `index.jsonl` 原封不动保留。
- 全部引擎的 `terminate()` 安全清理后台任务，不会将 `CancelledError` 外泄阻断热重载。

## 0.5.0 (2026-12-27)

升级方向：在原有 QQ 表情/戳一戳/贴表情/撤回/头像/点赞/单条转发能力之上，加入「群资料与卡片信息获取 + 在线状态/打字状态/日常互动 + 高权限群管（默认全关）+ 合并转发阅读」四大能力，逐步整合为零散插件收敛的 QQ 交互与信息套件。

### 1. 合并转发阅读正式并入（吸收自 `astrbot_plugin_forward_reader`）
- 核心解析子包内置于 `core/forward_reader/`（节点/内联嵌套/图片/表情/卡片文字化/防闭合标签注入/LRU 缓存与 single-flight/超时降级），由本插件通过官方 `context.service` 直接发布 **`forward-reader`** 服务（接口签名与旧独立插件完全一致）。
- 自动注入主模型请求：支持顶层直接合并转发（含「纯合并转发 + @」空文本被内核丢弃的抢救）、被引用合并转发展开、与内核 `<Quoted Message>` 去重；默认附带最多 **3 张压缩图**（`fwd_include_images` 开关与 `fwd_max_images` 数量可配）。
- 动态工具 **`qq_read_forward`**（分页读取合并转发原文，替代原 `view_forward_record` 名称以统一套件命名）与指令 **`/查看转发`**（别名 `/看转发`，纯文字输出不调用任何模型）。

### 2. 第一梯队：群资料、文件与分享卡片解析（默认开启，只读）
- `core/cards.py`：解析入站 JSON 小程序/B站/图文/音乐卡、XML、位置、名片、骰子、猜拳段，剥离 token/preview 等追踪与敏感参数，使用 `TextPart.mark_as_temp()` 临时注入 `<shared_card_note>`，**不写入会话历史**；与合并转发包内卡片严格分工（包内卡片只在合并转发块内渲染，外层不重复注入）。
- 新增 3 个合并只读工具（支持跨群严格限主人 QQ）：
  - `qq_group_info`（群资料/公告/精华/荣誉/禁言名单/剩余 @全体 次数）；
  - `qq_group_files`（群文件根目录、子文件夹、临时下载直链）；
  - `qq_account_lists`（好友列表、已加群列表，仅限主人 QQ）。

### 3. 第二梯队：状态、打字与互动（默认开启，带节流护栏）
- `core/presence.py`：通过官方 `HabitatStateService` 零等待读取 `inner_habitat` 状态，纯本地映射 QQ 在线状态（睡觉中/离开/被掏空/去旅行/学习中/摸鱼中），后台定时同步，切换间隔 ≥10 分钟；手动设置后锁定自动联动 2 小时。个性签名自动同步默认关闭（防风控，签名用本地模板拼接不调模型）。
- 新增工具：`qq_set_status`（管理员/主人）、`qq_dice_rps`（骰子/猜拳，3 秒冷却）、`qq_send_face`（发送原生 QQ 小黄脸）、`qq_send_forward_pack`（打包 2–20 段内容发合并转发，**固定以 Bot 自己的 QQ 署名禁止伪造他人**，图片限 AstrBot 安全目录）。
- `QQChatService` 新增 `send_typing_status(user_id, event_type=1)`：5 秒节流发送私聊「对方正在输入…」，供 `smart_segment`（0.4.2+）在打字间隔期间联动调用。
- `core/passive_log.py`：进退群/管理变动/文件上传与加群申请仅记录到环形缓冲（**绝不调用 `event.send`、绝不触发 LLM 或欢迎语**），仅在后续真实触发模型请求时用 `mark_as_temp()` 提供简短知情背景。

### 4. 第三梯队：高权限管理操作（代码上线但全部默认关闭）
- 总开关 `admin_ops_master_enabled` 默认 `false`，7 个子开关默认全部 `false`（含 `qq_qzone_post` QQ 空间说说）。
- **关闭态完全不调用 `add_llm_tools` 注册（0 工具栏 Token 消耗、模型不可见）**；开启后仍需运行期鉴权（高危仅限主人 QQ）+ 危险操作 `confirm=true` 二次确认 + 保护名单（禁止对主人/Bot 自身禁言踢人）+ `audit.log` 全量审计 + 每日次数限制（说说默认每日最多 2 条）。
- 所有动态工具在 `terminate()` 中通过 `unregister_llm_tool` 完整清理，重载零残留。

### 5. 兼容与安全
- `astrbot_version` 更新为 `>=4.30.4,<5`（官方 `context.service` 服务提供与协作要求），仓库配置默认值完全去个人化（`owner_qq_list` 默认 `[]`）；运行配置需在 `owner_qq_list` 中配置主人 QQ 以启用主人专属操作。
- 新增 `tests/test_v05_suite.py` 专项测试，全量离线测试通过，未调用任何模型 API。

# Changelog

## 0.4.0 (2026-12-26)

内置收录原 `astrbot_plugin_qq_face_to_text`（本地魔改版）功能并做全面增强：**启用本版本后请停用原 `qq_face_to_text` 插件**，避免重复处理。

- **新增 QQ 表情文字理解**（新增 `core/faces.py` 与钩子 `cache_face_descriptions`、`inject_face_understanding`，默认开启）：
  - **原位标注**：默认从 OneBot `raw.message` 按真实顺序重建文本，把小黄脸嵌入到它在句子里的实际位置（如 `今天真[表情:可怜]开心`），解决 AstrBot `aiocqhttp` `message_str` 丢弃 `Face` 段导致位置信息丢失的问题；纯表情消息也能得到非空文本；
  - **不改事件消息链**：只修改本次 `ProviderRequest` 副本，`debounce`、`context_aware`、`LivingMemory`、`LivingArchive`、`meme_manager` 等插件看到的组件链与原始文本完全不变；
  - **临时块不落历史**：`append` 模式或 `req.prompt` 被其他插件改写时回退为附加 `TextPart(...).mark_as_temp()` 临时摘要，不再像原插件那样把未标 `_no_save` 的“当前消息里的QQ表情”持久化到会话数据库；
  - **历史/引用/多模态全量翻译**：`translate_history` 在当前消息没有表情时也会执行；覆盖 `system_prompt`、`contexts`（字符串与多模态 text 块）、`<Quoted Message>` 引用块中，以及 `context_aware`（priority `-10`）刚注入文本中的 `[表情:数字]`（钩子 priority 设为 `-120`），复制后替换不改动共享历史；
  - **表情表补全与修正**：对齐 NapCat `QSid` 表扩充至 **329** 项（补全 422–484 共 36 个缺失表情），修正 `179` 误标为“总督”为“狗头”，保留 `raw.faceText` 优先；
  - **修正 `mface` 解析**：按 NapCat 真实字段 `summary` / `emoji_package_id` / `emoji_id` 解析商城动态贴纸，默认不再附加无意义的 `pack=... sticker=...` 参数尾巴；
  - **缓存与防刷屏**：LRU 缓存键改为 `平台:机器人QQ:message_id`（防跨机器人/跨群碰撞，供 `debounce` 无 `raw_message` 假事件找回表情）；连续 ≥3 个相同表情自动合并为“名字×N”；
  - **新增 7 项配置**：`face_understand_enabled`、`face_inject_mode`、`face_translate_history`、`face_merge_repeated`、`face_max_per_message`、`face_include_pack_meta`、`face_cache_limit`；
  - 新增 `tests/test_faces.py` 10 项离线单测（覆盖原位位置、纯表情、合并/截断、`_no_save`、prompt 被改写回退、LRU 与跨机器人隔离、历史与引用翻译不改共享对象），全部 65 项测试通过。

## 0.3.0 (2026-12-25)

大版本升级：重做发送状态感知、修复冷却与配置作用域旧 bug、新增名片点赞/查赞、表情明细查询、Bot 被贴表情感知与 QQ 原生转发四个能力，并逐一完善所有 LLM 工具契约。

### 新增（4 项互动能力）
- **`qq_like` / `qq_like_info`**：给 QQ 用户名片点赞（`send_like`，支持 `times` 与防刷冷却）与只读查询名片总赞数/今日新增赞（`get_profile_like`，支持 `user="self"` 查自己）；不能给自己点赞，配置 `like_tool_enabled`、`like_max_times`、`like_cooldown_seconds`；
- **`qq_emoji_likes`**：只读查询一条消息的表情回应。`emoji` 留空时返回全量表情汇总数量（`get_msg`），填表情名/ID 时返回贴该表情的昵称名单（`get_emoji_likes`）；配置 `emoji_likes_tool_enabled`；
- **Bot 被贴表情感知**：在 `on_notice` 中独立记录别人给 Bot 自己消息贴的表情（不受自动跟贴开关影响；带 `get_msg` 结果缓存与群级最小查询间隔，忽略取消表情并去重），在下一次模型请求时通过 `mark_as_temp()` 一次性附带昵称、表情名与原话片段，不要求专门回复；配置 `reaction_received_notice_enabled` 等；
- **`qq_forward`**：调用 QQ 原生转发（`forward_group_single_msg` / `forward_friend_single_msg`）原样转发单条消息，保留原图、动图与表情。转发到当前群不限用户；跨群或私聊仅限 AstrBot 管理员；对消息不在本地缓存导致失败有专门说明；配置 `forward_tool_enabled`。

### 发送感知重做（超频/禁言/超时/断线）
- **299 超频精确识别**：直接解析报错 `errMsg` 中的“每分钟只能发 5/10 条消息”，把真实上限告诉模型；
- **截断撞墙分段**：主回复某段遇到 `299` 或 `120` 时清空 `result.chain` 剩余未发分段，阻止 AstrBot 每 5 秒继续撞墙延长超频窗口（`send_failure_stop_remaining` 可关）；
- **只统计本轮回复**：按本轮回复纯文本匹配段落，忽略其他插件发送的合并转发（`Node`/`Nodes`）、文件、音视频或独立附加文案失败，修复旧版失败计数滚雪球到几十次的问题；
- **区分部分已发/全未发**：分别告知“前 N 段已送达 + 最后发出的片段 + 未发出的片段原文”或“全部未发 + 原文片段”；
- **多轮淡出不丢失**：用 `TextPart(...).mark_as_temp()` 附加到本轮 `extra_user_content_parts`（不写长期历史、不污染后续轮次），默认在 TTL 内最多注入 3 轮，并明确说明“对话历史里有文本不代表对方收到”（`send_failure_max_turns`）；
- **120 回执误报核验**：默认在 `after_message_sent` 轻量查询最近群历史（3 秒超时），若内容实际已出现在群里则判定回执误报并提示模型“不要重复发送”（`send_failure_verify_mute` 可关）；
- **区分超时与断线**：`timeout` 提示可能已收到不要盲目重发；`ApiNotAvailable` / `-10003` 明确是机器人连接/登录状态问题，不是对方无视；
- **限流冷却联动**：299 后暂停本群自动跟戳、自动反戳与 `qq_poke`（`send_rate_limit_cooldown_seconds` 默认 60 秒）；120 后暂停自动互动（`send_mute_cooldown_seconds` 默认 600 秒）；
- **禁言/解禁 notice**：`on_notice` 新增 `group_ban` 处理，记录冷却并下次告诉模型“刚被禁言/已解禁”（`ban_status_notice_enabled`）。

### 修复与旧能力优化
- **修复冷却秒数被钳成 1 秒的隐藏 bug**：旧版用概率函数 `as_float`（上限钳制为 1）读取 `follow_poke_cooldown` / `poke_back_cooldown` / `reaction_follow_cooldown`，导致 30 秒冷却实际只有 1 秒；已改为独立秒数解析且每次处理事件实时读取（改配置立即生效）；
- **配置范围解耦**：`follow_poke_groups` 白名单不再误伤被戳反戳与自动跟贴，仅作用于自动跟戳；
- **`qq_react` 大幅增强**：表情表补充经 QQNT `QSid` 核对的常用表情（`doge` 狗头 179、斜眼笑 178、吃瓜 271、比心 319、贴贴 350 等共 36 个规范英文名），支持中文名与别名；`message` 默认改为 `auto`（有引用贴引用、无引用贴当前）；`WAKE_HINT` 改为文字/`qq_react`/`qq_poke` 任选，不再只推戳一戳；
- **`qq_recall` 支持 `last` 与 `current`**：支持撤回 Bot 最近发出的一条消息（解决“撤回你刚才那句”总因无引用被拒的问题），并对非管理员撤回 Bot 消息增加时间窗保护（`recall_own_max_age_seconds` 默认 300 秒）；新增工具契约明确的 `current`；
- **`qq_poke` 细节**：回退 `send_poke` 只在非超频/禁言/超时/断线时发生；同目标防连戳间隔 `poke_tool_target_cooldown`（默认 8 秒）；成功返回文案不再带 QQ 号避免模型念号，工具错误返回中文摘要；
- **`qq_avatar`**：增加识图本地缓存（`avatar_cache_seconds` 默认 7 天）与 `refresh` 参数；`send_to_chat` 失败在返回文本中明确告知模型图片没发出去；
- **`_last_poked` 私聊隔离**：私聊按 `private:<QQ>` 存时间戳，不再多人共用一个键；
- **唤醒提示**：`WAKE_HINT` 提示文字、`qq_react`、`qq_poke` 三者任选、不必每次都用工具。

### 发版与合规修复（解决市场审核拦截）
- `service_compat.py` 移除 `import logging` / `logging.getLogger("astrbot")`，统一改为 `from astrbot.api import logger`（这是 0.2.1 未通过 AstrBot 市场静态审核的原因）；
- 从 git 仓库移除误提交的 `data/cmd_config.json` 与 `data/t2i_templates/`（纯本地测试生成的默认配置），`.gitignore` 增加 `/data/`；发布 zip 统一使用 `scripts/package_plugin.py` 打包（自动排除 `data/` 与 `tests/`）；
- 补回并扩充离线单元测试（覆盖发送感知、新工具与被贴表情感知、旧能力修正，共 55 项测试全部通过）；
- `README.md` 增加完整的 8 个工具契约表（参数、默认值、权限/冷却限制、返回值与模型接话要求）及同步配置表。

## 0.2.1 (2026-12-17)

- 适配 AstrBot 4.30.5 官方插件间服务（`context.service`）：发布 `qq-chat` 服务（`is_poke_back_enabled` / `last_poked_at`）并附带类型存根；
- 挂载 `@requires_services` 组件消费 `木有知/astrbot_plugin_poke_to_llm:poke-responder`，在 `only_if_no_llm_poke` 模式下优先走官方服务检测（旧环境兜底 `get_registered_star`）；
- `_conf_schema.json` 为 `avatar_vision_provider_id` 增加 `select_provider` 模型选择器。

## 0.2.0

- 新增发送失败回执：在 `on_decorating_result` 包装 `event.send`，捕获最终回复的发送异常，并在下一轮 `on_llm_request` 告诉模型“对方没有收到”，避免模型把没发出去的话当成已经说过；
- 异常摘要识别 `result 120`（被禁言）、`result 299`（本群发言超频，QQ 限制常见为每分钟 5 或 10 条）、`result 34`（消息超长）、`result 110`（已被移出群）、`-10003`（登录状态失效）、超时与 `retcode 1200`；
- 新增 `send_failure_notice`、`send_failure_ttl_seconds` 配置；
- 不改变原发送流程，发送异常仍按 AstrBot 原流程抛出并记录日志。

## 0.1.5

- 合并表情回应与戳一戳 notice 入口，统一使用 `ALL` 监听，避免 AstrBot 升级或重启后 notice 被归类为 `OTHER_MESSAGE` 时 `GROUP_MESSAGE` 监听静默失效；
- 表情回应不再依赖单独的 `GROUP_MESSAGE` handler。

## 0.1.4

- 修复 `resolve_user` 的 `at` 解析：群聊消息同时 @Bot 和 @目标时，默认跳过 Bot，`at` 解析到目标群成员而不是 Bot 自己；
- `qq_avatar` 改为“头像 URL + 头像画面识别”：内部调用配置的独立视觉 Provider（默认 `deepseek`）描述头像，再返回给主聊天模型；
- 新增 `avatar_vision_provider_id`、`avatar_vision_timeout`、`avatar_vision_prompt` 配置；留空 `avatar_vision_provider_id` 可退回只返回 URL；
- 新增头像意图提示：用户问被 @ 群成员头像时，引导模型调用 `qq_avatar`，不要拿群聊图片代替头像；
- 头像识图失败时仍返回头像链接，不阻断工具调用。

## 0.1.3

- 新增“被戳反戳”：Bot 被戳时按概率反戳发起者，支持群聊/私聊、概率、冷却和黑白名单；
- 新增 `poke_back_mode`：`coexist` 与 `poke_to_llm` 的文本响应共存，`only_if_no_llm_poke` 在检测到对方启用时只记录不反戳，避免双重响应；
- 新增 `poke_back_enabled`、`poke_back_probability`、`poke_back_cooldown`、`poke_back_allow_private` 配置；
- 反戳成功/跳过/失败写入审计日志。

## 0.1.2

- 修复群表情回应只响应管理员账号的问题：表情 notice 改为独立 `GROUP_MESSAGE` 监听，避免混在通用 notice 入口里被过滤；
- 反应归属使用 AstrBot 事件提供的 bot `self_id`，不再直接信任部分适配器可能不含 `self_id` 的 raw 字段，避免把用户反应误判为 bot 自己的反应；
- 新增 `reaction_seen` 审计记录（群、用户、消息 ID），便于核对非管理员反应是否上报；
- 保持原有跟贴概率、冷却、去重行为不变。

## 0.1.1

- 主动回复轮次支持本插件互动提示（`active_reply_hint_enabled`）；
- 主动回复可提示模型考虑 `qq_poke` / `qq_react`，但不自动执行；
- 修正与 `poke_to_llm` 共存说明。

## 0.1.0

- 首个版本；
- `qq_poke`、`qq_react`、`qq_recall`、`qq_avatar` 四个 LLM 工具；
- 被唤醒提示；
- 别人戳别人时低概率跟戳（默认 15% / 30 秒冷却）；
- 被戳只记录；
- 被引用的消息撤回；
- QQ 头像获取；
- aiocqhttp 平台适配。
