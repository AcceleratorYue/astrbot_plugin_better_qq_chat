- 资料卡与身份查询：`qq_profile_card`（查指定好友、群友、陌生人或私聊对面的 QQ 资料卡：签名/等级/性别/生日月日等，过滤敏感字段），以及群成员身份/头衔/生日工具 `qq_group_member_identity` / `qq_group_admin_list` / `qq_group_member_birthday` / `qq_group_upcoming_birthdays`。

- 群资料与成员查询：`qq_group_info` / `qq_group_files` / `qq_account_lists`，以及按需查询成员身份/头衔/等级/生日工具 `qq_group_member_identity` / `qq_group_admin_list` / `qq_group_member_birthday` / `qq_group_upcoming_birthdays`（整合自 AstrNa）。

> **v0.7.0 WebUI**：支持 AstrBot 4.30+ 新版插件页面「套件配置与状态中心」（在 WebUI 插件管理列表中点击本插件的页面入口即可打开），按 11 个模块分组管理配置、查看服务与工具实时状态；原生配置项也补充了条件显隐与高级折叠。

# 更好的 QQ 聊天交互（QQ 交互与信息套件）

> **v0.5.0 更新**：本插件已升级为集「QQ 表情理解、戳一戳/贴表情/撤回/头像/点赞/转发」「合并转发阅读（内置吸收原 forward_reader）」「群资料/群文件/好友群列表与分享卡片解析」「在线状态/输入状态/骰子小黄脸/打包合并转发」「高权限群管操作（默认全关）」于一体的 QQ 交互与信息套件。

- 合并转发阅读：自动展开直接发送或被引用的合并转发（默认附 3 张压缩图可配），支持 `/查看转发` 指令与工具 `qq_read_forward`；通过官方 `context.service` 提供 `forward-reader` 服务（已接入消息发送门控、LivingArchive 等插件）。
- 新增只读查询工具：`qq_group_info`、`qq_group_files`、`qq_account_lists`（跨群/好友列表仅限主人 `owner_qq_list`）。
- 新增互动工具：`qq_set_status`、`qq_dice_rps`、`qq_send_face`、`qq_send_forward_pack`。
- 高权限工具 `qq_group_admin_mod` 等 7 个默认**全部关闭**，关闭时不注册进模型工具列表（零 Token 占用），需要时必须显式开启并在运行配置 `owner_qq_list` 中设置主人 QQ。

> **v0.6.0 更新（第二步整合）**：文件仓库（`qq_file_vault` 三合一工具）、文本文件读取（自动注入）与 DeepSeek OCR（`/ocr` 命令与自动识别注入）现已内置进本套件，通过官方服务 `file-vault` 与 `ocr-read` 对外提供接口。首次启动会自动从旧独立插件配置文件迁移密钥与存储目录等设置，外部已归档文件不受影响。


---

![logo](logo.png)

# 更好的QQ聊天交互 · `astrbot_plugin_better_qq_chat`

> AstrBot 插件 · 版本 `0.4.0` · 作者 AcceleratorYue · MIT License  
> 仓库：<https://github.com/AcceleratorYue/astrbot_plugin_better_qq_chat>  
> 兼容：AstrBot `>=4.24,<5`（4.30.4+ 自动使用官方插件服务与 Provider 选择器），平台 `aiocqhttp`

给 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 的 QQ Bot 增加更自然的 QQ 互动能力、**QQ 小黄脸与贴纸的文字理解**，并能感知**被禁言、发言超频、超时或断线**导致的真实发送结果：

- **QQ 表情理解（0.4.0 新增，内置吸收自 qq_face_to_text）**：自动把用户消息里的 QQ 小黄脸与商城动态贴纸转成文字，模型无需识图即可读懂“[表情:可怜]”等含义；

