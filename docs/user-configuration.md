# 用户隔离配置

> 状态（2026-11-25）：已实现。管理台「用户」页先选用户，再用子标签查看 **配置 / 记忆 / 用量**；配置页集中管理角色、音色、功能开关、每用户 API/生成参数、插件数值和知识预设。用户侧没有自助配置。

## 目标

- 每个用户独立聊天、记忆、关系、待触发、知识、音色分配、插件开关、插件数值和模型 API；
- 角色是提示词与人设的唯一来源，由多个可增删的提示词模块组成；
- 音色由管理员维护成共享库，再分配给用户；
- 每个用户可以有自己的 OpenAI 兼容 API（key / Base URL / 聊天模型 / 视觉模型）；相关插件也走这套设置；
- 每个用户有独立的 token 用量统计；管理台同时提供全局视图；
- 管理员可以删除用户及其聊天、记忆、知识、配置和用量数据。

## 数据模型

| 表 / 列 | 用途 |
|---|---|
| `roles` | 角色：管理名、聊天显示名、说明 |
| `role_modules` | 角色的提示词模块：标题、内容、顺序 |
| `state.address_prompt` | 每用户自己的称呼提示（例如 Doki/对方的名字和常用称呼），注入 `[称呼]`；长期记忆里不保存姓名 |
| `users.persona_role_id` | 用户分配到的角色；可为空（使用内置默认） |
| `users.bot_name` | 旧版遗留名字；只在没有分配角色时作为回退，不再有编辑入口 |
| `voice_profiles` | 共享音色库 |
| `users.voice_profile_id` | 用户分配到的音色；空表示使用音色库默认 |
| `user_plugins` | 每用户插件开关覆盖；没有记录表示跟随全局 |
| `user_plugin_settings` | 每用户插件数值覆盖（JSON）；没有记录表示跟随全局 |
| `user_settings` | 每用户核心设置覆盖：API、生成参数、拆分、媒体 |
| `token_usage` | 每次模型调用的 prompt / completion / total token |
| `knowledge_categories` | 旧版固定分类；DB 版本 4 后不再使用，仅保留兼容 |
| `knowledge_notes` | 用户知识笔记；不分类，`category_id` 留空 |
| `knowledge_library` | 全局知识库（自习笔记副本，用 `tags` 分类，供预设） |

旧版 `private/users/<id>/prompts/` 提示词文件仍留在磁盘，但运行时不再读取；角色提示词已迁移进 `role_modules`。删除用户时，这些文件会随用户目录一起归档后删除。

## 用户设置（API / 生成 / 拆分 / 媒体）

管理台「用户 → 配置 → 模型 API 与生成参数」：

- **模型 API**：`DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`、`RAINDROPS_VISION_MODEL`；
  文本/密钥留空继承全局默认，填写后该用户独立使用；
- **生成参数**：温度、最大输出、上下文最近消息数/字符数、工具轮次、单轮最多消息；
- **消息拆分**：是否按换行拆条、最短间隔、最多段数（QQ 出站）；
- **媒体理解**：是否接收图片/视频、自动描述、图片最长边/大小、视频抽帧频率/帧数/大小。

保存后 `Runtime.invalidate_user(user_id)` 清掉该用户的 Engine/LLM 缓存，下一轮对话生效。所有真实模型调用（聊天、记忆整理、自习、主动预检）都走用户自己的 LLM 和 token 统计。联网插件默认继承用户的聊天 key，也可以在插件数值里单独覆盖。

## 用户级插件

管理台「用户 → 配置 → 功能开关」列出 7 个内置插件。每个插件可以：

- 跟随全局（清除覆盖）；
- 单独启用/停用；
- 点「数值」编辑该用户的插件数值（留空文本/密钥继承全局）。

| 插件 | 关闭后影响 |
|---|---|
| 记忆 | 不注入长期事实/事件、不跑记忆整理；记忆相关工具隐藏并拒绝执行 |
| 语音 | 不合成/不转写语音，发声工具回退文字 |
| 联网 | 不提供 web_search/web_fetch；自习跳过该用户 |
| 角色 | 该用户使用内置默认人设/话术，不使用分配的角色模块 |
| 主动策略 | 不为该用户触发主动消息、不注入待触发块、隐藏 schedule_think |
| 自习 | 不为该用户自习、不注入自习笔记 |
| 梗百科 | 不预查梗、不提供 search_meme_wiki |

全局停用是硬上限；全局插件页保留全局开关和数值默认值。

## 知识库与预设

- 用户笔记不做分类；
- 全局知识库用标签分类和检索：自习整理时让模型生成 1–3 个短标签，管理台按标签筛选；
- 自习笔记按用户归档，同时写入 `knowledge_library` 全局知识库（标题+来源去重）；
- 旧笔记在 DB 版本 3 迁移时补入全局知识库；DB 版本 4 把旧固定分类并入全局库标签，
  并把用户笔记的 `category_id` 清空；
