from __future__ import annotations

import asyncio
import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


class DouyinMcpError(RuntimeError):
    pass


def _json_text(result: dict[str, Any]) -> str:
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                return str(item.get("text") or "")
    return ""


def _payload(result: dict[str, Any]) -> dict[str, Any]:
    text = _json_text(result)
    if not text:
        raise DouyinMcpError("MCP 没有返回内容")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise DouyinMcpError("MCP 返回的不是 JSON") from exc
    if not isinstance(data, dict):
        raise DouyinMcpError("MCP 返回格式不对")
    return data


def _scrub(text: str, cookie: str) -> str:
    value = str(text or "")
    if cookie:
        value = value.replace(cookie, "***")
        for part in cookie.split(";"):
            token = part.split("=", 1)[-1].strip()
            if len(token) >= 6:
                value = value.replace(token, "***")
    return value[:300]


def _sse_message(body: str) -> dict[str, Any] | None:
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            payload = json.loads(data)
        except ValueError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


class DouyinMcpClient:
    """通过 MCP 调抖音采集；主进程不启动浏览器。"""

    def __init__(
        self,
        *,
        url: str = "",
        token: str = "",
        command: str = "",
        timeout: float = 300.0,
    ):
        self.url = str(url or "").strip()
        self.token = str(token or "").strip()
        self.command = str(command or "").strip()
        self.timeout = max(30.0, float(timeout or 300.0))

    async def discover(
        self,
        cookie: str,
        keywords: list[str],
        *,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        data = await self.call(
            "douyin_discover",
            {
                "cookie": cookie,
                "keywords": keywords,
                "limit": int(limit),
            },
            timeout=self.timeout,
            cookie=cookie,
        )
        items = data.get("items")
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    async def read(
        self,
        cookie: str,
        items: list[dict[str, Any]],
        *,
        max_comments: int = 20,
        pause_seconds: float = 0.0,
        cleanup_media: bool = False,
    ) -> list[dict[str, Any]]:
        data = await self.call(
            "douyin_read",
            {
                "cookie": cookie,
                "items": items,
                "max_comments": int(max_comments),
                "pause_seconds": float(pause_seconds),
                "cleanup_media": bool(cleanup_media),
            },
            timeout=max(self.timeout, 360.0),
            cookie=cookie,
        )
        result = data.get("items")
        return [item for item in result if isinstance(item, dict)] if isinstance(result, list) else []

    async def call(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float,
        cookie: str,
    ) -> dict[str, Any]:
        try:
            if self.url:
                return await self._call_http(tool, arguments, timeout)
            return await self._call_stdio(tool, arguments, timeout)
        except DouyinMcpError as exc:
            raise DouyinMcpError(_scrub(str(exc), cookie)) from exc
        except asyncio.TimeoutError as exc:
            raise DouyinMcpError("MCP 调用超时") from exc
        except Exception as exc:  # noqa: BLE001
            raise DouyinMcpError(
                _scrub(f"{type(exc).__name__}: {exc}", cookie)
            ) from exc

    async def _call_http(
        self, tool: str, arguments: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        import httpx

        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        session_id = ""
        async with httpx.AsyncClient(timeout=timeout) as client:
            async def post(payload: dict[str, Any]) -> dict[str, Any] | None:
                nonlocal session_id
                request_headers = dict(headers)
                if session_id:
                    request_headers["Mcp-Session-Id"] = session_id
                response = await client.post(
                    self.url, json=payload, headers=request_headers
                )
                session_id = (
                    response.headers.get("mcp-session-id") or session_id
                )
                if response.status_code == 401:
                    raise DouyinMcpError("MCP 未授权，请检查 mcp_token")
                if response.status_code >= 400:
                    raise DouyinMcpError(
                        f"MCP HTTP {response.status_code}"
                    )
                if response.status_code in (202, 204):
                    return None
                if not response.content:
                    return None
                content_type = (
                    response.headers.get("content-type") or ""
                ).lower()
                if "text/event-stream" in content_type:
                    return _sse_message(response.text)
                data = response.json()
                return data if isinstance(data, dict) else None

            init = await post(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {
                            "name": "raindrops",
                            "version": "1.0.0",
                        },
                    },
                }
            )
            if not init or "result" not in init:
                raise DouyinMcpError("MCP 初始化失败")
            await post(
                {
                    "jsonrpc": "2.0",
                    "method": "notifications/initialized",
                }
            )
            response = await post(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments},
                }
            )
        if not response:
            raise DouyinMcpError("MCP 没有返回结果")
        if response.get("error"):
            message = str(
                (response.get("error") or {}).get("message") or "MCP 错误"
            )
            raise DouyinMcpError(message)
        result = response.get("result")
        if not isinstance(result, dict):
            raise DouyinMcpError("MCP 返回缺少 result")
        if result.get("isError"):
            raise DouyinMcpError(_json_text(result) or "MCP 工具失败")
        return _payload(result)

    def _command(self) -> list[str]:
        if self.command:
            return shlex.split(self.command, posix=os.name != "nt")
        return [sys.executable, str(ROOT / "scripts" / "douyin_mcp_server.py")]

    async def _call_stdio(
        self, tool: str, arguments: dict[str, Any], timeout: float
    ) -> dict[str, Any]:
        env = os.environ.copy()
        current = env.get("PYTHONPATH") or ""
        env["PYTHONPATH"] = (
            str(ROOT) + (os.pathsep + current if current else "")
        )
        env["PYTHONIOENCODING"] = "utf-8"
        process = await asyncio.create_subprocess_exec(
            *self._command(),
            cwd=str(ROOT),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stderr_tail: list[str] = []

        async def drain() -> None:
            assert process.stderr is not None
            while True:
                line = await process.stderr.readline()
                if not line:
                    return
                text = line.decode("utf-8", "replace").strip()
                if text:
                    stderr_tail.append(text)
                    del stderr_tail[:-20]

        drain_task = asyncio.create_task(drain())
        try:
            await self._stdio_send(
                process,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {
                            "name": "raindrops",
                            "version": "1.0.0",
                        },
                    },
                },
            )
            await self._stdio_wait(process, 1, timeout, stderr_tail)
            await self._stdio_send(
                process,
                {
                    "jsonrpc": "2.0",
                    "method": "notifications/initialized",
                },
            )
            await self._stdio_send(
                process,
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments},
                },
            )
            response = await self._stdio_wait(process, 2, timeout, stderr_tail)
        finally:
            if process.stdin is not None:
                try:
                    process.stdin.close()
                except Exception:  # noqa: BLE001
                    pass
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except Exception:  # noqa: BLE001
                process.kill()
                try:
                    await process.wait()
                except Exception:  # noqa: BLE001
                    pass
            drain_task.cancel()
            try:
                await drain_task
            except Exception:  # noqa: BLE001
                pass
        if response.get("error"):
            message = str(
                (response.get("error") or {}).get("message") or "MCP 错误"
            )
            raise DouyinMcpError(message)
        result = response.get("result")
        if not isinstance(result, dict):
            raise DouyinMcpError("MCP 返回缺少 result")
        if result.get("isError"):
            raise DouyinMcpError(_json_text(result) or "MCP 工具失败")
        return _payload(result)

    async def _stdio_send(
        self, process: asyncio.subprocess.Process, payload: dict[str, Any]
    ) -> None:
        assert process.stdin is not None
        process.stdin.write(
            (json.dumps(payload, ensure_ascii=True) + "\n").encode("utf-8")
        )
        await process.stdin.drain()

    async def _stdio_wait(
        self,
        process: asyncio.subprocess.Process,
        request_id: int,
        timeout: float,
        stderr_tail: list[str] | None = None,
    ) -> dict[str, Any]:
        assert process.stdout is not None
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise asyncio.TimeoutError()
            line = await asyncio.wait_for(
                process.stdout.readline(), timeout=remaining
            )
            if not line:
                detail = (
                    f"（{stderr_tail[-1][:160]}）"
                    if stderr_tail
                    else ""
                )
                raise DouyinMcpError(f"MCP 进程提前退出{detail}")
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == request_id:
                return message
