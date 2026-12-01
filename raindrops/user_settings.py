from __future__ import annotations

import dataclasses
import json
import time
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .config import Settings
from .db import Database


@dataclass(frozen=True)
class UserSettingField:
    key: str
    attr: str
    label: str
    type: str = "text"
    group: str = ""
    help: str = ""
    min: float | int | None = None
    max: float | int | None = None
    step: float | None = None


USER_SETTING_GROUPS: tuple[tuple[str, tuple[UserSettingField, ...]], ...] = (
    (
        "模型 API",
        (
            UserSettingField(
                "DEEPSEEK_API_KEY",
                "deepseek_api_key",
                "API Key",
                "secret",
                help="留空继承全局默认；填写后该用户独立使用这个 key。",
            ),
            UserSettingField(
                "DEEPSEEK_BASE_URL",
                "deepseek_base_url",
                "Base URL",
                "text",
                help="OpenAI 兼容接口；留空继承全局默认。",
            ),
            UserSettingField(
                "DEEPSEEK_MODEL",
                "deepseek_model",
                "聊天模型",
                "text",
                help="留空继承全局默认。",
            ),
            UserSettingField(
                "RAINDROPS_VISION_MODEL",
                "vision_model",
                "视觉模型",
                "text",
                help="图片/视频描述使用；留空继承全局默认。",
            ),
        ),
    ),
    (
        "生成参数",
        (
            UserSettingField(
                "RAINDROPS_TEMPERATURE",
                "llm_temperature",
                "温度",
                "float",
                min=0.0,
                max=2.0,
                step=0.05,
            ),
            UserSettingField(
                "RAINDROPS_MAX_TOKENS",
                "llm_max_tokens",
                "最大输出 token",
                "int",
                min=64,
                max=8000,
            ),
            UserSettingField(
                "RAINDROPS_RECENT_MESSAGES",
                "recent_messages",
                "上下文最近消息数",
                "int",
                min=4,
                max=120,
            ),
            UserSettingField(
                "RAINDROPS_MAX_CONTEXT_CHARS",
                "max_context_chars",
                "上下文最大字符",
                "int",
                min=2000,
                max=60000,
            ),
            UserSettingField(
                "RAINDROPS_MAX_TOOL_ROUNDS",
                "max_tool_rounds",
                "单轮最多工具轮次",
                "int",
                min=1,
                max=20,
            ),
            UserSettingField(
                "RAINDROPS_MAX_BURST",
                "max_burst_messages",
                "一次最多消息条数",
                "int",
                min=1,
                max=50,
            ),
        ),
    ),
    (
        "消息拆分",
        (
            UserSettingField(
                "RAINDROPS_SPLIT_MESSAGES",
                "split_messages",
                "按换行拆成多条",
                "bool",
            ),
            UserSettingField(
                "RAINDROPS_SPLIT_DELAY",
                "split_delay_seconds",
                "每条间隔（秒）",
                "float",
                min=0.0,
                max=10.0,
                step=0.05,
            ),
            UserSettingField(
                "RAINDROPS_SPLIT_MAX_SEGMENTS",
                "split_max_segments",
                "最多拆分条数",
                "int",
                min=1,
                max=50,
            ),
        ),
    ),
    (
        "媒体理解",
        (
            UserSettingField(
                "RAINDROPS_MEDIA_ENABLED",
                "media_enabled",
                "接收图片/视频",
                "bool",
            ),
            UserSettingField(
                "RAINDROPS_MEDIA_DESCRIBE",
                "media_describe",
                "自动生成一句描述",
                "bool",
            ),
            UserSettingField(
                "RAINDROPS_IMAGE_MAX_SIDE",
                "image_max_side",
                "图片最长边",
                "int",
                min=320,
                max=4096,
            ),
            UserSettingField(
                "RAINDROPS_IMAGE_MAX_MB",
                "image_max_mb",
                "图片大小上限（MB）",
                "int",
                min=1,
                max=100,
            ),
            UserSettingField(
                "RAINDROPS_VIDEO_FPS",
                "video_fps",
                "视频抽帧频率（帧/秒）",
                "float",
                min=0.1,
                max=5.0,
                step=0.1,
            ),
            UserSettingField(
                "RAINDROPS_VIDEO_MAX_FRAMES",
                "video_max_frames",
                "视频最多抽帧",
                "int",
                min=1,
                max=120,
            ),
            UserSettingField(
                "RAINDROPS_VIDEO_MAX_MB",
                "video_max_mb",
                "视频大小上限（MB）",
                "int",
                min=5,
                max=500,
            ),
        ),
    ),
)

FIELDS: tuple[UserSettingField, ...] = tuple(
    field for _, fields in USER_SETTING_GROUPS for field in fields
)
FIELD_BY_KEY = {field.key: field for field in FIELDS}
SECRET_KEYS = {field.key for field in FIELDS if field.type == "secret"}


