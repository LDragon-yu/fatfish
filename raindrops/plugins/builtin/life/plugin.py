from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Mapping

from .... import users
from ....config import Settings
from ....db import Database
from ....life import service as life_service
from ....life.attention import ACTIVITY_META
from ....life.planner import ensure_daily_schedule
from ....life.presets import PLACE_CATEGORIES
from ....life.sleep import SLEEP_STATE_LABELS
from ...base import Plugin, PluginContext, SettingField

logger = logging.getLogger(__name__)

_TOOL_UPDATE_STATUS = {
    "type": "function",
    "function": {
        "name": "update_status",
        "description": "更新你此刻在做的事、位置或清醒/睡眠状态（换事、吃饭、睡觉或起床时调用）。",
        "parameters": {
            "type": "object",
            "properties": {
                "activity": {"type": "string", "description": "此刻在做什么"},
                "activity_type": {"type": "string", "enum": list(ACTIVITY_META.keys())},
                "place_name": {"type": "string", "description": "真实地点"},
                "detail": {"type": "string", "description": "细节"},
                "duration_minutes": {"type": "number", "description": "预计分钟数，默认 45"},
                "sleep_state": {"type": "string", "enum": list(SLEEP_STATE_LABELS.keys())},
            },
            "required": ["activity"],
        },
    },
}

_TOOL_UPDATE_SCHEDULE = {
    "type": "function",
    "function": {
        "name": "update_schedule",
        "description": "修改今天的日程（add/update/complete/skip）。",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "update", "complete", "skip"]},
                "item_id": {"type": "integer"},
                "title": {"type": "string"},
                "start_time": {"type": "string", "description": "HH:MM"},
                "end_time": {"type": "string", "description": "HH:MM"},
                "activity_type": {"type": "string", "enum": list(ACTIVITY_META.keys())},
                "place_name": {"type": "string"},
                "detail": {"type": "string"},
            },
            "required": ["action"],
        },
    },
}

_TOOL_LOOKUP_PROFILE = {
    "type": "function",
    "function": {
        "name": "lookup_life_profile",
        "description": "查真实校园档案（食堂、菜品、教学楼、宿舍、周边）。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "关键词，留空返回概览"},
                "category": {"type": "string", "enum": [""] + list(PLACE_CATEGORIES.keys())},
            },
            "required": [],
        },
    },
}

_TOOL_GET_SCHEDULE = {
    "type": "function",
    "function": {
        "name": "get_daily_schedule",
        "description": "查看今天、明天或本周课表与日程。",
        "parameters": {
            "type": "object",
            "properties": {
                "day": {"type": "string", "enum": ["today", "tomorrow", "week"]},
            },
            "required": [],
        },
    },
}


