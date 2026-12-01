from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from raindrops import prompts, users
from raindrops.config import Settings
from raindrops.db import Database


def test_unknown_contact_becomes_pending_and_can_activate(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            contact = await users.record_contact(db, "qq", "30001")
            assert contact is not None
            assert contact["status"] == "pending"
            assert not users.is_active(contact)

            activated = await users.set_status(db, int(contact["id"]), "active")
            assert activated["status"] == "active"
            assert users.is_active(activated)

            blocked = await users.set_status(db, int(contact["id"]), "blocked")
            assert blocked["status"] == "blocked"
            assert not users.is_active(blocked)

            again = await users.record_contact(db, "qq", "30001")
            assert again["status"] == "blocked"
            assert await db.count_messages(int(contact["id"])) == 0
        finally:
            await db.close()

    asyncio.run(scenario())


def test_owner_cannot_be_blocked(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            owner = await users.create_user(
                db, "10001", role="owner", status="active"
            )
            with pytest.raises(ValueError):
                await users.set_status(db, int(owner["id"]), "blocked")
        finally:
            await db.close()

    asyncio.run(scenario())

def test_delete_user_archives_and_removes_all_user_data(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            owner = await users.create_user(
                db, "10001", role="owner", status="active"
            )
            target = await users.create_user(
                db, "20002", status="active"
            )
            user_id = int(target["id"])
            media = settings.data_dir / "media" / "images" / "u2.jpg"
            media.parent.mkdir(parents=True, exist_ok=True)
            media.write_bytes(b"fake")
            await db.add_message(
                user_id,
                "user",
                "带图片的消息",
                meta={"media": [{"kind": "image", "path": "media/images/u2.jpg"}]},
            )
            await db.add_fact(user_id, "fact", "要删除的记忆")
            await db.upsert_tag(user_id, "标签", "值")
            await db.upsert_topic(user_id, "话题")
            await db.schedule_thought(user_id, time.time() + 60, "待触发")
            await db.add_knowledge_note(
                user_id,
                topic="主题",
                title="知识",
                summary="摘要",
                source_url="https://example.com",
            )
            await db.execute(
                "INSERT INTO user_plugins(user_id,plugin_id,enabled,updated_at) "
                "VALUES(?,?,?,?)",
                (user_id, "memory", 0, time.time()),
            )
            prompts.save_prompt(settings, "persona", "待删除", user_id)

            result = await users.delete_user_data(db, settings, user_id)
            assert result["counts"]["messages"] == 1
            assert Path(result["archive_path"]).is_file()
            assert await users.get_user(db, user_id) is None
            assert not media.exists()
            assert not (settings.data_dir / "users" / str(user_id)).exists()
            for table in (
                "messages", "facts", "tags", "topics",
                "scheduled_thoughts", "knowledge_notes", "user_plugins",
            ):
                row = await db.fetchone(
                    f"SELECT COUNT(*) AS n FROM {table} WHERE user_id=?",
                    (user_id,),
                )
                assert row is not None and int(row["n"]) == 0

            owner_id = int(owner["id"])
            with pytest.raises(ValueError):
                await users.delete_user_data(db, settings, owner_id)
        finally:
            await db.close()

    asyncio.run(scenario())

