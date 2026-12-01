from __future__ import annotations

import dataclasses
from typing import Any, Mapping

from ....config import Settings
from ....websearch import WebSearchClient, WebSearchError
from ...base import Plugin, PluginContext, SettingField


class NetworkPlugin(Plugin):
    id = "web"
    name = "联网"
    version = "1.0.0"
    description = "搜索与网页抓取；独立配置 API key、结果条数和正文上限。"
    default_enabled = True
    settings_schema = (
        SettingField(
            "api_key",
            "联网 API Key",
            "secret",
            "",
            help="默认继承 DeepSeek 聊天 key；也可以单独填一个。",
        ),
        SettingField(
            "base_url",
            "联网 Base URL",
            "text",
            "https://api.deepseek.com",
        ),
        SettingField(
            "max_results",
            "每次搜索返回条数",
            "int",
            8,
            min=1,
            max=20,
        ),
        SettingField(
            "fetch_max_chars",
            "单页正文上限（字）",
            "int",
            6000,
            min=500,
            max=20000,
            step=500,
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self.settings: Settings | None = None
        self.client: WebSearchClient | None = None
        self._core: Settings | None = None
        self._values: dict[str, Any] = {}
        self._clients: dict[tuple[Any, ...], WebSearchClient] = {}
        self._running = False

    def default_settings(self, core: Settings) -> dict[str, Any]:
        return {
            "api_key": core.deepseek_api_key,
            "base_url": core.deepseek_base_url,
            "max_results": core.web_search_max_results,
            "fetch_max_chars": core.web_fetch_max_chars,
        }

    @property
    def available(self) -> bool:
        return bool(
            self._running
            and self.settings is not None
            and self.settings.deepseek_api_key
            and self.client is not None
        )

    def _build_settings(
        self, values: Mapping[str, Any] | None = None
    ) -> Settings:
        if self._core is None:
            raise RuntimeError("联网插件尚未启动")
        core = self._core
        values = self._values if values is None else values

        def text(key: str, default: str = "") -> str:
            return str(values.get(key, default) or "").strip()

        try:
            max_results = int(values.get("max_results", core.web_search_max_results))
        except (TypeError, ValueError):
            max_results = core.web_search_max_results
        max_results = max(1, min(20, max_results))
        try:
            fetch_chars = int(
                values.get("fetch_max_chars", core.web_fetch_max_chars)
            )
        except (TypeError, ValueError):
            fetch_chars = core.web_fetch_max_chars
        fetch_chars = max(500, min(20000, fetch_chars))
        return dataclasses.replace(
            core,
            deepseek_api_key=text("api_key", core.deepseek_api_key),
            deepseek_base_url=text(
                "base_url", core.deepseek_base_url
            ).rstrip("/"),
            web_search_enabled=True,
            web_search_max_results=max_results,
            web_fetch_max_chars=fetch_chars,
        )

    async def start(self, ctx: PluginContext) -> None:
        self._core = ctx.settings
        self._values = dict(ctx.values)
        self.settings = self._build_settings()
        self.client = WebSearchClient(self.settings)
        self._running = True

    async def stop(self) -> None:
        self._running = False
        self.client = None
        self._clients.clear()

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)
        self._clients.clear()
        if self._core is None:
            return
        self.settings = self._build_settings()
        if self._running:
            self.client = WebSearchClient(self.settings)

    def client_for(
        self, values: Mapping[str, Any] | None = None
    ) -> WebSearchClient | None:
        if not self._running:
            return None
        if values is None:
            return self.client if self.available else None
        settings = self._build_settings(values)
        key = (
            settings.deepseek_api_key,
            settings.deepseek_base_url,
            settings.web_search_max_results,
            settings.web_fetch_max_chars,
        )
        cached = self._clients.get(key)
        if cached is not None:
            return cached
        if not settings.deepseek_api_key:
            return None
        client = WebSearchClient(settings)
        self._clients[key] = client
        return client

    async def search(
        self,
        query: str,
        count: int | None = None,
        values: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        client = self.client_for(values)
        if client is None:
            raise WebSearchError("联网插件未启用或缺少 API key")
        return await client.search(query, count)

    async def fetch(
        self, url: str, values: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        client = self.client_for(values)
        if client is None:
            raise WebSearchError("联网插件未启用或缺少 API key")
        return await client.fetch(url)