- **戳一戳**：`qq_poke` 自主戳一戳；被戳可反戳、别人互戳可跟戳；带目标冷却与超频冷却保护；
- **表情回应**：`qq_react` 贴小表情（支持中英文表情名，含狗头 `doge` 等），可选自动跟贴；
- **表情回应明细与感知**：`qq_emoji_likes` 查询表情回应汇总或名单；别人给 Bot 的消息贴表情时，把反馈带给模型；
- **撤回**：`qq_recall` 撤回被引用消息（`quoted`）、当前消息（`current`）或 Bot 最近发出的一条（`last`）；
- **头像**：`qq_avatar` 获取 QQ 高清头像，可选独立视觉 Provider 识别（带本地缓存），可选直接发到聊天；
- **名片点赞**：`qq_like` 给 QQ 资料卡点赞，`qq_like_info` 查询名片总赞数与今日新增赞；
- **原生转发**：`qq_forward` 用 QQ 原生接口转发单条消息（保留原图、动图与表情，不重新上传图片）；
- **发送状态感知**：识别 `299` 发言超频（直接读出本群每分钟 5 或 10 条上限，并截断剩余分段停止撞墙）、`120` 禁言（可选查群历史核验回执误报）、超时与断线；把“已发/未发段落和原因”临时带给后续模型请求，并监听到自身禁言/解禁通知。

> 仅支持 **aiocqhttp / OneBot v11（NapCat）**。  
> 跟戳、反戳、跟贴不会额外调用 LLM 生成文本；只有 `qq_avatar` 在配置视觉 Provider 时会调用你指定的视觉模型识图。

## 安装

### 方式一：插件市场

在 AstrBot WebUI →「插件」→「插件市场」搜索 **更好的QQ聊天交互**，安装后重载。

### 方式二：GitHub

```bash
cd <AstrBot根目录>/data/plugins
git clone https://github.com/AcceleratorYue/astrbot_plugin_better_qq_chat
```

### 方式三：本地目录

把本仓库文件复制到 `<AstrBot根目录>/data/plugins/astrbot_plugin_better_qq_chat`，然后在「插件管理」重载插件或重启 AstrBot。

## LLM 工具契约（模型可见行为总表）

工具描述（`main.py` 中各工具的 docstring）是给模型读的契约，参数默认值、取值范围、权限限制、冷却限制与返回值含义如下表。所有工具失败时返回**中文简短原因**，不会把协议端原始异常堆栈塞给模型。

### 1. `qq_poke` — 戳一戳

| 项 | 契约 |
| --- | --- |
| 签名 | `qq_poke(user="sender", times=1)` |
| `user` | `sender`（默认，当前发言人）、`quoted_sender`（被引用消息作者）、`at`（消息里第一个非 Bot 的 @ 人）、`at:N`（第 N 人）、纯数字 QQ 号 |
| `times` | 整数，默认 `1`；范围 `1` ~ `poke_max_times`（默认 2，范围 1~3），超出自动截断 |
| 权限/限制 | 不能戳 Bot 自己；私聊受 `poke_allow_private` 控制；`follow_poke_groups` 白名单**不限制**本工具；同一目标 `poke_tool_target_cooldown`（默认 8 秒）内重复调用拒绝；本群处于 299/120 超频或禁言冷却时暂停并返回剩余秒数 |
| 返回 | 成功：`已戳了对方一下。可以在正文里自然接一句话，不要提及对方 QQ 号或工具名。`；失败：`戳一戳失败：<中文原因>` |
| 接话要求 | 正文不要念对方 QQ 号，也不要说“我调用了工具”；轻松氛围自然接话即可 |

### 2. `qq_react` — 给消息贴小表情

