# Changelog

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
