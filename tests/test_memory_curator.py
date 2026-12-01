from __future__ import annotations

import asyncio

from raindrops import state, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.llm import MockLLM
from raindrops.plugins.builtin.memory.curator import MemoryCurator
from raindrops.models import LLMResponse


class JsonLLM:
    def __init__(self, content: str):
        self.content = content
        self.calls = []

    async def chat(self, messages, tools=None, temperature=None):
        self.calls.append(messages)
        return LLMResponse(content=self.content)


async def _db_for(tmp_path):
    settings = Settings.for_test(tmp_path)
    settings.memory_auto_extract = True
    settings.memory_extract_every = 4
    settings.mock_llm = False
    db = Database(settings.db_path)
    await db.connect()
    user = await users.create_user(db, "10001")
    user_id = int(user["id"])
    await state.ensure_ready(db, user_id)
    return settings, db, user_id


def test_curator_extracts_events_and_notes(tmp_path):
    async def scenario():
        settings, db, user_id = await _db_for(tmp_path)
        try:
            for text in ("我今天去看演唱会了", "没抢到票，有点难受", "下次再抢吧", "嗯嗯"):
                await db.add_message(user_id, "user", text)
            await db.add_message(user_id, "assistant", "摸摸，下次我陪你抢")
            llm = JsonLLM(
                '{"notes":"最近因为演唱会没抢到票，情绪有点低。","events":['
                '{"d":"2026-11-25","who":"他","t":"他去看演唱会但没抢到票","tags":["演唱会","感情"]},'
                '{"d":"2026-11-25","who":"共同","t":"两人约好下次一起抢票","tags":[]}]}'
            )
            curator = MemoryCurator(db, settings, llm)
            added = await curator.extract(user_id)
            assert added == 2
            memories = await db.list_memories(user_id, limit=10)
            texts = [memory["content"] for memory in memories]
            assert any("没抢到票" in text for text in texts)
            assert any("一起抢票" in text for text in texts)
            notes = await db.get_state(user_id, "relationship_notes")
            assert "演唱会" in notes
            assert llm.calls
        finally:
            await db.close()

    asyncio.run(scenario())


def test_curator_skips_duplicate_events(tmp_path):
    async def scenario():
        settings, db, user_id = await _db_for(tmp_path)
        try:
            await db.add_message(user_id, "user", "今天面试完了")
            await db.add_message(user_id, "assistant", "怎么样")
            await db.add_message(user_id, "user", "还行")
            await db.add_message(user_id, "assistant", "那就好")
            await db.add_memory(
                user_id,
                "episodic",
                "今天面试完了",
                "2026-11-25 · 他：今天面试完了",
                importance=4,
            )
            llm = JsonLLM(
                '{"notes":"","events":[{"d":"2026-11-25","who":"他",'
                '"t":"他今天面试完了","tags":[]}]}'
            )
            curator = MemoryCurator(db, settings, llm)
            added = await curator.extract(user_id)
            assert added == 0
            memories = await db.list_memories(user_id, limit=10)
            assert len([m for m in memories if "面试" in m["content"]]) == 1
        finally:
            await db.close()

    asyncio.run(scenario())


def test_curator_note_turn_respects_threshold(tmp_path):
    async def scenario():
        settings, db, user_id = await _db_for(tmp_path)
        try:
            for text in ("在吗", "在的", "今天好累", "那就早点睡"):
                await db.add_message(
                    user_id,
                    "assistant" if text == "在的" else "user",
                    text,
                )
            llm = JsonLLM('{"notes":"","events":[]}')
            curator = MemoryCurator(db, settings, llm)
            for _ in range(3):
                await curator.note_turn(user_id)
            assert llm.calls == []
            await curator.note_turn(user_id)
            await asyncio.sleep(0.1)
            assert llm.calls
        finally:
            await db.close()

    asyncio.run(scenario())


def test_curator_accepts_legacy_array_payload(tmp_path):
    async def scenario():
        settings, db, user_id = await _db_for(tmp_path)
        try:
            for text in ("在吗", "在的", "今天好累", "那就早点睡"):
                await db.add_message(
                    user_id,
                    "user" if text != "在的" else "assistant",
                    text,
                )
            llm = JsonLLM(
                '[{"d":"2026-11-25","who":"他","t":"他今天很累","tags":[]}]'
            )
            curator = MemoryCurator(db, settings, llm)
            assert await curator.extract(user_id) == 1
        finally:
            await db.close()

    asyncio.run(scenario())