| 项 | 契约 |
| --- | --- |
| 签名 | `qq_react(emoji, message="auto")` |
| `emoji` | 英文规范名、中文名或数字 ID 均可。常用英文名：`doge`(狗头,179)、`thumbs_up`(点赞,76)、`heart`(爱心,66)、`laugh_cry`(笑哭,182)、`facepalm`(捂脸,264)、`ok`(124)、`smirk`(坏笑,101)、`side_eye`(斜眼笑,178)、`melon`(吃瓜,271)、`chin_rest`(托腮,212)、`finger_heart`(比心,319)、`awesome`(牛啊,299)、`applause`(鼓掌,99)、`cute`(可爱,21)、`proud`(得意,4)、`cry`(大哭,9)、`tears`(流泪,5)、`hug`(抱抱,49)、`cuddle`(贴贴,350)、`rose`(玫瑰,63)、`celebrate`(庆祝,320)、`victory`(耶/胜利,79)、`angry`(生气,326)、`sweat`(汗,27)、`awkward`(尴尬,10)、`question`(问号脸,268)、`received`(收到,428)、`please`(拜托,353)、`koi`(摸锦鲤,293)、`slack_off`(摸鱼,285)、`smile`(微笑,14)、`cool`(酷,16)、`beg`(可怜,111)、`wronged`(委屈,106)、`humph`(哼,231)。中文如 `狗头`、`爱心`、`点赞`、`笑哭`、`捂脸`、`吃瓜`、`比心`、`贴贴`、`摸鱼`、`抱抱`、`生气` 都支持 |
| `message` | `auto`（默认：有引用消息贴引用，没有贴当前消息）/ `quoted`（仅被引用，无引用时报错）/ `current`（固定贴当前触发消息） |
| 权限/限制 | 一条回复建议最多调用一次；不对同一消息反复贴 |
| 返回 | 成功：`已贴上表情：狗头（ID 179）。不需要再特意向用户解释这个动作。`；失败返回不认识表情（附可用名提示）、未引用提示或发送错误中文摘要 |
| 接话要求 | 不需要特意向用户解释“我贴了表情”，可直接沉默或自然接一句短话 |

### 3. `qq_recall` — 撤回消息

| 项 | 契约 |
| --- | --- |
| 签名 | `qq_recall(message="quoted")` |
| `message` | `quoted`（默认，撤回用户引用的目标消息）/ `current`（撤回当前触发消息）/ `last`（撤回 Bot 自己在当前会话最近发出的一条消息） |
| 权限 | 撤回 Bot 自己的消息：群友也可请求，但非管理员默认仅限 `recall_own_max_age_seconds`（默认 300 秒 = 5 分钟，0 为不限）以内的；撤回他人消息：需 `recall_allow_others=true` 且请求者是 AstrBot 管理员或群管理员（通过 `get_group_member_info` 判断 role） |
| 定位限制 | `last` 通过只读 `get_group_msg_history`（群）或 `get_friend_msg_history`（私聊）查最近 20 条，定位 `sender.user_id == Bot QQ` 的最后一条；找不到则返回提示（建议引用目标） |
| 返回 | 成功：`已撤回这条消息（原内容开头：「…」）。` 或 `已撤回目标消息。`；失败返回权限不足、超出撤回时间窗或定位失败原因 |

### 4. `qq_avatar` — 获取并识别头像

| 项 | 契约 |
| --- | --- |
| 签名 | `qq_avatar(user="sender", send_to_chat=False, refresh=False)` |
| `user` | `sender`（默认）/ `quoted_sender` / `at`（跳过 Bot）/ `at:N` / QQ 号 |
| `send_to_chat` | `true` 时把头像图片发到当前聊天；失败时返回值开头会加 `【注意：头像图片发送失败，对方暂未收到图片】` |
| `refresh` | `false`（默认）使用本地缓存（`avatar_cache_seconds`，默认 7 天，上限缓存 500 人）；`true` 强制重新调用视觉模型识别 |
| 视觉模型 | 使用 `avatar_vision_provider_id` 指定的 Provider（`_special: select_provider`，留空则只返回 URL 不识图），超时 `avatar_vision_timeout`（默认 30 秒）；识图失败不阻断 URL 返回 |
| 返回 | 成功：`头像画面：<描述>\n头像链接：<url>`；无描述：`头像链接：<url>（未能获取头像画面描述）` |

