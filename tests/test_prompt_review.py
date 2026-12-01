from __future__ import annotations

import asyncio
import json
import time

from raindrops import prompt_review, roles, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.models import LLMResponse


class JsonLLM:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    async def chat(self, messages, tools=None, temperature=None, max_tokens=None):
        self.calls += 1
        return LLMResponse(content=json.dumps(self.payload, ensure_ascii=False))


def test_prompt_review_proposes_module_and_updates_notes(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10004")
            user_id = int(user["id"])
            role = await roles.create_role(
                db, name="测试角色", bot_name="小测"
            )
            await db.execute(
                "UPDATE users SET persona_role_id=? WHERE id=?",
                (int(role["id"]), user_id),
            )
            now = time.time()
            for index in range(50):
                await db.add_message(
                    user_id,
                    "user" if index % 2 == 0 else "assistant",
                    f"最近第 {index} 条聊天，聊了工作和周末安排。",
                    ts=now - (50 - index) * 60,
                )
            llm = JsonLLM(
                {
                    "relationship_notes": "最近聊工作比较多，周末想休息。",
                    "module_content": "相处时先听他说完，不急着给方案。\n他提到周末时，可以顺着问安排。",
                    "persona_patch": "最近说话更愿意先听他把话说完，再给出自己的判断。",
                    "changes": ["新增：先听他说完"],
                    "evidence": ["最近聊天"],
                    "confidence": 0.8,
                }
            )
            result = await prompt_review.run_for_user(
                db,
                settings,
                llm,
                user_id,
                role_id=int(role["id"]),
                interval_days=1,
                min_messages=10,
                auto_notes=True,
                auto_module=False,
                force=True,
            )
            assert result["ok"] is True
            assert result["status"] == "pending"
            assert result["module_proposed"] is True
            notes = await db.get_state(user_id, "relationship_notes")
            assert "周末" in notes
            modules = await roles.list_modules(db, int(role["id"]))
            assert any(module["title"] == "近期人设" for module in modules)
            reviews = await db.list_prompt_reviews(status="pending")
            assert reviews and reviews[0]["module_title"] == "长期关系与相处"

            await prompt_review.apply_review(db, reviews[0])
            block = await db.get_state(user_id, "relationship_prompt")
            assert "先听他说完" in block
            updated = await db.get_prompt_review(int(reviews[0]["id"]))
            assert updated is not None and updated["status"] == "applied"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_prompt_review_skips_without_enough_messages(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10005")
            user_id = int(user["id"])
            role = await roles.create_role(db, name="测试角色二")
            await db.execute(
                "UPDATE users SET persona_role_id=? WHERE id=?",
                (int(role["id"]), user_id),
            )
            await db.add_message(user_id, "user", "只有一条", ts=time.time())
            llm = JsonLLM({"relationship_notes": "不该写入", "module_content": ""})
            result = await prompt_review.run_for_user(
                db,
                settings,
                llm,
                user_id,
                role_id=int(role["id"]),
                interval_days=1,
                min_messages=10,
                force=True,
            )
            assert result["ok"] is False
            assert await db.list_prompt_reviews() == []
            assert await db.get_state(user_id, "relationship_notes", "") == ""
        finally:
            await db.close()

    asyncio.run(scenario())
