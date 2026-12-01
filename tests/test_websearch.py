from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from raindrops.config import Settings
from raindrops.db import Database
from raindrops.tools import ToolExecutor
from raindrops.websearch import WebSearchClient, WebSearchError, validate_public_url


def _settings(tmp_path):
    settings = Settings.for_test(tmp_path)
    settings.web_search_enabled = True
    settings.deepseek_api_key = "test-key"
    settings.deepseek_base_url = "https://api.deepseek.com"
    settings.web_search_max_results = 3
    settings.web_fetch_max_chars = 500
    return settings


def test_validate_public_url_rejects_local_and_credentials():
    assert validate_public_url("https://example.com/a?b=1").startswith("https://")
    for bad in (
        "http://127.0.0.1/x",
        "http://localhost/x",
        "http://user:pass@example.com/x",
        "ftp://example.com/x",
        "http://10.0.0.1/x",
        "http://[::1]/x",
    ):
        with pytest.raises(WebSearchError):
            validate_public_url(bad)


def test_web_search_parses_results(tmp_path):
    async def scenario():
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["path"] = request.url.path
            seen["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "标题",
                            "url": "https://example.com/a",
                            "summary": "摘要 A",
                        },
                        {
                            "title": "标题 B",
                            "url": "https://example.com/b",
                            "content": "摘要 B",
                        },
                    ]
                },
            )

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            results = await WebSearchClient(_settings(tmp_path), client=client).search(
                "今天 新闻", 2
            )
        assert seen["path"].endswith("/v1/tools/search")
        assert seen["body"]["query"] == "今天 新闻"
        assert seen["body"]["count"] == 2
        assert [item["index"] for item in results] == [1, 2]
        assert results[0]["snippet"] == "摘要 A"
        assert results[1]["snippet"] == "摘要 B"

    asyncio.run(scenario())


def test_web_fetch_truncates_and_validates(tmp_path):
    async def scenario():
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            assert body["url"] == "https://example.com/page"
            return httpx.Response(
                200, json={"title": "页面", "content": "x" * 900}
            )

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            page = await WebSearchClient(_settings(tmp_path), client=client).fetch(
                "https://example.com/page"
            )
        assert page["title"] == "页面"
        assert len(page["content"]) == 500
        assert page["truncated"] is True

    asyncio.run(scenario())


def test_web_search_http_error_is_readable(tmp_path):
    async def scenario():
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, text="forbidden")

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(WebSearchError) as caught:
                await WebSearchClient(_settings(tmp_path), client=client).search("x")
        assert "403" in str(caught.value)

    asyncio.run(scenario())


def test_tool_executor_exposes_web_search(tmp_path):
    class FakeWeb:
        async def search(self, query, count=None):
            return [{"index": 1, "title": "t", "url": "https://example.com", "snippet": "s"}]

    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.web_search_enabled = True
        db = Database(settings.db_path)
        await db.connect()
        try:
            executor = ToolExecutor(db, settings, 1, web=FakeWeb())
            result = await executor.execute("web_search", {"query": "x"})
            assert result["ok"] is True
            assert result["results"][0]["url"] == "https://example.com"
            assert result["note"]
        finally:
            await db.close()

    asyncio.run(scenario())