### 5. `qq_like` — QQ 名片点赞（新增）

| 项 | 契约 |
| --- | --- |
| 签名 | `qq_like(user="sender", times=1)` |
| 作用 | 给对方 QQ 资料卡点赞（底层 `send_like`，非给消息贴表情） |
| `user` | `sender`（默认）/ `quoted_sender` / `at` / `at:N` / QQ 号；`self`/`me`/`bot` 会被拒绝 |
| `times` | 默认 `1`，范围 `1` ~ `min(10, like_max_times)`（默认上限 5，协议硬上限 10） |
| 权限/限制 | 不能给 Bot 自己的名片点赞；同一目标 `like_cooldown_seconds`（默认 3600 秒）内冷却；受 `like_tool_enabled` 开关控制 |
| 返回 | 成功：`已成功给对方的 QQ 名片点了 N 个赞。`（附自然接话提示，不含 QQ 号）；失败：`名片点赞失败：<中文原因>（提示非好友/今日上限/操作频繁）` |

### 6. `qq_like_info` — 查询名片点赞数据（新增）

| 项 | 契约 |
| --- | --- |
| 签名 | `qq_like_info(user="sender")` |
| 作用 | 只读查询 QQ 名片点赞（底层 `get_profile_like`） |
| `user` | `sender`（默认）/ `self`（查 Bot 自己的名片赞）/ `quoted_sender` / `at` / `at:N` / QQ 号 |
| 返回 | `对方的名片点赞数据：总赞数 123，今日收到 4 个赞，近期新增 1 个赞。...`（缺失字段自动省略）；查 `self` 时称呼为“机器人自己” |

### 7. `qq_emoji_likes` — 查询表情回应明细（新增）

| 项 | 契约 |
| --- | --- |
| 签名 | `qq_emoji_likes(emoji="", message="auto", limit=20)` |
| 作用 | 只读查询某条消息上的表情回应（汇总或具体名单） |
| `emoji` | 留空 `""`（默认）：返回该消息所有表情种类的数量汇总（底层 `get_msg` 的 `emoji_likes_list`），如 `狗头×3、点赞×1`；填具体表情名或 ID：返回贴这个表情的昵称列表（底层 `get_emoji_likes`） |
| `message` | `auto`（默认）/ `quoted` / `current`；无引用也不是当前想查的消息时，模型应请用户先引用 |
| `limit` | 查询具体名单时最多列出多少人，默认 `20`（范围 1~50）；汇总模式不受此限（最多展示 20 种表情） |
| 返回 | 汇总文本或昵称列表，并提示模型用昵称自然回答、不要逐条念 QQ 号 |

### 8. `qq_forward` — QQ 原生转发单条消息（新增）

| 项 | 契约 |
| --- | --- |
| 签名 | `qq_forward(message="quoted", target_type="group", target_id="")` |
| 作用 | 用 QQNT 原生转发（`forward_group_single_msg` / `forward_friend_single_msg`）把原消息转到目标会话，**保留原图、动图、表情**，不重新上传图片、不伪造合并转发节点 |
| `message` | `quoted`（默认，需用户引用目标消息）/ `current` |
| `target_type` | `group`（默认，目标为群）/ `private`（目标为私聊） |
| `target_id` | 目标群号（`group`）或目标 QQ 号（`private`）；留空 `""` 默认当前群（`group`）或当前发言人私聊（`private`，但私聊仍需管理员权限） |
| 权限 | **转发到当前群**：任何用户可用；**转发到其他群或任何私聊**：仅 `event.is_admin()`（AstrBot 管理员）可用，普通用户返回权限拒绝 |
| 限制 | 协议端通过本地消息缓存定位原消息（约最近数千条），消息太久远或 QQ 重启找不到缓存时返回友好错误 |
| 返回 | 成功：`已通过 QQ 原生转发把这条消息发到当前群/目标群/对方私聊。`（提示模型只简短确认、不要复述原消息） |

