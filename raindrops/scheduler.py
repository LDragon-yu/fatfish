from __future__ import annotations

import asyncio
import inspect
import logging
import time
from datetime import datetime
from typing import Any

from . import users
from .character import service as character_service
from .config import Settings
from .db import Database
from .engine import Engine

logger = logging.getLogger(__name__)

AUTONOMY_TOPIC = "自主时间"


def autonomy_outcome_summary(result: Any) -> tuple[str, int]:
    """把一次自主时间的工具调用压缩成账本摘要。"""
    if result is None:
        return "没有产生结果", 1
    if getattr(result, "error", None):
        return f"处理出错：{str(result.error)[:160]}", 2
    calls = list(getattr(result, "tool_calls", []) or [])
    names = [str(getattr(call, "name", "")) for call in calls]
    outgoing = list(getattr(result, "outgoing", []) or [])
    reasons = []
    for call in calls:
        if str(getattr(call, "name", "")) != "no_op":
            continue
        args = getattr(call, "arguments", {}) or {}
        reason = " ".join(str(args.get("reason") or "").split()).strip()
        if reason:
            reasons.append(reason)
    parts: list[str] = []
    major = False
    if "browse_douyin" in names:
        parts.append("开始刷抖音")
        major = True
    if "web_search" in names or "web_fetch" in names:
        parts.append("查了资料")
    if "ask_claude" in names:
        parts.append("给 Claude 提了任务")
        major = True
    if "record_autonomy_request" in names:
        parts.append("记下了想做的事")
        major = True
    if "send_sticker" in names:
        parts.append("发了表情包")
        major = True
    if outgoing:
        parts.append(f"发了 {len(outgoing)} 条消息")
        major = True
    if "remember" in names or "update_tag" in names:
        parts.append("记了点东西")
    if not parts and "schedule_think" in names:
        parts.append("安排了下次思考")
    if not parts and "no_op" in names:
        detail = f"：{reasons[0][:160]}" if reasons else ""
        parts.append(f"没做什么{detail}")
    if not parts:
        parts.append("没有动作")
    return "、".join(parts)[:300], 2 if major else 1



