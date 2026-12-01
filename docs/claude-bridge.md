# 本地 Claude Code 桥

doki 可以通过 `ask_claude` 把研究、学习、创作或任何想做的事放进 `agent_tasks` 队列；
本机 Claude Code worker 领取只读任务，完成后把结构化结果写回 `agent_tasks`。

## 流程

```text
doki / 工具 ask_claude
      ↓
agent_tasks (pending / waiting_approval)
      ↓
scripts/claude_bridge_worker.py
      ↓
本机 claude -p --permission-mode plan（WebSearch/WebFetch/Read/Glob/Grep）
      ↓
agent_tasks.result
      ↓
插件 context_blocks 注入 [Claude 帮过忙]，或 check_claude_task 查询
```

## 任务类型

- `research`：查资料/了解任何话题，输出 summary / key_points / sources / note；
- `learn`：系统学习或整理任何主题，输出可转述的知识笔记；
- `action`：请求实现/修改/做东西；任何现有工具做不到的事都可以走这里，默认需要管理员在「Claude」页批准，P0 只排队，
  动作执行器后续接入（必须用独立 worktree、diff 和测试）。

不限于学习：画画、逛贴吧、做小工具、整理资料、研究一个兴趣点都可以提交；只是查一条最新消息优先用 `web_search`。

## 启动

默认 worker 使用 **DeepSeek 的 Anthropic 兼容接口** 驱动本机 Claude Code，不需要 Claude 登录：

```powershell
python scripts\claude_bridge_worker.py --provider deepseek
```

它会把 `DEEPSEEK_API_KEY` 作为 `ANTHROPIC_AUTH_TOKEN`，把
`https://api.deepseek.com/anthropic` 作为 `ANTHROPIC_BASE_URL`；Claude Code 的工具循环
（MCP、结构化输出）照常运行。联网由本地 MCP server `scripts/raindrops_mcp.py` 提供
`web_search` / `web_fetch`，走 DeepSeek 官方联网接口。

如果要用真正的 Claude 账号/CLI，先 `claude auth login`，再用：

```powershell
python scripts\claude_bridge_worker.py --provider claude
```

Windows 也可以双击 `scripts\windows\start_claude_bridge.cmd`（默认 DeepSeek）。

## 配置

插件「Claude 桥」：

- `allow_research`：允许研究/学习任务，默认开；
- `allow_actions`：允许动作任务，默认关；
- `daily_limit`：每用户每 24 小时最多任务数；
- `max_context_chars`：任务上下文上限。

## 安全边界

- 只读任务只允许 WebSearch / WebFetch / Read / Glob / Grep；
- `Bash` / `Edit` / `Write` / `NotebookEdit` 在只读 worker 中被明确禁用；
- 动作任务必须先进入 `waiting_approval`，在管理台「Claude」页批准；
- 任务内容不要放密钥、聊天隐私或无关个人信息；网页内容一律视为不可信资料；
- worker 心跳写入 `stats`，管理台显示在线状态；结果和错误可在「Claude」页查看。

## 管理接口

```text
GET  /api/admin/claude/tasks?status=&limit=
GET  /api/admin/claude/status
POST /api/admin/claude/tasks/{id}/approve
POST /api/admin/claude/tasks/{id}/cancel
```
