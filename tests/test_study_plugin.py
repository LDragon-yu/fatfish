from __future__ import annotations

import asyncio
import json

from raindrops import state, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.llm import MockLLM
from raindrops.models import LLMResponse
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.study import StudyPlugin


class FakeWeb:
    available = True

    async def search(self, query, count=None):
        return [
            {
                "index": 1,
                "title": "资料 A",
                "url": "https://example.com/a",
                "snippet": "摘要",
            }
        ]

    async def fetch(self, url):
        return {
            "url": url,
            "title": "资料 A",
            "content": "这是一段公开资料的正文。",
            "truncated": False,
        }


class FakeRegistry:
    def __init__(self, web):
        self.web = web

    def get(self, plugin_id):
        return self.web if plugin_id == "web" else None


class StudyLLM:
    def __init__(self):
        self.calls = 0

    async def chat(self, messages, tools=None, temperature=None):
        self.calls += 1
        text = " ".join(
            str(message.get("content") or "")
            for message in messages
            if message.get("role") == "user"
        )
        if "自习模式" in text:
            return LLMResponse(
                content=json.dumps(
                    {"topic": "大模型安全新闻", "query": "大模型安全 新闻"},
                    ensure_ascii=False,
                )
            )
        return LLMResponse(
            content=json.dumps(
                {
                    "notes": [
                        {
                            "title": "大模型安全新进展",
                            "summary": "看到有新的安全评测方法。"
                            + "论文给了具体数据集、指标和对比结果。" * 15,
                            "thought": "我觉得这类评测更适合防守方先跑一遍，"
                            "再决定模型怎么部署；可以跟对方聊聊实际取舍。",
                            "source_url": "https://example.com/a",
                            "tags": ["AI", "安全"],
                        }
                    ]
                },
                ensure_ascii=False,
            )
        )


def test_study_plugin_collects_notes_and_context(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.mock_llm = False
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(
                db, "10001", role="owner", status="active"
            )
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            web = FakeWeb()
            plugin = StudyPlugin()
            values = plugin.default_settings(settings)
            values.update(
                {
                    "share": True,
                    "share_delay_minutes": 10,
                    "max_pages": 1,
                    "max_notes": 2,
                }
            )
            ctx = PluginContext(
                db=db,
                settings=settings,
                llm=StudyLLM(),
                user_id=user_id,
                values=values,
                registry=FakeRegistry(web),
            )
            await plugin.start(ctx)
            try:
                added = await plugin.study_user(user_id, web)
                assert added == 1
                notes = await db.list_knowledge_notes(user_id)
                assert len(notes) == 1
                assert notes[0]["source_url"] == "https://example.com/a"
                assert notes[0]["title"] == "大模型安全新进展"
                assert len(notes[0]["summary"]) > 240
                assert notes[0]["thought"].startswith("我觉得")

                thoughts = await db.list_pending_thoughts(user_id)
                assert thoughts and "大模型安全新闻" in thoughts[0]["reason"]

                blocks = await plugin.context_blocks(
                    PluginContext(
                        db=db,
                        settings=settings,
                        llm=ctx.llm,
                        user_id=user_id,
                        query="大模型安全",
                        values=values,
                    )
                )
                assert any("[你最近自己看到的]" in block for block in blocks)
                assert any("大模型安全新进展" in block for block in blocks)
                assert any("我的想法" in block for block in blocks)

                assert await plugin.study_user(user_id, web) == 0
                assert len(await db.list_knowledge_notes(user_id)) == 1
            finally:
                await plugin.stop()
        finally:
            await db.close()

    asyncio.run(scenario())


def test_knowledge_note_search_and_delete(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            note_id = await db.add_knowledge_note(
                user_id,
                topic="大模型安全",
                title="新评测方法",
                summary="看到一种新的安全评测方法。",
                source_url="https://example.com/a",
                tags="AI,安全",
            )
            found = await db.search_knowledge_notes(user_id, "安全评测")
            assert found and found[0]["id"] == note_id
            assert await db.delete_knowledge_note(user_id, note_id) == 1
            assert await db.list_knowledge_notes(user_id) == []
        finally:
            await db.close()

    asyncio.run(scenario())
