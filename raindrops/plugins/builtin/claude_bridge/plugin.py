from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Mapping

from ....agent_runner import (
    BACKEND_OPTIONS,
    AgentConfig,
    detect_available_backends,
    execute_agent_task,
    recover_stale_tasks,
    resolve_backend,
)
from ....character import service as character_service
from ....config import Settings
from ....db import Database
from ...base import Plugin, PluginContext, SettingField

logger = logging.getLogger(__name__)

_TOOL_ASK = {
    "type": "function",
    "function": {
        "name": "ask_claude",
        "description": "把多步研究、论文阅读、综述或代码实现任务提交给本地 Agent 队列（提交后别假装已完成）。",
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["research", "learn", "action"],
                    "description": "research=查资料，learn=学习整理，action=写代码/修改（需批准）",
                },
                "title": {"type": "string", "description": "任务标题（<=40字）"},
                "goal": {"type": "string", "description": "具体目标"},
                "context": {"type": "string", "description": "必要背景（不含隐私/密钥）"},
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
        "description": "查看自己提交的本地 Agent 任务状态和结果。task_id 省略时返回最近几条。",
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


def _int_value(
    values: Mapping[str, Any], key: str, default: int, low: int, high: int
) -> int:
    try:
        return max(low, min(high, int(values.get(key, default))))
    except (TypeError, ValueError):
        return default


class ClaudeBridgePlugin(Plugin):
    id = "claude_bridge"
    name = "本地 Agent 桥"
    version = "2.0.0"
    description = (
        "通用本地 Agent 任务桥：支持 Claude Code / Codex / Gemini / OpenCode / "
        "内置联网 Agent / 任意自定义命令，启用后随核心自动在后台处理任务队列。"
    )
    data_page = "claude"
    default_enabled = True
    settings_schema = (
        SettingField(
            "auto_start_worker",
            "随核心自动启动后台 Worker",
            "bool",
            True,
            help="开启后随 Raindrops 核心自动在后台拉起任务执行器，一键启动即刻在线，无需另开窗口。",
        ),
        SettingField(
            "agent_backend",
            "Agent 后端",
            "select",
            "auto",
            options=BACKEND_OPTIONS,
            help=(
                "auto=自动探测本机可用 Agent（Claude/Codex/Gemini/OpenCode），"
                "都未安装时回退内置联网 Agent；custom=自定义任意 CLI 命令。"
            ),
        ),
        SettingField(
            "agent_command",
            "CLI 路径或自定义命令模板",
            "text",
            "",
            help=(
                "留空使用默认命令；custom 模式填完整模板（支持 {prompt}/{prompt_file}/"
                "{schema_file}/{mcp_config}/{cwd}，不写 prompt 占位符则自动通过 stdin 传入）。"
            ),
        ),
        SettingField(
            "agent_args",
            "附加 CLI 参数（可选）",
            "text",
            "",
            help="可选：追加给 Agent CLI 的参数，例如指定模型或额外选项。",
        ),
        SettingField(
            "agent_env",
            "附加环境变量（可选）",
            "text",
            "",
            help="可选：传给 Agent 进程的环境变量，用分号或换行分隔，格式 KEY=VALUE。",
        ),
        SettingField(
            "allow_research",
            "允许研究/学习任务",
            "bool",
            True,
            help="只读任务会自动进入队列，由本地 Agent worker 异步处理。",
        ),
        SettingField(
            "allow_actions",
            "允许动作任务",
            "bool",
            False,
            help="动作任务必须管理员在「Agent 任务」页批准后才会进入执行队列。",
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
        SettingField(
            "poll_interval",
            "轮询间隔（秒）",
            "int",
            5,
            min=2,
            max=120,
            help="后台 worker 检查待处理队列的频率。",
        ),
        SettingField(
            "task_timeout",
            "单任务超时（秒）",
            "int",
            180,
            min=30,
            max=1800,
        ),
        SettingField(
            "max_turns",
            "最大工具轮数",
            "int",
            12,
            min=1,
            max=50,
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self._db: Database | None = None
        self._core: Settings | None = None
        self._llm = None
        self._registry = None
        self._values: dict[str, Any] = {}
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._running = False
        self._explicit_worker_flag = False
        self._running_task_id: int | None = None
        self._last_backend: str = ""
        self._worker_lock = asyncio.Lock()

    def _agent_config(self) -> AgentConfig:
        return AgentConfig.from_values(self._values)

    @property
    def available(self) -> bool:
        if not self._running or self._core is None:
            return False
        cfg = self._agent_config()
        if not bool(self._values.get("auto_start_worker", True)):
            return True
        if cfg.backend == "auto":
            return True
        backends = {
            item["id"]: item
            for item in detect_available_backends(self._core, cfg)
        }
        info = backends.get(cfg.backend)
        return bool(info and info.get("available")) or (
            cfg.backend == "builtin" and self._llm is not None
        )

    def _should_run_embedded_worker(self) -> bool:
        if not self._running or self._db is None or self._core is None:
            return False
        if not bool(self._values.get("auto_start_worker", True)):
            return False
        # mock 模式下的独立单测未显式开启 auto_start_worker 时不自启后台轮询，
        # 避免和手动 claim_agent_task 测试产生竞争或遗留未关闭任务。
        if self._core.mock_llm and not self._explicit_worker_flag:
            return False
        return True

    async def start(self, ctx: PluginContext) -> None:
        await self.stop()
        self._db = ctx.db
        self._core = ctx.settings
        self._llm = ctx.llm
        self._registry = ctx.registry
        self._explicit_worker_flag = (
            bool((ctx.values or {}).get("auto_start_worker"))
            and (ctx.registry is None or not hasattr(ctx.registry, "store"))
        )
        self._values = dict(ctx.values or {})
        self._closed = False
        self._running = True
        await self._sync_worker()

    async def stop(self) -> None:
        self._closed = True
        self._running = False
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._running_task_id = None

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._explicit_worker_flag = "auto_start_worker" in values
        self._values = dict(values)
        await self._sync_worker()

    async def _sync_worker(self) -> None:
        want = self._should_run_embedded_worker()
        if not want:
            task = self._task
            self._task = None
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            return
        # 更新心跳与后端元信息，便于管理台与启动器立刻看到在线状态
        await self._write_heartbeat(time.time())
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(
                self._worker_loop(), name="raindrops-agent-bridge"
            )

    async def _write_heartbeat(self, now: float) -> None:
        if self._db is None or self._core is None:
            return
        cfg = self._agent_config()
        resolved = resolve_backend(cfg, self._core, has_llm=(self._llm is not None))
        self._last_backend = resolved
        try:
            await self._db.set_stat(0, "claude_bridge_heartbeat", now)
            await self._db.set_stat(
                0,
                "agent_bridge_worker",
                {
                    "mode": "plugin",
                    "backend": cfg.backend,
                    "resolved_backend": resolved,
                    "running_task_id": self._running_task_id,
                    "updated_at": now,
                },
            )
        except Exception:  # noqa: BLE001 - heartbeat is best effort
            pass

    async def _worker_loop(self) -> None:
        heartbeat = 0.0
        try:
            while not self._closed:
                now = time.time()
                if now - heartbeat >= 25:
                    await self._write_heartbeat(now)
                    heartbeat = now
                interval = _int_value(self._values, "poll_interval", 5, 2, 120)
                try:
                    processed = await self.process_one()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - worker must stay alive
                    logger.exception("本地 Agent 桥后台循环异常")
                    processed = False
                if not processed:
                    await asyncio.sleep(interval)
        except asyncio.CancelledError:
            return

    async def _user_runtime_for(self, user_id: int):
        settings = self._core
        llm = self._llm
        web = None
        if self._registry is not None:
            settings_fn = getattr(self._registry, "settings_for_user", None)
            if settings_fn is not None and user_id:
                try:
                    settings = await settings_fn(int(user_id))
                except Exception:  # noqa: BLE001
                    pass
            llm_fn = getattr(self._registry, "llm_for_user", None)
            if llm_fn is not None and user_id:
                try:
                    llm = await llm_fn(int(user_id))
                except Exception:  # noqa: BLE001
                    pass
            web_plugin = self._registry.get("web") if hasattr(self._registry, "get") else None
            if web_plugin is not None and getattr(web_plugin, "available", False):
                web = web_plugin
        return settings, llm, web

    async def process_one(self) -> bool:
        """尝试认领并执行一条待处理的只读任务；无任务返回 False。"""
        if self._db is None or self._core is None:
            return False
        if self._worker_lock.locked():
            return False
        async with self._worker_lock:
            cfg = self._agent_config()
            now = time.time()
            await recover_stale_tasks(self._db, now=now, timeout=cfg.timeout)
            resolved = resolve_backend(cfg, self._core, has_llm=(self._llm is not None))
            worker_id = f"plugin:{resolved}"
            task = await self._db.claim_agent_task(worker_id, ("research", "learn"))
            if task is None:
                return False
            self._running_task_id = int(task["id"])
            await self._write_heartbeat(time.time())
            try:
                user_id = int(task.get("user_id") or 0)
                user_settings, user_llm, web = await self._user_runtime_for(user_id)
                await execute_agent_task(
                    self._db,
                    user_settings or self._core,
                    task,
                    cfg,
                    llm=user_llm,
                    web=web,
                )
            finally:
                self._running_task_id = None
                await self._write_heartbeat(time.time())
            return True

    async def run_now(self) -> dict[str, Any]:
        """管理台“立即运行”：立刻检查队列并处理一条待执行任务。"""
        processed = await self.process_one()
        status = await self.status_snapshot()
        return {
            "processed": processed,
            "backend": status["resolved_backend"],
            "mode": status["mode"],
        }

    async def status_snapshot(self) -> dict[str, Any]:
        now = time.time()
        heartbeat = 0.0
        worker_meta: dict[str, Any] = {}
        if self._db is not None:
            try:
                heartbeat = float(
                    await self._db.get_stat(0, "claude_bridge_heartbeat", 0) or 0
                )
                raw_meta = await self._db.get_stat(0, "agent_bridge_worker", None)
                if isinstance(raw_meta, dict):
                    worker_meta = raw_meta
            except Exception:  # noqa: BLE001
                pass
        embedded_running = bool(self._task is not None and not self._task.done())
        alive = embedded_running or bool(heartbeat and now - heartbeat < 120)
        cfg = self._agent_config()
        backends = (
            detect_available_backends(self._core, cfg)
            if self._core is not None
            else []
        )
        resolved = (
            resolve_backend(cfg, self._core, has_llm=(self._llm is not None))
            if self._core is not None
            else cfg.backend
        )
        if embedded_running:
            mode = "plugin"
        elif alive:
            mode = str(worker_meta.get("mode") or "external")
            if worker_meta.get("resolved_backend"):
                resolved = str(worker_meta["resolved_backend"])
        else:
            mode = "stopped"
        return {
            "worker_alive": alive,
            "mode": mode,
            "auto_start_worker": bool(self._values.get("auto_start_worker", True)),
            "backend": cfg.backend,
            "resolved_backend": resolved,
            "running_task_id": self._running_task_id,
            "heartbeat": heartbeat,
            "age_seconds": round(max(0.0, now - heartbeat), 1) if heartbeat else None,
            "available_backends": backends,
        }

    async def health_summary(self) -> dict[str, Any]:
        snap = await self.status_snapshot()
        return {
            "worker_alive": snap["worker_alive"],
            "mode": snap["mode"],
            "backend": snap["backend"],
            "resolved_backend": snap["resolved_backend"],
            "auto_start_worker": snap["auto_start_worker"],
        }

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
            return {"ok": False, "error": "本地 Agent 桥未启动"}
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
            return {"ok": False, "error": "今天交给本地 Agent 的任务已经到上限"}
        requires_approval = kind == "action"
        task_id = await db.add_agent_task(
            user_id,
            kind,
            title or goal[:40],
            goal,
            context=context,
            requires_approval=requires_approval,
            priority=priority,
            meta={"requested_by": "assistant"},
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
            "note": "已提交给本地 Agent 队列；完成前不要编造结果。",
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
        return ["[后台 Agent 查到的结果]\n" + "\n".join(lines)]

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
            "worker": task.get("worker"),
            "created_at": task.get("created_at"),
            "finished_at": task.get("finished_at"),
            "error": task.get("error"),
        }
        if include_result:
            data["result"] = ClaudeBridgePlugin._result_summary(task)
        return data
