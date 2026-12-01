from __future__ import annotations

import ipaddress
import json
import logging
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import Settings

logger = logging.getLogger(__name__)


class WebSearchError(RuntimeError):
    """联网搜索/抓取失败。错误信息会回给模型，不包含密钥。"""


def _tools_url(settings: Settings, endpoint: str) -> str:
    base = settings.deepseek_base_url.rstrip("/")
    if base.endswith("/v1"):
        return f"{base}/tools/{endpoint}"
    return f"{base}/v1/tools/{endpoint}"


def validate_public_url(url: str) -> str:
    """只允许 HTTP(S) 公网地址，挡掉本机/内网和带凭据的 URL。"""
    text = str(url or "").strip()
    if not text or len(text) > 8192:
        raise WebSearchError("链接为空或过长")
    if any(character.isspace() for character in text):
        raise WebSearchError("链接里不能有空白字符")
    try:
        parsed = urlsplit(text)
        _ = parsed.port  # 触发端口格式校验
    except ValueError as exc:
        raise WebSearchError("链接格式不正确") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise WebSearchError("只支持带域名的 http/https 链接")
    if parsed.username or parsed.password:
        raise WebSearchError("链接里不能带账号密码")
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise WebSearchError("不能访问本机地址")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    ):
        raise WebSearchError("不能访问内网或保留地址")
    return text


class WebSearchClient:
    """DeepSeek 官方 tools/search 与 tools/fetch 的轻量封装。

    搜索和抓取都在服务端完成，这里只负责参数校验、结果归一化和长度限制。
    """

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ):
        self.settings = settings
        self._client = client

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }

    async def _post(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.settings.deepseek_api_key:
            raise WebSearchError("没有配置 DeepSeek API key")
        url = _tools_url(self.settings, endpoint)
        try:
            if self._client is not None:
                response = await self._client.post(
                    url, json=payload, headers=self._headers()
                )
            else:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(60.0, connect=10.0)
                ) as client:
                    response = await client.post(
                        url, json=payload, headers=self._headers()
                    )
        except httpx.HTTPError as exc:
            logger.warning("联网请求失败：%s", type(exc).__name__)
            raise WebSearchError(f"联网请求失败：{type(exc).__name__}") from exc
        if response.status_code != 200:
            detail = " ".join(response.text.strip().split())[:300]
            logger.warning("联网服务返回 %s：%s", response.status_code, detail)
            raise WebSearchError(f"联网服务返回 {response.status_code}：{detail}")
        try:
            data = response.json()
        except ValueError as exc:
            raise WebSearchError("联网服务返回了非 JSON 内容") from exc
        if not isinstance(data, dict):
            raise WebSearchError("联网服务返回格式不正确")
        return data

    async def search(self, query: str, count: int | None = None) -> list[dict[str, Any]]:
        text = " ".join(str(query or "").split())
        if not text:
            raise WebSearchError("搜索词为空")
        text = text[:128]
        limit = self.settings.web_search_max_results
        if count is not None:
            try:
                limit = int(count)
            except (TypeError, ValueError):
                pass
        limit = max(1, min(20, limit))
        data = await self._post(
            "search",
            {"query": text, "count": limit, "need_content": False},
        )
        results: list[dict[str, Any]] = []
        for item in data.get("results") or []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            snippet = (
                item.get("summary")
                or item.get("snippet")
                or item.get("content")
                or ""
            )
            results.append(
                {
                    "index": len(results) + 1,
                    "title": str(item.get("title") or "").strip(),
                    "url": url,
                    "snippet": " ".join(str(snippet).split())[:800],
                }
            )
            if len(results) >= limit:
                break
        return results

    async def fetch(self, url: str) -> dict[str, Any]:
        safe_url = validate_public_url(url)
        data = await self._post("fetch", {"url": safe_url})
        content = str(data.get("content") or "").strip()
        if not content:
            raise WebSearchError("页面没有可读正文")
        limit = max(500, int(self.settings.web_fetch_max_chars))
        return {
            "url": safe_url,
            "title": str(data.get("title") or "").strip(),
            "content": content[:limit],
            "truncated": len(content) > limit,
        }


def search_payload(results: list[dict[str, Any]]) -> str:
    """给模型看的 JSON 字符串；不包含任何本地路径或密钥。"""
    return json.dumps({"results": results}, ensure_ascii=False)
