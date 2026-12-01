from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

from ..config import Settings
from .base import Plugin


class PluginStore:
    """插件的启停状态与独立配置。

    - ``private/plugins/plugins.json``：``{plugin_id: {"enabled": bool}}``
    - ``private/plugins/<id>/settings.json``：插件自己的配置，600
    """

    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "plugins"
        self.state_path = self.root / "plugins.json"

    def _read_json(self, path: Path) -> dict[str, Any]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def is_enabled(self, plugin: Plugin) -> bool:
        state = self._read_json(self.state_path)
        row = state.get(plugin.id)
        if isinstance(row, dict) and isinstance(row.get("enabled"), bool):
            return bool(row["enabled"])
        return bool(plugin.default_enabled)

    def set_enabled(self, plugin_id: str, enabled: bool) -> None:
        state = self._read_json(self.state_path)
        row = state.get(plugin_id)
        if not isinstance(row, dict):
            row = {}
        row["enabled"] = bool(enabled)
        state[plugin_id] = row
        self._write_json(self.state_path, state)

    def settings_path(self, plugin_id: str) -> Path:
        return self.root / plugin_id / "settings.json"

    def saved_settings(self, plugin: Plugin) -> dict[str, Any]:
        return self._read_json(self.settings_path(plugin.id))

    def load_settings(self, plugin: Plugin, core: Settings) -> dict[str, Any]:
        defaults = plugin.default_settings(core)
        saved = self.saved_settings(plugin)
        values = dict(defaults)
        for field in plugin.settings_schema:
            if field.key in saved:
                try:
                    values[field.key] = self._coerce(field, saved[field.key])
                except ValueError:
                    values[field.key] = defaults.get(field.key, field.default)
        return values

    def save_settings(self, plugin: Plugin, values: Mapping[str, Any]) -> dict[str, Any]:
        current = self.saved_settings(plugin)
        merged = {
            field.key: current.get(field.key, field.default)
            for field in plugin.settings_schema
        }
        for field in plugin.settings_schema:
            if field.key not in values:
                continue
            merged[field.key] = self._coerce(field, values[field.key])
        self._write_json(self.settings_path(plugin.id), merged)
        return merged

    @staticmethod
    def _coerce(field, raw: Any) -> Any:
        kind = field.type
        if kind == "bool":
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in {"1", "true", "yes", "on"}
        if kind == "int":
            try:
                value = int(float(raw))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{field.label} 需要整数") from exc
            if field.min is not None and value < field.min:
                raise ValueError(f"{field.label} 不能小于 {field.min}")
            if field.max is not None and value > field.max:
                raise ValueError(f"{field.label} 不能大于 {field.max}")
            return value
        if kind == "float":
            try:
                value = float(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{field.label} 需要数字") from exc
            if field.min is not None and value < field.min:
                raise ValueError(f"{field.label} 不能小于 {field.min}")
            if field.max is not None and value > field.max:
                raise ValueError(f"{field.label} 不能大于 {field.max}")
            return value
        if kind == "select":
            value = str(raw)
            if value not in field.options:
                raise ValueError(f"{field.label} 取值不合法")
            return value
        value = str(raw or "").strip()
        if len(value) > 8000:
            raise ValueError(f"{field.label} 太长")
        return value

    @staticmethod
    def _write_json(path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            dir=str(path.parent), prefix=".plugin-", suffix=".json"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.replace(tmp, path)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        try:
            path.chmod(0o600)
        except OSError:
            pass
