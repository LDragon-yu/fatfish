from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest

from raindrops.config import Settings
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.memewiki import MemeWikiPlugin
from raindrops.plugins.builtin.memewiki.sync import MemeWikiSyncer, to_row


def _create_db(
    settings: Settings,
    rows: list[tuple[str, str, str, str, str, str, str, str]],
    *,
    built_at: str = "",
) -> Path:
    path = settings.data_dir / "plugins" / "memewiki" / "memes.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE memes (
            title TEXT PRIMARY KEY,
            slug TEXT,
            tags TEXT,
            usage TEXT,
            origin TEXT,
            other TEXT,
            summary TEXT,
            aliases TEXT
        );
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        """
    )
    conn.executemany(
        "INSERT INTO memes(title,slug,tags,usage,origin,other,summary,aliases) "
        "VALUES(?,?,?,?,?,?,?,?)",
        rows,
    )
    if built_at:
        conn.execute(
            "INSERT INTO meta(key,value) VALUES('built_at',?)", (built_at,)
        )
        conn.execute(
            "INSERT INTO meta(key,value) VALUES('count',?)", (str(len(rows)),)
        )
    conn.commit()
    conn.close()
    return path


def _meta(path: Path, key: str) -> str:
    conn = sqlite3.connect(path)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row else ""
    finally:
        conn.close()


def _transport(
    items: list[dict],
    details: dict[str, dict],
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/v1/public/memes"):
            offset = int(request.url.params.get("offset", "0"))
            batch = items[offset : offset + 30]
            return httpx.Response(
                200,
                json={
                    "items": batch,
                    "has_more": offset + len(batch) < len(items),
                },
            )
        slug = unquote(request.url.path.rsplit("/", 1)[-1])
        if slug not in details:
            return httpx.Response(404, json={"detail": "not found"})
        return httpx.Response(
            200, json={"schema_version": 1, "item": details[slug]}
        )

    return httpx.MockTransport(handler)


def _item(title: str, slug: str, updated_at: str) -> dict:
    return {"title": title, "slug": slug, "updated_at": updated_at}


def _detail(
    title: str,
    slug: str,
    summary: str,
    *,
    aliases: list[str] | None = None,
    tags: list[str] | None = None,
) -> dict:
    return {
        "title": title,
        "slug": slug,
        "summary": summary,
        "tags": tags or [],
        "aliases": aliases or [],
        "content_html": (
            "<h2>来源</h2><p>站点出处</p>"
            "<h2>用法</h2><p>站点用法</p>"
            "<h2>其他</h2><ul><li>一</li><li>二</li></ul>"
        ),
    }


def test_to_row_parses_sections():
    row = to_row(
        {
            "title": "梗",
            "slug": "g",
            "summary": "释义",
            "tags": ["标签1", "标签2"],
            "aliases": ["a", "b"],
            "content_html": (
                "<h2>来源</h2><p>出处 <strong>一</strong></p>"
                "<h2>用法</h2><ul><li>这么用</li><li>那么用</li></ul>"
                "<h2>补充</h2><blockquote><p>备注</p></blockquote>"
            ),
        }
    )
    assert row["title"] == "梗"
    assert row["slug"] == "g"
    assert row["tags"] == "标签1、标签2"
    assert row["aliases"] == "a,b"
    assert row["origin"] == "出处 一"
    assert row["usage"] == "- 这么用\n\n- 那么用"
    assert row["other"] == "补充\n备注"


def test_sync_adds_updates_and_preserves_manual_edits(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = _create_db(
            settings,
            [
                ("旧梗", "old", "", "", "", "", "旧释义", "oldalias"),
                ("锁定梗", "locked", "", "", "", "", "手工改过", ""),
                ("未变梗", "same", "", "", "", "", "不变", ""),
            ],
            built_at="2026-01-01 00:00:00",
        )
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE local_overrides(title TEXT PRIMARY KEY, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO local_overrides(title,updated_at) VALUES('锁定梗','2026-01-01')"
        )
        conn.commit()
        conn.close()

        items = [
            _item("新梗", "new", "2026-01-02T00:00:00+00:00"),
            _item("旧梗", "old", "2026-01-02T00:00:00+00:00"),
            _item("锁定梗", "locked", "2026-01-02T00:00:00+00:00"),
            _item("未变梗", "same", "2025-12-31T00:00:00+00:00"),
        ]
        details = {
            "new": _detail("新梗", "new", "新释义", aliases=["newa"], tags=["标签"]),
            "old": _detail("旧梗", "old", "更新后的释义"),
            "locked": _detail("锁定梗", "locked", "站点释义"),
            "same": _detail("未变梗", "same", "站点释义"),
        }
        state: dict = {}
        syncer = MemeWikiSyncer(
            db,
            api_base="http://test.local/api/v1/public/memes",
            transport=_transport(items, details),
            list_delay=0,
            detail_delay=0,
        )
        await syncer.run(mode="incremental", state=state)
        assert state["status"] == "done"
        assert state["added"] == 1
        assert state["updated"] == 1
        assert state["skipped_manual"] == 1
        assert state["after"] == 4
        assert state["backup"]
        assert state["removed"] == 0
        assert _meta(db, "built_at") != "2026-01-01 00:00:00"
        assert _meta(db, "last_sync_at")

        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        rows = {row["title"]: dict(row) for row in conn.execute("SELECT * FROM memes")}
        conn.close()
        assert rows["新梗"]["summary"] == "新释义"
        assert rows["新梗"]["aliases"] == "newa"
        assert rows["旧梗"]["summary"] == "更新后的释义"
        assert rows["旧梗"]["aliases"] == "oldalias"
        assert rows["锁定梗"]["summary"] == "手工改过"
        assert "未变梗" in rows

    asyncio.run(scenario())


def test_sync_only_new_and_dry_run(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = _create_db(
            settings,
            [("旧梗", "old", "", "", "", "", "旧释义", "")],
            built_at="2026-01-01 00:00:00",
        )
        items = [
            _item("旧梗", "old", "2026-01-02T00:00:00+00:00"),
            _item("新梗", "new", "2026-01-02T00:00:00+00:00"),
        ]
        details = {
            "old": _detail("旧梗", "old", "站点释义"),
            "new": _detail("新梗", "new", "新释义"),
        }
        transport = _transport(items, details)
        state: dict = {}
        syncer = MemeWikiSyncer(
            db,
            api_base="http://test.local/api/v1/public/memes",
            transport=transport,
            list_delay=0,
            detail_delay=0,
        )
        await syncer.run(mode="new", state=state)
        assert state["added"] == 1
        assert state["updated"] == 0
        assert _meta(db, "built_at") == "2026-01-01 00:00:00"
        conn = sqlite3.connect(db)
        summary = conn.execute(
            "SELECT summary FROM memes WHERE title='旧梗'"
        ).fetchone()[0]
        conn.close()
        assert summary == "旧释义"

        # 只补新词条的模式不应推进水位；试运行同样不写库。
        before = _meta(db, "built_at")
        dry_state: dict = {}
        dry = MemeWikiSyncer(
            db,
            api_base="http://test.local/api/v1/public/memes",
            transport=transport,
            list_delay=0,
            detail_delay=0,
        )
        await dry.run(mode="incremental", dry_run=True, state=dry_state)
        assert dry_state["dry_run"] is True
        assert dry_state["added"] == 0
        assert dry_state["updated"] == 2
        assert _meta(db, "built_at") == before

    asyncio.run(scenario())


def test_sync_does_not_resurrect_deleted_entry(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = _create_db(settings, [], built_at="2026-01-01 00:00:00")
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE local_overrides(title TEXT PRIMARY KEY, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO local_overrides(title,updated_at) VALUES('删掉的梗','2026-01-01')"
        )
        conn.commit()
        conn.close()
        items = [_item("删掉的梗", "deleted", "2026-01-02T00:00:00+00:00")]
        details = {"deleted": _detail("删掉的梗", "deleted", "站点释义")}
        state: dict = {}
        syncer = MemeWikiSyncer(
            db,
            api_base="http://test.local/api/v1/public/memes",
            transport=_transport(items, details),
            list_delay=0,
            detail_delay=0,
        )
        await syncer.run(mode="incremental", state=state)
        assert state["added"] == 0
        assert state["skipped_manual"] == 1
        conn = sqlite3.connect(db)
        count = conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0]
        conn.close()
        assert count == 0

    asyncio.run(scenario())


def test_sync_paginates_more_than_one_batch(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = _create_db(settings, [])
        items = [
            _item(f"梗{i:03d}", f"g{i:03d}", "2026-01-02T00:00:00+00:00")
            for i in range(75)
        ]
        details = {
            f"g{i:03d}": _detail(f"梗{i:03d}", f"g{i:03d}", f"释义{i}")
            for i in range(75)
        }
        state: dict = {}
        syncer = MemeWikiSyncer(
            db,
            api_base="http://test.local/api/v1/public/memes",
            transport=_transport(items, details),
            list_delay=0,
            detail_delay=0,
            detail_concurrency=8,
        )
        await syncer.run(mode="incremental", state=state)
        assert state["status"] == "done"
        assert state["scanned"] == 75
        assert state["pages"] == 3
        assert state["added"] == 75
        assert state["failed"] == 0
        conn = sqlite3.connect(db)
        count = conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0]
        conn.close()
        assert count == 75

    asyncio.run(scenario())


def test_plugin_marks_manual_edits_and_syncs(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = _create_db(
            settings,
            [
                ("TES48", "tes48", "电竞", "旧用法", "", "", "旧释义", "tes"),
            ],
            built_at="2026-01-01 00:00:00",
        )
        items = [
            _item("TES48", "tes48", "2026-01-02T00:00:00+00:00"),
            _item("新梗", "new", "2026-01-02T00:00:00+00:00"),
        ]
        details = {
            "tes48": _detail("TES48", "tes48", "站点释义"),
            "new": _detail("新梗", "new", "新释义"),
        }
        plugin = MemeWikiPlugin()
        ctx = PluginContext(
            db=None, settings=settings, user_id=1, values=plugin.default_settings(settings)
        )
        await plugin.start(ctx)
        plugin.sync_list_delay = 0
        plugin.sync_detail_delay = 0
        try:
            await plugin.save_entry(
                {
                    "old_title": "TES48",
                    "title": "TES48",
                    "tags": "电竞",
                    "summary": "我改过的释义",
                    "aliases": "tes",
                }
            )
            stats = await plugin.stats()
            assert stats["overrides"] == 1
            page = await plugin.list_entries("TES48", 10, 0)
            assert page["items"][0]["locked"] is True

            await plugin.start_sync(
                mode="incremental",
                api_base="http://test.local/api/v1/public/memes",
                transport=_transport(items, details),
            )
            for _ in range(200):
                status = plugin.sync_status()
                if status["status"] != "running":
                    break
                await asyncio.sleep(0.02)
            assert status["status"] == "done"
            assert status["added"] == 1
            assert status["updated"] == 0
            assert status["skipped_manual"] == 1
            page = await plugin.list_entries("TES48", 10, 0)
            assert page["items"][0]["summary"] == "我改过的释义"

            assert await plugin.release_override("TES48") is True
            assert (await plugin.stats())["overrides"] == 0
            assert (await plugin.list_entries("TES48", 10, 0))["items"][0]["locked"] is False

            await plugin.start_sync(
                mode="incremental",
                api_base="http://test.local/api/v1/public/memes",
                transport=_transport(items, details),
            )
            for _ in range(200):
                status = plugin.sync_status()
                if status["status"] != "running":
                    break
                await asyncio.sleep(0.02)
            assert status["status"] == "done"
            assert status["updated"] == 1
            page = await plugin.list_entries("TES48", 10, 0)
            assert page["items"][0]["summary"] == "站点释义"
        finally:
            await plugin.stop()

    asyncio.run(scenario())


def test_sync_http_error_does_not_write(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = _create_db(
            settings,
            [("旧梗", "old", "", "", "", "", "旧释义", "")],
            built_at="2026-01-01 00:00:00",
        )
        syncer = MemeWikiSyncer(
            db,
            api_base="http://test.local/api/v1/public/memes",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(404, json={"detail": "not found"})
            ),
            list_delay=0,
            detail_delay=0,
        )
        with pytest.raises(RuntimeError):
            await syncer.run(mode="incremental", state={})
        assert _meta(db, "built_at") == "2026-01-01 00:00:00"

    asyncio.run(scenario())
