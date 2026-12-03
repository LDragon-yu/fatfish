from __future__ import annotations

import asyncio

import pytest

from raindrops import prompts, roles, users
from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database
from raindrops.engine import Engine
from raindrops.llm import MockLLM
from raindrops.plugins import PluginRegistry


def test_role_modules_and_assignment(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            role = await roles.create_role(
                db,
                name="测试角色",
                bot_name="小雨",
                description="测试",
                modules=[
                    {"title": "人设", "content": "你是小雨，这是角色模块。"},
                    {"title": "补充", "content": "补充模块。"},
                ],
            )
            assert role["module_count"] == 2
            modules = await roles.list_modules(db, int(role["id"]))
            assert [m["title"] for m in modules] == ["人设", "补充"]
            assert roles.render_modules(
                modules, bot_name="小雨", user_name="你"
            ) == "你是小雨，这是角色模块。\n\n补充模块。"

            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await users.update_profile(
                db, user_id, persona_role_id=int(role["id"]), bot_name="旧名字"
            )
            assigned = await users.get_user(db, user_id)
            assert assigned is not None
            assert assigned["persona_role_name"] == "测试角色"
            assert users.bot_name_for(assigned, settings) == "小雨"

            with pytest.raises(ValueError):
                await roles.delete_role(db, int(role["id"]))

            await users.update_profile(
                db, user_id, persona_role_id=0
            )
            cleared = await users.get_user(db, user_id)
            assert cleared is not None
            assert users.bot_name_for(cleared, settings) == "旧名字"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_per_user_plugin_switches(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        registry = PluginRegistry(db, settings, MockLLM())
        await registry.start()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await db.add_fact(
                user_id, "fact", "这是一条只应该出现在记忆里的长期事实。", importance=5
            )

            assert await registry.is_enabled_for(user_id, "memory") is True
            payload = await registry.user_plugins_payload(user_id)
            memory = next(item for item in payload if item["id"] == "memory")
            assert memory["override"] is None
            assert memory["effective"] is True

            await registry.set_user_enabled(user_id, "memory", False)
            assert await registry.is_enabled_for(user_id, "memory") is False
            payload = await registry.user_plugins_payload(user_id)
            memory = next(item for item in payload if item["id"] == "memory")
            assert memory["override"] is False
            assert memory["effective"] is False

            builder = ContextBuilder(db, settings)
            builder.plugins = registry
            messages = await builder.build(
                user_id, "user", user_text="记得那条长期事实吗"
            )
            assert "这是一条只应该出现在记忆里的长期事实。" not in messages[0]["content"]

            await registry.set_user_enabled(user_id, "memory", None)
            assert await registry.is_enabled_for(user_id, "memory") is True
            messages = await builder.build(
                user_id, "user", user_text="记得那条长期事实吗"
            )
            assert "这是一条只应该出现在记忆里的长期事实。" in messages[0]["content"]

            engine = Engine(db, settings, MockLLM(), ContextBuilder(db, settings))
            engine.plugins = registry
            names = {
                tool.get("function", {}).get("name")
                for tool in await engine._tools_for(user_id)
            }
            assert "remember" in names
            await registry.set_user_enabled(user_id, "memory", False)
            names = {
                tool.get("function", {}).get("name")
                for tool in await engine._tools_for(user_id)
            }
            assert "remember" not in names
        finally:
            await registry.stop()
            await db.close()

    asyncio.run(scenario())
