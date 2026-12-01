from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, Mapping

from .... import users
from ....character import service as character_service
from ....config import Settings
from ....db import Database
from ...base import Plugin, PluginContext, SettingField

logger = logging.getLogger(__name__)

AUTONOMY_TOPIC = "自主时间"
AUTONOMY_REASON = (
    "自主时间：先看看最近的聊天、学习笔记和自己在想什么，再决定要不要做点什么。"
    "想画画、逛贴吧、刷视频、查资料、读论文、做小东西、发呆、休息或睡觉都可以，"
    "不必每件事都为了学习；一次只做一件，像人一样慢一点。"
    "想刷抖音用 browse_douyin；想查论文/资料先用 web_search，再用 web_fetch 读具体链接，"
    "多篇/系统研究用 ask_claude。不要因为“觉得没有好用的工具”就直接 no_op；"
    "现有工具做不到时用 record_autonomy_request 记下来，不要假装已经做到。"
    "不需要每次都给主人发消息。"
)


def _int_value(
    values: Mapping[str, Any], key: str, default: int, low: int, high: int
) -> int:
    try:
        return max(low, min(high, int(values.get(key, default))))
    except (TypeError, ValueError):
        return default


class AutonomyPlugin(Plugin):
    id = "autonomy"
    name = "自主时间"
    version = "1.0.0"
    description = "每半小时左右给自己一段自主时间：想画画、逛贴吧、刷视频、查资料、休息或做任何想做的事。"
    default_enabled = True
    settings_schema = (
        SettingField(
            "interval_minutes",
            "每隔多少分钟自主一次",
            "int",
            30,
            min=10,
            max=1440,
        ),
        SettingField(
            "seed_minutes",
            "启动后首次自主（分钟）",
            "int",
            15,
            min=1,
            max=720,
        ),
        SettingField(
            "delay_minutes",
            "安排后多久进入自主时间（分钟）",
            "int",
            1,
            min=0,
            max=30,
            help="不要立刻触发，给角色一点“回过神来”的时间。",
        ),
        SettingField(
            "scope",
            "自主范围（全局）",
            "select",
            "owner",
            options=("owner", "all"),
            help="owner=只给主人；all=所有 active 用户。",
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self._core: Settings | None = None
        self._db: Database | None = None
        self._registry = None
        self._values: dict[str, Any] = {}
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._running = False

    @property
    def available(self) -> bool:
        return self._running and self._core is not None

    async def start(self, ctx: PluginContext) -> None:
        await self.stop()
        self._core = ctx.settings
        self._db = ctx.db
        self._registry = ctx.registry
        self._values = dict(ctx.values)
        self._closed = False
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="raindrops-autonomy")

    async def stop(self) -> None:
        self._closed = True
        self._running = False
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)

    async def _values_for(self, user_id: int) -> dict[str, Any]:
        if self._registry is not None:
            loader = getattr(self._registry, "user_plugin_values", None)
            if loader is not None:
                try:
                    return await loader(int(user_id), "autonomy")
                except Exception:  # noqa: BLE001
                    logger.exception("读取自主时间配置失败 user=%s", user_id)
        return dict(self._values)

    async def _user_feature(self, user_id: int, plugin_id: str) -> bool:
        if self._registry is None:
            return True
        checker = getattr(self._registry, "is_enabled_for", None)
        if checker is None:
            return True
        return bool(await checker(int(user_id), plugin_id))

    async def _targets(self) -> list[dict[str, Any]]:
        if self._db is None:
            return []
        if str(self._values.get("scope") or "owner") == "all":
            return await users.active_users(self._db)
        owner = await users.owner(self._db)
        if owner is not None and users.is_active(owner):
            return [owner]
        return []

    async def _loop(self) -> None:
        try:
            await asyncio.sleep(60)
            while not self._closed:
                try:
                    await self.run_cycle()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    logger.exception("自主时间循环异常")
                await asyncio.sleep(60)
        except asyncio.CancelledError:
            return

    async def run_cycle(self, *, force: bool = False) -> int:
        if not self.available or self._core is None or self._db is None:
            return 0
        now = time.time()
        scheduled = 0
        for user in await self._targets():
            user_id = int(user["id"])
            if not await self._user_feature(user_id, "autonomy"):
                continue
            # 没有主动策略时，调度器不会处理 thoughts，避免空排。
            if not await self._user_feature(user_id, "proactive"):
                continue
            values = await self._values_for(user_id)
            try:
                next_at = float(
                    await self._db.get_stat(user_id, "autonomy_next_at", 0) or 0
                )
            except (TypeError, ValueError):
                next_at = 0.0
            if not force:
                if next_at <= 0:
                    seed = _int_value(values, "seed_minutes", 15, 1, 720)
                    await self._db.set_stat(
                        user_id, "autonomy_next_at", now + seed * 60
                    )
                    continue
                if now < next_at:
                    continue
            delay = _int_value(values, "delay_minutes", 1, 0, 30) * 60
            # 不精确卡点，给一点人类式抖动。
            due_at = now + delay + random.uniform(15, 90)
            await self._db.upsert_thought_for_topic(
                user_id, due_at, AUTONOMY_REASON, AUTONOMY_TOPIC
            )
            interval = _int_value(
                values, "interval_minutes", 30, 10, 1440
            )
            await self._db.set_stat(
                user_id, "autonomy_next_at", now + interval * 60
            )
            scheduled += 1
            try:
                await character_service.record_event(
                    self._db,
                    user_id,
                    "autonomy_trigger",
                    source="autonomy",
                    summary="安排了一段自主时间",
                    meta={"due_at": due_at, "interval_minutes": interval},
                    ts=now,
                )
            except Exception:  # noqa: BLE001
                pass
            logger.info(
                "自主时间已安排 user=%s due=%s",
                user_id,
                time.strftime("%H:%M", time.localtime(due_at)),
            )
        return scheduled

    async def run_now(self) -> dict[str, Any]:
        return {"scheduled": await self.run_cycle(force=True)}

    def tools(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "record_autonomy_request",
                    "description": (
                        "当你想做一件事（画画、逛贴吧、做东西、查资料或任何事），"
                        "但系统没有对应能力或被限制时使用。记录你的愿望和需要什么能力，"
                        "等主人批准后再扩展；不要假装已经做完。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "intent": {
                                "type": "string",
                                "description": "你想做什么，具体一点",
                            },
                            "needed": {
                                "type": "string",
                                "description": "需要什么能力/工具/权限",
                            },
                            "why": {
                                "type": "string",
                                "description": "为什么想做，可选",
                            },
                        },
                        "required": ["intent", "needed"],
                    },
                },
            }
        ]

    async def handle_tool(
        self, name: str, args: dict[str, Any], ctx: PluginContext
    ) -> dict[str, Any] | None:
        if name != "record_autonomy_request":
            return None
        if self._db is None or ctx.user_id is None:
            return {"ok": False, "error": "没有当前用户"}
        intent = " ".join(str(args.get("intent") or "").split()).strip()[:300]
        needed = " ".join(str(args.get("needed") or "").split()).strip()[:300]
        why = " ".join(str(args.get("why") or "").split()).strip()[:300]
        if not intent or not needed:
            return {"ok": False, "error": "intent 和 needed 不能为空"}
        try:
            await character_service.record_event(
                self._db,
                int(ctx.user_id),
                "autonomy_request",
                source="autonomy",
                summary=intent,
                meta={"needed": needed, "why": why, "status": "pending"},
                ts=time.time(),
                level=2,
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"记录失败：{exc}"}
        return {
            "ok": True,
            "note": "已记录在行为账本，等主人看到后再决定要不要扩展能力。",
        }
