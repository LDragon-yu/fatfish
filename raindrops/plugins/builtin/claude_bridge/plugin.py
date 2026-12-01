from __future__ import annotations

import json
import time
from typing import Any, Mapping

from ....character import service as character_service
from ....config import Settings
from ...base import Plugin, PluginContext, SettingField

_TOOL_ASK = {
    "type": "function",
    "function": {
        "name": "ask_claude",
        "description": (
            "把想做的研究、学习、创作或实现任务交给本机 Claude Code 桥。"
            "适合多步查证、读多篇论文/资料、写综述、系统学习一个主题、写代码/做工具，"
            "或任何现有工具做不到、需要 Claude 帮忙的事。"
            "研究/学习任务会自动排队；动作任务需要管理员批准。"
            "提交后不要假装已经完成，等结果回来再分享。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["research", "learn", "action"],
                    "description": "research=查资料/了解任何话题，learn=系统学习/整理一个主题，action=请求实现/修改/做东西",
                },
                "title": {"type": "string", "description": "不超过 40 字的任务标题"},
                "goal": {"type": "string", "description": "你希望 Claude 帮你完成什么，越具体越好"},
                "context": {
                    "type": "string",
                    "description": "必要的背景；不要放聊天隐私、密钥或无关个人信息",
                },
                "priority": {"type": "integer", "description": "1–5，默认 3"},
            },
            "required": ["kind", "title", "goal"],
        },
    },
}

_TOOL_CHECK = {
    "type": "function",
    "function": {
        "name": "check_claude_task",
        "description": "查看自己提交的 Claude 任务状态和结果。task_id 省略时返回最近几条。",
        "parameters": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer", "description": "可选：任务编号"},
            },
            "required": [],
        },
    },
}


def _clip(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split()).strip()[:limit]


class ClaudeBridgePlugin(Plugin):
    id = "claude_bridge"
    name = "Claude 桥"
    version = "1.0.0"
    description = "把研究、学习、创作或想做的事放进本地 Claude Code 任务队列。"
    data_page = "claude"
    default_enabled = True
    settings_schema = (
        SettingField(
            "allow_research",
            "允许研究/学习任务",
            "bool",
            True,
            help="只读任务会自动进入队列，由本地 Claude Code worker 处理。",
        ),
        SettingField(
            "allow_actions",
            "允许动作任务",
            "bool",
            False,
            help="动作任务必须管理员在 Claude 页批准后才会执行。",
        ),
        SettingField(
            "daily_limit",
            "每天最多任务数",
            "int",
            8,
            min=1,
            max=50,
        ),
        SettingField(
            "max_context_chars",
            "任务上下文上限",
            "int",
            4000,
            min=500,
            max=8000,
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self._db = None
        self._values: dict[str, Any] = {}

    async def start(self, ctx: PluginContext) -> None:
        self._db = ctx.db
        self._values = dict(ctx.values)

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)

    def tools(self) -> list[dict[str, Any]]:
        return [_TOOL_ASK, _TOOL_CHECK]

    def default_settings(self, core: Settings) -> dict[str, Any]:
        return super().default_settings(core)

    async def handle_tool(
        self, name: str, args: dict[str, Any], ctx: PluginContext
    ) -> dict[str, Any] | None:
        if name not in {"ask_claude", "check_claude_task"}:
            return None
        if self._db is None or ctx.user_id is None:
            return {"ok": False, "error": "Claude 桥未启动"}
        db = self._db
        user_id = int(ctx.user_id)
        if name == "check_claude_task":
            try:
                task_id = int(args.get("task_id") or 0)
            except (TypeError, ValueError):
                task_id = 0
            if task_id:
                task = await db.get_agent_task(task_id)
                if task is None or int(task["user_id"]) != user_id:
                    return {"ok": False, "error": "任务不存在"}
                return {"ok": True, "task": self._task_public(task, include_result=True)}
            tasks = await db.list_agent_tasks(user_id, limit=5)
            return {
                "ok": True,
                "tasks": [self._task_public(task, include_result=False) for task in tasks],
            }

        kind = str(args.get("kind") or "research").strip().lower()
        if kind not in {"research", "learn", "action"}:
            kind = "research"
        title = _clip(args.get("title"), 120)
        goal = _clip(args.get("goal"), 2000)
        context = _clip(args.get("context"), int(self._values.get("max_context_chars", 4000)))
        if len(goal) < 4:
            return {"ok": False, "error": "任务目标太短"}
        try:
            priority = max(1, min(5, int(args.get("priority") or 3)))
        except (TypeError, ValueError):
            priority = 3
        if kind in {"research", "learn"} and not bool(self._values.get("allow_research", True)):
            return {"ok": False, "error": "研究/学习任务未启用"}
        if kind == "action" and not bool(self._values.get("allow_actions", False)):
            return {"ok": False, "error": "动作任务未启用，需要管理员在插件设置里开启"}
        limit = max(1, int(self._values.get("daily_limit", 8)))
        count = await db.count_agent_tasks_since(user_id, time.time() - 86400)
        if count >= limit:
            return {"ok": False, "error": "今天交给 Claude 的任务已经到上限"}
        requires_approval = kind == "action"
        task_id = await db.add_agent_task(
            user_id,
            kind,
            title or goal[:40],
            goal,
            context=context,
            requires_approval=requires_approval,
            priority=priority,
            meta={"requested_by": "doki"},
        )
        try:
            await character_service.record_event(
                db,
                user_id,
                "claude_task",
                source="claude_bridge",
                summary=title or goal[:80],
                meta={"task_id": task_id, "kind": kind, "requires_approval": requires_approval},
                level=2,
            )
        except Exception:  # noqa: BLE001 - audit is best effort
            pass
        return {
            "ok": True,
            "task_id": task_id,
            "status": "waiting_approval" if requires_approval else "pending",
            "note": "已交给 Claude Code；完成前不要编造结果。",
        }

    async def context_blocks(self, ctx: PluginContext) -> list[str]:
        if self._db is None or ctx.user_id is None:
            return []
        try:
            rows = await self._db.unseen_agent_results(int(ctx.user_id), limit=3)
        except Exception:  # noqa: BLE001 - context is best effort
            return []
        if not rows:
            return []
        lines = []
        seen_ids = []
        for row in rows:
            seen_ids.append(int(row["id"]))
            summary = self._result_summary(row)
            if summary:
                lines.append(f"- #{row['id']} {row.get('title') or '任务'}：{summary}")
        await self._db.mark_agent_results_seen(int(ctx.user_id), seen_ids)
        if not lines:
            return []
        return ["[Claude 帮过忙]\n" + "\n".join(lines)]

    @staticmethod
    def _result_summary(row: dict[str, Any]) -> str:
        raw = str(row.get("result") or "").strip()
        if not raw:
            return ""
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            return _clip(raw, 240)
        if isinstance(payload, dict):
            for key in ("summary", "answer", "result"):
                value = payload.get(key)
                if value:
                    return _clip(value, 240)
        return _clip(raw, 240)

    @staticmethod
    def _task_public(task: dict[str, Any], *, include_result: bool) -> dict[str, Any]:
        data = {
            "id": int(task["id"]),
            "kind": task.get("kind"),
            "title": task.get("title"),
            "status": task.get("status"),
            "created_at": task.get("created_at"),
            "finished_at": task.get("finished_at"),
            "error": task.get("error"),
        }
        if include_result:
            data["result"] = ClaudeBridgePlugin._result_summary(task)
        return data
