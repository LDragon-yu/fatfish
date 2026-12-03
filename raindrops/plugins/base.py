from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from ..config import Settings
from ..db import Database
from ..llm import LLMClient


@dataclass(frozen=True)
class SettingField:
    """一个插件配置字段。value 的校验/归一化在 store 里完成。"""

    key: str
    label: str
    type: str = "text"
    default: Any = None
    help: str = ""
    min: float | int | None = None
    max: float | int | None = None
    step: float | int | None = None
    options: tuple[str, ...] = ()

    def public(self, value: Any, *, has_value: bool = True) -> dict[str, Any]:
        masked = value
        if self.type == "secret":
            raw = str(value or "")
            masked = ("…" + raw[-4:]) if len(raw) > 8 else ("••••" if raw else "")
        item: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "help": self.help,
            "value": masked,
            "has_value": bool(has_value),
        }
        for name in ("min", "max", "step"):
            value_at = getattr(self, name)
            if value_at is not None:
                item[name] = value_at
        if self.options:
            item["options"] = list(self.options)
        return item


@dataclass
class PluginContext:
    db: Database
    settings: Settings
    llm: LLMClient | None = None
    user_id: int | None = None
    query: str = ""
    user_text: str | None = None
    now: float = 0.0
    values: Mapping[str, Any] = field(default_factory=dict)
    registry: Any = None
    trigger: str = "user"


class Plugin:
    """内置插件协议。插件只依赖核心通过 PluginContext 暴露的能力。"""

    id: str = ""
    name: str = ""
    version: str = "1.0.0"
    description: str = ""
    data_page: str | None = None
    default_enabled: bool = True
    settings_schema: tuple[SettingField, ...] = ()

    def __init__(self) -> None:
        self.last_error: str = ""

    def default_settings(self, core: Settings) -> dict[str, Any]:
        return {field.key: field.default for field in self.settings_schema}

    def default_enabled_for(self, core: Settings) -> bool:
        """插件第一次启动时的默认启停状态；可覆盖以继承旧配置。"""
        return bool(self.default_enabled)

    async def start(self, ctx: PluginContext) -> None:
        """插件启用后调用一次；失败会被注册表捕获并记录。"""

    async def stop(self) -> None:
        """插件停用/进程退出时调用。"""

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        """插件自己的配置保存后调用。"""

    async def on_turn(self, ctx: PluginContext) -> None:
        """一轮用户消息结束后调用；只用于后台任务，不应阻塞回复。"""

    async def context_blocks(self, ctx: PluginContext) -> list[str]:
        """返回要拼进 system prompt 的块；每个字符串自带 [标题]。"""
        return []

    def tools(self) -> list[dict[str, Any]]:
        """预留：插件可以声明 OpenAI function schema。"""
        return []

    async def handle_tool(
        self, name: str, args: dict[str, Any], ctx: PluginContext
    ) -> dict[str, Any] | None:
        """预留：处理插件自己的工具调用；返回 None 表示不认识。"""
        return None