---

## QQ 表情文字理解（内置吸收自 qq_face_to_text）

0.4.0 起本插件内置了 QQ 表情理解能力。**启用本插件后，请在 AstrBot 插件管理中停用原 `astrbot_plugin_qq_face_to_text` 插件**，避免两套钩子重复处理。

### 与原 `qq_face_to_text` 相比的改进

1. **原位标注，表情位置不丢失**：AstrBot `aiocqhttp` 核心拼接 `message_str` 时会直接丢掉 `Face` 段，原插件只能在句尾附加一个表情列表（例如“今天真[可怜]开心”变成“今天真开心”+ 句尾“可怜”），模型不知道表情在哪。新版默认从 NapCat 原始段按顺序原位重建（如 `今天真[表情:可怜]开心`），纯表情消息也能拿到完整文本；
2. **不改动事件消息链**：只修改本轮 `ProviderRequest` 的副本字段，不动 `event.message_obj.message` 与 `event.message_str`，因此不会干扰 `debounce`、`context_aware`、`LivingMemory`、`LivingArchive`、`meme_manager` 等依赖组件类型或原始文本的插件；
3. **临时附加块不写长期历史**：当 `append` 模式或 `req.prompt` 被其他插件改写不宜覆盖时，附加的表情摘要使用 `TextPart(...).mark_as_temp()`（带 `_no_save` 标记），不会像原插件那样因未标 `_no_save` 而沉淀进对话数据库；
4. **上下文与引用中的数字标签全量翻译**：把历史 `contexts`（字符串及多模态 text 块）、`system_prompt`、`<Quoted Message>` 引用块、以及 `context_aware`（priority `-10`）刚注入文本里的 `[表情:数字]` 统一替换为中文名（本钩子 priority `-120` 在其之后执行）；即使当前消息没有表情也会清理；
5. **映射扩充至 329 项并修正误标**：对齐 NapCat `QSid` 表，补全原表缺失的 36 个新表情（422–484，如“优雅”“硬撑”“宕机”“给你一拳”“干饭”“对的对的”等），修正 `179` 原表误写的“总督”为“狗头”；优先读 `raw.faceText`；
6. **修正 `mface` 字段与噪音**：按 NapCat 真实字段 `summary` / `emoji_package_id` / `emoji_id` 读取商城贴纸名，默认不再拼无意义的 `pack=5 sticker=7` 尾巴；
7. **防刷屏合并与可靠缓存**：连续 3 个及以上相同表情合并为 `[表情:狗头×8]`；缓存键改为 `平台:机器人QQ:message_id` 并使用 LRU 淘汰，`debounce` 超时重建的假事件（丢失 `raw_message`）也能找回原始表情名。

### 相关配置

| 键 | 默认值 | 说明 |
|---|---|---|
| `face_understand_enabled` | `true` | 启用 QQ 表情文字理解 |
| `face_inject_mode` | `inline_prompt` | `inline_prompt` 原位嵌入当前消息文本；`append` 保留原文并末尾临时附加表情摘要 |
| `face_translate_history` | `true` | 把历史/引用/其他插件文本里的 `[表情:数字]` 替换为中文标签 |
| `face_merge_repeated` | `true` | 连续 3 个以上相同表情合并为“名字×N” |
| `face_max_per_message` | `20` | 非原位模式下表情摘要最多列出多少个，超出合并为“等共 N 个” |
| `face_include_pack_meta` | `false` | 是否附带 pack/sticker 内部编号（默认关闭以减少噪音） |
| `face_cache_limit` | `2000` | 原始表情解析 LRU 缓存上限（条） |

---

## 发送状态感知与限频/禁言对策

### 1. 错误识别与准确文案

