from __future__ import annotations

import asyncio
import time

from raindrops import memory_graph, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.models import LLMResponse


class JsonLLM:
    def __init__(self, content: str):
        self.content = content

    async def chat(self, messages, tools=None, temperature=None):
        return LLMResponse(content=self.content)


async def _context(tmp_path):
    settings = Settings.for_test(tmp_path)
    db = Database(settings.db_path)
    await db.connect()
    user = await users.create_user(db, "10003")
    return settings, db, int(user["id"])


def test_decay_and_dormant_transition(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            now = time.time()
            episodic = await db.add_memory(
                user_id,
                "episodic",
                "很久以前的一次面试",
                "那次面试很紧张。",
                importance=3,
                strength=90,
            )
            preference = await db.add_memory(
                user_id,
                "preference",
                "不想再养宠物",
                "小白走丢以后，他还没有准备好再养宠物。",
                importance=5,
                strength=90,
            )
            await db.execute(
                "UPDATE memories SET decayed_at=? WHERE id IN (?,?)",
                (now - 200 * 86400, episodic, preference),
            )
            changed = await memory_graph.apply_decay(
                db, user_id, now=now, force=True
            )
            assert changed == 2
            first = await db.get_memory(user_id, episodic)
            second = await db.get_memory(user_id, preference)
            assert first["strength"] < 20
            assert first["status"] == "dormant"
            assert second["strength"] >= 55
            assert second["status"] == "active"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_reinforcement_revives_dormant_memory(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            memory_id = await db.add_memory(
                user_id,
                "episodic",
                "面试前的晚上",
                "他说明天要面试，有点紧张。",
                importance=3,
                strength=90,
            )
            await db.execute(
                "UPDATE memories SET status='dormant', strength=20 WHERE id=?",
                (memory_id,),
            )
            count = await db.reinforce_memories(
                user_id, [memory_id], amount=12, now=time.time()
            )
            assert count == 1
            memory = await db.get_memory(user_id, memory_id)
            assert memory["status"] == "active"
            assert memory["strength"] == 32
            assert memory["activation_count"] == 1
        finally:
            await db.close()

    asyncio.run(scenario())


def test_supersede_versions_and_graph_hides_old(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            old_id = await db.add_memory(
                user_id,
                "preference",
                "喜欢猫",
                "他以前说想养一只猫。",
                importance=4,
                keywords=["猫", "宠物"],
            )
            new_id = await db.add_memory(
                user_id,
                "preference",
                "暂时不想养宠物",
                "小白走丢以后，他改变主意，暂时不养了。",
                importance=5,
                keywords=["宠物", "小白"],
            )
            assert await db.supersede_memory(user_id, old_id, new_id) == 1
            old = await db.get_memory(user_id, old_id)
            assert old["status"] == "superseded"
            versions = await db.list_memory_versions(user_id, old_id)
            assert versions and versions[0]["reason"] == "superseded"
            graph = await memory_graph.graph_data(db, user_id)
            assert f"m:{old_id}" not in {node["id"] for node in graph["nodes"]}
            assert f"m:{new_id}" in {node["id"] for node in graph["nodes"]}
        finally:
            await db.close()

    asyncio.run(scenario())


def test_merge_moves_evidence_and_keywords(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            target = await db.add_memory(
                user_id,
                "semantic",
                "他在南京读书",
                "他在南京读书，方向和大模型安全有关。",
                importance=4,
                keywords=["南京", "学校"],
            )
            source = await db.add_memory(
                user_id,
                "semantic",
                "他准备大模型安全",
                "他最近在准备大模型安全方向的事情。",
                importance=4,
                keywords=["大模型", "安全"],
            )
            await db.add_memory_evidence(
                user_id, source, quote="最近在准备大模型安全"
            )
            merged = await db.merge_memories(user_id, target, source)
            assert merged is not None
            assert "大模型安全" in merged["content"]
            assert {item["keyword"] for item in merged["keywords"]} >= {
                "南京",
                "学校",
                "大模型",
                "安全",
            }
            old_source = await db.get_memory(user_id, source)
            assert old_source["status"] == "superseded"
            evidence = await db.list_memory_evidence(user_id, target)
            assert evidence
            assert await db.list_memory_versions(user_id, target)
            assert await db.list_memory_versions(user_id, source)
        finally:
            await db.close()

    asyncio.run(scenario())


def test_update_memory_keeps_version(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            memory_id = await db.add_memory(
                user_id,
                "semantic",
                "旧事实",
                "原来的内容。",
                importance=3,
            )
            await db.update_memory(
                user_id,
                memory_id,
                content="更正后的内容。",
                version_reason="manual_edit",
            )
            versions = await db.list_memory_versions(user_id, memory_id)
            assert len(versions) == 1
            assert versions[0]["old_content"] == "原来的内容。"
            assert versions[0]["new_content"] == "更正后的内容。"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_extraction_supersedes_old_memory(tmp_path):
    async def scenario():
        settings, db, user_id = await _context(tmp_path)
        try:
            for text in ("我之前说想养猫", "现在不想了", "小白走丢以后不敢养", "再等等"):
                await db.add_message(user_id, "user", text)
            old_id = await db.add_memory(
                user_id,
                "preference",
                "想养猫",
                "他以前说想养一只猫。",
                importance=4,
                keywords=["猫"],
            )
            llm = JsonLLM(
                '{"notes":"","memories":[{"type":"preference","title":"暂时不养宠物",'
                '"content":"小白走丢以后，他改变主意，暂时不养宠物了。",'
                '"importance":5,"confidence":0.9,"keywords":["宠物","小白"],'
                f'"supersedes_ids":[{old_id}],"quote":"现在不想了"}}],"links":[]}}'
            )
            added, _ = await memory_graph.extract_from_conversation(
                db, settings, llm, user_id, await db.recent_messages(user_id, 20)
            )
            assert added == 1
            old = await db.get_memory(user_id, old_id)
            assert old["status"] == "superseded"
            versions = await db.list_memory_versions(user_id, old_id)
            assert versions and versions[0]["reason"] == "superseded"
            memories = await db.list_memories(user_id)
            assert any("暂时不养宠物" in item["content"] for item in memories)
        finally:
            await db.close()

    asyncio.run(scenario())
