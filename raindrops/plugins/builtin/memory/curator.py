from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from ....character import service as character_service
from ....config import Settings
from ....db import Database
from ....llm import LLMClient
from .... import memory_graph

logger = logging.getLogger(__name__)


class MemoryCurator:
    """把聊天里新出现的内容抽取成记忆图谱节点。

    每聊若干轮抽一次，写入 memories / 关键词 / 关系边 / 证据链，
    关系近况写进 state.relationship_notes。
    """

    def __init__(
        self,
        db: Database,
        settings: Settings,
        llm: LLMClient | None,
        values: dict[str, Any] | None = None,
    ):
        self.db = db
        self.settings = settings
        self.llm = llm
        self.values: dict[str, Any] = dict(values or {})
        self._tasks: dict[int, asyncio.Task[None]] = {}
        self._closed = False

    def update_runtime(
        self,
        db: Database,
        settings: Settings,
        llm: LLMClient | None,
        values: dict[str, Any] | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.llm = llm
        if values is not None:
            self.values = dict(values)

    async def note_turn(
        self,
        user_id: int,
        *,
        values: dict[str, Any] | None = None,
        settings: Settings | None = None,
        llm: LLMClient | None = None,
    ) -> None:
        runtime_values = dict(self.values if values is None else values)
        runtime_settings = settings or self.settings
        runtime_llm = self.llm if llm is None else llm
        if (
            not bool(
                runtime_values.get(
                    "auto_extract", runtime_settings.memory_auto_extract
                )
            )
            or runtime_settings.mock_llm
            or runtime_llm is None
            or self._closed
        ):
            return
        user_id = int(user_id)
        every = max(
            4,
            int(
                runtime_values.get(
                    "extract_every", runtime_settings.memory_extract_every
                )
            ),
        )
        counter = int(await self.db.get_stat(user_id, "memory_turn_counter", 0) or 0) + 1
        running = self._tasks.get(user_id)
        if running is not None and not running.done():
            counter = min(every, counter)
        await self.db.set_stat(user_id, "memory_turn_counter", counter)
        if counter < every or (running is not None and not running.done()):
            return
        await self.db.set_stat(user_id, "memory_turn_counter", 0)
        task = asyncio.create_task(
            self.extract(
                user_id,
                values=runtime_values,
                settings=runtime_settings,
                llm=runtime_llm,
            ),
            name=f"raindrops-memory-{user_id}",
        )
        self._tasks[user_id] = task
        task.add_done_callback(
            lambda finished, uid=user_id: self._forget_task(uid, finished)
        )

    def _forget_task(self, user_id: int, finished: asyncio.Task[None]) -> None:
        current = self._tasks.get(user_id)
        if current is finished:
            self._tasks.pop(user_id, None)

    async def extract(
        self,
        user_id: int,
        *,
        values: dict[str, Any] | None = None,
        settings: Settings | None = None,
        llm: LLMClient | None = None,
    ) -> int:
        """抽取一次；返回新增记忆数。失败只记日志，不影响聊天。"""
        runtime_values = dict(self.values if values is None else values)
        runtime_settings = settings or self.settings
        runtime_llm = self.llm if llm is None else llm
        if runtime_llm is None:
            return 0
        user_id = int(user_id)
        try:
            rows = await self.db.recent_messages(user_id, 20)
        except Exception:  # noqa: BLE001 - curation is best effort
            logger.exception("读取最近聊天失败 user=%s", user_id)
            return 0
        notes = str(await self.db.get_state(user_id, "relationship_notes", "") or "")
        max_items = max(1, min(20, int(runtime_values.get("max_events", 8))))
        try:
            added, _ = await memory_graph.extract_from_conversation(
                self.db,
                runtime_settings,
                runtime_llm,
                user_id,
                rows,
                max_items=max_items,
                notes=notes,
            )
        except Exception:  # noqa: BLE001 - curation must not break chat
            logger.exception("记忆抽取失败 user=%s", user_id)
            return 0
        if added:
            logger.info("自动记忆新增 %s 条 user=%s", added, user_id)
            try:
                await character_service.record_event(
                    self.db,
                    user_id,
                    "memory_extract",
                    source="memory",
                    summary=f"整理出 {added} 条新记忆",
                    meta={"added": added},
                    ts=time.time(),
                )
            except Exception:  # noqa: BLE001 - audit must not break curation
                pass
        return added

    @staticmethod
    def _parse_payload(content: str) -> dict[str, Any] | None:
        return memory_graph.parse_json_payload(content)

    async def close(self) -> None:
        self._closed = True
        tasks = [task for task in self._tasks.values() if not task.done()]
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks.clear()
