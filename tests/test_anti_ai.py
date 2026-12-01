from __future__ import annotations

import asyncio
import json
import time

from raindrops import roles, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.models import LLMResponse
from raindrops.plugins.builtin.anti_ai.plugin import AntiAIPlugin


class FakeLLM:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def chat(self, messages, temperature=None, max_tokens=None):
        self.calls.append(messages)
        return LLMResponse(content=json.dumps(self.payload, ensure_ascii=False))


def test_anti_ai_plugin_updates_expression_module(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.mock_llm = False
        db = Database(settings.db_path)
        await db.connect()
        try:
            role = await roles.create_role(
                db,
                name="doki",
                bot_name="doki",
                modules=[{"title": "人设", "content": "你是 doki。"}],
            )
            user = await users.create_user(db, "50001")
            user_id = int(user["id"])
            await users.update_profile(
                db, user_id, persona_role_id=int(role["id"])
            )
            now = time.time()
            for index in range(20):
                await db.add_message(
                    user_id,
                    "assistant",
                    f"你这句话挺稳的，换个说法可能更自然 {index}",
                    ts=now - index,
                )
            llm = FakeLLM(
                {
                    "findings": [
                        {
                            "pattern": "你这句话挺稳的",
                            "why": "像在评价用户的话，而不是接住内容",
                            "fix": "直接回应用户说的事，不要先评价这句话",
                        }
                    ],
                    "module_content": (
                        "不要评价对方刚说的话（例如“你这句话挺稳的”“你说得很有道理”），"
                        "直接接内容或表达自己的反应。少用“首先、其次、总的来说”这类连接词。"
                    ),
                    "changes": ["新增表达禁忌"],
                    "confidence": 0.9,
                }
            )
            plugin = AntiAIPlugin()
            plugin._core = settings
            plugin._db = db
            plugin._llm = llm
            plugin._registry = None
            result = await plugin.review_user(
                user_id,
                values={
                    "min_messages": 5,
                    "lookback_messages": 80,
                    "auto_apply": True,
                    "max_rules": 4,
                },
            )
            assert result["updated"] is True
            assert result["status"] == "applied"
            module = await roles.find_module_by_title(
                db, int(role["id"]), "近期表达"
            )
            assert module is not None
            assert "你这句话挺稳的" in module["content"]
            events = await db.list_character_events(
                user_id, kind="anti_ai_review", limit=5
            )
            assert events and events[0]["kind"] == "anti_ai_review"
            assert "更新「近期表达」" in events[0]["summary"]
            assert await db.get_stat(user_id, "anti_ai_last_at", 0) > 0
            assert llm.calls
        finally:
            await db.close()

    asyncio.run(scenario())


def test_anti_ai_plugin_skips_too_few_messages(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.mock_llm = False
        db = Database(settings.db_path)
        await db.connect()
        try:
            role = await roles.create_role(
                db,
                name="doki",
                bot_name="doki",
                modules=[{"title": "人设", "content": "你是 doki。"}],
            )
            user = await users.create_user(db, "50002")
            user_id = int(user["id"])
            await users.update_profile(
                db, user_id, persona_role_id=int(role["id"])
            )
            await db.add_message(user_id, "assistant", "只有一条", ts=time.time())
            plugin = AntiAIPlugin()
            plugin._core = settings
            plugin._db = db
            plugin._llm = FakeLLM({})
            result = await plugin.review_user(
                user_id, values={"min_messages": 5}
            )
            assert result["ok"] is False
            assert "助手消息不足" in result["reason"]
        finally:
            await db.close()

    asyncio.run(scenario())
