#!/usr/bin/env python3
"""最小 MCP stdio server：把 Raindrops 的 DeepSeek web_search/web_fetch 暴露给 Claude Code worker。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops.config import Settings  # noqa: E402
from raindrops.websearch import WebSearchClient, WebSearchError  # noqa: E402
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TOOLS = [
    {
        "name": "web_search",
        "description": "搜索公开网页，返回标题、链接和摘要。适合查最新信息。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索词，最多 128 字"},
                "count": {"type": "integer", "description": "返回条数，1–20"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "web_fetch",
        "description": "打开一个公开 http(s) 链接并读取正文。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "要读取的公开链接"},
            },
            "required": ["url"],
        },
    },
]


def _send(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
    sys.stdout.flush()


async def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    settings = Settings.load()
    client = WebSearchClient(settings)
    if name == "web_search":
        results = await client.search(
            str(arguments.get("query") or ""),
            arguments.get("count"),
        )
        return {"content": [{"type": "text", "text": json.dumps({"results": results}, ensure_ascii=True)}]}
    if name == "web_fetch":
        payload = await client.fetch(str(arguments.get("url") or ""))
        return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=True)}]}
    raise WebSearchError(f"未知工具：{name}")


def _handle(message: dict[str, Any]) -> dict[str, Any] | None:
    method = str(message.get("method") or "")
    request_id = message.get("id")
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": str(
                    (message.get("params") or {}).get("protocolVersion") or "2025-06-18"
                ),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "raindrops-web", "version": "1.0.0"},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = message.get("params") or {}
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        try:
            result = asyncio.run(_call_tool(name, arguments))
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                    "isError": True,
                },
            }
    if method.startswith("notifications/"):
        return None
    if request_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    return None


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        response = _handle(message)
        if response is not None:
            _send(response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
