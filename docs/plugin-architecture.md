# 插件化架构（草案）

> 状态（2026-11-25）：Step 1–7 已实现——插件框架、插件管理页、记忆/语音/联网/角色/主动策略/自习/梗百科插件迁移完成。
> 记忆插件沿用现有 `facts` / `state` 表；语音插件沿用现有 `voice_profiles` 表并把音色工作室改为共享音色库；
> 角色模块、音色和功能开关都可由管理员按用户分配；提示词跟着角色走，详见 [用户隔离配置](user-configuration.md)；
> 联网插件提供搜索/抓取服务与配置；角色插件按角色模块组装 system prompt，角色库是其管理入口；
> 主动策略插件提供时间窗、每日上限、最小间隔、思考间隔和重启播种，调度器在触发前向它请求放行；
> 自习插件按兴趣搜索/读页，把带来源的摘要写入 `knowledge_notes`，并在上下文里注入；
> 梗百科插件读取本地 `memes.db`，问梗时只注入命中的那一条，并提供 `search_meme_wiki` 工具；
> 抖音插件通过静默 MCP 只读浏览视频/评论；自主时间插件按间隔调度一段“自己决定做什么”的时间；
> 知识库的「网络梗」支持从 cnmeme.wiki 公开接口增量同步，手工修改默认不被覆盖。
> 工具 schema 仍暂留核心 `tools.py`，但插件工具钩子已接入。

## 为什么做

现在 `Settings` 字段、后台 `FIELDS`、WebUI 配置页和运行时服务是同一层：
语音（provider / key / 克隆 / 音色档案）、记忆（自动整理 / 事实 / 关系近况）、联网（搜索 / 抓取 / 限额）
都挤在全局配置里。每加一个能力，配置页就膨胀一轮，前后端都要改。

目标是把“能力”拆成插件：核心只保留模型、数据库、OneBot、调度器、上下文和权限；
插件自带配置、数据、工具、上下文块和后台任务，前端按插件的 schema 渲染。

## 核心与插件的边界

核心（`raindrops/`）：

- `config.py`：只保留服务级配置（host/port/tz、DB 路径、模型 base、日志级别）；
- `db.py`：schema、迁移、公共访问；
- `engine.py` / `context.py`：一轮对话、上下文拼装、工具分发；
- `scheduler.py`：定时器；
- `onebot.py`：QQ 接入；
- `web.py` / `admin.py`：页面、WebSocket、通用后台接口；
- `plugins/`：插件协议、注册表、内置插件。

插件（`raindrops/plugins/builtin/<id>/`）：

- `plugin.py`：实现 `Plugin` 协议；
- `schema.py` 或 `schema.json`：配置字段（类型、默认值、是否 secret、说明）；
- 可选 `README.md`、静态资源、迁移脚本。

插件数据与配置：

```text
private/plugins/<plugin_id>/
├─ settings.json        # 插件配置，600；secret 只保存，不回显
├─ data/                # 插件自己的 SQLite / JSON / 音频
└─ logs/                # 可选
```

全局 `private/settings.json` 只保留核心服务和插件启用列表；旧 `RAINDROPS_*` / `FATFISH_*`
继续作为兼容回退，插件配置优先。

## 插件协议（草案）

```python
class Plugin:
    id: str
    name: str
    version: str
    description: str
    settings_schema: list[SettingField]
    default_enabled: bool = False

    async def start(self, ctx: PluginContext) -> None: ...
    async def stop(self) -> None: ...
    async def on_settings_changed(self, settings: dict) -> None: ...

    def tools(self) -> list[dict]: ...                 # OpenAI function schema
    async def handle_tool(self, name, args, ctx) -> dict | None: ...

    async def context_blocks(self, ctx) -> list[str]: ...  # 动态注入
    def admin_router(self) -> APIRouter | None: ...         # 插件自己的管理接口
```

`PluginContext` 提供：db、settings、llm、用户、当前轮次、日志、插件数据目录。
工具名冲突在注册时拒绝；插件异常只影响自己，不拖垮核心（捕获并记日志）。

## 管理界面

新增「插件」页：

- 列表：名称、版本、状态（启用/停用/异常）、最近一次错误；
- 开关：启用/停用，写入核心的 `plugins.enabled`；
- 配置：列表行只显示摘要；点「设置」在弹窗里按 `settings_schema` 自动生成表单；secret 只显示掩码；
- 数据：插件页不再跳数据页面；角色库、音色库、知识库在左侧独立入口，用户配置收进「用户」页；
- 日志：最近一次错误显示在列表行。

现有页面逐步下沉：

| 现在 | 迁移后 |
|---|---|
| 原「模型与参数」里的 TTS/ASR/语音概率/音色名（现收在插件配置） | 语音插件配置 |
| 「音色库」 | 共享音色库页面 |
| 「记忆」页 + 自动记忆参数 | 记忆插件页面 |
| 联网搜索/抓取参数 | 联网插件配置 |
| 提示词/角色名 | 角色库（角色模块编辑器） |

## 分阶段实施

### Step 1：插件框架 + 记忆插件（已实现）

- 新增 `raindrops/plugins/`：`base.py`、`registry.py`、`store.py`、`builtin/memory/`；
- 记忆插件的自动整理、关系近况、事实召回与配置已迁入 `plugins/builtin/memory/`；
- 后台新增 `/api/admin/plugins`（列表、启停、schema、配置读写）；
- WebUI 新增「插件」页，配置表单由 schema 生成；
- 记忆配置写入 `private/plugins/memory/settings.json`，启停状态在 `private/plugins/plugins.json`；
- 兼容：旧 `RAINDROPS_MEMORY_*` 仍作为首次默认值，存在插件配置后以插件配置为准。