- `299`：解析 `errMsg`（去 `\u0000`）中的 `每分钟只能发 N 条消息`，明确告诉模型本群上限是 **5 条还是 10 条**；
- `120`：判定为“被禁言或发言受限”；默认开启 `send_failure_verify_mute`（只读查最近 8 条群消息），若发现 Bot 的内容**实际已在群里**，标记为“回执误报”，下一轮提示模型**内容已发出、不要重复刷屏**；
- `timeout`：提示“可能已送达也可能未送达，不要盲目重发长文”；
- `ApiNotAvailable` / `-10003`：提示“是机器人连接/登录状态问题，不是被禁言，也不是对方不理你”；
- `34`/`10`（超长）、`110`（被移出群）、`16`（非好友）分别给出明确原因。

### 2. 按“本轮回复”统计，截断撞墙分段

- 在 `on_decorating_result(priority=500)` 快照本轮回复纯文本，包装 `event.send`：
  - 只统计属于本轮回复文本的段落；
  - 其他插件发的合并转发（`Node`/`Nodes`）、文件、音视频或独立附加文案失败**不计入模型回复状态**（只记审计 `scope=auxiliary`）；
- 某段遇到 `299` 或 `120` 时（`send_failure_stop_remaining` 默认开），立即清空 `result.chain` 中剩余未发分段，**停止 AstrBot 每 5 秒继续撞墙**；
- 区分**部分已发 / 全部未发**：
  - 部分已发：告诉模型前 N 段已送达、最后成功发出的是哪句、哪几段没发出、未发出的原文片段是什么；
  - 全部未发：告诉模型整轮未送达与原文片段。

### 3. 提示不提前丢失，且不写入长期历史

- AstrBot 会在发送前把完整 assistant 回复写进对话历史。插件通过 `TextPart(...).mark_as_temp()` 注入到本轮 `extra_user_content_parts`（不落历史，仅在当前 turn 给模型看）：
  - **不一次 pop 就丢**：默认在 TTL（`send_failure_ttl_seconds=900` 秒）内、对后续 `send_failure_max_turns`（默认 3）次主会话请求各注入一次；
  - 文案中明确提醒模型“你的对话历史里有完整文本，但对方实际没收到”，避免模型误以为对方装没看见；
  - `OnLLMRequestEvent` 在主会话每轮触发一次（子 Agent 默认不触发该钩子），因此不会把一次工具循环误判成多轮。

### 4. 冷却联动与禁言/解禁 notice

- 触发 `299` 后，本群自动跟戳、自动反戳和 `qq_poke` 工具在 `send_rate_limit_cooldown_seconds`（默认 60 秒）内暂停；本群有主回复发送成功时提前清除超频冷却；
- 触发 `120` 后，自动互动在 `send_mute_cooldown_seconds`（默认 600 秒）内暂停；
- `on_notice` 监听 `group_ban`：
  - 自己被禁言或全员禁言：记录冷却（时长取 notice 的 `duration`），并在下一轮给模型一句简短状态提示（“你刚被禁言了 X 分钟，有人追问没回复可如实说明”）；
  - 收到 `lift_ban`（解禁）：立即解除冷却，并告知模型已恢复发言；
- 自动跟戳/反戳失败时，**只有非超频/禁言/超时/断线错误才回退 `send_poke`**，避免 299/120 连续打两次接口。

## 被贴表情感知

- 别人给 **Bot 自己发的消息**贴表情时（取消贴表情 `is_add=false` 不触发），插件用只读 `get_msg`（带结果缓存与群级 `reaction_received_min_interval` 默认 3 秒间隔）确认消息作者确实是 Bot，并读取群友昵称（优先群名片）；
- 同一用户对同一消息同一表情 30 分钟内去重；
- 在下一次该群模型请求时通过 `mark_as_temp()` 一次性带给模型，**不要求专门回复**（气氛合适才顺带接一句）；
- 该能力由独立开关 `reaction_received_notice_enabled`（默认开）控制，**不依赖 `reaction_follow_enabled`（自动跟贴）开关**。

## 自动行为与旧规则说明

### 白名单 / 黑名单解耦

