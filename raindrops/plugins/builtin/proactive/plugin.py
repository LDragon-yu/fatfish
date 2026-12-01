from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Mapping

from ....config import Settings
from ...base import Plugin, PluginContext, SettingField


class ProactivePlugin(Plugin):
    id = "proactive"
    name = "主动策略"
    version = "1.0.0"
    description = "主动消息的时间窗、每日上限、最小间隔、思考间隔和重启播种。"
    default_enabled = True
    settings_schema = (
        SettingField(
            "windows",
            "可主动时段",
            "text",
            "",
            help="24 小时制，逗号分隔，例如 09:30-11:30,20:30-22:30；留空=不限制。",
        ),
        SettingField(
            "daily_cap",
            "每天最多主动几条",
            "int",
            0,
            min=0,
            max=20,
            help="0=不限制。",
        ),
        SettingField(
            "min_gap_minutes",
            "两次主动最小间隔（分钟）",
            "int",
            0,
            min=0,
            max=1440,
            help="0=不限制。",
        ),
        SettingField(
            "min_think_minutes",
            "下次思考最短（分钟）",
            "int",
            5,
            min=1,
            max=1440,
        ),
        SettingField(
            "max_think_minutes",
            "下次思考最长（分钟）",
            "int",
            720,
            min=5,
            max=10080,
        ),
        SettingField(
            "seed_minutes",
            "重启后首次主动思考（分钟）",
            "int",
            30,
            min=5,
            max=720,
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self._core: Settings | None = None
        self._db = None
        self._values: dict[str, Any] = {}
        self._running = False

    def default_settings(self, core: Settings) -> dict[str, Any]:
        return {
            "windows": "",
            "daily_cap": 0,
            "min_gap_minutes": 0,
            "min_think_minutes": core.min_think_minutes,
            "max_think_minutes": core.max_think_minutes,
            "seed_minutes": 30,
        }

    def default_enabled_for(self, core: Settings) -> bool:
        return bool(core.proactive_enabled)

    @property
    def available(self) -> bool:
        return self._running and self._core is not None

    @property
    def windows(self) -> list[tuple[int, int]]:
        return self.windows_for(self._values)

    def windows_for(
        self, values: Mapping[str, Any] | None = None
    ) -> list[tuple[int, int]]:
        values = self._values if values is None else values
        raw = str(values.get("windows") or "")
        windows: list[tuple[int, int]] = []
        for part in raw.split(","):
            text = part.strip()
            if "-" not in text:
                continue
            start_text, end_text = text.split("-", 1)
            try:
                start_h, start_m = (int(x) for x in start_text.strip().split(":", 1))
                end_h, end_m = (int(x) for x in end_text.strip().split(":", 1))
            except (TypeError, ValueError):
                continue
            start = max(0, min(23, start_h)) * 60 + max(0, min(59, start_m))
            end = max(0, min(23, end_h)) * 60 + max(0, min(59, end_m))
            if start == end:
                windows.append((0, 1440))
            else:
                windows.append((start, end))
        return windows

    @property
    def min_think_minutes(self) -> int:
        return self.min_think_minutes_for(self._values)

    def min_think_minutes_for(self, values: Mapping[str, Any] | None = None) -> int:
        values = self._values if values is None else values
        try:
            value = int(values.get("min_think_minutes", 5))
        except (TypeError, ValueError):
            value = 5
        return max(1, min(1440, value))

    @property
    def max_think_minutes(self) -> int:
        return self.max_think_minutes_for(self._values)

    def max_think_minutes_for(self, values: Mapping[str, Any] | None = None) -> int:
        values = self._values if values is None else values
        try:
            value = int(values.get("max_think_minutes", 720))
        except (TypeError, ValueError):
            value = 720
        value = max(5, min(10080, value))
        return max(value, self.min_think_minutes_for(values))

    @property
    def seed_minutes(self) -> int:
        return self.seed_minutes_for(self._values)

    def seed_minutes_for(self, values: Mapping[str, Any] | None = None) -> int:
        values = self._values if values is None else values
        try:
            value = int(values.get("seed_minutes", 30))
        except (TypeError, ValueError):
            value = 30
        return max(5, min(720, value))

    @property
    def daily_cap(self) -> int:
        return self.daily_cap_for(self._values)

    def daily_cap_for(self, values: Mapping[str, Any] | None = None) -> int:
        values = self._values if values is None else values
        try:
            return max(0, min(20, int(values.get("daily_cap", 0))))
        except (TypeError, ValueError):
            return 0

    @property
    def min_gap_minutes(self) -> int:
        return self.min_gap_minutes_for(self._values)

    def min_gap_minutes_for(self, values: Mapping[str, Any] | None = None) -> int:
        values = self._values if values is None else values
        try:
            return max(0, min(1440, int(values.get("min_gap_minutes", 0))))
        except (TypeError, ValueError):
            return 0

    def _in_window(
        self, moment: datetime, values: Mapping[str, Any] | None = None
    ) -> bool:
        windows = self.windows_for(values)
        if not windows:
            return True
        minute = moment.hour * 60 + moment.minute
        for start, end in windows:
            if start <= end:
                if start <= minute < end:
                    return True
            elif minute >= start or minute < end:
                return True
        return False

    def _next_window_start(
        self, now: float, values: Mapping[str, Any] | None = None
    ) -> float:
        windows = self.windows_for(values)
        if not windows:
            return now + 300
        tz = self._core.tz if self._core is not None else None
        base = datetime.fromtimestamp(now, tz)
        candidates: list[float] = []
        for offset in range(0, 3):
            day = (base + timedelta(days=offset)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            for start, _ in windows:
                start_minutes = 0 if start == 1440 else start
                moment = day + timedelta(minutes=start_minutes)
                if moment.timestamp() > now + 1:
                    candidates.append(moment.timestamp())
        return min(candidates) if candidates else now + 300

    def _next_day_start(
        self, now: float, values: Mapping[str, Any] | None = None
    ) -> float:
        tz = self._core.tz if self._core is not None else None
        base = datetime.fromtimestamp(now, tz)
        tomorrow = (base + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        if self.windows_for(values):
            return self._next_window_start(tomorrow.timestamp(), values)
        return tomorrow.timestamp()

    async def _daily_state(self, user_id: int) -> dict[str, Any]:
        if self._db is None:
            return {}
        value = await self._db.get_stat(user_id, "proactive_day", {})
        return value if isinstance(value, dict) else {}

    async def _last_sent(self, user_id: int) -> float:
        if self._db is None:
            return 0.0
        value = await self._db.get_stat(user_id, "proactive_last_at", 0)
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    async def allow_now(
        self,
        user_id: int,
        now: float,
        values: Mapping[str, Any] | None = None,
    ) -> bool:
        if not self.available:
            return False
        tz = self._core.tz if self._core is not None else None
        moment = datetime.fromtimestamp(now, tz)
        if not self._in_window(moment, values):
            return False
        cap = self.daily_cap_for(values)
        if cap > 0:
            day = moment.strftime("%Y-%m-%d")
            state = await self._daily_state(user_id)
            if state.get("date") == day and int(state.get("count") or 0) >= cap:
                return False
        gap = self.min_gap_minutes_for(values)
        if gap > 0:
            last = await self._last_sent(user_id)
            if last and now - last < gap * 60:
                return False
        return True

    async def next_allowed_at(
        self,
        user_id: int,
        now: float,
        values: Mapping[str, Any] | None = None,
    ) -> float:
        if not self.available:
            return now + 300
        candidates = [now + 300]
        tz = self._core.tz if self._core is not None else None
        moment = datetime.fromtimestamp(now, tz)
        if not self._in_window(moment, values):
            candidates.append(self._next_window_start(now, values))
        cap = self.daily_cap_for(values)
        if cap > 0:
            day = moment.strftime("%Y-%m-%d")
            state = await self._daily_state(user_id)
            if state.get("date") == day and int(state.get("count") or 0) >= cap:
                candidates.append(self._next_day_start(now, values))
        gap = self.min_gap_minutes_for(values)
        if gap > 0:
            last = await self._last_sent(user_id)
            if last and now - last < gap * 60:
                candidates.append(last + gap * 60)
        return max(candidates)

    async def record_sent(self, user_id: int, now: float) -> None:
        if self._db is None:
            return
        tz = self._core.tz if self._core is not None else None
        day = datetime.fromtimestamp(now, tz).strftime("%Y-%m-%d")
        state = await self._daily_state(user_id)
        count = int(state.get("count") or 0) + 1 if state.get("date") == day else 1
        await self._db.set_stat(
            user_id, "proactive_day", {"date": day, "count": count}
        )
        await self._db.set_stat(user_id, "proactive_last_at", float(now))

    async def start(self, ctx: PluginContext) -> None:
        self._core = ctx.settings
        self._db = ctx.db
        self._values = dict(ctx.values)
        self._running = True

    async def stop(self) -> None:
        self._running = False

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)
