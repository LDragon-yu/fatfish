from __future__ import annotations

import asyncio
import json
from pathlib import Path

from raindrops import users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.stickers import StickerLibrary
from raindrops.tools import ToolExecutor


def test_sticker_library_builds_from_archive_cache(tmp_path):
    settings = Settings.for_test(tmp_path)
    settings.root = tmp_path
    emoji = tmp_path / "emojis" / "a.gif"
    emoji.parent.mkdir(parents=True)
    emoji.write_bytes(b"GIF89a")
    cache = tmp_path / "archive" / "media_cache.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(
        json.dumps(
            {
                "rel:emojis/a.gif": {
                    "kind": "emoji",
                    "status": "ok",
                    "text": "表示无语",
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    library = StickerLibrary(settings)
    assert library.count() == 1
    hits = library.search("无语")
    assert len(hits) == 1
    assert hits[0].description == "表示无语"
    assert library.file_path(hits[0]) == emoji.resolve()


def test_sticker_library_update_and_remove(tmp_path):
    settings = Settings.for_test(tmp_path)
    settings.root = tmp_path
    emoji = tmp_path / "emojis" / "a.gif"
    emoji.parent.mkdir(parents=True)
    emoji.write_bytes(b"GIF89a")
    cache = tmp_path / "archive" / "media_cache.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(
        json.dumps(
            {
                "rel:emojis/a.gif": {
                    "kind": "emoji",
                    "status": "ok",
                    "text": "表示无语",
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    library = StickerLibrary(settings)
    sticker = library.search("无语")[0]
    listed = library.list_items("无语")
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == sticker.id

    library.update_item(
        sticker.id, description="翻白眼，很无语", tags="无语,生气"
    )
    reloaded = StickerLibrary(settings)
    updated = reloaded.get(sticker.id)
    assert updated is not None
    assert updated.description == "翻白眼，很无语"
    assert updated.tags == "无语,生气"

    assert reloaded.remove_item(sticker.id) is True
    empty = StickerLibrary(settings)
    # 索引被有意清空后，不应再从归档缓存自动重建。
    assert empty.count() == 0


def test_tool_search_and_send_sticker(tmp_path):
    settings = Settings.for_test(tmp_path)
    settings.root = tmp_path
    emoji = tmp_path / "emojis" / "a.gif"
    emoji.parent.mkdir(parents=True)
    emoji.write_bytes(b"GIF89a")
    cache = tmp_path / "archive" / "media_cache.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(
        json.dumps(
            {
                "rel:emojis/a.gif": {
                    "kind": "emoji",
                    "status": "ok",
                    "text": "表示无语",
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    async def scenario():
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "40001")
            executor = ToolExecutor(db, settings, int(user["id"]))
            found = await executor.execute("search_stickers", {"query": "无语"})
            assert found["ok"] is True
            sticker_id = found["items"][0]["id"]
            sent = await executor.execute(
                "send_sticker", {"sticker_id": sticker_id}
            )
            assert sent["ok"] is True
            assert executor.outgoing
            outgoing = executor.outgoing[0]
            assert outgoing.kind == "sticker"
            assert outgoing.text == "[表情包:表示无语]"
            assert Path(outgoing.meta["sticker_path"]) == emoji.resolve()
            row = await db.fetchone(
                "SELECT channel, text FROM messages WHERE user_id=? ORDER BY id DESC LIMIT 1",
                (int(user["id"]),),
            )
            assert row["channel"] == "sticker"
            assert row["text"] == "[表情包:表示无语]"

            await db.log_decision(
                int(user["id"]), "user", "测试", {"calls": []}, reasoning="先想一下"
            )
            decision = (await db.recent_decisions(int(user["id"]), 1))[0]
            assert decision["reasoning"] == "先想一下"
        finally:
            await db.close()

    asyncio.run(scenario())
