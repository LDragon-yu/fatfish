# 本地 Agent 任务桥（通用可插拔架构）

角色可以通过 `ask_claude` 把研究、学习、创作或任何想做的事放进 `agent_tasks` 队列；
内置插件 **「本地 Agent 桥」**（`claude_bridge`）随核心自动在后台轮询并调用你选定的任意 Agent 执行，完成后把结构化结果写回 `agent_tasks`。

> **不写死 Claude**：支持 **Claude Code（DeepSeek 接口 / 原生账号）**、**Codex CLI**、**Gemini CLI**、**OpenCode CLI**、**内置联网研究 Agent（零外部 CLI 依赖）**，以及通过命令模板接入的 **任意自定义 CLI Agent（`custom`）**。

## 流程

```text
角色 / 工具 ask_claude
      ↓
agent_tasks (pending / waiting_approval)
      ↓
内置插件 ClaudeBridgePlugin 后台 Worker（或独立 scripts/claude_bridge_worker.py）
      ↓
raindrops/agent_runner.py 可插拔适配器：
  auto / claude_deepseek / claude / codex / gemini / opencode / builtin / custom
      ↓
agent_tasks.result
      ↓
插件 context_blocks 注入 [后台 Agent 查到的结果]，或 check_claude_task 查询
```

## 一键启动（默认自动托管）

直接双击根目录 `start.cmd`（或 `python -m raindrops`）：

- 插件「本地 Agent 桥」默认开启 `auto_start_worker = true` 与 `agent_backend = auto`；
- 核心启动后自动在后台运行 Agent 任务执行器，**不需要再额外开第三个黑窗口**；
- `auto` 会按顺序自动探测本机可用的 Agent：`claude_deepseek` → `claude` → `codex` → `gemini` → `opencode` → `builtin`（零 CLI 依赖的内置联网研究 Agent）；
- 如果你仍想在独立窗口运行外部 Worker，可以带参数运行：

```powershell
# 启动器强制另开外部独立 Worker 窗口并指定后端
.\start.cmd -ExternalAgentWorker -AgentBackend codex

# 或单独运行脚本
python scripts\claude_bridge_worker.py --list-backends
python scripts\claude_bridge_worker.py --backend auto
python scripts\claude_bridge_worker.py --backend codex
python scripts\claude_bridge_worker.py --backend builtin
```

停止时运行 `scripts\windows\stop_raindrops.cmd` 会同时停止 core、独立 Agent Worker 与 NapCat。

## 切换任意 Agent（插件中心热生效）

在管理台 **「插件中心 → 本地 Agent 桥」** 中随时切换，保存后立即生效、无需重启：

| 配置项 | 说明 |
|---|---|
| `auto_start_worker` | 随核心自动在后台启动 Agent Worker（默认开） |
| `agent_backend` | `auto` / `claude_deepseek` / `claude` / `codex` / `gemini` / `opencode` / `builtin` / `custom` |
| `agent_command` | 可选：覆盖 CLI 路径，或在 `custom` 模式填任意命令模板 |
| `agent_args` | 可选：附加 CLI 参数（如指定模型） |
| `agent_env` | 可选：附加环境变量（`KEY=VALUE`，换行或分号分隔） |
| `allow_research` | 允许研究/学习任务自动入队执行（默认开） |
| `allow_actions` | 允许动作任务（仍需在「Agent 任务」页人工批准） |
| `daily_limit` / `max_context_chars` | 每用户每日任务上限与上下文上限 |
| `poll_interval` / `task_timeout` / `max_turns` | 轮询秒数、单任务超时、最大工具轮数 |

### 接入任意自定义 CLI Agent（`custom` 模式）

将 `agent_backend` 设为 `custom`，在 `agent_command` 中填入命令模板即可，支持以下占位符：

- `{prompt}`：完整任务提示词
- `{prompt_file}`：临时提示词文件路径（推荐，避免 Windows 命令行长度限制）
- `{schema_file}`：输出 JSON Schema 文件路径
- `{mcp_config}`：内置 `raindrops-web` MCP 配置文件路径
- `{cwd}` / `{kind}` / `{title}` / `{goal}`

如果命令模板里没写 `{prompt}` 或 `{prompt_file}`，系统会自动通过 **stdin** 把完整任务提示词传给该 Agent，并从 **stdout** 提取 JSON（或自动包装纯文本为 `{"summary": ...}`）。

## 安全边界

- 只读任务（`research` / `learn`）自动执行，写操作类工具在只读适配器中被禁用；
- 动作任务（`action`）必须先进入 `waiting_approval`，在管理台「Agent 任务」页人工批准；
- 任务内容不放密钥、聊天隐私或无关个人信息；网页内容一律视为不可信资料。

## 管理接口

```text
GET  /api/admin/claude/tasks?status=&limit=
GET  /api/admin/claude/status
POST /api/admin/claude/tasks/{id}/approve
POST /api/admin/claude/tasks/{id}/cancel
POST /api/admin/plugins/claude_bridge/run
```