class LifePlugin(Plugin):
    id = "life"
    name = "生活与日程"
    version = "1.0.0"
    description = "真实校园生活档案、每日日程规划、实时状态足迹、情绪驱动注意力与拟真随机作息。"
    data_page = "life"
    default_enabled = True
    settings_schema = (
        SettingField(
            "random_sleep_enabled",
            "拟真随机作息",
            "bool",
            True,
            help="允许概率出现晚睡/熬夜、半夜短暂醒来、早醒或赖床，让作息像真人一样波动。",
        ),
        SettingField(
            "pause_proactive_when_sleeping",
            "熟睡期暂缓主动消息",
            "bool",
            True,
            help="开启后，处于熟睡态（sleeping）时自动把主动消息/自主时间顺延到醒来后；半夜随机醒来（night_awake）不锁死。",
        ),
        SettingField(
            "llm_plan_polish",
            "用模型润色每日日程细节",
            "bool",
            False,
            help="每天首次生成日程时调用模型润色细节（仍严格限定在真实校园档案地点内）；关闭则用规则零成本生成。",
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self._core: Settings | None = None
        self._db: Database | None = None
        self._values: dict[str, Any] = {}
        self._running = False

    @property
    def available(self) -> bool:
        return self._running and self._core is not None and self._db is not None

    async def start(self, ctx: PluginContext) -> None:
        self._core = ctx.settings
        self._db = ctx.db
        self._values = dict(ctx.values)
        self._running = True

    async def stop(self) -> None:
        self._running = False

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)

    def tools(self) -> list[dict[str, Any]]:
        return [
            _TOOL_UPDATE_STATUS,
            _TOOL_UPDATE_SCHEDULE,
            _TOOL_LOOKUP_PROFILE,
            _TOOL_GET_SCHEDULE,
        ]

    async def context_blocks(self, ctx: PluginContext) -> list[str]:
        if not self.available or ctx.user_id is None:
            return []
        query_text = str(ctx.user_text or ctx.query or "").strip()
        # 日常闲聊不硬塞日程与足迹；只有问到在干嘛/吃睡/日程/地点，或主动思考回合才检索注入。
        if ctx.trigger == "user" and not life_service.needs_life_context(query_text):
            return []
        values = dict(ctx.values or self._values)
        return await life_service.render_context_blocks(
            ctx.db,
            ctx.settings,
            int(ctx.user_id),
            query=query_text,
            now=ctx.now or time.time(),
            llm=ctx.llm,
            use_llm=bool(values.get("llm_plan_polish", False)),
            enable_random_sleep=bool(values.get("random_sleep_enabled", True)),
            compact=(ctx.trigger == "user"),
        )

    async def on_turn(self, ctx: PluginContext) -> None:
        if not self.available or ctx.user_id is None:
            return
        await life_service.extend_bedtime_for_late_chat(
            ctx.db, ctx.settings, int(ctx.user_id), now=ctx.now or time.time()
        )

    async def sleep_defer_until(
        self,
        user_id: int,
        now: float,
        values: Mapping[str, Any] | None = None,
    ) -> float | None:
        """若启用熟睡护栏且当前处于熟睡态，返回应顺延到的醒来时间戳；否则返回 None。"""
        if not self.available or self._db is None or self._core is None:
            return None
        cfg = dict(self._values if values is None else values)
        if not bool(cfg.get("pause_proactive_when_sleeping", True)):
            return None
        sleeping, awake_at = await life_service.is_sleeping_for_proactive(
            self._db,
            self._core,
            int(user_id),
            now=now,
            enable_random_sleep=bool(cfg.get("random_sleep_enabled", True)),
        )
        return awake_at if sleeping else None

    async def handle_tool(
        self, name: str, args: dict[str, Any], ctx: PluginContext
    ) -> dict[str, Any] | None:
        if name not in {
            "update_status",
            "update_schedule",
            "lookup_life_profile",
            "get_daily_schedule",
        }:
            return None
        if not self.available or ctx.user_id is None:
            return {"ok": False, "error": "生活与日程插件未就绪"}
        user_id = int(ctx.user_id)
        now = ctx.now or time.time()
        values = dict(ctx.values or self._values)

        if name == "update_status":
            activity = str(args.get("activity") or "").strip()
            if not activity:
                return {"ok": False, "error": "activity 不能为空"}
            try:
                snap = await life_service.set_user_status(
                    ctx.db,
                    ctx.settings,
                    user_id,
                    activity=activity,
                    activity_type=str(args.get("activity_type") or "leisure"),
                    place_name=str(args.get("place_name") or ""),
                    detail=str(args.get("detail") or ""),
                    duration_minutes=args.get("duration_minutes") or 45,
                    sleep_state=str(args.get("sleep_state") or "awake"),
                    is_override=True,
                    source="model",
                    now=now,
                )
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            return {
                "ok": True,
                "status": {
                    "activity": snap["status"]["activity"],
                    "place_name": snap["status"]["place_name"],
                    "sleep_state": snap["status"]["sleep_state"],
                    "attention_label": snap["attention"]["attention_label"],
                    "focus": snap["attention"]["focus"],
                },
            }

        if name == "update_schedule":
            action = str(args.get("action") or "add").strip().lower()
            try:
                if action == "add":
                    item = await life_service.add_schedule_item(
                        ctx.db,
                        ctx.settings,
                        user_id,
                        args,
                        source="model_edit",
                        now=now,
                    )
                    return {"ok": True, "action": "add", "item": item}
                item_id = int(args.get("item_id") or 0)
                if item_id <= 0:
                    return {"ok": False, "error": "请先通过 get_daily_schedule 获取要修改的 item_id"}
                patch = dict(args)
                if action == "complete":
                    patch["status"] = "done"
                elif action == "skip":
                    patch["status"] = "skipped"
                item = await life_service.update_schedule_item(
                    ctx.db, ctx.settings, user_id, item_id, patch, now=now
                )
                return {"ok": True, "action": action, "item": item}
            except (KeyError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}

        if name == "lookup_life_profile":
            user = await users.get_user(ctx.db, user_id)
            role_id = user.get("persona_role_id") if user else None
            if not role_id:
                return {"ok": False, "error": "当前用户尚未分配角色，暂无校园生活档案"}
            role_life = await life_service.get_role_life(ctx.db, int(role_id))
            query = str(args.get("query") or "").strip()
            category = str(args.get("category") or "").strip()
            matched = await life_service.search_places(
                ctx.db, int(role_id), query=query, category=category, limit=8
            )
            return {
                "ok": True,
                "profile": role_life.get("profile"),
                "places": [
                    {
                        "name": p["name"],
                        "short_name": p["short_name"],
                        "category": PLACE_CATEGORIES.get(p["category"], p["category"]),
                        "location_hint": p["location_hint"],
                        "open_hours": p["open_hours"],
                        "items": p["items"],
                        "notes": p["notes"],
                    }
                    for p in matched
                ],
                "note": "只能引用这里真实存在的地点、档口和菜品，不要编造不存在的名称。",
            }

        if name == "get_daily_schedule":
            day = str(args.get("day") or "today").strip().lower()
            now_dt = datetime.fromtimestamp(now, ctx.settings.tz)
            if day == "week":
                user = await users.get_user(ctx.db, user_id)
                role_id = user.get("persona_role_id") if user else None
                courses = await life_service.format_week_courses(ctx.db, role_id)
                return {"ok": True, "day": "week", "courses": courses}
            if day == "tomorrow":
                tomorrow_str = (now_dt + timedelta(days=1)).strftime("%Y-%m-%d")
                sched, items = await ensure_daily_schedule(
                    ctx.db,
                    ctx.settings,
                    user_id,
                    now,
                    day_date=tomorrow_str,
                    enable_random_sleep=bool(values.get("random_sleep_enabled", True)),
                )
                return {
                    "ok": True,
                    "day": tomorrow_str,
                    "wake_time": sched.get("wake_time"),
                    "planned_bedtime": sched.get("planned_bedtime"),
                    "day_theme": sched.get("day_theme"),
                    "items": [
                        {
                            "id": int(it["id"]),
                            "time": f"{int(it['start_min']) // 60:02d}:{int(it['start_min']) % 60:02d}-{int(it['end_min']) // 60:02d}:{int(it['end_min']) % 60:02d}",
                            "title": it["title"],
                            "place_name": it["place_name"],
                            "detail": it["detail"],
                            "status": it["status"],
                        }
                        for it in items
                    ],
                }
            snap = await life_service.get_user_life_snapshot(
                ctx.db,
                ctx.settings,
                user_id,
                now=now,
                enable_random_sleep=bool(values.get("random_sleep_enabled", True)),
            )
            return {
                "ok": True,
                "day": snap["day_date"],
                "status": snap["status"],
                "attention": snap["attention"],
                "schedule": snap["schedule"],
                "items": [
                    {
                        "id": int(it["id"]),
                        "time": f"{it['start_time']}-{it['end_time']}",
                        "title": it["title"],
                        "place_name": it["place_name"],
                        "detail": it["detail"],
                        "status": it["status"],
                    }
                    for it in snap["items"]
                ],
                "logs": [
                    {"time": lg["time_str"], "place": lg["place_name"], "summary": lg["summary"]}
                    for lg in snap["logs"][:12]
                ],
            }
        return None