class Scheduler:
    def __init__(self, engine: Engine, db: Database, settings: Settings):
        self.engine = engine
        self.engine_for = None
        self.plugin_values_for = None
        self.db = db
        self.settings = settings
        self.proactive = None
        self.life = None
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    async def _proactive_values(self, user_id: int) -> dict | None:
        if self.plugin_values_for is None:
            return None
        try:
            return await self.plugin_values_for(
                int(user_id), "proactive"
            )
        except Exception:  # noqa: BLE001 - per-user values are best effort
            logger.exception("读取用户主动策略配置失败 user=%s", user_id)
            return None

    @staticmethod
    def _accepts_values(method) -> bool:
        try:
            return len(inspect.signature(method).parameters) >= 3
        except (TypeError, ValueError):
            return True

    async def _allow_now(
        self, user_id: int, now: float, values: dict | None
    ) -> bool:
        if values is not None and self._accepts_values(
            self.proactive.allow_now
        ):
            return bool(
                await self.proactive.allow_now(user_id, now, values)
            )
        return bool(await self.proactive.allow_now(user_id, now))

    async def _next_allowed_at(
        self, user_id: int, now: float, values: dict | None
    ) -> float:
        if values is not None and self._accepts_values(
            self.proactive.next_allowed_at
        ):
            return float(
                await self.proactive.next_allowed_at(user_id, now, values)
            )
        return float(await self.proactive.next_allowed_at(user_id, now))

    def _active(self) -> bool:
        if self.proactive is not None:
            return bool(self.proactive.available)
        return bool(self.settings.proactive_enabled)

    async def start(self) -> None:
        self._stop.clear()
        await self.db.reset_processing_thoughts()
        await self._seed_if_needed()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="raindrops-scheduler")

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
            self._task = None

    async def _seed_if_needed(self) -> None:
        """Give every active user a first chance to be proactive after a restart."""
        if not self._active():
            return
        default_delay = (
            self.proactive.seed_minutes if self.proactive is not None else 30
        )
        for user in await users.active_users(self.db):
            user_id = int(user["id"])
            engine = (
                await self.engine_for(user_id)
                if self.engine_for is not None
                else self.engine
            )
            if getattr(engine, "plugins", None) is not None and not await engine.plugins.is_enabled_for(
                user_id, "proactive"
            ):
                continue
            if await self.db.count_pending_thoughts(user_id) > 0:
                continue
            if await self.db.count_messages(user_id) <= 0:
                continue
            values = await self._proactive_values(user_id)
            if self.proactive is not None:
                seed_fn = getattr(self.proactive, "seed_minutes_for", None)
                delay_minutes = (
                    seed_fn(values)
                    if callable(seed_fn)
                    else int(self.proactive.seed_minutes)
                )
            else:
                delay_minutes = default_delay
            await self.db.schedule_thought(
                user_id,
                time.time() + delay_minutes * 60,
                "看看要不要主动找对方",
            )
            logger.info(
                "已为用户 %s 播种一条 %s 分钟后的主动思考",
                user_id,
                delay_minutes,
            )

    async def run_once(self) -> int:
        if not self._active():
            return 0
        processed = 0
        for user in await users.active_users(self.db):
            user_id = int(user["id"])
            engine = (
                await self.engine_for(user_id)
                if self.engine_for is not None
                else self.engine
            )
            if engine.is_busy:
                continue
            if getattr(engine, "plugins", None) is not None and not await engine.plugins.is_enabled_for(
                user_id, "proactive"
            ):
                continue
            now = time.time()
            values = await self._proactive_values(user_id)
            due = await self.db.due_thoughts(user_id, now)
            for thought in due:
                thought_topic = str(thought.get("topic") or "")
                thought_reason = str(thought.get("reason") or "")
                is_autonomy = (
                    thought_topic == AUTONOMY_TOPIC
                    or thought_reason.startswith(AUTONOMY_TOPIC)
                )
                if self.life is not None and getattr(self.life, "available", False):
                    life_enabled = True
                    if getattr(engine, "plugins", None) is not None:
                        life_enabled = await engine.plugins.is_enabled_for(
                            user_id, "life"
                        )
                    if life_enabled:
                        life_values = None
                        if self.plugin_values_for is not None:
                            try:
                                life_values = await self.plugin_values_for(
                                    int(user_id), "life"
                                )
                            except Exception:  # noqa: BLE001
                                life_values = None
                        awake_at = await self.life.sleep_defer_until(
                            user_id, now, life_values
                        )
                        if awake_at is not None and awake_at > now + 60:
                            await self.db.update_thought(
                                user_id, thought["id"], due_at=awake_at
                            )
                            logger.info(
                                "熟睡期间暂缓主动触发 user=%s thought=%s 到 %s",
                                user_id,
                                thought["id"],
                                datetime.fromtimestamp(
                                    awake_at, self.settings.tz
                                ).strftime("%m-%d %H:%M"),
                            )
                            continue
                if self.proactive is not None and not await self._allow_now(
                    user_id, now, values
                ):
                    next_at = await self._next_allowed_at(
                        user_id, now, values
                    )
                    await self.db.update_thought(
                        user_id, thought["id"], due_at=next_at
                    )
                    logger.info(
                        "主动策略暂缓 user=%s thought=%s 到 %s",
                        user_id,
                        thought["id"],
                        datetime.fromtimestamp(
                            next_at, self.settings.tz
                        ).strftime("%m-%d %H:%M"),
                    )
                    continue
                precheck = getattr(engine, "precheck_thought", None)
                if precheck is not None and not is_autonomy:
                    check = await precheck(user_id, thought)
                    action = str(check.get("action") or "fire")
                    if action == "cancel":
                        await self.db.mark_thought(thought["id"], "cancelled")
                        logger.info(
                            "主动思考预检取消 user=%s thought=%s reason=%s",
                            user_id,
                            thought["id"],
                            check.get("reason") or "",
                        )
                        continue
                    if action == "revise":
                        new_reason = str(check.get("new_reason") or "").strip()
                        if new_reason:
                            new_topic = str(check.get("new_topic") or "").strip()
                            await self.db.update_thought(
                                user_id,
                                thought["id"],
                                reason=new_reason,
                                topic=new_topic,
                            )
                            thought = {
                                **thought,
                                "reason": new_reason,
                                "topic": new_topic,
                            }
                            logger.info(
                                "主动思考预检改写 user=%s thought=%s -> %s",
                                user_id,
                                thought["id"],
                                new_reason,
                            )
                await self.db.mark_thought(thought["id"], "processing")
                try:
                    await character_service.record_event(
                        self.db,
                        user_id,
                        "thought_fired",
                        source="scheduler",
                        summary=str(thought.get("reason") or thought.get("topic") or ""),
                        meta={"thought_id": thought.get("id")},
                    )
                except Exception:  # noqa: BLE001 - audit must not block firing
                    pass
                try:
                    result = await engine.handle_proactive(user_id, thought)
                    await self.db.mark_thought(thought["id"], "done")
                    if (
                        self.proactive is not None
                        and result is not None
                        and getattr(result, "outgoing", None)
                    ):
                        await self.proactive.record_sent(user_id, time.time())
                    if is_autonomy:
                        try:
                            summary, level = autonomy_outcome_summary(result)
                            tools = [
                                str(getattr(call, "name", ""))
                                for call in (
                                    getattr(result, "tool_calls", []) or []
                                )
                            ]
                            await character_service.record_event(
                                self.db,
                                user_id,
                                "autonomy_result",
                                source="autonomy",
                                summary=summary,
                                meta={
                                    "thought_id": thought.get("id"),
                                    "tools": tools,
                                    "outgoing": len(
                                        getattr(result, "outgoing", []) or []
                                    ),
                                },
                                ts=time.time(),
                                level=level,
                            )
                        except Exception:  # noqa: BLE001 - audit best effort
                            pass
                    processed += 1
                except Exception:  # noqa: BLE001 - keep the thought for retry
                    logger.exception("主动思考处理失败，恢复为 pending")
                    await self.db.mark_thought(thought["id"], "pending")
                    if is_autonomy:
                        try:
                            await character_service.record_event(
                                self.db,
                                user_id,
                                "autonomy_result",
                                source="autonomy",
                                summary="自主时间处理失败，稍后重试",
                                meta={"thought_id": thought.get("id")},
                                ts=time.time(),
                                level=2,
                            )
                        except Exception:  # noqa: BLE001
                            pass
        return processed

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.run_once()
            except Exception:  # noqa: BLE001 - scheduler must keep running
                logger.exception("调度器循环异常")
            try:
                await asyncio.wait_for(
                    self._stop.wait(),
                    timeout=max(1, self.settings.scheduler_interval_seconds),
                )
            except asyncio.TimeoutError:
                pass
