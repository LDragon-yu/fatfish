from __future__ import annotations

import asyncio

from raindrops import users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.claude_bridge import ClaudeBridgePlugin


async def _setup(tmp_path, *, allow_actions=False):
    settings = Settings.for_test(tmp_path)
    db = Database(settings.db_path)
    await db.connect()
    user = await users.create_user(db, "10006")
    user_id = int(user["id"])
    plugin = ClaudeBridgePlugin()
    await plugin.start(
        PluginContext(
            db=db,
            settings=settings,
            user_id=user_id,
            values={"allow_research": True, "allow_actions": allow_actions, "daily_limit": 8},
        )
    )
    return settings, db, user_id, plugin


def test_research_task_enqueues_and_context_delivers(tmp_path):
    async def scenario():
        settings, db, user_id, plugin = await _setup(tmp_path)
        try:
            result = await plugin.handle_tool(
                "ask_claude",
                {"kind": "research", "title": "了解一个话题", "goal": "查一下这个话题"},
                PluginContext(db=db, settings=settings, user_id=user_id),
            )
            assert result and result["ok"] is True
            assert result["status"] == "pending"
            task_id = int(result["task_id"])
            task = await db.get_agent_task(task_id)
            assert task is not None and task["kind"] == "research"
            claimed = await db.claim_agent_task("worker", ("research", "learn"))
            assert claimed is not None and int(claimed["id"]) == task_id
            await db.complete_agent_task(
                task_id,
                result='{"summary":"这是结果","sources":["https://example.com"]}',
            )
            blocks = await plugin.context_blocks(
                PluginContext(db=db, settings=settings, user_id=user_id)
            )
            assert blocks and "这是结果" in blocks[0]
            assert await db.unseen_agent_results(user_id) == []
        finally:
            await db.close()

    asyncio.run(scenario())


def test_action_requires_approval_and_worker_skips_it(tmp_path):
    async def scenario():
        settings, db, user_id, plugin = await _setup(tmp_path, allow_actions=True)
        try:
            result = await plugin.handle_tool(
                "ask_claude",
                {"kind": "action", "title": "改一个页面", "goal": "实现一个功能"},
                PluginContext(db=db, settings=settings, user_id=user_id),
            )
            assert result and result["ok"] is True
            assert result["status"] == "waiting_approval"
            task_id = int(result["task_id"])
            assert await db.claim_agent_task("worker") is None
            await db.approve_agent_task(task_id)
            task = await db.get_agent_task(task_id)
            assert task is not None and task["status"] == "pending"
            assert await db.claim_agent_task("worker") is None
        finally:
            await db.close()

    asyncio.run(scenario())


def test_action_disabled_returns_error(tmp_path):
    async def scenario():
        settings, db, user_id, plugin = await _setup(tmp_path)
        try:
            result = await plugin.handle_tool(
                "ask_claude",
                {"kind": "action", "title": "改一个页面", "goal": "实现一个功能"},
                PluginContext(db=db, settings=settings, user_id=user_id),
            )
            assert result and result["ok"] is False
            assert await db.list_agent_tasks(user_id) == []
        finally:
            await db.close()

    asyncio.run(scenario())
