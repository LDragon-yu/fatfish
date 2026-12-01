from __future__ import annotations

import asyncio
from datetime import datetime

from raindrops import memory_graph, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.models import LLMResponse


class JsonLLM:
    def __init__(self, content: str):
        self.content = content
        self.calls = 0

    async def chat(self, messages, tools=None, temperature=None):
        self.calls += 1
        return LLMResponse(content=self.content)


async def _context(tmp_path):
    settings = Settings.for_test(tmp_path)
    db = Database(settings.db_path)
    await db.connect()
    user = await users.create_user(db, "10001")
    return settings, db, int(user["id"])


def test_extract_creates_memories_keywords_and_evidence(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            for text in (
                "今天路过宠物店又看到一只白猫",
                "我还是没准备好再养",
                "怕再经历一次小白走丢",
                "再等等吧",
            ):
                await db.add_message(user_id, "user", text)
            await db.add_message(user_id, "assistant", "嗯，不着急")
            llm = JsonLLM(
                '{"notes":"他还在想小白的事。","memories":['
                '{"type":"preference","title":"暂时不想养宠物",'
                '"content":"小白走丢以后，他还没有准备好再养宠物。",'
                '"importance":5,"confidence":0.92,'
                '"keywords":[{"text":"小白","kind":"entity"},{"text":"宠物","kind":"theme"}],'
                '"related_ids":[],"quote":"我还是没准备好再养","happened_at":"2026-11-23"}],'
                '"links":[]}'
            )
            added, notes = await memory_graph.extract_from_conversation(
                db, settings, llm, user_id, await db.recent_messages(user_id, 20)
            )
            assert added == 1
            assert "小白" in notes
            memories = await db.list_memories(user_id)
            assert memories and memories[0]["title"] == "暂时不想养宠物"
            assert {item["keyword"] for item in memories[0]["keywords"]} == {"小白", "宠物"}
            evidence = await db.list_memory_evidence(user_id, int(memories[0]["id"]))
            assert evidence and "准备好" in evidence[0]["quote"]

            activation = await memory_graph.activate(db, user_id, "宠物")
            assert activation["items"]
            assert activation["items"][0]["direct"] is True

            graph = await memory_graph.graph_data(db, user_id, core_label="doki")
            assert any(node["kind"] == "memory" for node in graph["nodes"])
            assert any(node["kind"] == "keyword" for node in graph["nodes"])
            assert any(link["kind"] == "keyword" for link in graph["links"])
        finally:
            await db.close()

    asyncio.run(scenario())


def test_extract_skips_duplicate_and_links_related(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            for text in ("在吗", "今天面试完了", "感觉一般", "等结果吧"):
                await db.add_message(user_id, "user", text)
            existing_id = await db.add_memory(
                user_id,
                "episodic",
                "今天面试完了",
                "2026-11-25 · 他：今天面试完了",
                importance=4,
            )
            llm = JsonLLM(
                '{"notes":"","memories":['
                '{"type":"episodic","title":"面试结束","content":"今天面试完了，感觉一般。",'
                '"importance":3,"confidence":0.8,"keywords":["面试"],'
                f'"related_ids":[{existing_id}],"quote":"今天面试完了"}}],'
                '"links":[]}'
            )
            added, _ = await memory_graph.extract_from_conversation(
                db, settings, llm, user_id, await db.recent_messages(user_id, 20)
            )
            assert added == 0
            memories = await db.list_memories(user_id)
            assert len([item for item in memories if "面试" in item["content"]]) == 1
            evidence = await db.list_memory_evidence(user_id, existing_id)
            assert evidence
        finally:
            await db.close()

    asyncio.run(scenario())


def test_activation_spreads_and_archived_hidden(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            first = await db.add_memory(
                user_id,
                "semantic",
                "小白走丢了",
                "他养过一只白猫小白，后来走丢了。",
                importance=5,
                keywords=["小白", "宠物"],
            )
            second = await db.add_memory(
                user_id,
                "preference",
                "暂时不养新的宠物",
                "因为小白的离开，他暂时不想再养宠物。",
                importance=5,
                keywords=["宠物"],
            )
            await db.add_memory_edge(user_id, first, second, weight=0.9)
            activation = await memory_graph.activate(db, user_id, "小白", limit=10)
            ids = [item["id"] for item in activation["items"]]
            assert f"m:{first}" in ids
            assert f"m:{second}" in ids

            await db.update_memory_status(user_id, second, "archived")
            graph = await memory_graph.graph_data(db, user_id)
            node_ids = {node["id"] for node in graph["nodes"]}
            assert f"m:{second}" not in node_ids
            graph_all = await memory_graph.graph_data(
                db, user_id, include_archived=True
            )
            assert f"m:{second}" in {node["id"] for node in graph_all["nodes"]}
        finally:
            await db.close()

    asyncio.run(scenario())


def test_build_memory_blocks_uses_graph(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            await db.add_memory(
                user_id,
                "preference",
                "不想再养宠物",
                "小白走丢以后，他还没有准备好再养宠物。",
                importance=5,
                keywords=["宠物", "小白"],
                happened_at=datetime(2026, 11, 23, 12, tzinfo=settings.tz).timestamp(),
            )
            blocks = await memory_graph.build_memory_blocks(
                db, settings, user_id, "宠物"
            )
            joined = "\n".join(blocks)
            assert "[长期记忆]" in joined
            assert "再养宠物" in joined
            assert "2026-11-23" in joined
        finally:
            await db.close()

    asyncio.run(scenario())


def test_build_memory_blocks_prioritizes_query_memory(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            for index in range(12):
                await db.add_memory(
                    user_id,
                    "preference",
                    f"稳定偏好 {index}",
                    f"这是一条无关但高重要度的稳定偏好 {index}。",
                    importance=5,
                    keywords=["其他"],
                )
            await db.add_memory(
                user_id,
                "preference",
                "本命是陈奕迅",
                "Doki 的本命是陈奕迅，但还没看过他的现场。",
                importance=3,
                keywords=["陈奕迅"],
            )
            blocks = await memory_graph.build_memory_blocks(
                db, settings, user_id, "你喜欢陈奕迅吗", core_limit=10, max_lines=14
            )
            joined = "\n".join(blocks)
            assert "本命是陈奕迅" in joined
            assert joined.index("本命是陈奕迅") < joined.index("稳定偏好")

            unknown = await memory_graph.build_memory_blocks(
                db, settings, user_id, "你不是喜欢周桢斌吗", core_limit=10, max_lines=14
            )
            assert "没有检索到与这句话直接相关的长期记忆" in "\n".join(unknown)
        finally:
            await db.close()

    asyncio.run(scenario())


def test_migration_copies_facts_and_adds_auto_keywords(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10002")
            user_id = int(user["id"])
            await db.add_fact(
                user_id,
                "event",
                "2026-11-25 · 他：今天去面试了，有点紧张",
                importance=4,
            )
            await db.execute("PRAGMA user_version=4")
        finally:
            await db.close()

        db = Database(settings.db_path)
        await db.connect()
        try:
            rows = await db.fetchall(
                "SELECT * FROM memories WHERE user_id=1"
            )
            assert len(rows) == 1
            memory = await db.get_memory(1, int(rows[0]["id"]))
            assert memory is not None
            assert memory["type"] == "episodic"
            assert memory["legacy_fact_id"] is not None
            assert memory["keywords"]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_context_injects_graph_memory(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            await db.add_memory(
                user_id,
                "preference",
                "不想再养宠物",
                "小白走丢以后，他还没有准备好再养宠物。",
                importance=5,
                keywords=["宠物", "小白"],
            )
            from raindrops.context import ContextBuilder

            context = ContextBuilder(db, settings)
            messages = await context.build(
                user_id, "user", user_text="小白的事情还是很难过"
            )
            system = str(messages[0]["content"])
            assert "[长期记忆]" in system
            assert "再养宠物" in system
        finally:
            await db.close()

    asyncio.run(scenario())
