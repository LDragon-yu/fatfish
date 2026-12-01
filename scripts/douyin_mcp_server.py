#!/usr/bin/env python3
"""抖音静默 MCP 服务。

主程序不直接启动浏览器：它调用这个 MCP 服务完成“发现候选”和“读取选中视频”。
本机默认用无头 Edge；迁移到服务器后，可以把 Raindrops 的 mcp_url 指向
另一台有浏览器的机器（HTTP 模式），或者换成提供同类工具的 MCP 服务。

只读：不点赞、不评论、不发布。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from fastapi import Request

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops.config import Settings  # noqa: E402
from raindrops.douyin import (  # noqa: E402
    DouyinBrowser,
    DouyinBrowserError,
    cleanup_media_paths,
)

if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

logger = logging.getLogger("raindrops.douyin.mcp")

TOOLS = [
    {
        "name": "douyin_discover",
        "description": (
            "只读浏览抖音推荐流，返回候选视频的标题、作者和评论数，不打开视频。"
            "用于先看文案再决定要不要看。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "cookie": {"type": "string", "description": "本人抖音 Cookie"},
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选，搜索关键词；推荐流为空时才使用",
                },
                "limit": {
                    "type": "integer",
                    "description": "候选数量 1–20，默认 8",
                },
            },
            "required": ["cookie"],
        },
    },
    {
        "name": "douyin_read",
        "description": (
            "打开已经选中的抖音视频，读取评论并准备媒体：短视频转码后给视觉模型，"
            "长视频交给上层做转录和关键帧。不会点赞、评论或发布。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "cookie": {"type": "string", "description": "本人抖音 Cookie"},
                "items": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "douyin_discover 返回的候选对象",
                },
                "max_comments": {
                    "type": "integer",
                    "description": "每条最多读多少评论，0–50",
                },
                "pause_seconds": {
                    "type": "number",
                    "description": "两条视频之间的停顿秒数，0–15",
                },
                "cleanup_media": {
                    "type": "boolean",
                    "description": "读取后删除本机临时视频（远程调用时建议开启）",
                },
            },
            "required": ["cookie", "items"],
        },
    },
]


class McpToolError(RuntimeError):
    pass


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def _keywords(value: Any) -> list[str]:
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, list):
        raw = value
    else:
        raw = []
    result = []
    for item in raw:
        text = " ".join(str(item or "").split()).strip()[:40]
        if text and text not in result:
            result.append(text)
    return result[:8]


async def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    cookie = str(arguments.get("cookie") or "").strip()
    if not cookie:
        raise McpToolError("缺少抖音 Cookie")
    settings = Settings.load()
    if name == "douyin_discover":
        limit = _clamp_int(arguments.get("limit"), 8, 1, 20)
        browser = DouyinBrowser(
            settings, cookie, headless=True, max_comments=0
        )
        items = await browser.discover(
            _keywords(arguments.get("keywords")), limit=limit
        )
        return {"items": items}
    if name == "douyin_read":
        raw_items = arguments.get("items")
        if not isinstance(raw_items, list):
            raise McpToolError("items 必须是数组")
        items = [item for item in raw_items if isinstance(item, dict)][:5]
        if not items:
            raise McpToolError("items 为空")
        max_comments = _clamp_int(
            arguments.get("max_comments"), 20, 0, 50
        )
        try:
            pause = float(arguments.get("pause_seconds") or 0)
        except (TypeError, ValueError):
            pause = 0.0
        browser = DouyinBrowser(
            settings, cookie, headless=True, max_comments=max_comments
        )
        results = await browser.read(
            items,
            max_comments=max_comments,
            pause_seconds=max(0.0, min(15.0, pause)),
        )
        if bool(arguments.get("cleanup_media")):
            cleanup_media_paths(
                settings, [str(item.get("file_path") or "") for item in results]
            )
            for item in results:
                item["file_path"] = ""
        return {"items": results}
    raise McpToolError(f"未知工具：{name}")


def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _tools_call_result(request_id: Any, payload: dict[str, Any]) -> dict[str, Any]:
    return _result(
        request_id,
        {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(payload, ensure_ascii=False),
                }
            ]
        },
    )


def _tools_call_error(request_id: Any, exc: Exception) -> dict[str, Any]:
    # 不把 Cookie/完整异常回显给调用方。
    if isinstance(exc, (McpToolError, DouyinBrowserError)):
        message = str(exc)[:300]
    else:
        message = f"{type(exc).__name__}"
    return _result(
        request_id,
        {
            "content": [{"type": "text", "text": message}],
            "isError": True,
        },
    )


def _handle(message: dict[str, Any]) -> dict[str, Any] | None:
    method = str(message.get("method") or "")
    request_id = message.get("id")
    if method == "initialize":
        params = message.get("params") or {}
        return _result(
            request_id,
            {
                "protocolVersion": str(
                    params.get("protocolVersion") or "2025-06-18"
                ),
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "raindrops-douyin",
                    "version": "1.0.0",
                },
            },
        )
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return _result(request_id, {"tools": TOOLS})
    if method == "tools/call":
        params = message.get("params") or {}
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        try:
            payload = asyncio.run(_call_tool(name, arguments))
            return _tools_call_result(request_id, payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("MCP 工具失败：%s", type(exc).__name__)
            return _tools_call_error(request_id, exc)
    if method.startswith("notifications/"):
        return None
    if request_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {
                "code": -32601,
                "message": f"Method not found: {method}",
            },
        }
    return None


def _send(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def serve_stdio() -> int:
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


def serve_http(host: str, port: int, token: str) -> int:
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse, Response
    import uvicorn

    app = FastAPI(title="Raindrops Douyin MCP", docs_url=None, redoc_url=None)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "service": "raindrops-douyin"}

    @app.post("/mcp")
    async def mcp(request: Request):
        if token:
            auth = request.headers.get("authorization") or ""
            if auth != f"Bearer {token}":
                return JSONResponse(
                    {"error": "unauthorized"}, status_code=401
                )
        try:
            message = await request.json()
        except Exception:  # noqa: BLE001
            return JSONResponse({"error": "invalid json"}, status_code=400)
        if not isinstance(message, dict):
            return JSONResponse({"error": "invalid message"}, status_code=400)
        # _handle 内部用 asyncio.run；放到线程里，避免和 uvicorn 的事件循环冲突。
        response = await asyncio.to_thread(_handle, message)
        if response is None:
            return Response(status_code=202)
        return JSONResponse(response)

    logger.info("抖音 MCP HTTP 监听 %s:%s", host, port)
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Raindrops 抖音静默 MCP")
    parser.add_argument("--http", action="store_true", help="启动 HTTP MCP")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--token",
        default=os.environ.get("DOUYIN_MCP_TOKEN", ""),
        help="HTTP 模式 Bearer token；也可用 DOUYIN_MCP_TOKEN",
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    if args.http:
        return serve_http(args.host, args.port, args.token)
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
