from __future__ import annotations

import asyncio

from raindrops import roles, state, users
from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database
from raindrops.llm import MockLLM
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.role import RolePlugin


def test_role_plugin_defaults_and_role_name_precedence(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.bot_name = "测试角色"
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            role = await roles.create_role(
                db, name="角色 A", bot_name="小A"
            )
            await users.update_profile(
                db, user_id, persona_role_id=int(role["id"]), bot_name="旧名字"
            )
            assigned = await users.get_user(db, user_id)
            plugin = RolePlugin()
            values = plugin.default_settings(settings)
            ctx = PluginContext(
                db=db,
                settings=settings,
                llm=MockLLM(),
                values=values,
            )
            await plugin.start(ctx)
            try:
                assert plugin.available is True
                assert plugin.default_bot_name == "测试角色"
                assert assigned is not None
                assert plugin.bot_name_for(assigned) == "小A"
            finally:
                await plugin.stop()
        finally:
            await db.close()

    asyncio.run(scenario())


def test_role_plugin_uses_role_modules_and_defaults_when_disabled(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            role = await roles.create_role(
                db,
                name="模块角色",
                bot_name="模块名",
                modules=[
                    {
                        "title": "人设",
                        "content": "这是角色模块人设，你是{bot_name}。",
                    }
                ],
            )
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            await users.update_profile(
                db, user_id, persona_role_id=int(role["id"])
            )
            plugin = RolePlugin()
            values = plugin.default_settings(settings)
            ctx = PluginContext(
                db=db,
                settings=settings,
                llm=MockLLM(),
                values=values,
            )
            builder = ContextBuilder(db, settings)
            builder.role = plugin

            await plugin.start(ctx)
            try:
                messages = await builder.build(user_id, "user", user_text="你好")
                assert "这是角色模块人设，你是模块名。" in messages[0]["content"]
            finally:
                await plugin.stop()

            messages = await builder.build(user_id, "user", user_text="你好")
            system = messages[0]["content"]
            assert "这是角色模块人设" not in system
            assert "24 岁" in system
        finally:
            await db.close()

    asyncio.run(scenario())
