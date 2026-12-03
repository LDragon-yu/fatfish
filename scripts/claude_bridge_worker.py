#!/usr/bin/env python3
"""独立运行的本地 Agent 任务桥 Worker（支持任意 Agent 后端）。

默认使用 Raindrops 插件设置（或 --backend auto）自动选择本机可用的 Agent
（Claude Code / Codex / Gemini / OpenCode / 内置联网研究 / 自定义命令）。
常规使用已由 ClaudeBridgePlugin 在 core 内自动托管，此脚本用于独立进程或远端部署。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops.agent_runner import (  # noqa: E402
    BACKEND_OPTIONS,
    AgentConfig,
    detect_available_backends,
    execute_agent_task,
    recover_stale_tasks,
    resolve_backend,
)
from raindrops.config import Settings  # noqa: E402
from raindrops.db import Database  # noqa: E402

LOG = logging.getLogger("agent_bridge")


def _load_plugin_defaults(settings: Settings) -> dict:
    path = settings.data_dir / "plugins" / "claude_bridge" / "settings.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


async def main_async(args: argparse.Namespace) -> int:
    settings = Settings.load()
    plugin_cfg = _load_plugin_defaults(settings)

    backend = args.backend
    if not backend:
        if args.provider == "claude":
            backend = "claude"
        elif args.provider == "deepseek":
            backend = "claude_deepseek"
        else:
            backend = str(plugin_cfg.get("agent_backend") or "auto")

    config = AgentConfig(
        backend=backend,
        command=args.command or args.claude or str(plugin_cfg.get("agent_command") or ""),
        extra_args=args.extra_args or str(plugin_cfg.get("agent_args") or ""),
        env_text=args.env or str(plugin_cfg.get("agent_env") or ""),
        timeout=args.timeout,
        max_turns=args.max_turns,
    )
    resolved = resolve_backend(config, settings)
    if args.list_backends:
        for item in detect_available_backends(settings, config):
            mark = "OK" if item["available"] else "--"
            print(f"[{mark}] {item['id']:16s} {item['name']} ({item['reason']})")
        return 0

    LOG.info(
        "启动独立本地 Agent Worker：backend=%s（实际解析=%s） worker=%s",
        config.backend,
        resolved,
        args.worker,
    )
    db = Database(Path(args.db))
    await db.connect()
    try:
        heartbeat = 0.0
        while True:
            now = time.time()
            if now - heartbeat > 25:
                resolved = resolve_backend(config, settings)
                await db.set_stat(0, "claude_bridge_heartbeat", now)
                await db.set_stat(
                    0,
                    "agent_bridge_worker",
                    {
                        "mode": "external",
                        "backend": config.backend,
                        "resolved_backend": resolved,
                        "worker": args.worker,
                        "updated_at": now,
                    },
                )
                heartbeat = now
            if not args.once:
                await recover_stale_tasks(db, now=now, timeout=config.timeout)
            worker_tag = f"{args.worker}:{resolved}"
            task = await db.claim_agent_task(worker_tag, ("research", "learn"))
            if task is None:
                if args.once:
                    return 0
                await asyncio.sleep(max(1, args.interval))
                continue
            await execute_agent_task(db, settings, task, config)
            if args.once:
                return 0
    finally:
        await db.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Raindrops 通用本地 Agent 任务桥 Worker"
    )
    parser.add_argument("--db", default=str(ROOT / "private" / "raindrops.db"))
    parser.add_argument(
        "--backend",
        choices=list(BACKEND_OPTIONS),
        default="",
        help="Agent 后端（默认读取插件配置或 auto 自动探测）",
    )
    parser.add_argument(
        "--provider",
        choices=["deepseek", "claude"],
        default="",
        help="兼容旧参数：deepseek=claude_deepseek，claude=claude",
    )
    parser.add_argument("--command", default="", help="覆盖 CLI 路径或 custom 命令模板")
    parser.add_argument("--claude", default="", help="兼容旧参数：等同 --command")
    parser.add_argument("--extra-args", default="", help="附加 CLI 参数")
    parser.add_argument("--env", default="", help="附加环境变量（KEY=VAL;...）")
    parser.add_argument("--worker", default="local-agent")
    parser.add_argument("--interval", type=int, default=5)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--max-turns", type=int, default=12)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--list-backends", action="store_true", help="列出本机可用 Agent 后端并退出")
    args = parser.parse_args()

    log_dir = ROOT / "private" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler(log_dir / "claude_bridge.log", encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