def _mask(value: str) -> str:
    raw = str(value or "")
    if len(raw) > 8:
        return "…" + raw[-4:]
    return "••••" if raw else ""


def _bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    raw = str(value or "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def _coerce(field: UserSettingField, value: Any, base: Settings) -> Any:
    fallback = getattr(base, field.attr)
    if field.type == "bool":
        return _bool(value, bool(fallback))
    if field.type == "int":
        try:
            parsed = int(float(str(value).strip()))
        except (TypeError, ValueError):
            parsed = int(fallback)
        if field.min is not None:
            parsed = max(int(field.min), parsed)
        if field.max is not None:
            parsed = min(int(field.max), parsed)
        return parsed
    if field.type == "float":
        try:
            parsed = float(str(value).strip())
        except (TypeError, ValueError):
            parsed = float(fallback)
        if field.min is not None:
            parsed = max(float(field.min), parsed)
        if field.max is not None:
            parsed = min(float(field.max), parsed)
        return parsed
    text = str(value if value is not None else fallback).strip()
    return text


async def get_overrides(db: Database, user_id: int) -> dict[str, Any]:
    rows = await db.fetchall(
        "SELECT key, value FROM user_settings WHERE user_id=?",
        (int(user_id),),
    )
    result: dict[str, Any] = {}
    for row in rows:
        try:
            result[str(row["key"])] = json.loads(str(row["value"]))
        except (TypeError, ValueError):
            result[str(row["key"])] = str(row["value"])
    return result


def settings_for(base: Settings, overrides: Mapping[str, Any]) -> Settings:
    updates: dict[str, Any] = {}
    for field in FIELDS:
        if field.key not in overrides:
            continue
        value = overrides[field.key]
        if field.type == "secret" and not str(value or "").strip():
            continue
        updates[field.attr] = _coerce(field, value, base)
    if not updates:
        return base
    settings = dataclasses.replace(base, **updates)
    if not settings.deepseek_api_key:
        settings.mock_llm = True
    return settings


def _field_public(base: Settings, field: UserSettingField, overrides: Mapping[str, Any]) -> dict[str, Any]:
    raw = overrides.get(field.key)
    overridden = field.key in overrides
    effective = (
        _coerce(field, raw, base)
        if overridden
        else getattr(base, field.attr)
    )
    if field.type == "secret":
        value = _mask(str(raw or "")) if overridden else _mask(getattr(base, field.attr))
        has_value = bool(str(raw or getattr(base, field.attr) or ""))
    else:
        value = effective
        has_value = True
    item = {
        "key": field.key,
        "label": field.label,
        "type": field.type,
        "group": field.group,
        "help": field.help,
        "value": value,
        "effective_value": value,
        "overridden": overridden,
        "has_value": has_value,
    }
    for name in ("min", "max", "step"):
        value_at = getattr(field, name)
        if value_at is not None:
            item[name] = value_at
    return item


def payload(
    base: Settings, overrides: Mapping[str, Any]
) -> list[dict[str, Any]]:
    return [
        {
            "name": group,
            "fields": [
                _field_public(base, field, overrides) for field in fields
            ],
        }
        for group, fields in USER_SETTING_GROUPS
    ]


async def save_overrides(
    db: Database,
    user_id: int,
    values: Mapping[str, Any],
    base: Settings,
) -> None:
    now = time.time()
    for key, value in values.items():
        field = FIELD_BY_KEY.get(str(key))
        if field is None:
            continue
        if field.type == "secret":
            text = str(value or "").strip()
            if not text:
                await db.execute(
                    "DELETE FROM user_settings WHERE user_id=? AND key=?",
                    (int(user_id), field.key),
                )
            else:
                await db.execute(
                    "INSERT OR REPLACE INTO user_settings(user_id,key,value,updated_at) "
                    "VALUES(?,?,?,?)",
                    (int(user_id), field.key, json.dumps(text), now),
                )
            continue
        if field.type == "text":
            text = str(value or "").strip()
            if not text:
                await db.execute(
                    "DELETE FROM user_settings WHERE user_id=? AND key=?",
                    (int(user_id), field.key),
                )
            else:
                await db.execute(
                    "INSERT OR REPLACE INTO user_settings(user_id,key,value,updated_at) "
                    "VALUES(?,?,?,?)",
                    (int(user_id), field.key, json.dumps(text), now),
                )
            continue
        coerced = _coerce(field, value, base)
        await db.execute(
            "INSERT OR REPLACE INTO user_settings(user_id,key,value,updated_at) "
            "VALUES(?,?,?,?)",
            (int(user_id), field.key, json.dumps(coerced), now),
        )


async def delete_user_settings(db: Database, user_id: int) -> None:
    await db.execute("DELETE FROM user_settings WHERE user_id=?", (int(user_id),))
    await db.execute(
        "DELETE FROM user_plugin_settings WHERE user_id=?", (int(user_id),)
    )
    await db.execute(
        "DELETE FROM token_usage WHERE user_id=?", (int(user_id),)
    )
