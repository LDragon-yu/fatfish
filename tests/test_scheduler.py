from __future__ import annotations

import asyncio
import time

from raindrops import users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.scheduler import Scheduler


class FakeEngine:
    def __init__(self, precheck=None):
        self.calls = []
        self.precheck = precheck

    @property
    def is_busy(self):
        return False

    async def precheck_thought(self, user_id, thought):
        if self.precheck is None:
            return {"action": "fire"}
        return self.precheck

    async def handle_proactive(self, user_id, thought):
        self.calls.append((user_id, thought))


def test_run_once_processes_due_thought(tmp_path):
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
            engine = FakeEngine()
            scheduler = Scheduler(engine, db, settings)

            processed = await scheduler.run_once()
            assert processed == 1
            assert len(engine.calls) == 1
            assert engine.calls[0][0] == user_id
            assert engine.calls[0][1]["id"] == thought_id

            row = (
                await db.fetchall(
                    "SELECT * FROM scheduled_thoughts WHERE id=?", (thought_id,)
                )
            )[0]
            assert row["status"] == "done"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_seed_only_when_history_exists_and_no_pending(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.proactive_enabled = True
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            engine = FakeEngine()
            scheduler = Scheduler(engine, db, settings)
            await scheduler._seed_if_needed()
            assert await db.count_pending_thoughts(user_id) == 0

            await db.add_message(user_id, "user", "你好")
            await scheduler._seed_if_needed()
            assert await db.count_pending_thoughts(user_id) == 1
        finally:
            await db.close()

    asyncio.run(scenario())


def test_precheck_cancel_skips_thought(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.proactive_enabled = True
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            thought_id = await db.schedule_thought(
                user_id, time.time() - 5, "问问组会"
            )
            engine = FakeEngine(
                precheck={"action": "cancel", "reason": "下午已经聊过组会"}
            )
            scheduler = Scheduler(engine, db, settings)

            processed = await scheduler.run_once()
            assert processed == 0
            assert engine.calls == []
            row = (
                await db.fetchall(
                    "SELECT * FROM scheduled_thoughts WHERE id=?", (thought_id,)
                )
            )[0]
            assert row["status"] == "cancelled"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_precheck_revise_updates_thought(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.proactive_enabled = True
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            thought_id = await db.schedule_thought(
                user_id, time.time() - 5, "提醒关灯，顺便问问组会"
            )
            engine = FakeEngine(
                precheck={
                    "action": "revise",
                    "reason": "组会已经聊过",
                    "new_reason": "只提醒他关灯",
                    "new_topic": "",
                }
            )
            scheduler = Scheduler(engine, db, settings)

            processed = await scheduler.run_once()
            assert processed == 1
            assert engine.calls
            assert engine.calls[0][1]["reason"] == "只提醒他关灯"
            row = (
                await db.fetchall(
                    "SELECT * FROM scheduled_thoughts WHERE id=?", (thought_id,)
                )
            )[0]
            assert row["status"] == "done"
            assert row["reason"] == "只提醒他关灯"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_autonomy_outcome_summary():
    from types import SimpleNamespace

    from raindrops.scheduler import autonomy_outcome_summary

    def call(name, **arguments):
        return SimpleNamespace(name=name, arguments=arguments)

    summary, level = autonomy_outcome_summary(
        SimpleNamespace(
            tool_calls=[call("no_op", reason="刚说完晚安，等早上")],
            outgoing=[],
            error=None,
        )
    )
    assert "没做什么" in summary
    assert "刚说完晚安" in summary
    assert level == 1

    summary, level = autonomy_outcome_summary(
        SimpleNamespace(
            tool_calls=[call("browse_douyin", keywords="历史")],
            outgoing=[],
            error=None,
        )
    )
    assert "开始刷抖音" in summary
    assert level == 2

    summary, level = autonomy_outcome_summary(
        SimpleNamespace(
            tool_calls=[call("web_search", query="AI")],
            outgoing=[SimpleNamespace(kind="text")],
            error=None,
        )
    )
    assert "查了资料" in summary
    assert "发了 1 条消息" in summary
    assert level == 2

    summary, level = autonomy_outcome_summary(None)
    assert "没有产生结果" in summary
    assert level == 1