### Step 2：语音插件（已实现）

- TTS/ASR provider、API key、参考音频、语速、语音概率和 `TTS_MAX_CHARS` 已迁入语音插件；
- `voice_profiles` 表和音色库保留，音色库作为语音插件的 **共享音色库** 管理入口；用户选择记录在 `users.voice_profile_id`；
- Runtime 通过语音插件提供 `tts_for()` 和 ASR；停用插件时 `send_voice` 回退文字，
  OneBot ASR 关闭；重新启用后自动恢复；
- 配置写入 `private/plugins/voice/settings.json`，旧 `.env` 语音键作为首次默认值。

### Step 3：联网插件（已实现）

- 搜索/抓取服务、API key、Base URL、结果条数和正文上限已迁入联网插件；
- 联网插件默认继承 DeepSeek 聊天 key，也可以单独填一个；
- 停用联网插件时 `web_search` / `web_fetch` 返回未启用；重新启用后恢复；
- 配置写入 `private/plugins/web/settings.json`；
- 工具 schema 仍在核心 `tools.py`，后续可通过插件工具钩子迁移。

### Step 4：角色/提示词插件（已实现）

- 角色插件提供 system prompt（人设/原则/工具协议）、主动触发话术和兜底话术；
- 角色提示词改为 `role_modules` 模块，角色库是角色插件的管理入口；用户只分配角色，不能再按用户覆盖提示词；
- 插件设置里的 `default_bot_name` 是用户没有单独角色名时的默认值；
- 停用角色插件时回退到内置默认人设/原则/工具协议，自定义提示词文件保留，重新启用后恢复。

### Step 5：主动策略插件（已实现）

- 主动策略插件提供可主动时段、每日上限、两次主动最小间隔、下次思考最短/最长和重启播种时间；
- `Scheduler` 在触发待办前调用插件 `allow_now`；被时段/上限/间隔挡住时把待办延后，不丢；
- 插件在真正发出主动消息后记录当日计数和最后发送时间；
- 插件停用时调度器停止；重新启用后恢复，已有待办保留；
- 配置写入 `private/plugins/proactive/settings.json`。

### Step 6：自习/研究插件（已实现）

- 按兴趣和最近话题选题，通过联网插件搜索、读页；
- 把资料整理成带 `source_url` 和 1–3 个标签的笔记，写入 `knowledge_notes`（用户笔记不分类），
  并同步一份到 `knowledge_library` 全局知识库（用标签分类/筛选）；
- 相关笔记以 `[你最近自己看到的]` 注入上下文；笔记在知识库可查看/删除；
- 可安排一条“想跟他说说今天看到的 X”的待办，由主动策略插件决定何时/是否发送；
- 设置包含频率、首次延迟、范围（owner/all）、兴趣、最多读几页/写几条、是否分享；
- 插件页支持“立即运行”，不需要等定时任务。

### Step 7：梗百科插件（已实现）

- 本地 SQLite 词库 `private/plugins/memewiki/memes.db`（来自 cnmeme.wiki / dsh-memewiki，MIT 代码）；
- 问梗句式/裸词闸门，匹配顺序：精确 → 别名 → 前缀 → 查询包含标题 → 标题包含查询；
- 命中时只注入一条 `[梗百科]` 词条 + 接梗规则，不把词库塞进上下文；
- 提供 `search_meme_wiki` 插件工具，模型不确定时主动查；
- 管理台「知识库 → 网络梗」部分支持搜索、分页、新增、编辑、删除和改名；第一次写入前自动备份当天词库；
- 「同步词库」从 cnmeme.wiki 公开接口增量拉取新增/更新词条，写库前生成时间戳备份；
  本地手工修改记录在 `local_overrides`，默认不被覆盖，可「恢复同步」并强制更新一次；
- 保守的玩梗尺度：不使用侮辱性黑称、不攻击外貌/家人；默认交给角色判断；
- 暂不做 DSH 的 cnmeme.wiki 反馈/上传、图片卡片。

## 安全与兼容

- 只加载仓库内置、随代码审查的插件；第一版不做“从 URL 安装任意插件”；
- 插件配置里的 secret 只写不读，接口只返回掩码；
- 插件数据目录默认 700；备份脚本按插件目录打包；
- 插件停用后，其工具和上下文块立即从模型可见范围消失；
- 插件异常隔离：工具/上下文/后台任务各自捕获，核心继续工作；
- 迁移期间旧配置继续生效，避免一次切换丢数据。

## 建议顺序

Step 1（框架 + 记忆）、Step 2（语音）、Step 3（联网）、Step 4（角色）、Step 5（主动策略）、Step 6（自习）、Step 7（梗百科）已完成；
记忆/语音/角色分别收在用户子标签、音色库、角色库；知识库独立；插件页只做全局开关和数值默认值。
后续可迭代自习的选题质量、来源筛选、笔记衰减，以及知识库/网络梗词库更新。

## 用户级插件配置（2026-11-25）

- 全局插件页保留开关和数值默认值，作为所有用户的默认；
- `user_plugins` 记录每用户开关覆盖，`user_plugin_settings` 记录每用户数值覆盖；
- 运行时 `PluginRegistry` 会把全局值与用户覆盖合并后传给插件的 `PluginContext`；
- 记忆整理、自习、主动预检等会调用模型的插件使用用户自己的 LLM（`Runtime.llm_for`）；
- 联网插件默认继承用户聊天 API；用户级 `api_key/base_url` 可单独覆盖；
- 管理台「用户 → 配置」的「数值」弹窗编辑用户覆盖，「跟随全局」清除覆盖。