- 「用户 → 配置 → 知识预设」从全局知识库勾选条目，复制到该用户的知识；
- 知识库页面分三块：用户笔记（不分类、可删除）、全局知识库（标签筛选、搜索、删除、复制到当前用户）、
  网络梗（原资料库）。

## Token 用量

- 每次真实模型调用记录 `source=llm`、模型名和 prompt/completion/total；
- 用户页「用量」：今天 / 近 7 天 / 近 30 天 / 全部，以及近 30 天每日明细；
- 概览页「Token 用量（全局）」：全局窗口汇总和近 30 天按用户排行；
- 不估算费用。

## 角色模块

角色由模块按顺序拼成 system prompt：

```text
模块 1 内容
模块 2 内容
...
+ 系统自动追加的工具与发消息协议
```

- 管理员在「角色库 → 新建/编辑」中新增模块、修改模块标题和内容、上移/下移、删除；
- 模块内容支持 `{bot_name}`、`{user_name}` 占位符；
- 角色没有模块时退回内置默认人设；
- 用户只分配角色，不能单独编辑角色名或提示词；
- 修改角色模块会影响所有使用该角色的用户，下一轮生效；
- 角色名解析：角色的聊天显示名 > 旧版用户名字 > 全局默认名。

现有 owner 的旧提示词通过 `scripts/create_owner_role.py` 迁移为角色 `doki`（两个模块：人设、行为原则），并分配给 owner。

## 音色

- 「音色库」只保留列表：试听、上传、归档、删除；新建音色改为按钮打开的弹窗；
- 「用户 → 配置」里给用户选择音色；
- 选「使用默认音色」时使用音色库最早的一套非归档档案；
- 归档/删除音色会清空相关用户的分配，用户自动回退默认；
- 语音插件按用户关闭后，不合成/不转写语音，`send_voice` 回退文字。

## 管理入口

- **用户**页：主视图只显示用户列表；右上角「添加用户」打开弹窗；点击用户卡片在列表内展开配置/记忆/用量；
- **用户 → 配置**：再分「角色与音色 / 功能与数值 / 模型与 API / 知识预设」四个子标签；用户状态和删除也在配置顶部；
- **用户 → 记忆**：关系、人格与心情（十轴/MBTI/塔罗/行为账本）、长期事实、标签与话题、待触发、聊天记录分层展示；
- **用户 → 用量**：该用户的 token 汇总和每日明细；
- **角色库**：角色列表、分块编辑器、复制/删除；
- **音色库**：共享音色列表 + 新建音色弹窗；
- **知识库**：用户笔记 / 全局知识库 / 网络梗；
- **概览**：页内分「状态 / Token 用量 / 全局默认值 / 日志」；状态页第一张卡就是全局 token 用量；全局默认值再按模型与密钥 / QQ / OneBot / 其他服务分标签；
- **插件**：全局开关和数值默认值。

## 删除用户

`DELETE /api/admin/users/{id}`，界面要求输入 QQ 号确认：

- 先写 `private/archive/deleted-user-<id>-<时间>.json`（用户行、聊天、记忆、标签、话题、待触发、知识笔记、用户插件开关/数值、用户核心设置、token 用量、提示词文件内容、媒体路径）；
- 再删除 `users`、`messages`、`facts`、`tags`、`topics`、`scheduled_thoughts`、`state`、`stats`、`decisions`、`knowledge_notes`、`user_plugins`、`user_settings`、`user_plugin_settings`、`token_usage`；
- 删除引用到的 `private/media` 文件和 TTS 输出，删除用户提示词目录；
- 共享音色库、角色和全局知识库不删除；
- owner 用户不能删除。

## 相关接口

```text
GET/POST/PUT/DELETE /api/admin/roles
GET/PUT            /api/admin/roles/{id}          # 角色信息 + modules
DELETE             /api/admin/users/{id}          # 输入 confirm=QQ 号
GET/PUT            /api/admin/users/{id}/config
GET/PUT            /api/admin/users/{id}/features[/{plugin_id}]
GET/PUT/DELETE     /api/admin/users/{id}/settings
GET/PUT/DELETE     /api/admin/users/{id}/plugin-settings/{plugin_id}
GET                /api/admin/users/{id}/usage
GET/PUT/POST       /api/admin/users/{id}/character[/virtue|/mood|/tarot|/reset]
GET                /api/admin/usage
GET/DELETE         /api/admin/knowledge/library[/{id}]
GET                /api/admin/users/{id}/knowledge
POST               /api/admin/users/{id}/knowledge/preset
GET/PUT            /api/admin/voices
```

## 暂不做

- 用户侧自助配置页面；
- 角色模块的版本历史（当前保存即覆盖，删除角色会清理模块）。
