from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database
from raindrops.engine import Engine
from raindrops.llm import MockLLM
from raindrops.plugins import PluginRegistry
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.memewiki import MemeWikiPlugin
from raindrops.plugins.builtin.memewiki.plugin import extract_query
from raindrops.tools import ToolExecutor


def _make_lexicon(settings: Settings) -> Path:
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
        """
    )
    rows = [
        ("去码头整点薯条", "qumatou", "梗", "用于突然跑题的接梗。", "来源 A", "", "突然去干点不相干的事。", "码头,薯条"),
        ("TES48", "tes48", "电竞", "用于调侃战队。", "来源 B", "", "一个战队梗。", "tes"),
        ("48上单", "48shangdan", "电竞", "用于调侃上单。", "来源 C", "", "上单梗。", ""),
        ("康神开播了", "kangshen", "直播", "用于催开播。", "来源 D", "", "主播开播梗。", "kskbl"),
    ]
    conn.executemany(
        "INSERT INTO memes(title,slug,tags,usage,origin,other,summary,aliases) "
        "VALUES(?,?,?,?,?,?,?,?)",
        rows,
    )
    conn.commit()
    conn.close()
    return path


def test_extract_query_and_lookup(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        _make_lexicon(settings)
        plugin = MemeWikiPlugin()
        values = plugin.default_settings(settings)
        ctx = PluginContext(
            db=None,
            settings=settings,
            user_id=1,
            values=values,
        )
        await plugin.start(ctx)
        try:
            assert plugin.available is True
            assert extract_query("去码头整点薯条是什么梗") == "去码头整点薯条"
            assert extract_query("码头是什么梗") == "码头"
            assert extract_query("tes") == "tes"
            assert extract_query("今天吃什么") is None
            assert extract_query("在吗") is None

            block = (
                await plugin.context_blocks(
                    PluginContext(
                        db=None,
                        settings=settings,
                        user_id=1,
                        user_text="码头是什么梗",
                        values=values,
                    )
                )
            )[0]
            assert "[梗百科]" in block
            assert "去码头整点薯条" in block
            assert "怎么用 / 怎么接" in block
            assert "玩梗尺度" not in block

            values["tone_enabled"] = True
            values["tone"] = 20
            await plugin.on_settings_changed(values)
            block = (
                await plugin.context_blocks(
                    PluginContext(
                        db=None,
                        settings=settings,
                        user_id=1,
                        user_text="tes是什么梗",
                        values=values,
                    )
                )
            )[0]
            assert "TES48" in block
            assert "玩梗尺度" in block

            values["auto_lookup"] = False
            await plugin.on_settings_changed(values)
            assert (
                await plugin.context_blocks(
                    PluginContext(
                        db=None,
                        settings=settings,
                        user_id=1,
                        user_text="tes是什么梗",
                        values=values,
                    )
                )
                == []
            )
        finally:
            await plugin.stop()

    asyncio.run(scenario())


def test_memewiki_tool_found_and_missing(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        _make_lexicon(settings)
        plugin = MemeWikiPlugin()
        values = plugin.default_settings(settings)
        ctx = PluginContext(
            db=None, settings=settings, user_id=1, values=values
        )
        await plugin.start(ctx)
        try:
            found = await plugin.handle_tool(
                "search_meme_wiki", {"query": "康神开播了"}, ctx
            )
            assert found and found["found"] is True
            assert "康神开播了" in found["entry"]
            missing = await plugin.handle_tool(
                "search_meme_wiki", {"query": "不存在的梗"}, ctx
            )
            assert missing and missing["found"] is False
            assert "没收录" in missing["message"]
            assert plugin.tools()[0]["function"]["name"] == "search_meme_wiki"
        finally:
            await plugin.stop()

    asyncio.run(scenario())


def test_memewiki_management_crud(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        _make_lexicon(settings)
        plugin = MemeWikiPlugin()
        values = plugin.default_settings(settings)
        await plugin.start(
            PluginContext(
                db=None, settings=settings, user_id=1, values=values
            )
        )
        try:
            page = await plugin.list_entries("TES", 10, 0)
            assert page["total"] == 1
            assert page["items"][0]["title"] == "TES48"

            created = await plugin.save_entry(
                {
                    "title": "新梗",
                    "tags": "测试",
                    "summary": "新词条",
                    "usage": "这么用",
                    "origin": "测试出处",
                }
            )
            assert created["title"] == "新梗"

            duplicate = await plugin.handle_tool(
                "search_meme_wiki", {"query": "新梗"}, None
            )
            assert duplicate["found"] is True

            updated = await plugin.save_entry(
                {
                    "old_title": "新梗",
                    "title": "新梗2",
                    "tags": "测试",
                    "summary": "改过的释义",
                }
            )
            assert updated["title"] == "新梗2"
            assert await plugin.delete_entry("新梗2") is True
            assert (await plugin.list_entries("新梗2", 10, 0))["total"] == 0
            backups = list(
                (settings.data_dir / "plugins" / "memewiki").glob(
                    "memes.db.bak-*"
                )
            )
            assert backups
        finally:
            await plugin.stop()

    asyncio.run(scenario())


def test_tool_executor_dispatches_plugin_tools(tmp_path):
    class FakePlugins:
        async def handle_tool(self, name, args, *, user_id=None, now=0.0):
            return {"ok": True, "name": name, "query": args.get("query")}

    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            executor = ToolExecutor(db, settings, 1, plugins=FakePlugins())
            result = await executor.execute(
                "search_meme_wiki", {"query": "码头"}
            )
            assert result["ok"] is True
            assert result["name"] == "search_meme_wiki"
            assert result["query"] == "码头"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_engine_exposes_memewiki_tool(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        _make_lexicon(settings)
        db = Database(settings.db_path)
        await db.connect()
        try:
            registry = PluginRegistry(db, settings, MockLLM())
            await registry.start()
            try:
                engine = Engine(
                    db, settings, MockLLM(), ContextBuilder(db, settings)
                )
                engine.plugins = registry
                names = [
                    tool.get("function", {}).get("name")
                    for tool in engine._tools()
                ]
                assert "search_meme_wiki" in names
            finally:
                await registry.stop()
        finally:
            await db.close()

    asyncio.run(scenario())