- `blocked_groups`（群黑名单）和 `blocked_users`（用户黑名单）对所有自动互动生效；
- `follow_poke_groups`（允许跟戳的群白名单）**只作用于“自动跟戳”**，不再误伤“被戳反戳”和“自动跟贴”。

### 冷却秒数热更新（含历史 bug 修复）

`follow_poke_cooldown`、`poke_back_cooldown`、`reaction_follow_cooldown` 每次处理事件时实时读取配置，改完立即生效。  
旧版曾误用概率函数 `as_float` 读取秒数，导致任何超过 1 秒的冷却都被钳成 **1 秒**；0.3.0 已改为专用秒数解析，配置多少秒就是多少秒。

### `poke_back_mode` 与 `poke_to_llm` 协作

- `coexist`（默认）：反戳与 `poke_to_llm` 的文本响应可同时发生；
- `only_if_no_llm_poke`：优先通过 AstrBot 4.30.4+ 官方 `poke-responder` 服务（`context.service`）检测 `poke_to_llm` 是否活跃，旧宿主兜底查 `get_registered_star`，检测到启用时不反戳。

本插件也通过 `context.service` 对外发布 `qq-chat` 服务（`is_poke_back_enabled` / `last_poked_at`），供其他插件查询互动状态。

## 配置项

配置文件：`data/config/astrbot_plugin_better_qq_chat_config.json`（在 WebUI → 插件管理 → 更好的QQ聊天交互 中修改，保存即时生效；重载插件也可应用）。

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `enable` | `true` | 总开关 |
| `audit_enabled` | `true` | 写审计日志 `plugin_data/astrbot_plugin_better_qq_chat/audit.log` |
| `poke_tool_enabled` | `true` | 启用 `qq_poke` |
| `poke_wake_hint_enabled` | `true` | 被唤醒时注入可选互动提示（文字 / `qq_react` / `qq_poke` 任选） |
| `active_reply_hint_enabled` | `true` | 主动回复时注入可选互动提示 |
| `poke_max_times` | `2` | `qq_poke` 单次最大次数（1~3） |
| `poke_allow_private` | `true` | 允许私聊戳 |
| `poke_tool_target_cooldown` | `8` | `qq_poke` 对同一目标的防连戳间隔秒数（0 关闭） |
| `send_failure_notice` | `true` | 开启发送状态感知与模型提示 |
| `send_failure_ttl_seconds` | `900` | 发送状态提示有效期（秒） |
| `send_failure_max_turns` | `3` | 发送状态提示最多注入轮数 |
| `send_failure_verify_mute` | `true` | 120 禁言时查询群历史核验回执误报 |
| `send_failure_stop_remaining` | `true` | 遇 299/120 截断本轮剩余分段停止撞墙 |
| `send_rate_limit_cooldown_seconds` | `60` | 299 后本群自动互动与 `qq_poke` 暂停秒数 |
| `send_mute_cooldown_seconds` | `600` | 120 后本群自动互动暂停秒数（解禁通知提前解除） |
| `ban_status_notice_enabled` | `true` | 自身/全员禁言与解禁 notice 告知模型 |
| `poke_back_enabled` | `true` | 被戳反戳开关 |
| `poke_back_probability` | `0.35` | 被戳反戳概率（0~1） |
| `poke_back_cooldown` | `30` | 反戳冷却秒数（热更新） |
| `poke_back_allow_private` | `true` | 私聊被戳也反戳 |
| `poke_back_mode` | `coexist` | `coexist` / `only_if_no_llm_poke` |
| `follow_poke_enabled` | `true` | 自动跟戳开关 |
| `follow_poke_probability` | `0.15` | 自动跟戳概率 |
| `follow_poke_cooldown` | `30` | 跟戳冷却秒数（热更新） |
| `follow_poke_target` | `original` | 跟戳目标：`original`（被戳的人）或 `sender`（发起戳的人） |
| `follow_poke_groups` | 空 | **仅跟戳**群白名单，逗号分隔；不影响反戳和跟贴 |
| `blocked_groups` | 空 | 全局群黑名单（对所有自动互动生效） |
| `blocked_users` | 空 | 全局用户黑名单 |
| `reaction_tool_enabled` | `true` | 启用 `qq_react` |
| `reaction_follow_enabled` | `false` | 别人贴表情时自动跟贴 |
| `reaction_follow_probability` | `0.1` | 跟贴概率 |
| `reaction_follow_cooldown` | `30` | 跟贴冷却秒数（热更新） |
| `reaction_max_faces` | `1` | 一次最多跟贴几个表情（1~3） |
| `reaction_received_notice_enabled` | `true` | Bot 被贴表情感知并带给模型 |
| `reaction_received_ttl_seconds` | `1800` | 被贴表情背景有效期秒数 |
| `reaction_received_min_interval` | `3` | 群内被贴表情查询原消息的最短间隔秒数 |
| `emoji_likes_tool_enabled` | `true` | 启用 `qq_emoji_likes` |
| `recall_tool_enabled` | `true` | 启用 `qq_recall` |
| `recall_allow_others` | `true` | 允许管理员/群管撤回他人被引用消息 |
| `recall_own_max_age_seconds` | `300` | 非管理员撤回 Bot 消息的时间窗秒数（0 不限） |
| `avatar_tool_enabled` | `true` | 启用 `qq_avatar` |
| `avatar_vision_provider_id` | `gemini_relay_source/cc-gemini-3.7-flash` | 头像识图 Provider（选择器；留空只返回 URL） |
| `avatar_vision_timeout` | `30` | 头像识图超时秒数 |
| `avatar_vision_prompt` | 中文提示词 | 头像识图提示词 |
| `avatar_cache_seconds` | `604800` | 头像画面描述缓存秒数（默认 7 天） |
| `like_tool_enabled` | `true` | 启用 `qq_like` 与 `qq_like_info` |
| `like_max_times` | `5` | 单次名片点赞最大次数（1~10） |
| `like_cooldown_seconds` | `3600` | 同一目标名片点赞冷却秒数 |
| `forward_tool_enabled` | `true` | 启用 `qq_forward`（跨群/私聊仍限管理员） |

