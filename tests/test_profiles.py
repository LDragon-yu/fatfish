from __future__ import annotations

import asyncio

from raindrops import prompts, users, voices
from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database


def test_user_prompt_files_do_not_override_role_system(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            prompts.save_prompt(
                settings,
                "persona",
                "这是旧版用户私有提示词，不应进入新的角色 system prompt。",
                user_id,
            )
            builder = ContextBuilder(db, settings)
            messages = await builder.build(
                user_id, "user", user_text="在吗"
            )
            system = messages[0]["content"]
            assert "这是旧版用户私有提示词" not in system
            assert "24 岁" in system
        finally:
            await db.close()

    asyncio.run(scenario())


def test_context_uses_user_bot_name(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001", bot_name="小乙")
            user_id = int(user["id"])
            messages = await ContextBuilder(db, settings).build(
                user_id, "user", user_text="在吗"
            )
            assert "你是小乙" in messages[0]["content"]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_owner_bot_name_survives_ensure_owner(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            owner = await users.create_user(
                db, "10001", role="owner", status="active", bot_name="旧名字"
            )
            settings.owner_qq = "10001"
            updated = await users.ensure_owner(db, settings)
            assert updated is not None
            assert updated["bot_name"] == "旧名字"

            changed = await users.update_profile(
                db, int(owner["id"]), bot_name="新名字"
            )
            assert changed["bot_name"] == "新名字"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_voice_profiles_are_shared_and_assignable(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            first = await users.create_user(db, "10001")
            second = await users.create_user(db, "10002")
            first_id = int(first["id"])
            second_id = int(second["id"])

            first_profile = await voices.create_profile(
                db, first_id, name="甲的声线", provider="mimo",
                mode="preset", voice_name="甲",
            )
            second_profile = await voices.create_profile(
                db, second_id, name="乙的声线", provider="mimo",
                mode="preset", voice_name="乙",
            )

            listed = await voices.list_profiles(db)
            assert {item["id"] for item in listed} == {
                first_profile["id"],
                second_profile["id"],
            }

            await voices.assign_profile(db, first_id, first_profile["id"])
            await voices.assign_profile(db, second_id, second_profile["id"])
            assert (await voices.get_active(db, first_id))["id"] == first_profile["id"]
            assert (await voices.get_active(db, second_id))["id"] == second_profile["id"]

            await voices.assign_profile(db, first_id, second_profile["id"])
            assert (await voices.get_active(db, first_id))["id"] == second_profile["id"]
            assert (await voices.get_active(db, second_id))["id"] == second_profile["id"]

            await voices.archive_profile(db, second_profile["id"])
            assert (await voices.get_active(db, first_id))["id"] == first_profile["id"]
            assert (await voices.get_active(db, second_id))["id"] == first_profile["id"]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_last_voice_profile_can_be_deleted_without_auto_recreate(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            profile = await voices.create_profile(
                db,
                0,
                name="唯一音色",
                provider="breeze",
                mode="voice_id",
                voice_uri="test-voice-id",
            )
            await voices.ensure_default_profile(db, settings, 0)
            await voices.delete_profile(db, profile["id"])
            assert await voices.list_profiles(db) == []
            assert await voices.ensure_default_profile(db, settings, 0) is None
        finally:
            await db.close()

    asyncio.run(scenario())
