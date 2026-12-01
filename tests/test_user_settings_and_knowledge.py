from __future__ import annotations

import asyncio
import json
import time

from raindrops import user_settings, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.llm import MockLLM
from raindrops.plugins.registry import PluginRegistry


def test_user_settings_inherit_and_override(tmp_path):
    base = Settings.for_test(tmp_path)
    base.deepseek_api_key = "global-key"
    base.deepseek_model = "global-model"
    overrides = {
        "DEEPSEEK_MODEL": "user-model",
        "RAINDROPS_TEMPERATURE": 0.65,
    }
    merged = user_settings.settings_for(base, overrides)
    assert merged.deepseek_model == "user-model"
    assert merged.deepseek_api_key == "global-key"
    assert abs(merged.llm_temperature - 0.65) < 1e-9
    assert merged is not base


def test_user_settings_db_roundtrip_and_reset(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.deepseek_api_key = "global-key"
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            uid = int(user["id"])
            await user_settings.save_overrides(
                db,
                uid,
                {
                    "DEEPSEEK_API_KEY": "user-key",
                    "DEEPSEEK_MODEL": "user-model",
                    "RAINDROPS_SPLIT_MESSAGES": False,
                },
                settings,
            )
            overrides = await user_settings.get_overrides(db, uid)
            assert overrides["DEEPSEEK_API_KEY"] == "user-key"
            merged = user_settings.settings_for(settings, overrides)
            assert merged.deepseek_api_key == "user-key"
            assert merged.deepseek_model == "user-model"
            assert merged.split_messages is False

            await user_settings.save_overrides(
                db, uid, {"DEEPSEEK_API_KEY": ""}, settings
            )
            overrides = await user_settings.get_overrides(db, uid)
            assert "DEEPSEEK_API_KEY" not in overrides
            payload = user_settings.payload(settings, overrides)
            keys = {
                field["key"]
                for group in payload
                for field in group["fields"]
            }
            assert "DEEPSEEK_MODEL" in keys
            assert "RAINDROPS_VIDEO_MAX_FRAMES" in keys
        finally:
            await db.close()

    asyncio.run(scenario())


def test_per_user_plugin_values_merge_and_reset(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            uid = int(user["id"])
            registry = PluginRegistry(db, settings, MockLLM())
            registry.values["web"] = {
                "api_key": "global",
                "base_url": "https://api.example.com",
                "max_results": 8,
                "fetch_max_chars": 6000,
            }
            await registry.save_user_plugin_settings(
                uid, "web", {"max_results": 3}
            )
            values = await registry.user_plugin_values(uid, "web")
            assert values["max_results"] == 3
            assert values["fetch_max_chars"] == 6000
            payload = await registry.user_plugin_settings_payload(uid, "web")
            field = next(
                item for item in payload["settings"] if item["key"] == "max_results"
            )
            assert field["from_overlay"] is True

            await registry.reset_user_plugin_settings(uid, "web")
            values = await registry.user_plugin_values(uid, "web")
            assert values["max_results"] == 8
        finally:
            await db.close()

    asyncio.run(scenario())


def test_token_usage_summary(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            uid = int(user["id"])
            now = time.time()
            await db.record_token_usage(
                uid,
                source="llm",
                model="deepseek-flash",
                prompt_tokens=10,
                completion_tokens=5,
                total_tokens=15,
                ts=now - 3600,
            )
            await db.record_token_usage(
                uid,
                source="llm",
                model="deepseek-flash",
                prompt_tokens=20,
                completion_tokens=10,
                total_tokens=30,
                ts=now - 8 * 86400,
            )
            today = await db.token_usage_summary(uid, now - 7200)
            assert today["total_tokens"] == 15
            week = await db.token_usage_summary(uid, now - 7 * 86400)
            assert week["total_tokens"] == 15
            month = await db.token_usage_summary(uid, 0)
            assert month["total_tokens"] == 45
            by_user = await db.token_usage_by_user(0)
            assert by_user and int(by_user[0]["total_tokens"]) == 45
        finally:
            await db.close()

    asyncio.run(scenario())


def test_knowledge_tags_library_and_preset(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            first = await users.create_user(db, "10001")
            second = await users.create_user(db, "10002")
            first_id = int(first["id"])
            second_id = int(second["id"])

            note_id = await db.add_knowledge_note(
                first_id,
                topic="大模型安全",
                title="新的评测方法",
                summary="看到一种新的安全评测方法。" + "论文给了具体指标、数据集和对比结果。" * 12,
                source_url="https://example.com/a",
                tags="AI,安全",
                share_global=True,
                thought="我觉得这类评测对防守方更实用，可以先跑一遍再决定怎么部署。",
            )
            assert note_id > 0
            notes = await db.list_knowledge_notes(first_id)
            assert len(notes) == 1
            assert notes[0]["category_id"] is None
            assert len(notes[0]["summary"]) > 120
            assert notes[0]["thought"].startswith("我觉得")

            library = await db.list_knowledge_library()
            assert library["total"] == 1
            entry = library["items"][0]
            assert entry["title"] == "新的评测方法"
            assert entry["thought"].startswith("我觉得")

            tags = {
                item["name"]: item["count"]
                for item in await db.knowledge_library_tags()
            }
            assert tags == {"AI": 1, "安全": 1}
            filtered = await db.list_knowledge_library(tag="安全")
            assert filtered["total"] == 1

            added = await db.copy_library_to_user(second_id, [entry["id"]])
            assert added == 1
            copied = await db.list_knowledge_notes(second_id)
            assert len(copied) == 1
            assert copied[0]["title"] == "新的评测方法"
            assert copied[0]["category_id"] is None
            assert copied[0]["thought"].startswith("我觉得")
            assert await db.copy_library_to_user(second_id, [entry["id"]]) == 0
        finally:
            await db.close()

    asyncio.run(scenario())


def test_migration_moves_categories_to_tags(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            await db.execute(
                "INSERT INTO knowledge_categories(name,position,created_at,updated_at)"
                " VALUES(?,?,?,?)",
                ("历史", 0, time.time(), time.time()),
            )
            category = await db.fetchone(
                "SELECT id FROM knowledge_categories WHERE name='历史'"
            )
            assert category is not None
            category_id = int(category["id"])
            await db.execute(
                "INSERT INTO knowledge_notes(user_id,ts,topic,category_id,title,"
                "summary,source_url,tags,content,active) VALUES(?,?,?,?,?,?,?,?,?,1)",
                (
                    1, time.time(), "旧笔记", category_id, "旧标题",
                    "旧摘要", "https://example.com/old", "AI", "旧标题",
                ),
            )
            await db.execute(
                "INSERT INTO knowledge_library(ts,topic,category_id,title,summary,"
                "source_url,tags,content,active) VALUES(?,?,?,?,?,?,?,?,1)",
                (
                    time.time(), "旧笔记", category_id, "旧标题", "旧摘要",
                    "https://example.com/old", "AI", "旧标题",
                ),
            )
            await db.execute("PRAGMA user_version=3")
        finally:
            await db.close()

        db = Database(settings.db_path)
        await db.connect()
        try:
            note = await db.fetchone("SELECT * FROM knowledge_notes LIMIT 1")
            assert note["category_id"] is None
            entry = await db.fetchone("SELECT * FROM knowledge_library LIMIT 1")
            assert entry["category_id"] is None
            assert "历史" in str(entry["tags"])
            tags = {
                item["name"]
                for item in await db.knowledge_library_tags()
            }
            assert {"AI", "历史"} <= tags
        finally:
            await db.close()

    asyncio.run(scenario())


def test_delete_user_cleans_new_tables(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            await users.create_user(db, "99999", role="owner", status="active")
            user = await users.create_user(db, "10001")
            uid = int(user["id"])
            await db.execute(
                "INSERT INTO user_settings(user_id,key,value,updated_at) "
                "VALUES(?,?,?,?)",
                (uid, "DEEPSEEK_MODEL", json.dumps("x"), time.time()),
            )
            await db.execute(
                "INSERT INTO user_plugin_settings(user_id,plugin_id,\"values\","
                "updated_at) VALUES(?,?,?,?)",
                (uid, "web", json.dumps({"max_results": 2}), time.time()),
            )
            await db.record_token_usage(
                uid, source="llm", model="m", total_tokens=1
            )
            result = await users.delete_user_data(db, settings, uid)
            assert result["user_id"] == uid
            for table in ("user_settings", "user_plugin_settings", "token_usage"):
                rows = await db.fetchall(
                    f"SELECT * FROM {table} WHERE user_id=?", (uid,)
                )
                assert rows == []
        finally:
            await db.close()

    asyncio.run(scenario())
