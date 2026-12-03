from __future__ import annotations

import json
import logging
import time
from typing import Any, Mapping

from ..config import Settings
from ..db import Database
from ..llm import LLMClient
from .base import Plugin, PluginContext
from .builtin import builtin_plugins
from .store import PluginStore

logger = logging.getLogger(__name__)


class PluginRegistry:
    """内置插件的注册、启停、配置与上下文/回合钩子。"""

    def __init__(self, db: Database, settings: Settings, llm: LLMClient | None = None):
        self.db = db
        self.settings = settings
        self.llm = llm
        self.store = PluginStore(settings.data_dir)
        self.plugins: dict[str, Plugin] = {plugin.id: plugin for plugin in builtin_plugins()}
        self.values: dict[str, dict[str, Any]] = {}
        self.started: set[str] = set()
        self.settings_for_user = None
        self.llm_for_user = None

    # ---------------- lifecycle ----------------

    async def start(self) -> None:
        for plugin_id, plugin in self.plugins.items():
            plugin.default_enabled = plugin.default_enabled_for(self.settings)
            self.values[plugin_id] = self.store.load_settings(plugin, self.settings)
            if self.store.is_enabled(plugin) and plugin_id not in self.started:
                await self._start(plugin)

    async def _start(self, plugin: Plugin) -> None:
        if plugin.id in self.started:
            return
        values = self.values.setdefault(
            plugin.id, self.store.load_settings(plugin, self.settings)
        )
        try:
            await plugin.start(self._context(values=values))
            self.started.add(plugin.id)
            plugin.last_error = ""
        except Exception as exc:  # noqa: BLE001 - one plugin must not kill the core
            plugin.last_error = f"{type(exc).__name__}: {exc}"
            logger.exception("插件启动失败：%s", plugin.id)

    async def _stop(self, plugin: Plugin) -> None:
        if plugin.id not in self.started:
            return
        try:
            await plugin.stop()
        except Exception:  # noqa: BLE001 - shutdown is best effort
            logger.exception("插件停止失败：%s", plugin.id)
        finally:
            self.started.discard(plugin.id)

    async def stop(self) -> None:
        for plugin in list(self.plugins.values()):
            await self._stop(plugin)

    async def reload_all(self) -> None:
        await self.stop()
        await self.start()

    def update_runtime(
        self, db: Database, settings: Settings, llm: LLMClient | None
    ) -> None:
        self.db = db
        self.settings = settings
        self.llm = llm

    # ---------------- state / settings ----------------

    def is_enabled(self, plugin_id: str) -> bool:
        plugin = self._plugin_or_raise(plugin_id)
        return self.store.is_enabled(plugin)

    def get(self, plugin_id: str) -> Plugin | None:
        return self.plugins.get(str(plugin_id))

    def _plugin_or_raise(self, plugin_id: str) -> Plugin:
        plugin = self.plugins.get(str(plugin_id))
        if plugin is None:
            raise KeyError(f"未知插件：{plugin_id}")
        return plugin

    async def set_enabled(self, plugin_id: str, enabled: bool) -> dict[str, Any]:
        plugin = self._plugin_or_raise(plugin_id)
        self.store.set_enabled(plugin.id, bool(enabled))
        if enabled:
            self.values[plugin.id] = self.store.load_settings(plugin, self.settings)
            if plugin.id not in self.started:
                await self._start(plugin)
        else:
            await self._stop(plugin)
        return self.plugin_payload(plugin.id)

    async def save_settings(
        self, plugin_id: str, values: Mapping[str, Any]
    ) -> dict[str, Any]:
        plugin = self._plugin_or_raise(plugin_id)
        base = dict(
            self.values.get(
                plugin.id, self.store.load_settings(plugin, self.settings)
            )
        )
        base.update(values)
        merged = self.store.save_settings(plugin, base)
        self.values[plugin.id] = merged
        if plugin.id in self.started:
            try:
                await plugin.on_settings_changed(merged)
            except Exception as exc:  # noqa: BLE001 - report to admin
                plugin.last_error = f"{type(exc).__name__}: {exc}"
                raise
        elif self.store.is_enabled(plugin):
            await self._start(plugin)
        return self.plugin_payload(plugin.id)

    # ---------------- admin ----------------

    def admin_payload(self) -> dict[str, Any]:
        return {
            "items": [self.plugin_payload(plugin_id) for plugin_id in self.plugins]
        }

    def plugin_payload(self, plugin_id: str) -> dict[str, Any]:
        plugin = self._plugin_or_raise(plugin_id)
        values = self.values.get(plugin_id)
        if values is None:
            values = self.store.load_settings(plugin, self.settings)
        saved = self.store.saved_settings(plugin)
        fields = []
        for field in plugin.settings_schema:
            value = values.get(field.key, field.default)
            item = field.public(value, has_value=bool(value))
            item["from_overlay"] = field.key in saved
            fields.append(item)
        return {
            "id": plugin.id,
            "name": plugin.name,
            "version": plugin.version,
            "description": plugin.description,
            "data_page": plugin.data_page,
            "enabled": self.store.is_enabled(plugin),
            "started": plugin_id in self.started,
            "available": bool(getattr(plugin, "available", True)),
            "runnable": bool(callable(getattr(plugin, "run_now", None))),
            "last_error": plugin.last_error,
            "settings": fields,
            "settings_path": str(self.store.settings_path(plugin.id)),
        }

    # ---------------- runtime hooks ----------------

    def set_user_context_providers(self, settings_for, llm_for) -> None:
        self.settings_for_user = settings_for
        self.llm_for_user = llm_for

    async def user_plugin_values(
        self, user_id: int, plugin_id: str
    ) -> dict[str, Any]:
        plugin = self._plugin_or_raise(plugin_id)
        base = dict(
            self.values.get(
                plugin_id, self.store.load_settings(plugin, self.settings)
            )
        )
        row = await self.db.fetchone(
            "SELECT \"values\" FROM user_plugin_settings "
            "WHERE user_id=? AND plugin_id=?",
            (int(user_id), plugin_id),
        )
        if row is None:
            return base
        try:
            overrides = json.loads(str(row["values"] or "{}"))
        except (TypeError, ValueError):
            return base
        if not isinstance(overrides, dict):
            return base
        for field in plugin.settings_schema:
            if field.key not in overrides:
                continue
            try:
                base[field.key] = self.store._coerce(
                    field, overrides[field.key]
                )
            except ValueError:
                continue
        if plugin_id == "web" and self.settings_for_user is not None:
            try:
                user_settings = await self.settings_for_user(int(user_id))
            except Exception:  # noqa: BLE001 - fall back to global web values
                user_settings = None
            if user_settings is not None:
                if (
                    str(base.get("api_key") or "")
                    == str(self.settings.deepseek_api_key or "")
                ):
                    base["api_key"] = user_settings.deepseek_api_key
                if (
                    str(base.get("base_url") or "")
                    == str(self.settings.deepseek_base_url or "")
                ):
                    base["base_url"] = user_settings.deepseek_base_url
        return base

    async def user_plugin_settings_payload(
        self, user_id: int, plugin_id: str
    ) -> dict[str, Any]:
        plugin = self._plugin_or_raise(plugin_id)
        values = await self.user_plugin_values(int(user_id), plugin_id)
        row = await self.db.fetchone(
            "SELECT \"values\" FROM user_plugin_settings "
            "WHERE user_id=? AND plugin_id=?",
            (int(user_id), plugin_id),
        )
        overrides: set[str] = set()
        if row is not None:
            try:
                data = json.loads(str(row["values"] or "{}"))
                if isinstance(data, dict):
                    overrides = set(map(str, data.keys()))
            except (TypeError, ValueError):
                pass
        fields = []
        for field in plugin.settings_schema:
            value = values.get(field.key, field.default)
            item = field.public(value, has_value=bool(value))
            item["from_overlay"] = field.key in overrides
            fields.append(item)
        return {
            "id": plugin.id,
            "name": plugin.name,
            "settings": fields,
            "settings_path": str(self.store.settings_path(plugin.id)),
        }

    async def save_user_plugin_settings(
        self, user_id: int, plugin_id: str, values: Mapping[str, Any]
    ) -> dict[str, Any]:
        plugin = self._plugin_or_raise(plugin_id)
        row = await self.db.fetchone(
            "SELECT \"values\" FROM user_plugin_settings "
            "WHERE user_id=? AND plugin_id=?",
            (int(user_id), plugin_id),
        )
        merged: dict[str, Any] = {}
        if row is not None:
            try:
                existing = json.loads(str(row["values"] or "{}"))
                if isinstance(existing, dict):
                    merged = dict(existing)
            except (TypeError, ValueError):
                pass
        for field in plugin.settings_schema:
            if field.key not in values:
                continue
            raw = values.get(field.key)
            if field.type in {"secret", "text"} and not str(raw or "").strip():
                merged.pop(field.key, None)
                continue
            merged[field.key] = self.store._coerce(field, raw)
        await self.db.execute(
            "INSERT OR REPLACE INTO user_plugin_settings"
            "(user_id,plugin_id,\"values\",updated_at) VALUES(?,?,?,?)",
            (
                int(user_id),
                plugin_id,
                json.dumps(merged, ensure_ascii=False),
                time.time(),
            ),
        )
        return await self.user_plugin_settings_payload(
            int(user_id), plugin_id
        )

    async def reset_user_plugin_settings(
        self, user_id: int, plugin_id: str
    ) -> dict[str, Any]:
        self._plugin_or_raise(plugin_id)
        await self.db.execute(
            "DELETE FROM user_plugin_settings WHERE user_id=? AND plugin_id=?",
            (int(user_id), plugin_id),
        )
        return await self.user_plugin_settings_payload(
            int(user_id), plugin_id
        )

    async def _user_context(
        self,
        *,
        user_id: int,
        plugin_id: str,
        query: str = "",
        user_text: str | None = None,
        now: float = 0.0,
        trigger: str = "user",
    ) -> PluginContext:
        settings = self.settings
        llm = self.llm
        if self.settings_for_user is not None:
            settings = await self.settings_for_user(int(user_id))
        if self.llm_for_user is not None:
            llm = await self.llm_for_user(int(user_id))
        values = await self.user_plugin_values(int(user_id), plugin_id)
        return PluginContext(
            db=self.db,
            settings=settings,
            llm=llm,
            user_id=int(user_id),
            query=query,
            user_text=user_text,
            now=now,
            values=values,
            registry=self,
            trigger=trigger,
        )

    def _context(
        self,
        *,
        user_id: int | None = None,
        query: str = "",
        user_text: str | None = None,
        now: float = 0.0,
        values: Mapping[str, Any] | None = None,
    ) -> PluginContext:
        return PluginContext(
            db=self.db,
            settings=self.settings,
            llm=self.llm,
            user_id=user_id,
            query=query,
            user_text=user_text,
            now=now,
            values=values or {},
            registry=self,
        )

    async def context_blocks(
        self,
        *,
        user_id: int,
        query: str,
        user_text: str | None,
        now: float,
        trigger: str = "user",
    ) -> list[str]:
        blocks: list[str] = []
        overrides = await self._user_overrides(int(user_id))
        for plugin_id, plugin in self.plugins.items():
            if not self._allowed(plugin_id, plugin, overrides):
                continue
            ctx = await self._user_context(
                user_id=int(user_id),
                plugin_id=plugin_id,
                query=query,
                user_text=user_text,
                now=now,
                trigger=trigger,
            )
            try:
                blocks.extend(await plugin.context_blocks(ctx))
            except Exception as exc:  # noqa: BLE001 - plugin isolation
                plugin.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("插件上下文失败：%s", plugin_id)
        return blocks

    async def on_turn(self, user_id: int, now: float) -> None:
        overrides = await self._user_overrides(int(user_id))
        for plugin_id, plugin in self.plugins.items():
            if not self._allowed(plugin_id, plugin, overrides):
                continue
            ctx = await self._user_context(
                user_id=int(user_id),
                plugin_id=plugin_id,
                now=now,
            )
            try:
                await plugin.on_turn(ctx)
            except Exception as exc:  # noqa: BLE001 - plugin isolation
                plugin.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("插件回合钩子失败：%s", plugin_id)

    async def _user_overrides(self, user_id: int) -> dict[str, bool]:
        rows = await self.db.fetchall(
            "SELECT plugin_id, enabled FROM user_plugins WHERE user_id=?",
            (int(user_id),),
        )
        return {str(row["plugin_id"]): bool(row["enabled"]) for row in rows}

    def _allowed(
        self,
        plugin_id: str,
        plugin: Plugin,
        overrides: dict[str, bool] | None = None,
    ) -> bool:
        if (
            plugin_id not in self.started
            or not self.store.is_enabled(plugin)
            or not getattr(plugin, "available", True)
        ):
            return False
        if overrides is not None and plugin_id in overrides:
            return bool(overrides[plugin_id])
        return True

    async def is_enabled_for(self, user_id: int, plugin_id: str) -> bool:
        plugin = self.plugins.get(str(plugin_id))
        if plugin is None:
            return False
        if not self._allowed(plugin.id, plugin):
            return False
        row = await self.db.fetchone(
            "SELECT enabled FROM user_plugins WHERE user_id=? AND plugin_id=?",
            (int(user_id), plugin.id),
        )
        return True if row is None else bool(row["enabled"])

    async def set_user_enabled(
        self, user_id: int, plugin_id: str, enabled: bool | None
    ) -> dict[str, Any]:
        plugin = self._plugin_or_raise(plugin_id)
        if enabled is None:
            await self.db.execute(
                "DELETE FROM user_plugins WHERE user_id=? AND plugin_id=?",
                (int(user_id), plugin.id),
            )
        else:
            await self.db.execute(
                "INSERT OR REPLACE INTO user_plugins(user_id,plugin_id,enabled,updated_at) "
                "VALUES(?,?,?,?)",
                (int(user_id), plugin.id, 1 if enabled else 0, time.time()),
            )
        return await self.user_plugin_payload(int(user_id), plugin.id)

    async def user_plugin_payload(
        self, user_id: int, plugin_id: str
    ) -> dict[str, Any]:
        plugin = self._plugin_or_raise(plugin_id)
        row = await self.db.fetchone(
            "SELECT enabled FROM user_plugins WHERE user_id=? AND plugin_id=?",
            (int(user_id), plugin.id),
        )
        override = None if row is None else bool(row["enabled"])
        global_enabled = bool(
            plugin.id in self.started
            and self.store.is_enabled(plugin)
            and getattr(plugin, "available", True)
        )
        return {
            "id": plugin.id,
            "name": plugin.name,
            "description": plugin.description,
            "global_enabled": global_enabled,
            "started": plugin.id in self.started,
            "available": bool(getattr(plugin, "available", True)),
            "override": override,
            "effective": global_enabled
            and (True if override is None else override),
        }

    async def user_plugins_payload(self, user_id: int) -> list[dict[str, Any]]:
        return [
            await self.user_plugin_payload(int(user_id), plugin_id)
            for plugin_id in self.plugins
        ]

    def tool_definitions(
        self, user_id: int | None = None
    ) -> list[dict[str, Any]]:
        """同步版本：不区分用户，供测试/管理台查看插件工具。"""
        definitions: list[dict[str, Any]] = []
        for plugin_id, plugin in self.plugins.items():
            if self._allowed(plugin_id, plugin):
                definitions.extend(plugin.tools())
        return definitions

    async def tool_definitions_for(
        self, user_id: int
    ) -> list[dict[str, Any]]:
        overrides = await self._user_overrides(int(user_id))
        definitions: list[dict[str, Any]] = []
        for plugin_id, plugin in self.plugins.items():
            if self._allowed(plugin_id, plugin, overrides):
                definitions.extend(plugin.tools())
        return definitions

    async def handle_tool(
        self, name: str, args: dict[str, Any], *, user_id: int | None = None, now: float = 0.0
    ) -> dict[str, Any] | None:
        """把未知工具名交给插件处理。"""
        overrides = (
            await self._user_overrides(int(user_id))
            if user_id is not None
            else None
        )
        for plugin_id, plugin in self.plugins.items():
            if not self._allowed(plugin_id, plugin, overrides):
                continue
            ctx = await self._user_context(
                user_id=int(user_id),
                plugin_id=plugin_id,
                now=now,
            )
            try:
                result = await plugin.handle_tool(name, args, ctx)
            except Exception as exc:  # noqa: BLE001 - plugin isolation
                plugin.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("插件工具失败：%s", plugin_id)
                return {"ok": False, "error": f"{plugin.name} 工具失败"}
            if result is not None:
                return result
        return None
