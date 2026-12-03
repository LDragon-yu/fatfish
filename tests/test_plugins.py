from __future__ import annotations

import asyncio

from raindrops import state, users
from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database
from raindrops.engine import Engine
from raindrops.llm import MockLLM
from raindrops.models import LLMResponse, LLMToolCall
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.memory import MemoryPlugin
from raindrops.plugins.registry import PluginRegistry
from raindrops.plugins.store import PluginStore


def test_plugin_store_defaults_and_toggle(tmp_path):
    settings = Settings.for_test(tmp_path)
    settings.memory_auto_extract = False
    settings.memory_extract_every = 9
    plugin = MemoryPlugin()
    store = PluginStore(settings.data_dir)

    defaults = store.load_settings(plugin, settings)
    assert defaults["auto_extract"] is False
    assert defaults["extract_every"] == 9
    assert store.is_enabled(plugin) is True

    store.save_settings(plugin, {"auto_extract": True, "extract_every": 7})
    reloaded = store.load_settings(plugin, settings)
    assert reloaded["auto_extract"] is True
    assert reloaded["extract_every"] == 7
    assert store.settings_path(plugin.id).exists()

    store.set_enabled(plugin.id, False)
    assert store.is_enabled(plugin) is False


def test_memory_plugin_context_blocks(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            await db.set_state(user_id, "relationship_notes", "最近聊得比较近。")
            await db.add_fact(user_id, "fact", "你在南京读书。", importance=5)
            await db.add_fact(
                user_id, "event", "2026-11-20 · 他：去看演唱会", importance=3
            )
            await db.add_message(user_id, "user", "今天去看演唱会")
            plugin = MemoryPlugin()
            values = plugin.default_settings(settings)
            values.update({"core_limit": 2, "recent_events": 2, "raw_limit": 2})
            ctx = PluginContext(
                db=db,
                settings=settings,
                llm=MockLLM(),
                user_id=user_id,
                query="演唱会",
                user_text="今天去看演唱会",
                now=1.0,
                values=values,
            )
            await plugin.start(ctx)
            try:
                blocks = await plugin.context_blocks(ctx)
            finally:
                await plugin.stop()
            text = "\n\n".join(blocks)
            assert "[关系近况]" in text
            assert "最近聊得比较近" in text
            assert "[长期记忆]" in text
            assert "你在南京读书" in text
            assert "去看演唱会" in text
        finally:
            await db.close()

    asyncio.run(scenario())


def test_registry_can_disable_memory_plugin(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            await db.set_state(user_id, "relationship_notes", "关系近况测试。")
            registry = PluginRegistry(db, settings, MockLLM())
            await registry.start()
            try:
                payload = registry.admin_payload()
                assert payload["items"][0]["id"] == "memory"
                assert payload["items"][0]["enabled"] is True
                blocks = await registry.context_blocks(
                    user_id=user_id, query="", user_text=None, now=1.0
                )
                assert any("[关系近况]" in block for block in blocks)

                await registry.set_enabled("memory", False)
                blocks = await registry.context_blocks(
                    user_id=user_id, query="", user_text=None, now=1.0
                )
                assert not any(
                    "[关系近况]" in block or "[长期记忆]" in block
                    for block in blocks
                )

                await registry.set_enabled("memory", True)
                blocks = await registry.context_blocks(
                    user_id=user_id, query="", user_text=None, now=1.0
                )
                assert any("[关系近况]" in block for block in blocks)

                saved = await registry.save_settings(
                    "memory", {"core_limit": 1, "extract_every": 8}
                )
                core_field = next(
                    field for field in saved["settings"] if field["key"] == "core_limit"
                )
                assert core_field["value"] == 1
            finally:
                await registry.stop()
        finally:
            await db.close()

    asyncio.run(scenario())


class CountingLLM:
    def __init__(self):
        self.calls = 0

    async def chat(self, messages, tools=None, temperature=None):
        self.calls += 1
        return None


def test_memory_plugin_respects_auto_extract_false(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.memory_auto_extract = True
        settings.mock_llm = False
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            llm = CountingLLM()
            plugin = MemoryPlugin()
            values = plugin.default_settings(settings)
            values["auto_extract"] = False
            ctx = PluginContext(
                db=db,
                settings=settings,
                llm=llm,
                user_id=user_id,
                now=1.0,
                values=values,
            )
            await plugin.start(ctx)
            try:
                await plugin.on_turn(ctx)
            finally:
                await plugin.stop()
            assert llm.calls == 0
        finally:
            await db.close()

    asyncio.run(scenario())


class DualLLM:
    """聊天时发文字；记忆整理时返回 JSON。"""

    def __init__(self):
        self.extractions = 0

    async def chat(self, messages, tools=None, temperature=None):
        if tools:
            return LLMResponse(
                content=None,
                tool_calls=[
                    LLMToolCall(
                        id="t1",
                        name="send_text",
                        arguments={"text": "嗯嗯", "delay": 0},
                    )
                ],
            )
        self.extractions += 1
        return LLMResponse(
            content='{"notes":"最近聊得挺自然。","events":['
            '{"d":"2026-11-25","who":"他","t":"他今天去看了演唱会","tags":["演唱会"]}]}'
        )


def test_engine_runs_memory_plugin_after_turns(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.memory_auto_extract = True
        settings.memory_extract_every = 4
        settings.mock_llm = False
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            llm = DualLLM()
            registry = PluginRegistry(db, settings, llm)
            await registry.start()
            try:
                context = ContextBuilder(db, settings)
                context.plugins = registry
                engine = Engine(db, settings, llm, context)
                engine.plugins = registry
                for text in ("在吗", "今天去看了演唱会", "人好多", "有点累"):
                    await engine.handle_user_message(user_id, text)
                for _ in range(20):
                    await asyncio.sleep(0.01)
                    memories = await db.list_memories(user_id, limit=10)
                    if any("演唱会" in memory["content"] for memory in memories):
                        break
                assert llm.extractions >= 1
                memories = await db.list_memories(user_id, limit=10)
                assert any("演唱会" in memory["content"] for memory in memories)
                notes = await db.get_state(user_id, "relationship_notes")
                assert "自然" in notes
            finally:
                await registry.stop()
        finally:
            await db.close()

    asyncio.run(scenario())
