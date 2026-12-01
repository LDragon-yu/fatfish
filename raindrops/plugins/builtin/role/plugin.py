from __future__ import annotations

from typing import Any, Mapping

from .... import prompts, roles
from ....config import Settings
from ...base import Plugin, PluginContext, SettingField


class RolePlugin(Plugin):
    id = "role"
    name = "角色"
    version = "1.0.0"
    description = "角色模块、人设与提示词；在角色库维护，按用户分配。"
    data_page = "roles"
    default_enabled = True
    settings_schema = (
        SettingField(
            "default_bot_name",
            "默认角色名",
            "text",
            "",
            help="用户没有分配角色时使用；角色库里的显示名优先。",
        ),
        SettingField(
            "prompt_review_enabled",
            "定期关系复盘",
            "bool",
            True,
            help="定期根据最近聊天更新关系近况，并生成「长期关系与相处」模块建议。",
        ),
        SettingField(
            "prompt_review_interval_days",
            "复盘间隔（天）",
            "int",
            14,
            min=3,
            max=90,
            help="默认两周一次；聊天太少时会跳过。",
        ),
        SettingField(
            "prompt_review_min_messages",
            "最少聊天条数",
            "int",
            40,
            min=10,
            max=500,
            help="最近区间内消息不足时不调用模型。",
        ),
        SettingField(
            "prompt_review_auto_notes",
            "自动更新关系近况",
            "bool",
            True,
            help="关系近况会自动更新；核心人设和原则不会被修改。",
        ),
        SettingField(
            "prompt_review_auto_module",
            "自动更新长期关系模块",
            "bool",
            False,
            help="关闭时只生成待确认建议；开启后只修改每用户的「长期关系与相处」提示块。",
        ),
        SettingField(
            "prompt_review_auto_persona",
            "自动更新近期人设",
            "bool",
            True,
            help="只增量更新角色模块「近期人设」，不改核心人设和行为原则。",
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self._core: Settings | None = None
        self._db = None
        self._values: dict[str, Any] = {}
        self._running = False

    def default_settings(self, core: Settings) -> dict[str, Any]:
        values = super().default_settings(core)
        values["default_bot_name"] = core.bot_name
        return values

    @property
    def available(self) -> bool:
        return self._running and self._core is not None

    @property
    def default_bot_name(self) -> str:
        fallback = self._core.bot_name if self._core is not None else ""
        return str(self._values.get("default_bot_name") or fallback).strip()

    def bot_name_for(self, user: dict[str, Any] | None) -> str:
        role_name = str(
            (user or {}).get("persona_role_bot_name") or ""
        ).strip()
        legacy_name = str((user or {}).get("bot_name") or "").strip()
        return role_name or legacy_name or self.default_bot_name

    async def start(self, ctx: PluginContext) -> None:
        self._core = ctx.settings
        self._db = ctx.db
        self._values = dict(ctx.values)
        self._running = True

    async def stop(self) -> None:
        self._running = False

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)

    async def stable_system(
        self, user_id: int, bot_name: str, role_id: int | None = None
    ) -> str:
        if self._core is None:
            return ""
        if self._db is not None and role_id:
            modules = await roles.list_modules(self._db, int(role_id))
            if modules:
                rendered = roles.render_modules(
                    modules,
                    bot_name=bot_name,
                    user_name=self._core.user_name,
                )
                tool = prompts.tool_protocol(
                    self._core, custom=False
                )
                return "\n\n".join(
                    part for part in (rendered, tool) if part.strip()
                )
        return prompts.stable_system(
            self._core,
            bot_name=bot_name,
            custom=False,
        )

    def proactive_cue(
        self,
        now_text: str,
        thought: dict[str, Any] | None,
        user_id: int,
        role_id: int | None = None,
    ) -> str:
        if self._core is None:
            return ""
        return prompts.proactive_cue(
            self._core,
            now_text,
            thought,
            custom=False,
        )

    def fallback_error_text(
        self,
        user_id: int,
        bot_name: str,
        role_id: int | None = None,
    ) -> str:
        if self._core is None:
            return ""
        return prompts.fallback_error_text(
            self._core,
            bot_name=bot_name,
            custom=False,
        )