## 权限与风控注意

- `qq_like` 名片点赞受 QQ 自身上限约束（非好友可能失败，频繁点赞会报频率过快）；默认同目标 1 小时冷却已较保守，不要调得太短；
- `qq_forward` 跨群/私聊已限制管理员，但管理员使用时仍应确认目标群是否适合接收该内容；
- 自动跟戳/反戳/跟贴在超频或禁言冷却内自动静默，恢复后再按概率和冷却运行。

## 已知限制

- 仅支持 aiocqhttp / OneBot v11（NapCat）；
- 跟贴依赖协议端上报 `group_msg_emoji_like`；若协议端未上报（例如旧消息查询不到导致 NapCat 内部丢弃）则收不到；
- `group_ban` notice 依赖协议端灰条事件上报；若没收到灰条，发送失败时仍会通过 `120` 或 `get_group_member_info` 相关错误回执感知到被禁言；
- `qq_forward` 依赖 NapCat 本地短 ID 映射缓存，过老或重启前的消息可能无法定位；
- 发送失败回执依赖发送时抛出异常：普通回复走 `event.send` 能被捕获；若其他插件自己吞掉异常或通过独立通道（`context.send_message`）发送，则不在本条主回复统计内。

## 开发与测试

```bash
# 使用安装 AstrBot 的 Python 环境
python -m unittest discover -s tests -v
# 打包发布 zip（自动排除 data/、tests/、dist/、__pycache__ 等）
python scripts/package_plugin.py
```

测试全部离线运行（mock OneBot `call_action` 与 `event.send`），不会调用真实模型 API 或向真实 QQ 发消息。

## 许可证

MIT License，详见 [LICENSE](LICENSE)。
