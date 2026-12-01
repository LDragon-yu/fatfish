from __future__ import annotations

import asyncio

from raindrops.config import Settings
from raindrops.db import Database
from raindrops.llm import MockLLM
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.web import NetworkPlugin
from raindrops.tools import ToolExecutor


class FakeClient:
    async def search(self, query, count=None):
        return [{"index": 1, "title": "t", "url": "https://example.com", "snippet": "s"}]

    async def fetch(self, url):
        return {"url": url, "title": "t", "content": "正文", "truncated": False}


def test_web_plugin_defaults_and_derived_settings(tmp_path):
    settings = Settings.for_test(tmp_path)
    settings.deepseek_api_key = "core-key"
    settings.deepseek_base_url = "https://api.deepseek.com"
    settings.web_search_max_results = 5
    settings.web_fetch_max_chars = 1234
    plugin = NetworkPlugin()
    values = plugin.default_settings(settings)
    assert values["api_key"] == "core-key"
    assert values["max_results"] == 5
    assert values["fetch_max_chars"] == 1234

    async def scenario():
        db = Database(settings.db_path)
        await db.connect()
        try:
            ctx = PluginContext(
                db=db,
                settings=settings,
                llm=MockLLM(),
                values={**values, "api_key": "plugin-key", "max_results": 7},
            )
            await plugin.start(ctx)
            try:
                assert plugin.available is True
                assert plugin.settings is not None
                assert plugin.settings.deepseek_api_key == "plugin-key"
                assert plugin.settings.web_search_max_results == 7
                plugin.client = FakeClient()
                assert (await plugin.search("x"))[0]["url"] == "https://example.com"
                assert (await plugin.fetch("https://example.com"))["content"] == "正文"
            finally:
                await plugin.stop()
                assert plugin.available is False
        finally:
            await db.close()

    asyncio.run(scenario())


def test_tool_executor_rejects_disabled_web_plugin(tmp_path):
    class DisabledWeb:
        available = False

        async def search(self, query, count=None):
            raise AssertionError("不应调用")

    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.web_search_enabled = True
        db = Database(settings.db_path)
        await db.connect()
        try:
            executor = ToolExecutor(db, settings, 1, web=DisabledWeb())
            result = await executor.execute("web_search", {"query": "x"})
            assert result["ok"] is False
            assert "联网插件" in result["error"]
        finally:
            await db.close()

    asyncio.run(scenario())
