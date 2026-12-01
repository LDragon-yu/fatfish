from __future__ import annotations

import asyncio
import time
from datetime import datetime

from raindrops import users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.llm import MockLLM
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.proactive import ProactivePlugin
from raindrops.scheduler import Scheduler
from raindrops.tools import ToolExecutor


def _local_ts(settings, hour, minute=0):
    return datetime(2026, 11, 25, hour, minute, tzinfo=settings.tz).timestamp()


def test_proactive_plugin_windows_cap_and_gap(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            plugin = ProactivePlugin()
            values = plugin.default_settings(settings)
            values.update(
                {
                    "windows": "09:00-10:00",
                    "daily_cap": 1,
                    "min_gap_minutes": 60,
                }
            )
            ctx = PluginContext(
                db=db, settings=settings, llm=MockLLM(), values=values
            )
            await plugin.start(ctx)
            try:
                inside = _local_ts(settings, 9, 30)
                outside = _local_ts(settings, 11, 0)
                assert await plugin.allow_now(user_id, inside) is True
                assert await plugin.allow_now(user_id, outside) is False
                assert await plugin.next_allowed_at(user_id, outside) > outside

                await plugin.record_sent(user_id, inside)
                assert await plugin.allow_now(user_id, inside + 5 * 60) is False
                next_at = await plugin.next_allowed_at(user_id, inside + 5 * 60)
                assert next_at > inside + 5 * 60

                next_day = inside + 24 * 3600
                assert await plugin.allow_now(user_id, next_day) is True
            finally:
                await plugin.stop()
        finally:
            await db.close()

    asyncio.run(scenario())


def test_scheduler_defers_when_proactive_plugin_blocks(tmp_path):
    class BlockingPlugin:
        available = True

        async def allow_now(self, user_id, now):
            return False

        async def next_allowed_at(self, user_id, now):
            return now + 600

        async def record_sent(self, user_id, now):
            raise AssertionError("不应记录")

    class FakeEngine:
        is_busy = False

        async def precheck_thought(self, user_id, thought):
            return {"action": "fire"}

        async def handle_proactive(self, user_id, thought):
            raise AssertionError("不应触发")

    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.proactive_enabled = True
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            thought_id = await db.schedule_thought(
                user_id, time.time() - 5, "问问他面试"
            )
            scheduler = Scheduler(FakeEngine(), db, settings)
            scheduler.proactive = BlockingPlugin()
            processed = await scheduler.run_once()
            assert processed == 0
            row = (
                await db.fetchall(
                    "SELECT * FROM scheduled_thoughts WHERE id=?", (thought_id,)
                )
            )[0]
            assert row["status"] == "pending"
            assert row["due_at"] > time.time() + 500
        finally:
            await db.close()

    asyncio.run(scenario())


def test_tool_schedule_think_uses_plugin_bounds(tmp_path):
    class Bounds:
        min_think_minutes = 10
        max_think_minutes = 20

    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            executor = ToolExecutor(db, settings, 1, proactive=Bounds())
            result = await executor.execute("schedule_think", {"in_minutes": 1})
            assert result["in_minutes"] == 10.0
            result = await executor.execute("schedule_think", {"in_minutes": 999})
            assert result["in_minutes"] == 20.0
        finally:
            await db.close()

    asyncio.run(scenario())
