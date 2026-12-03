from __future__ import annotations

from typing import Any, Mapping

from ....config import Settings
from ....memory_recall import build_memory_blocks
from ...base import Plugin, PluginContext, SettingField
from .curator import MemoryCurator


class MemoryPlugin(Plugin):
    id = "memory"
    name = "记忆"
    version = "1.0.0"
    description = "关系近况、长期事实与事件检索；每几轮自动整理新记忆。"
    data_page = "memory"
    default_enabled = True
    settings_schema = (
        SettingField(
            "auto_extract",
            "自动整理新记忆",
            "bool",
            True,
            help="每聊几轮，用一次模型调用把新事件补进长期记忆。",
        ),
        SettingField(
            "extract_every",
            "每几轮整理一次",
            "int",
            6,
            min=4,
            max=50,
        ),
        SettingField(
            "max_events",
            "每次最多补几条事件",
            "int",
            8,
            min=1,
            max=20,
        ),
        SettingField(
            "core_limit",
            "每轮常驻核心记忆",
            "int",
            0,
            min=0,
            max=30,
            help="默认 0（严格按当前话题检索命中才注入，不每轮硬塞）；调大则常驻高重要度记忆。",
        ),
        SettingField(
            "recent_events",
            "最近事件兜底",
            "int",
            0,
            min=0,
            max=10,
            help="默认 0（无命中时不硬塞最近事件）。",
        ),
        SettingField(
            "recall_limit",
            "按话题激活记忆",
            "int",
            4,
            min=1,
            max=20,
        ),
        SettingField(
            "raw_limit",
            "检索原话条数",
            "int",
            2,
            min=0,
            max=20,
        ),
        SettingField(
            "max_lines",
            "长期记忆最多几行",
            "int",
            5,
            min=1,
            max=30,
        ),
        SettingField(
            "reinforce_recall",
            "召回后强化",
            "bool",
            True,
            help="当前话题直接唤起的记忆会小幅增强；只在真实用户回合发生。",
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self.curator: MemoryCurator | None = None
        self._values: dict[str, Any] = {}
        self._last_recall: dict[int, list[int]] = {}

    def default_settings(self, core: Settings) -> dict[str, Any]:
        values = super().default_settings(core)
        values["auto_extract"] = bool(core.memory_auto_extract)
        values["extract_every"] = int(core.memory_extract_every)
        return values

    async def start(self, ctx: PluginContext) -> None:
        self._values = dict(ctx.values)
        self.curator = MemoryCurator(
            ctx.db, ctx.settings, ctx.llm, values=self._values
        )

    async def stop(self) -> None:
        if self.curator is not None:
            await self.curator.close()
            self.curator = None

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)
        if self.curator is not None:
            self.curator.update_runtime(
                self.curator.db,
                self.curator.settings,
                self.curator.llm,
                values=self._values,
            )

    async def on_turn(self, ctx: PluginContext) -> None:
        if self.curator is not None and ctx.user_id is not None:
            await self.curator.note_turn(
                int(ctx.user_id),
                values=ctx.values,
                settings=ctx.settings,
                llm=ctx.llm,
            )
        user_id = int(ctx.user_id) if ctx.user_id is not None else 0
        if not user_id:
            return
        recalled = self._last_recall.pop(user_id, [])
        if recalled and bool(self._values.get("reinforce_recall", True)):
            try:
                await ctx.db.reinforce_memories(
                    user_id,
                    recalled,
                    amount=1.2,
                    now=ctx.now or None,
                )
            except Exception:  # noqa: BLE001 - reinforcement is best effort
                pass

    async def context_blocks(self, ctx: PluginContext) -> list[str]:
        if ctx.user_id is None:
            return []
        values = dict(ctx.values or self._values)
        recall_out: list[int] = []
        core_limit = int(values.get("core_limit", 0))
        blocks = await build_memory_blocks(
            ctx.db,
            ctx.settings,
            int(ctx.user_id),
            ctx.query,
            ctx.user_text,
            core_limit=core_limit,
            recent_events=int(values.get("recent_events", 0)),
            recall_limit=int(values.get("recall_limit", 4)),
            raw_limit=int(values.get("raw_limit", 2)),
            max_lines=int(values.get("max_lines", 5)),
            include_notes=(
                ctx.trigger != "user" or ctx.user_text is None or core_limit > 0
            ),
            recall_out=recall_out,
        )
        if (
            recall_out
            and ctx.user_text is not None
            and bool(values.get("reinforce_recall", True))
        ):
            self._last_recall[int(ctx.user_id)] = recall_out
        return blocks
