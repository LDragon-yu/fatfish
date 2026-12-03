from __future__ import annotations

import json
import shutil
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from . import (
    announcements,
    memory_graph,
    prompt_review,
    prompts,
    roles,
    settings_store,
    state,
    user_settings,
    users,
    voices,
)
from .character import service as character_service
from .life import planner as life_planner
from .life import presets as life_presets
from .life import service as life_service
from .config import Settings
from .runtime import runtime
from .stickers import StickerLibrary

SETTING_GROUPS: list[dict[str, Any]] = [
    {
        "name": "模型与密钥",
        "fields": [
            {
                "key": "DEEPSEEK_API_KEY",
                "attr": "deepseek_api_key",
                "label": "DeepSeek API Key",
                "type": "secret",
                "help": "聊天、视觉描述、主动思考都用它。留空表示不修改。",
            },
            {
                "key": "DEEPSEEK_BASE_URL",
                "attr": "deepseek_base_url",
                "label": "DeepSeek Base URL",
                "type": "text",
            },
            {
                "key": "DEEPSEEK_MODEL",
                "attr": "deepseek_model",
                "label": "聊天模型",
                "type": "text",
                "suggestions": ["deepseek-flash", "deepseek-chat"],
            },
            {
                "key": "RAINDROPS_VISION_MODEL",
                "attr": "vision_model",
                "label": "视觉描述模型",
                "type": "text",
                "help": "留空或与聊天模型相同即可。",
                "suggestions": ["deepseek-flash"],
            },
        ],
    },
    {
        "name": "QQ / OneBot",
        "fields": [
            {
                "key": "OWNER_QQ",
                "attr": "owner_qq",
                "label": "主人 QQ（OWNER_QQ）",
                "type": "text",
                "help": "只接受并回复这个 QQ 号的私聊。",
            },
            {
                "key": "ONEBOT_ACCESS_TOKEN",
                "attr": "onebot_access_token",
                "label": "OneBot Access Token",
                "type": "secret",
                "help": "需与 NapCat WebSocket 客户端里的 token 一致。",
            },
            {
                "key": "ONEBOT_ENABLED",
                "attr": "onebot_enabled",
                "label": "启用 OneBot",
                "type": "bool",
            },
            {
                "key": "ONEBOT_CATCHUP_ENABLED",
                "attr": "onebot_catchup_enabled",
                "label": "重连后补读离线消息",
                "type": "bool",
                "help": "NapCat 重连或 core 重启后，向 QQ 拉取最近历史并补上漏掉的消息。",
            },
            {
                "key": "ONEBOT_CATCHUP_HOURS",
                "attr": "onebot_catchup_hours",
                "label": "补读时间窗（小时）",
                "type": "int",
                "help": "只补读最近这段时间内的消息，避免重启后回复很久以前的内容。",
            },
            {
                "key": "ONEBOT_CATCHUP_COUNT",
                "attr": "onebot_catchup_count",
                "label": "每次拉取条数",
                "type": "int",
                "help": "每次向 NapCat 拉取的历史条数，10–100。",
            },
        ],
    },
    {
        "name": "视频 / 动图（千问）",
        "fields": [
            {
                "key": "QWEN_API_KEY",
                "attr": "qwen_api_key",
                "label": "千问 API Key",
                "type": "secret",
                "help": "阿里云百炼 OpenAI 兼容接口；留空时视频/动图回退到 DeepSeek 单帧描述。",
            },
            {
                "key": "QWEN_BASE_URL",
                "attr": "qwen_base_url",
                "label": "千问兼容地址",
                "type": "text",
                "help": "例如 https://…/compatible-mode/v1",
            },
            {
                "key": "QWEN_VL_MODEL",
                "attr": "qwen_vl_model",
                "label": "视频/动图模型",
                "type": "text",
                "suggestions": ["qwen3-vl-plus"],
            },
        ],
    },
    {
        "name": "其他服务",
        "fields": [
            {"key": "RAINDROPS_USER_NAME", "attr": "user_name", "label": "你的称呼", "type": "text"},
            {"key": "RAINDROPS_TZ", "attr": "timezone", "label": "时区", "type": "text"},
            {"key": "FFMPEG_PATH", "attr": "ffmpeg_path", "label": "ffmpeg 路径", "type": "text"},
            {
                "key": "RAINDROPS_SCHEDULER_INTERVAL",
                "attr": "scheduler_interval_seconds",
                "label": "主动思考检查间隔（秒）",
                "type": "int",
                "min": 5,
                "max": 3600,
            },
            {
                "key": "RAINDROPS_LOG_LEVEL",
                "attr": "log_level",
                "label": "日志级别",
                "type": "select",
                "options": ["DEBUG", "INFO", "WARNING", "ERROR"],
            },
            {
                "key": "RAINDROPS_HOST",
                "attr": "host",
                "label": "监听地址（重启生效）",
                "type": "text",
                "restart": True,
            },
            {
                "key": "RAINDROPS_PORT",
                "attr": "port",
                "label": "监听端口（重启生效）",
                "type": "int",
                "min": 1,
                "max": 65535,
                "restart": True,
            },
        ],
    },
]

FIELDS: list[dict[str, Any]] = [
    field for group in SETTING_GROUPS for field in group["fields"]
]
FIELD_BY_KEY = {field["key"]: field for field in FIELDS}


async def local_guard(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise HTTPException(status_code=403, detail="管理接口仅限本机访问")
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    if request.headers.get("x-raindrops-admin") != "1":
        raise HTTPException(status_code=403, detail="缺少 X-Raindrops-Admin 头")
    origin = request.headers.get("origin")
    if origin:
        host_header = request.headers.get("host", "")
        allowed = {
            f"http://{host_header}",
            f"https://{host_header}",
            "http://127.0.0.1:8080",
            "http://localhost:8080",
        }
        if origin not in allowed:
            raise HTTPException(status_code=403, detail="来源不被允许")


router = APIRouter(prefix="/api/admin", dependencies=[Depends(local_guard)])


def _field_payload(field: dict[str, Any], overlay: dict[str, str]) -> dict[str, Any]:
    value = getattr(runtime.settings, field["attr"])
    item = {
        "key": field["key"],
        "label": field["label"],
        "type": field["type"],
        "help": field.get("help", ""),
        "restart": bool(field.get("restart")),
        "from_overlay": field["key"] in overlay,
    }
    for key in ("min", "max", "step", "options", "suggestions"):
        if key in field:
            item[key] = field[key]
    if field["type"] == "secret":
        item["value"] = settings_store.mask_secret(str(value or ""))
        item["has_value"] = bool(str(value or ""))
    else:
        item["value"] = value
    return item


def _settings_payload() -> dict[str, Any]:
    overlay = settings_store.load_overlay()
    return {
        "groups": [
            {
                "name": group["name"],
                "fields": [_field_payload(field, overlay) for field in group["fields"]],
            }
            for group in SETTING_GROUPS
        ]
    }


def _coerce(field: dict[str, Any], raw: Any) -> str:
    kind = field["type"]
    if kind == "bool":
        if isinstance(raw, bool):
            return "1" if raw else "0"
        return "1" if str(raw).strip().lower() in {"1", "true", "yes", "on"} else "0"
    if kind == "int":
        try:
            value = int(float(raw))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"{field['label']} 需要整数") from exc
        if "min" in field and value < field["min"]:
            raise HTTPException(status_code=400, detail=f"{field['label']} 不能小于 {field['min']}")
        if "max" in field and value > field["max"]:
            raise HTTPException(status_code=400, detail=f"{field['label']} 不能大于 {field['max']}")
        return str(value)
    if kind == "float":
        try:
            value = float(raw)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"{field['label']} 需要数字") from exc
        if "min" in field and value < field["min"]:
            raise HTTPException(status_code=400, detail=f"{field['label']} 不能小于 {field['min']}")
        if "max" in field and value > field["max"]:
            raise HTTPException(status_code=400, detail=f"{field['label']} 不能大于 {field['max']}")
        return str(value)
    if kind == "select":
        value = str(raw)
        if value not in field.get("options", []):
            raise HTTPException(status_code=400, detail=f"{field['label']} 取值不合法")
        return value
    return str(raw or "").strip()


@router.get("/overview")
async def overview() -> dict[str, Any]:
    settings = runtime.settings
    db = runtime.db
    now = time.time()
    midnight = (
        datetime.fromtimestamp(now, settings.tz)
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )
    today_row = await db.fetchone(
        "SELECT COUNT(*) AS n FROM messages WHERE ts >= ?", (midnight,)
    )
    media_bytes = _dir_size(settings.data_dir / "media")
    try:
        db_bytes = settings.db_path.stat().st_size
    except OSError:
        db_bytes = 0
    active_voice = None
    owner = await users.owner(db)
    if (
        owner is not None
        and runtime.voice is not None
        and runtime.voice.available
    ):
        active_voice = await runtime.voice.active_profile(int(owner["id"]))
    user_rows = await db.fetchall(
        "SELECT status, COUNT(*) AS n FROM users GROUP BY status"
    )
    user_counts = {row["status"]: int(row["n"]) for row in user_rows}
    usage = {
        "today": await db.token_usage_summary(None, midnight),
        "7d": await db.token_usage_summary(None, now - 7 * 86400),
        "30d": await db.token_usage_summary(None, now - 30 * 86400),
        "all": await db.token_usage_summary(None, 0),
    }
    return {
        "usage": usage,
        "settings": {
            "bot_name": (
                runtime.bot_name_for(owner)
                if owner
                else runtime.default_bot_name
            ),
            "user_name": settings.user_name,
            "model": settings.deepseek_model,
            "vision_model": settings.vision_model,
            "mock": settings.mock_llm,
            "proactive": settings.proactive_enabled,
        },
        "users": {
            "total": sum(user_counts.values()),
            "active": user_counts.get("active", 0),
            "pending": user_counts.get("pending", 0),
            "blocked": user_counts.get("blocked", 0),
        },
        "services": {
            "tts": runtime.voice_available,
            "tts_voice": (
                {
                    "id": active_voice.get("id"),
                    "name": active_voice.get("name"),
                    "provider": active_voice.get("provider"),
                    "mode": active_voice.get("mode"),
                }
                if active_voice
                else None
            ),
            "asr": runtime.asr is not None,
            "web": runtime.web_available,
            "onebot": runtime.onebot.status(),
        },
        "db": {
            "path": str(settings.db_path),
            "messages": await db.count_all_messages(),
            "today": int(today_row["n"]) if today_row else 0,
            "bytes": db_bytes,
        },
        "media": {"bytes": media_bytes},
        "scheduler": {
            "proactive": runtime.proactive_active,
            "pending_thoughts": await db.count_all_pending_thoughts(),
        },
        "last_error": runtime.engine.last_error,
        "logs": _tail_log(settings, 40),
    }


@router.get("/onebot/history")
async def onebot_history(
    user_id: int = 1, count: int = 20, disable_url: bool = True
) -> dict[str, Any]:
    """诊断用：只返回最近历史消息的类型和时间，不返回正文。"""
    user = await _user_or_404(user_id)
    platform_id = str(user.get("platform_id") or "").strip()
    if not platform_id:
        raise HTTPException(status_code=400, detail="用户没有 QQ 号")
    if not runtime.onebot.status().get("connected"):
        raise HTTPException(status_code=503, detail="OneBot 未连接")
    try:
        response = await runtime.onebot._call_action(
            "get_friend_msg_history",
            {
                "user_id": platform_id,
                "message_seq": "0",
                "count": max(1, min(50, int(count))),
                "disable_get_url": bool(disable_url),
            },
            timeout=15.0,
        )
    except Exception as exc:  # noqa: BLE001 - diagnostic endpoint
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    messages = ((response or {}).get("data") or {}).get("messages") or []
    items = []
    for event in messages:
        if not isinstance(event, dict):
            continue
        segments = event.get("message")
        types = []
        if isinstance(segments, list):
            types = [
                str(segment.get("type"))
                for segment in segments
                if isinstance(segment, dict)
            ]
        items.append(
            {
                "message_id": event.get("message_id"),
                "time": event.get("time"),
                "user_id": event.get("user_id"),
                "types": types,
            }
        )
    return {
        "ok": bool(response) and response.get("retcode") == 0,
        "retcode": (response or {}).get("retcode"),
        "count": len(items),
        "items": items,
    }


@router.get("/settings")
async def get_settings() -> dict[str, Any]:
    return _settings_payload()


async def _effective_bot_name(user: dict[str, Any]) -> str:
    if runtime.plugins is not None and not await runtime.plugins.is_enabled_for(
        int(user["id"]), "role"
    ):
        return runtime.settings.bot_name
    return runtime.bot_name_for(user)


@router.get("/users")
async def list_users() -> dict[str, Any]:
    items = await users.list_users(runtime.db)
    for item in items:
        item["effective_bot_name"] = await _effective_bot_name(item)
    return {"items": items}


@router.post("/users")
async def create_user(payload: dict[str, Any]) -> dict[str, Any]:
    platform_id = str(payload.get("platform_id") or "").strip()
    if not platform_id.isdigit():
        raise HTTPException(status_code=400, detail="QQ 号必须是纯数字")
    status = str(payload.get("status") or "active")
    if status not in {"pending", "active", "blocked"}:
        raise HTTPException(status_code=400, detail="status 不合法")
    display_name = str(payload.get("display_name") or "").strip()
    user = await users.create_user(
        runtime.db,
        platform_id,
        display_name=display_name,
        status=status,
        role="user",
    )
    await runtime.ensure_user(int(user["id"]))
    return {"ok": True, "user": user}


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    user = await _user_or_404(user_id)
    if user.get("role") == "owner":
        raise HTTPException(status_code=400, detail="不能删除 owner 用户")
    confirm = str(payload.get("confirm") or "").strip()
    if confirm != str(user.get("platform_id") or ""):
        raise HTTPException(
            status_code=400, detail="请输入该用户的 QQ 号确认删除"
        )
    try:
        result = await users.delete_user_data(
            runtime.db, runtime.settings, int(user_id)
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    runtime.invalidate_user(int(user_id))
    return {"ok": True, "result": result}


@router.post("/users/{user_id}/status")
async def set_user_status(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    status = str(payload.get("status") or "").strip()
    try:
        user = await users.set_status(runtime.db, user_id, status)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="用户不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if status == "active":
        await runtime.ensure_user(int(user_id))
    return {"ok": True, "user": user}


@router.put("/users/{user_id}/profile")
async def update_user_profile(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    fields: dict[str, str] = {}
    if "display_name" in payload:
        fields["display_name"] = str(payload.get("display_name") or "")
    user = await users.update_profile(runtime.db, user_id, **fields)
    return {"ok": True, "user": user}


async def _user_or_404(user_id: int) -> dict[str, Any]:
    user = await users.get_user(runtime.db, int(user_id))
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


# ---------------- role library ----------------


def _role_public(role: dict[str, Any]) -> dict[str, Any]:
    data = dict(role)
    data["user_count"] = int(data.get("user_count") or 0)
    data["module_count"] = int(data.get("module_count") or 0)
    return data


async def _role_detail(role_id: int) -> dict[str, Any]:
    role = await roles.get_role(runtime.db, int(role_id))
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    data = _role_public(role)
    data["modules"] = await roles.list_modules(runtime.db, int(role_id))
    return data


@router.get("/roles")
async def list_roles() -> dict[str, Any]:
    items = await roles.list_roles(runtime.db)
    return {
        "items": [_role_public(role) for role in items],
        "default_modules": roles.default_modules(),
    }


@router.get("/roles/{role_id}")
async def get_role(role_id: int) -> dict[str, Any]:
    return {"role": await _role_detail(int(role_id))}


def _legacy_user_modules(user_id: int) -> list[dict[str, str]]:
    modules = []
    for name, title in (
        ("persona", "人设"),
        ("principles", "行为原则"),
    ):
        text = prompts.read_prompt(
            runtime.settings, name, int(user_id)
        ).strip()
        if text:
            modules.append({"title": title, "content": text})
    return modules


@router.post("/roles")
async def create_role(payload: dict[str, Any]) -> dict[str, Any]:
    modules = payload.get("modules")
    source_role = payload.get("copy_from_role_id")
    source_user = payload.get("copy_from_user_id")
    if modules is None and source_role:
        source = await roles.get_role(runtime.db, int(source_role))
        if source is None:
            raise HTTPException(status_code=404, detail="来源角色不存在")
        modules = await roles.list_modules(runtime.db, int(source["id"]))
    if modules is None and source_user:
        user = await _user_or_404(int(source_user))
        modules = _legacy_user_modules(int(user["id"]))
    try:
        role = await roles.create_role(
            runtime.db,
            name=str(payload.get("name") or ""),
            bot_name=str(payload.get("bot_name") or ""),
            description=str(payload.get("description") or ""),
            modules=modules,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "role": _role_public(role)}


@router.put("/roles/{role_id}")
async def update_role(role_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key in ("name", "bot_name", "description"):
        if key in payload:
            fields[key] = payload.get(key)
    if "modules" in payload:
        fields["modules"] = payload.get("modules")
    try:
        await roles.update_role(runtime.db, int(role_id), **fields)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "role": await _role_detail(int(role_id))}


@router.delete("/roles/{role_id}")
async def delete_role(role_id: int) -> dict[str, Any]:
    try:
        await roles.delete_role(runtime.db, int(role_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    shutil.rmtree(
        runtime.settings.data_dir / "roles" / str(int(role_id)),
        ignore_errors=True,
    )
    return {"ok": True}


# ---------------- user assignment / per-user features ----------------


async def _user_config_payload(user_id: int) -> dict[str, Any]:
    user = await _user_or_404(user_id)
    role_rows = await roles.list_roles(runtime.db)
    voice_rows = await voices.list_profiles(
        runtime.db, include_archived=False
    )
    active_voice = await voices.get_active(runtime.db, int(user_id))
    return {
        "user": user,
        "roles": [_role_public(role) for role in role_rows],
        "voices": [_profile_public(profile) for profile in voice_rows],
        "assigned_voice_id": user.get("voice_profile_id"),
        "selected_voice_id": active_voice.get("id") if active_voice else None,
        "effective_voice_id": active_voice.get("id") if active_voice else None,
        "effective_voice_name": active_voice.get("name") if active_voice else "",
        "effective_bot_name": await _effective_bot_name(user),
        "role_enabled": await runtime.plugins.is_enabled_for(int(user_id), "role"),
        "plugins": await runtime.plugins.user_plugins_payload(int(user_id)),
    }


@router.get("/users/{user_id}/config")
async def get_user_config(user_id: int) -> dict[str, Any]:
    return await _user_config_payload(int(user_id))


@router.put("/users/{user_id}/config")
async def update_user_config(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    fields: dict[str, Any] = {}
    if "persona_role_id" in payload:
        raw = payload.get("persona_role_id")
        fields["persona_role_id"] = int(raw) if raw else 0
    if "voice_profile_id" in payload:
        raw = payload.get("voice_profile_id")
        fields["voice_profile_id"] = int(raw) if raw else 0
    if "display_name" in payload:
        fields["display_name"] = str(payload.get("display_name") or "")
    try:
        await users.update_profile(runtime.db, int(user_id), **fields)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "voice_profile_id" in fields:
        await runtime.reload_voice(int(user_id))
    return await _user_config_payload(int(user_id))


@router.get("/users/{user_id}/features")
async def get_user_features(user_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    return {
        "items": await runtime.plugins.user_plugins_payload(int(user_id))
    }


@router.put("/users/{user_id}/features/{plugin_id}")
async def update_user_feature(
    user_id: int, plugin_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    raw = payload.get("enabled", "inherit")
    if raw is None or str(raw).lower() == "inherit":
        enabled: bool | None = None
    elif isinstance(raw, str):
        enabled = raw.lower() in {"1", "true", "yes", "on"}
    else:
        enabled = bool(raw)
    try:
        item = await runtime.plugins.set_user_enabled(
            int(user_id), plugin_id, enabled
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if plugin_id == "voice":
        await runtime.reload_voice(int(user_id))
    return {"ok": True, "item": item}


# ---------------- per-user core settings / plugin values / usage ----------------


@router.get("/users/{user_id}/settings")
async def get_user_settings(user_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    overrides = await user_settings.get_overrides(runtime.db, int(user_id))
    return {
        "groups": user_settings.payload(runtime.settings, overrides),
        "model_defaults": {
            "base_url": runtime.settings.deepseek_base_url,
            "model": runtime.settings.deepseek_model,
            "vision_model": runtime.settings.vision_model,
        },
    }


@router.put("/users/{user_id}/settings")
async def save_user_settings(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    values = payload.get("values") if isinstance(payload, dict) else None
    if not isinstance(values, dict):
        values = payload if isinstance(payload, dict) else {}
    await user_settings.save_overrides(
        runtime.db, int(user_id), values, runtime.settings
    )
    runtime.invalidate_user(int(user_id))
    return await get_user_settings(int(user_id))


@router.delete("/users/{user_id}/settings")
async def reset_user_settings(user_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    await runtime.db.execute(
        "DELETE FROM user_settings WHERE user_id=?", (int(user_id),)
    )
    runtime.invalidate_user(int(user_id))
    return await get_user_settings(int(user_id))


@router.get("/users/{user_id}/plugin-settings/{plugin_id}")
async def get_user_plugin_settings(
    user_id: int, plugin_id: str
) -> dict[str, Any]:
    await _user_or_404(user_id)
    try:
        return await runtime.plugins.user_plugin_settings_payload(
            int(user_id), plugin_id
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/users/{user_id}/plugin-settings/{plugin_id}")
async def save_user_plugin_settings(
    user_id: int, plugin_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    values = payload.get("values") if isinstance(payload, dict) else None
    if not isinstance(values, dict):
        values = payload if isinstance(payload, dict) else {}
    try:
        item = await runtime.plugins.save_user_plugin_settings(
            int(user_id), plugin_id, values
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if plugin_id == "voice":
        await runtime.reload_voice(int(user_id))
    return {"ok": True, **item}


@router.delete("/users/{user_id}/plugin-settings/{plugin_id}")
async def reset_user_plugin_settings(
    user_id: int, plugin_id: str
) -> dict[str, Any]:
    await _user_or_404(user_id)
    try:
        item = await runtime.plugins.reset_user_plugin_settings(
            int(user_id), plugin_id
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if plugin_id == "voice":
        await runtime.reload_voice(int(user_id))
    return {"ok": True, **item}


def _usage_windows() -> dict[str, float]:
    now = time.time()
    midnight = (
        datetime.fromtimestamp(now, runtime.settings.tz)
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )
    return {
        "today": midnight,
        "7d": now - 7 * 86400,
        "30d": now - 30 * 86400,
        "all": 0.0,
    }


@router.get("/users/{user_id}/usage")
async def get_user_usage(user_id: int) -> dict[str, Any]:
    user = await _user_or_404(user_id)
    windows = _usage_windows()
    summary = {
        name: await runtime.db.token_usage_summary(int(user_id), since)
        for name, since in windows.items()
    }
    return {
        "user": {
            "id": user.get("id"),
            "platform_id": user.get("platform_id"),
            "display_name": user.get("display_name") or "",
            "effective_bot_name": await _effective_bot_name(user),
        },
        "windows": summary,
        "daily": await runtime.db.token_usage_daily(
            int(user_id), windows["30d"]
        ),
    }


@router.get("/usage")
async def get_global_usage() -> dict[str, Any]:
    windows = _usage_windows()
    summary = {
        name: await runtime.db.token_usage_summary(None, since)
        for name, since in windows.items()
    }
    per_user = await runtime.db.token_usage_by_user(windows["30d"])
    users_by_id = {
        int(row["id"]): row for row in await runtime.db.fetchall(
            "SELECT id, platform_id, display_name FROM users"
        )
    }
    items = []
    for row in per_user:
        info = users_by_id.get(int(row["user_id"])) or {}
        items.append(
            {
                "user_id": int(row["user_id"]),
                "platform_id": info.get("platform_id") or "",
                "display_name": info.get("display_name") or "",
                "prompt_tokens": int(row["prompt_tokens"] or 0),
                "completion_tokens": int(row["completion_tokens"] or 0),
                "total_tokens": int(row["total_tokens"] or 0),
                "calls": int(row["calls"] or 0),
            }
        )
    items.sort(key=lambda item: item["total_tokens"], reverse=True)
    return {
        "windows": summary,
        "by_user": items,
        "daily": await runtime.db.token_usage_daily(None, windows["30d"]),
    }


# ---------------- knowledge categories / global library ----------------


@router.get("/knowledge/categories")
async def list_knowledge_categories() -> dict[str, Any]:
    return {"items": await runtime.db.list_knowledge_categories()}


@router.post("/knowledge/categories")
async def create_knowledge_category(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        item = await runtime.db.create_knowledge_category(
            str(payload.get("name") or "")
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "item": item}


@router.put("/knowledge/categories/{category_id}")
async def update_knowledge_category(
    category_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    try:
        item = await runtime.db.update_knowledge_category(
            int(category_id), str(payload.get("name") or "")
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "item": item}


@router.delete("/knowledge/categories/{category_id}")
async def delete_knowledge_category(category_id: int) -> dict[str, Any]:
    try:
        await runtime.db.delete_knowledge_category(int(category_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.get("/knowledge/library")
async def list_knowledge_library(
    query: str = "",
    tag: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    data = await runtime.db.list_knowledge_library(
        query, None, limit, offset, tag
    )
    data["tags"] = await runtime.db.knowledge_library_tags()
    return data


@router.delete("/knowledge/library/{entry_id}")
async def delete_knowledge_library_entry(entry_id: int) -> dict[str, Any]:
    removed = await runtime.db.delete_knowledge_library_entry(int(entry_id))
    if not removed:
        raise HTTPException(status_code=404, detail="词条不存在")
    return {"ok": True}


@router.get("/stickers")
async def list_stickers(
    query: str = "",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    library = StickerLibrary(runtime.settings)
    return library.list_items(query, limit=limit, offset=offset)


@router.patch("/stickers/{sticker_id}")
async def update_sticker(
    sticker_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    library = StickerLibrary(runtime.settings)
    try:
        item = library.update_item(
            sticker_id,
            description=str(payload.get("description") or ""),
            tags=str(payload.get("tags") or ""),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "id": item.id,
        "description": item.description,
        "tags": item.tags,
        "path": item.path,
    }


@router.delete("/stickers/{sticker_id}")
async def delete_sticker(sticker_id: str) -> dict[str, Any]:
    library = StickerLibrary(runtime.settings)
    if not library.remove_item(sticker_id):
        raise HTTPException(status_code=404, detail="表情包不存在")
    return {"ok": True}


@router.get("/users/{user_id}/knowledge")
async def get_user_knowledge(user_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    notes = await runtime.db.list_knowledge_notes(int(user_id), 500)
    return {"notes": notes}


@router.post("/users/{user_id}/knowledge/preset")
async def preset_user_knowledge(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    raw = payload.get("ids") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="ids 需要是数组")
    ids: list[int] = []
    for value in raw:
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    added = await runtime.db.copy_library_to_user(int(user_id), ids)
    return {"ok": True, "added": added}


# ---------------- character / personality ----------------

@router.get("/users/{user_id}/character")
async def get_character(
    user_id: int, event_min_level: int = 1
) -> dict[str, Any]:
    await _user_or_404(user_id)
    return await character_service.admin_snapshot(
        runtime.db, int(user_id), event_min_level=event_min_level
    )


@router.get("/users/{user_id}/character/events")
async def get_character_events(
    user_id: int,
    limit: int = 100,
    kind: str = "",
    min_level: int = 1,
    before_ts: float | None = None,
    before_id: int | None = None,
) -> dict[str, Any]:
    await _user_or_404(user_id)
    items = await character_service.list_events(
        runtime.db,
        int(user_id),
        limit=max(1, min(500, int(limit))) + 1,
        kind=kind,
        min_level=min_level,
        before_ts=before_ts,
        before_id=before_id,
    )
    has_more = len(items) > int(limit)
    items = items[: max(1, int(limit))]
    next_before = None
    if has_more and items:
        next_before = {
            "ts": items[-1].get("ts"),
            "id": items[-1].get("id"),
        }
    return {"items": items, "has_more": has_more, "next_before": next_before}


@router.put("/users/{user_id}/character/virtue")
async def save_character_virtue(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    axes = payload.get("axes") if isinstance(payload, dict) else None
    if not isinstance(axes, dict):
        raise HTTPException(status_code=400, detail="axes 需要是对象")
    return await character_service.set_virtue_axes(
        runtime.db, int(user_id), axes
    )


@router.put("/users/{user_id}/character/mood")
async def save_character_mood(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    body = payload if isinstance(payload, dict) else {}
    try:
        return await character_service.set_mood(
            runtime.db,
            int(user_id),
            tier=body.get("tier"),
            cause=str(body.get("cause") or ""),
            special=str(body.get("special") or ""),
            clear_special=str(body.get("clear_special") or ""),
            clear_all=bool(body.get("clear_all")),
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/users/{user_id}/character/tarot/reroll")
async def reroll_character_tarot(user_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    return await character_service.reroll_tarot(runtime.db, int(user_id))


@router.put("/users/{user_id}/character/tarot")
async def set_character_tarot(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    enabled = bool((payload or {}).get("enabled"))
    return await character_service.set_tarot_enabled(
        runtime.db, int(user_id), enabled
    )


@router.post("/users/{user_id}/character/reset")
async def reset_character(user_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    return await character_service.reset_character(runtime.db, int(user_id))


def _admin_message(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "role": row.get("role"),
        "text": row.get("text") or "",
        "channel": row.get("channel") or "text",
        "ts": row.get("ts") or 0,
    }


def _fact_kind_to_type(kind: str) -> str:
    aliases = {
        "fact": "semantic",
        "preference": "preference",
        "event": "episodic",
        "impression": "relationship",
    }
    return aliases.get(str(kind or ""), memory_graph.memory_type(kind))


def _memory_to_fact(row: dict[str, Any]) -> dict[str, Any]:
    keywords = row.get("keywords") or []
    topic = ",".join(
        str(item.get("keyword") if isinstance(item, dict) else item)
        for item in keywords
        if item
    )
    return {
        "id": row.get("id"),
        "kind": memory_graph.TYPE_TO_LEGACY_KIND.get(
            str(row.get("type") or ""), str(row.get("type") or "fact")
        ),
        "topic": topic,
        "content": row.get("content") or "",
        "importance": row.get("importance") or 3,
        "active": 0
        if str(row.get("status") or "") in {"archived", "superseded"}
        else 1,
        "status": str(row.get("status") or "active"),
        "source_message_id": row.get("source_message_id"),
        "ts": row.get("happened_at") or row.get("created_at") or 0,
    }


@router.get("/users/{user_id}/memory")
async def get_memory(user_id: int) -> dict[str, Any]:
    user = await _user_or_404(user_id)
    db = runtime.db
    memories = await db.list_memories(user_id, 200, include_archived=True)
    facts = [_memory_to_fact(row) for row in memories]
    tags = await db.list_tags(user_id)
    topics = await db.list_topics(user_id)
    thoughts = await db.list_thoughts(user_id, 200)
    mood, rel = await state.load_state(db, user_id)
    behavior = await state.get_behavior(db, user_id)
    messages = await db.recent_messages(user_id, 30)
    return {
        "user": {
            **user,
            "effective_bot_name": await _effective_bot_name(user),
        },
        "facts": facts,
        "tags": tags,
        "topics": topics,
        "thoughts": thoughts,
        "mood": mood,
        "relationship": rel,
        "behavior": behavior,
        "notes": await db.get_state(user_id, "relationship_notes", ""),
        "knowledge": await db.list_knowledge_notes(user_id, 50),
        "messages": [_admin_message(row) for row in messages],
    }


@router.put("/users/{user_id}/notes")
async def save_notes(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    await _user_or_404(user_id)
    notes = " ".join(str(payload.get("notes") or "").split()).strip()[:300]
    await runtime.db.set_state(user_id, "relationship_notes", notes)
    return {"ok": True, "notes": notes}


@router.post("/users/{user_id}/facts")
async def create_fact(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    await _user_or_404(user_id)
    content = str(payload.get("content") or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="事实内容不能为空")
    memory_type = _fact_kind_to_type(str(payload.get("kind") or "fact"))
    title = str(payload.get("title") or "").strip() or memory_graph.memory_title(content)
    importance = max(1, min(5, int(payload.get("importance") or 3)))
    keywords = [
        part.strip()
        for part in str(payload.get("topic") or "").replace("，", ",").split(",")
        if part.strip()
    ]
    memory_id = await runtime.db.add_memory(
        user_id,
        memory_type,
        title,
        content,
        importance=importance,
        source="manual",
        keywords=keywords,
    )
    memory = await runtime.db.get_memory(user_id, memory_id)
    return {
        "ok": True,
        "fact": _memory_to_fact(memory) if memory else None,
    }


@router.put("/users/{user_id}/facts/{fact_id}")
async def update_fact(
    user_id: int, fact_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    fields: dict[str, Any] = {}
    if "kind" in payload:
        fields["memory_type"] = _fact_kind_to_type(str(payload.get("kind") or "fact"))
    if "content" in payload:
        content = str(payload.get("content") or "").strip()
        fields["content"] = content
        if "title" not in payload and content:
            fields["title"] = memory_graph.memory_title(content)
    if "importance" in payload:
        fields["importance"] = max(1, min(5, int(payload.get("importance") or 3)))
    if "topic" in payload:
        fields["keywords"] = [
            part.strip()
            for part in str(payload.get("topic") or "")
            .replace("，", ",")
            .split(",")
            if part.strip()
        ]
    if "active" in payload:
        fields["status"] = "active" if payload.get("active") else "archived"
    memory = await runtime.db.update_memory(user_id, fact_id, **fields)
    if memory is None:
        raise HTTPException(status_code=404, detail="事实不存在")
    return {"ok": True, "fact": _memory_to_fact(memory)}


@router.delete("/users/{user_id}/facts/{fact_id}")
async def delete_fact(user_id: int, fact_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    deleted = await runtime.db.delete_memory(user_id, fact_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="事实不存在")
    return {"ok": True}


@router.get("/users/{user_id}/graph")
async def get_memory_graph(
    user_id: int,
    types: str = "",
    include_archived: bool = False,
    limit: int = 3000,
) -> dict[str, Any]:
    user = await _user_or_404(user_id)
    type_list = [part.strip() for part in types.split(",") if part.strip()]
    return await memory_graph.graph_data(
        runtime.db,
        user_id,
        core_label=await _effective_bot_name(user),
        limit=max(1, min(5000, int(limit))),
        include_archived=bool(include_archived),
        types=type_list or None,
    )


@router.post("/users/{user_id}/graph/query")
async def query_memory_graph(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    query = str(payload.get("query") or "").strip()[:200]
    limit = max(1, min(100, int(payload.get("limit") or 36)))
    return await memory_graph.activate(runtime.db, user_id, query, limit=limit)


@router.get("/users/{user_id}/graph/node/{node_id}")
async def get_memory_graph_node(user_id: int, node_id: str) -> dict[str, Any]:
    await _user_or_404(user_id)
    detail = await memory_graph.graph_node_detail(
        runtime.db, user_id, node_id
    )
    if detail is None:
        raise HTTPException(status_code=404, detail="节点不存在")
    return detail


@router.post("/users/{user_id}/graph/memories/{memory_id}/status")
async def set_memory_status(
    user_id: int, memory_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    status = str(payload.get("status") or "active")
    if status not in memory_graph.STATUSES:
        raise HTTPException(status_code=400, detail="status 不合法")
    memory = await runtime.db.update_memory_status(user_id, memory_id, status)
    if memory is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return {"ok": True, "memory": _memory_to_fact(memory)}


@router.get("/users/{user_id}/graph/memories/{memory_id}/versions")
async def list_memory_versions(
    user_id: int, memory_id: int
) -> dict[str, Any]:
    await _user_or_404(user_id)
    versions = await runtime.db.list_memory_versions(
        user_id, memory_id, limit=50
    )
    return {"ok": True, "versions": versions}


@router.post("/users/{user_id}/graph/memories/{target_id}/merge")
async def merge_memories(
    user_id: int, target_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    try:
        source_id = int(payload.get("source_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="source_id 不合法")
    memory = await runtime.db.merge_memories(user_id, target_id, source_id)
    if memory is None:
        raise HTTPException(status_code=404, detail="记忆不存在或不能合并")
    return {"ok": True, "memory": _memory_to_fact(memory)}


@router.post("/users/{user_id}/graph/memories/{old_id}/supersede")
async def supersede_memory(
    user_id: int, old_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    try:
        new_id = int(payload.get("new_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="new_id 不合法")
    changed = await runtime.db.supersede_memory(
        user_id,
        old_id,
        new_id,
        note=str(payload.get("note") or ""),
    )
    if not changed:
        raise HTTPException(status_code=404, detail="记忆不存在或不能取代")
    return {"ok": True}


@router.post("/users/{user_id}/graph/decay")
async def decay_memories(user_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    changed = await memory_graph.apply_decay(
        runtime.db, user_id, force=True
    )
    return {"ok": True, "changed": changed}


@router.put("/users/{user_id}/tags")
async def upsert_tag(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    await _user_or_404(user_id)
    tag = str(payload.get("tag") or "").strip()
    value = str(payload.get("value") or "").strip()
    if not tag or not value:
        raise HTTPException(status_code=400, detail="tag/value 不能为空")
    confidence = max(
        0.0, min(1.0, float(payload.get("confidence") or 0.5))
    )
    await runtime.db.upsert_tag(
        user_id,
        tag,
        value,
        confidence=confidence,
        evidence=str(payload.get("evidence") or ""),
        source="admin",
    )
    row = await runtime.db.fetchone(
        "SELECT * FROM tags WHERE user_id=? AND tag=?", (user_id, tag)
    )
    return {"ok": True, "tag": row}


@router.delete("/users/{user_id}/tags")
async def delete_tag(user_id: int, tag: str) -> dict[str, Any]:
    await _user_or_404(user_id)
    deleted = await runtime.db.delete_tag(user_id, tag)
    if not deleted:
        raise HTTPException(status_code=404, detail="标签不存在")
    return {"ok": True}


@router.put("/users/{user_id}/topics")
async def upsert_topic(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    await _user_or_404(user_id)
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="话题名不能为空")
    status = str(payload.get("status") or "open")
    if status not in {"open", "waiting", "closed"}:
        raise HTTPException(status_code=400, detail="话题状态不合法")
    importance = max(1, min(5, int(payload.get("importance") or 3)))
    next_check_at = payload.get("next_check_at")
    if next_check_at is not None:
        try:
            next_check_at = float(next_check_at)
        except (TypeError, ValueError):
            next_check_at = None
    await runtime.db.upsert_topic(
        user_id,
        name,
        status=status,
        importance=importance,
        last_mentioned=time.time(),
        next_check_at=next_check_at,
    )
    topic = await runtime.db.get_topic(user_id, name)
    return {"ok": True, "topic": topic}


@router.delete("/users/{user_id}/topics")
async def delete_topic(user_id: int, name: str) -> dict[str, Any]:
    await _user_or_404(user_id)
    deleted = await runtime.db.delete_topic(user_id, name)
    if not deleted:
        raise HTTPException(status_code=404, detail="话题不存在")
    return {"ok": True}


@router.post("/users/{user_id}/thoughts")
async def create_thought(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    await _user_or_404(user_id)
    minutes = max(1.0, float(payload.get("in_minutes") or 60))
    thought_id = await runtime.db.schedule_thought(
        user_id,
        time.time() + minutes * 60.0,
        str(payload.get("reason") or "主动想想"),
        topic=str(payload.get("topic") or ""),
    )
    thought = await runtime.db.fetchone(
        "SELECT * FROM scheduled_thoughts WHERE id=?", (thought_id,)
    )
    return {"ok": True, "thought": thought}


@router.put("/users/{user_id}/thoughts/{thought_id}")
async def update_thought(
    user_id: int, thought_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    fields: dict[str, Any] = {}
    if "in_minutes" in payload:
        minutes = max(1.0, float(payload.get("in_minutes") or 60))
        fields["due_at"] = time.time() + minutes * 60.0
    if "reason" in payload:
        fields["reason"] = str(payload.get("reason") or "")
    if "topic" in payload:
        fields["topic"] = str(payload.get("topic") or "")
    if "status" in payload:
        status = str(payload.get("status") or "")
        if status not in {"pending", "cancelled", "done"}:
            raise HTTPException(status_code=400, detail="状态不合法")
        fields["status"] = status
    thought = await runtime.db.update_thought(user_id, thought_id, **fields)
    if thought is None:
        raise HTTPException(status_code=404, detail="待触发不存在")
    return {"ok": True, "thought": thought}


@router.delete("/users/{user_id}/thoughts/{thought_id}")
async def delete_thought(user_id: int, thought_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    deleted = await runtime.db.delete_thought(user_id, thought_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="待触发不存在")
    return {"ok": True}


@router.put("/users/{user_id}/state")
async def update_state(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    await _user_or_404(user_id)
    _, rel = await state.load_state(runtime.db, user_id)
    raw_rel = payload.get("relationship")
    if isinstance(raw_rel, dict):
        for key, value in raw_rel.items():
            if key in rel:
                try:
                    rel[key] = state.clamp(float(value))
                except (TypeError, ValueError):
                    pass
    await runtime.db.set_state(user_id, "relationship", rel)
    return {"ok": True, "relationship": rel}


@router.post("/users/{user_id}/state/reset")
async def reset_state(user_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    rel = state.default_relationship()
    await runtime.db.set_state(user_id, "relationship", rel)
    return {"ok": True, "relationship": rel}


@router.get("/users/{user_id}/messages")
async def get_messages(
    user_id: int, query: str = "", limit: int = 50
) -> dict[str, Any]:
    await _user_or_404(user_id)
    limit = max(1, min(300, int(limit)))
    if query.strip():
        rows = await runtime.db.search_messages(user_id, query, limit)
    else:
        rows = await runtime.db.recent_messages(user_id, limit)
    return {"items": [_admin_message(row) for row in rows]}


@router.delete("/users/{user_id}/messages/{message_id}")
async def delete_message(user_id: int, message_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    deleted = await runtime.db.delete_message(user_id, message_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="消息不存在")
    return {"ok": True}


@router.delete("/users/{user_id}/knowledge/{note_id}")
async def delete_knowledge_note(user_id: int, note_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    deleted = await runtime.db.delete_knowledge_note(user_id, note_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="笔记不存在")
    return {"ok": True}


@router.put("/settings")
async def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    values = payload.get("values") or {}
    if not isinstance(values, dict):
        raise HTTPException(status_code=400, detail="values 必须是对象")
    updates: dict[str, str] = {}
    for key, raw in values.items():
        field = FIELD_BY_KEY.get(str(key))
        if field is None:
            continue
        if field["type"] == "secret":
            text = "" if raw is None else str(raw)
            if not text or text.startswith("…") or text == "••••":
                continue
            updates[str(key)] = text.strip()
            continue
        updates[str(key)] = _coerce(field, raw)
    if updates:
        settings_store.save_overrides(updates)
        await runtime.apply_settings(Settings.load())
    return _settings_payload()


# ---------------- plugins ----------------


@router.get("/plugins")
async def list_plugins() -> dict[str, Any]:
    return runtime.plugins.admin_payload()


@router.put("/plugins/{plugin_id}/settings")
async def save_plugin_settings(
    plugin_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    values = payload.get("values") or {}
    if not isinstance(values, dict):
        raise HTTPException(status_code=400, detail="values 必须是对象")
    try:
        plugin = await runtime.plugins.save_settings(plugin_id, values)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    runtime.sync_plugins()
    await runtime.ensure_scheduler()
    return {"ok": True, "plugin": plugin}


@router.post("/plugins/{plugin_id}/toggle")
async def toggle_plugin(
    plugin_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    if "enabled" not in payload:
        raise HTTPException(status_code=400, detail="缺少 enabled")
    raw = payload.get("enabled")
    if isinstance(raw, str):
        enabled = raw.strip().lower() in {"1", "true", "yes", "on"}
    else:
        enabled = bool(raw)
    try:
        plugin = await runtime.plugins.set_enabled(plugin_id, enabled)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    runtime.sync_plugins()
    await runtime.ensure_scheduler()
    return {"ok": True, "plugin": plugin}


@router.post("/plugins/{plugin_id}/run")
async def run_plugin(plugin_id: str) -> dict[str, Any]:
    plugin = runtime.plugins.get(plugin_id)
    if plugin is None:
        raise HTTPException(status_code=404, detail="未知插件")
    runner = getattr(plugin, "run_now", None)
    if not callable(runner):
        raise HTTPException(status_code=400, detail="该插件不支持立即运行")
    try:
        result = await runner()
    except Exception as exc:  # noqa: BLE001 - surfaced to the UI
        raise HTTPException(status_code=502, detail=f"运行失败：{exc}") from exc
    return {"ok": True, "result": result}


# ---------------- memewiki ----------------


def _memewiki_plugin():
    plugin = runtime.plugins.get("memewiki")
    if plugin is None or not getattr(plugin, "available", False):
        raise HTTPException(
            status_code=400, detail="梗百科插件未启用或词库缺失"
        )
    return plugin


@router.get("/memewiki")
async def list_memewiki(
    query: str = "", limit: int = 30, offset: int = 0
) -> dict[str, Any]:
    plugin = _memewiki_plugin()
    data = await plugin.list_entries(query, limit, offset)
    data["stats"] = await plugin.stats()
    return data


@router.get("/memewiki/sync")
async def memewiki_sync_status() -> dict[str, Any]:
    plugin = _memewiki_plugin()
    return {"status": plugin.sync_status()}


@router.post("/memewiki/sync")
async def start_memewiki_sync(payload: dict[str, Any]) -> dict[str, Any]:
    plugin = _memewiki_plugin()
    mode = str(payload.get("mode") or "incremental").strip()
    raw_dry = payload.get("dry_run", False)
    if isinstance(raw_dry, str):
        dry_run = raw_dry.strip().lower() in {"1", "true", "yes", "on"}
    else:
        dry_run = bool(raw_dry)
    try:
        status = await plugin.start_sync(mode=mode, dry_run=dry_run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "status": status}


@router.post("/memewiki/sync/cancel")
async def cancel_memewiki_sync() -> dict[str, Any]:
    plugin = _memewiki_plugin()
    status = await plugin.cancel_sync()
    return {"ok": True, "status": status}


@router.post("/memewiki/unlock")
async def unlock_memewiki(payload: dict[str, Any]) -> dict[str, Any]:
    plugin = _memewiki_plugin()
    title = str(payload.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="标题不能为空")
    try:
        released = await plugin.release_override(title)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "released": released}


@router.post("/memewiki")
async def create_memewiki(payload: dict[str, Any]) -> dict[str, Any]:
    plugin = _memewiki_plugin()
    try:
        entry = await plugin.save_entry(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "entry": entry}


@router.put("/memewiki")
async def update_memewiki(payload: dict[str, Any]) -> dict[str, Any]:
    plugin = _memewiki_plugin()
    try:
        entry = await plugin.save_entry(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "entry": entry}


@router.delete("/memewiki")
async def delete_memewiki(title: str) -> dict[str, Any]:
    plugin = _memewiki_plugin()
    try:
        deleted = await plugin.delete_entry(title)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="词条不存在")
    return {"ok": True}


# ---------------- system prompt preview ----------------


async def _prompt_user(user_id: int) -> dict[str, Any]:
    return await _user_or_404(user_id)


@router.get("/system-prompt")
async def system_prompt(user_id: int = 1) -> dict[str, str]:
    user = await _prompt_user(user_id)
    role_id = user.get("persona_role_id")
    bot_name = runtime.bot_name_for(user)
    role_enabled = True
    if runtime.plugins is not None:
        role_enabled = await runtime.plugins.is_enabled_for(user_id, "role")
    if runtime.role_available and role_enabled:
        text = await runtime.role.stable_system(user_id, bot_name, role_id)
    else:
        text = prompts.stable_system(
            runtime.settings,
            bot_name=bot_name,
            custom=False,
        )
    return {"text": text}


# ---------------- voices ----------------


def _profile_public(profile: dict[str, Any]) -> dict[str, Any]:
    data = dict(profile)
    reference = str(data.get("reference_path") or "")
    data["has_reference"] = bool(reference and Path(reference).is_file())
    data["reference_file"] = Path(reference).name if reference else ""
    data["assigned_users"] = int(data.get("assigned_users") or 0)
    return data


@router.get("/voices")
async def list_voices() -> dict[str, Any]:
    profiles = await voices.list_profiles(runtime.db)
    settings = runtime.voice_settings
    return {
        "items": [_profile_public(profile) for profile in profiles],
        "tts_available": runtime.voice_available,
        "defaults": {
            "siliconflow_model": settings.siliconflow_tts_model,
            "mimo_voice": settings.mimo_tts_voice,
        },
    }


def _require_voice() -> Settings:
    if not runtime.voice_available:
        raise HTTPException(status_code=400, detail="语音插件未启用")
    return runtime.voice_settings


@router.post("/voices")
async def create_voice(
    name: str = Form(...),
    provider: str = Form("siliconflow"),
    mode: str = Form("references"),
    model: str = Form(""),
    speed: float = Form(0.8),
    voice_name: str = Form(""),
    voice_id: str = Form(""),
    transcript: str = Form(""),
    audio: UploadFile | None = File(None),
) -> dict[str, Any]:
    settings = _require_voice()
    provider = provider.strip() or "siliconflow"
    if provider not in {"siliconflow", "mimo", "breeze"}:
        raise HTTPException(
            status_code=400,
            detail="provider 只能是 siliconflow、mimo 或 breeze",
        )
    if provider == "mimo":
        mode = "preset"
        voice_name = (voice_name or settings.mimo_tts_voice).strip()
        profile = await voices.create_profile(
            runtime.db,
            0,
            name=name or f"MiMo 预设（{voice_name}）",
            provider="mimo",
            mode="preset",
            model=model or settings.mimo_tts_model,
            voice_name=voice_name,
            active=False,
        )
        await runtime.reload_voice()
        return {"ok": True, "profile": _profile_public(profile)}

    if provider == "breeze":
        existing_voice_id = voice_id.strip()
        if existing_voice_id:
            if len(existing_voice_id) > 160 or any(
                char.isspace() for char in existing_voice_id
            ):
                raise HTTPException(status_code=400, detail="voice_id 格式不合法")
            try:
                await voices.validate_breeze_voice(settings, existing_voice_id)
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            profile = await voices.create_profile(
                runtime.db,
                0,
                name=name or f"Breeze 音色（{existing_voice_id[:8]}）",
                provider="breeze",
                mode="voice_id",
                model=settings.breeze_tts_model,
                speed=1.0,
                voice_uri=existing_voice_id,
                active=False,
            )
            await runtime.reload_voice()
            return {"ok": True, "profile": _profile_public(profile)}
        if audio is None:
            raise HTTPException(
                status_code=400,
                detail="Breeze 需要填写已有 voice_id，或上传参考音频",
            )
        suffix = Path(audio.filename or "").suffix.lower()
        if suffix not in {
            ".mp3", ".wav", ".m4a", ".flac", ".aac",
            ".ogg", ".opus", ".webm", ".wma", ".aiff", ".aif",
        }:
            raise HTTPException(status_code=400, detail="Breeze 不支持该音频格式")
        data = await audio.read()
        if len(data) > 5 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Breeze 参考音频不能超过 5 MB")
        try:
            voice_id = await voices.clone_breeze_voice(
                settings,
                data,
                audio.filename or f"sample{suffix}",
                name or "Breeze 克隆音色",
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        stored = voices.store_reference(settings, data, suffix)
        profile = await voices.create_profile(
            runtime.db,
            0,
            name=name or "Breeze 克隆音色",
            provider="breeze",
            mode="voice_id",
            model=settings.breeze_tts_model,
            reference_path=str(stored),
            speed=1.0,
            voice_uri=voice_id,
            active=False,
        )
        await runtime.reload_voice()
        return {"ok": True, "profile": _profile_public(profile)}

    if mode not in {"references", "upload"}:
        raise HTTPException(status_code=400, detail="siliconflow 只支持 references/upload")
    if audio is None:
        raise HTTPException(status_code=400, detail="需要上传参考音频")
    suffix = Path(audio.filename or "").suffix.lower()
    if suffix not in {".mp3", ".wav", ".m4a", ".flac", ".ogg"}:
        raise HTTPException(status_code=400, detail="音频格式只支持 mp3/wav/m4a/flac/ogg")
    data = await audio.read()
    if len(data) > 30 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="参考音频不能超过 30 MB")
    if mode == "references" and not transcript.strip():
        raise HTTPException(status_code=400, detail="references 模式需要参考音频逐字稿")
    stored = voices.store_reference(settings, data, suffix)
    profile = await voices.create_profile(
        runtime.db,
        0,
        name=name or "克隆音色",
        provider="siliconflow",
        mode=mode,
        model=model or settings.siliconflow_tts_model,
        reference_path=str(stored),
        reference_text=transcript.strip(),
        speed=speed,
        active=False,
    )
    await runtime.reload_voice()
    return {"ok": True, "profile": _profile_public(profile)}


async def _profile_or_404(
    profile_id: int, user_id: int | None = None
) -> dict[str, Any]:
    profile = await voices.get_profile(runtime.db, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="音色不存在")
    return profile


@router.post("/voices/{profile_id}/activate")
async def activate_voice(
    profile_id: int, user_id: int
) -> dict[str, Any]:
    profile = await _profile_or_404(profile_id)
    try:
        await voices.set_active(runtime.db, profile_id, int(user_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="音色不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await runtime.reload_voice(int(user_id))
    return {"ok": True, "profile": _profile_public(profile)}


@router.post("/voices/{profile_id}/archive")
async def archive_voice(
    profile_id: int, user_id: int | None = None
) -> dict[str, Any]:
    profile = await _profile_or_404(profile_id)
    try:
        profile = await voices.archive_profile(runtime.db, profile_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="音色不存在") from exc
    await runtime.reload_voice()
    return {"ok": True, "profile": _profile_public(profile)}


@router.delete("/voices/{profile_id}")
async def delete_voice(
    profile_id: int, user_id: int | None = None
) -> dict[str, Any]:
    profile = await _profile_or_404(profile_id)
    try:
        profile = await voices.delete_profile(runtime.db, profile_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="音色不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await runtime.reload_voice()
    return {"ok": True, "profile": _profile_public(profile)}


@router.post("/voices/{profile_id}/preview")
async def preview_voice(
    profile_id: int, payload: dict[str, Any], user_id: int | None = None
) -> dict[str, Any]:
    _require_voice()
    profile = await _profile_or_404(profile_id)
    text = str(payload.get("text") or "").strip() or "你好呀，这是音色预览。"
    service = runtime.voice.build_tts_for_profile(profile)
    if service is None:
        raise HTTPException(status_code=400, detail="该音色缺少可用的 API key")
    try:
        path = await service.synthesize(text)
    except Exception as exc:  # noqa: BLE001 - report provider errors
        message = f"合成失败：{exc}"
        if "401" in message or "AUTH_REQUIRED" in message:
            message += "（Breeze API Key 被拒绝，请在插件设置里更新 BREEZE_API_KEY）"
        raise HTTPException(status_code=502, detail=message) from exc
    return {"ok": True, "audio_url": f"/api/audio/{path.name}"}


@router.post("/voices/{profile_id}/upload-provider")
async def upload_voice(
    profile_id: int, user_id: int | None = None
) -> dict[str, Any]:
    settings = _require_voice()
    profile = await _profile_or_404(profile_id)
    if profile.get("provider") != "siliconflow":
        raise HTTPException(status_code=400, detail="只有 SiliconFlow 音色需要上传")
    try:
        uri = await voices.upload_voice_to_provider(settings, profile)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    updated = await voices.update_profile(
        runtime.db, profile_id, mode="upload", voice_uri=uri
    )
    await runtime.reload_voice()
    return {"ok": True, "profile": _profile_public(updated)}


@router.get("/voices/{profile_id}/reference")
async def voice_reference(
    profile_id: int, user_id: int | None = None
):
    profile = await _profile_or_404(profile_id)
    path = Path(str(profile.get("reference_path") or ""))
    if not path.is_file():
        raise HTTPException(status_code=404, detail="没有参考音频")
    return FileResponse(path)


# ---------------- periodic prompt reviews ----------------


@router.get("/prompt-reviews")
async def list_prompt_reviews(
    status: str = "pending", limit: int = 50
) -> dict[str, Any]:
    status_value = status.strip() or None
    items = await runtime.db.list_prompt_reviews(
        status=status_value, limit=max(1, min(200, int(limit)))
    )
    return {"items": items}


@router.post("/prompt-reviews/{review_id}/apply")
async def apply_prompt_review(review_id: int) -> dict[str, Any]:
    review = await runtime.db.get_prompt_review(review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="复盘建议不存在")
    if review.get("status") not in {"pending", "notes_applied"}:
        raise HTTPException(status_code=400, detail="该建议已经处理过")
    try:
        result = await prompt_review.apply_review(runtime.db, review)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


@router.post("/prompt-reviews/{review_id}/dismiss")
async def dismiss_prompt_review(review_id: int) -> dict[str, Any]:
    review = await runtime.db.get_prompt_review(review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="复盘建议不存在")
    if review.get("status") not in {"pending", "notes_applied"}:
        raise HTTPException(status_code=400, detail="该建议已经处理过")
    await runtime.db.update_prompt_review_status(review_id, "dismissed")
    return {"ok": True}


@router.post("/users/{user_id}/prompt-review/run")
async def run_prompt_review(user_id: int) -> dict[str, Any]:
    user = await _user_or_404(user_id)
    role_id = user.get("persona_role_id")
    if not role_id:
        raise HTTPException(status_code=400, detail="该用户还没有分配角色")
    values = (
        await runtime.plugins.user_plugin_values(user_id, "role")
        if runtime.plugins is not None
        else {}
    )
    settings = await runtime.settings_for(user_id)
    llm = await runtime.llm_for(user_id)
    try:
        result = await prompt_review.run_for_user(
            runtime.db,
            settings,
            llm,
            user_id,
            role_id=int(role_id),
            interval_days=int(values.get("prompt_review_interval_days", 14)),
            min_messages=int(values.get("prompt_review_min_messages", 40)),
            auto_notes=bool(values.get("prompt_review_auto_notes", True)),
            auto_module=bool(values.get("prompt_review_auto_module", False)),
            auto_persona=bool(values.get("prompt_review_auto_persona", True)),
            force=True,
        )
    except Exception as exc:  # noqa: BLE001 - report provider errors
        raise HTTPException(status_code=502, detail=f"关系复盘失败：{exc}") from exc
    return result


# ---------------- local Claude bridge ----------------

CLAUDE_TASK_STATUS = {
    "pending": "排队中",
    "waiting_approval": "待批准",
    "running": "运行中",
    "done": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
}


def _agent_task_public(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["status_label"] = CLAUDE_TASK_STATUS.get(str(data.get("status")), str(data.get("status")))
    meta_raw = data.get("meta")
    meta_obj: dict[str, Any] = {}
    if isinstance(meta_raw, str) and meta_raw.strip():
        try:
            parsed_meta = json.loads(meta_raw)
            if isinstance(parsed_meta, dict):
                meta_obj = parsed_meta
        except (TypeError, ValueError):
            meta_obj = {}
    elif isinstance(meta_raw, dict):
        meta_obj = meta_raw
    data["backend"] = str(meta_obj.get("backend") or "")
    raw = str(data.get("result") or "").strip()
    summary = ""
    if raw:
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict):
                summary = str(payload.get("summary") or payload.get("result") or "")
                data["result_json"] = payload
        except (TypeError, ValueError):
            summary = raw[:500]
    data["result_summary"] = summary[:500]
    data["result"] = raw[:4000]
    return data


@router.get("/claude/tasks")
async def list_claude_tasks(
    status: str = "", limit: int = 50
) -> dict[str, Any]:
    rows = await runtime.db.list_agent_tasks(
        status=status.strip() or None,
        limit=max(1, min(200, int(limit))),
    )
    return {"items": [_agent_task_public(row) for row in rows]}


@router.get("/claude/status")
async def claude_bridge_status() -> dict[str, Any]:
    plugin = (
        runtime.plugins.get("claude_bridge")
        if runtime.plugins is not None
        else None
    )
    if plugin is not None and hasattr(plugin, "status_snapshot"):
        return await plugin.status_snapshot()
    from .agent_runner import AgentConfig, detect_available_backends, resolve_backend

    heartbeat = float(
        await runtime.db.get_stat(0, "claude_bridge_heartbeat", 0) or 0
    )
    cfg = AgentConfig()
    alive = bool(heartbeat and time.time() - heartbeat < 120)
    return {
        "worker_alive": alive,
        "mode": "external" if alive else "stopped",
        "auto_start_worker": False,
        "backend": cfg.backend,
        "resolved_backend": resolve_backend(cfg, runtime.settings),
        "running_task_id": None,
        "heartbeat": heartbeat,
        "age_seconds": round(time.time() - heartbeat, 1) if heartbeat else None,
        "available_backends": detect_available_backends(runtime.settings, cfg),
    }


@router.post("/claude/tasks/{task_id}/approve")
async def approve_claude_task(task_id: int) -> dict[str, Any]:
    task = await runtime.db.get_agent_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if str(task.get("status")) != "waiting_approval":
        raise HTTPException(status_code=400, detail="任务不在待批准状态")
    await runtime.db.approve_agent_task(task_id)
    return {"ok": True}


@router.post("/claude/tasks/{task_id}/cancel")
async def cancel_claude_task(task_id: int) -> dict[str, Any]:
    task = await runtime.db.get_agent_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    await runtime.db.cancel_agent_task(task_id)
    return {"ok": True}


# ---------------- life profile, schedule, status & attention ----------------


async def _role_or_404(role_id: int) -> dict[str, Any]:
    role = await roles.get_role(runtime.db, int(role_id))
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    return role


@router.get("/roles/{role_id}/life")
async def get_role_life_api(role_id: int) -> dict[str, Any]:
    await _role_or_404(role_id)
    return await life_service.get_role_life(runtime.db, int(role_id))


@router.put("/roles/{role_id}/life")
async def put_role_life_api(role_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    await _role_or_404(role_id)
    try:
        return await life_service.upsert_role_profile(
            runtime.db, int(role_id), payload or {}
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/roles/{role_id}/life/preset/bupt")
async def apply_bupt_preset_api(
    role_id: int, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    await _role_or_404(role_id)
    body = payload if isinstance(payload, dict) else {}
    overwrite = bool(body.get("overwrite", False))
    result = await life_presets.apply_bupt_preset(
        runtime.db, int(role_id), overwrite=overwrite
    )
    life = await life_service.get_role_life(runtime.db, int(role_id))
    return {"ok": True, **result, "life": life}


@router.post("/roles/{role_id}/life/places")
async def add_role_place_api(role_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    await _role_or_404(role_id)
    try:
        place = await life_service.add_role_place(
            runtime.db, int(role_id), payload or {}
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "place": place}


@router.put("/roles/{role_id}/life/places/{place_id}")
async def update_role_place_api(
    role_id: int, place_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _role_or_404(role_id)
    try:
        place = await life_service.update_role_place(
            runtime.db, int(role_id), int(place_id), payload or {}
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "place": place}


@router.delete("/roles/{role_id}/life/places/{place_id}")
async def delete_role_place_api(role_id: int, place_id: int) -> dict[str, Any]:
    await _role_or_404(role_id)
    await life_service.delete_role_place(runtime.db, int(role_id), int(place_id))
    return {"ok": True}


@router.post("/roles/{role_id}/life/courses")
async def add_role_course_api(role_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    await _role_or_404(role_id)
    try:
        course = await life_service.add_role_course(
            runtime.db, int(role_id), payload or {}
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "course": course}


@router.put("/roles/{role_id}/life/courses/{course_id}")
async def update_role_course_api(
    role_id: int, course_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _role_or_404(role_id)
    try:
        course = await life_service.update_role_course(
            runtime.db, int(role_id), int(course_id), payload or {}
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "course": course}


@router.delete("/roles/{role_id}/life/courses/{course_id}")
async def delete_role_course_api(role_id: int, course_id: int) -> dict[str, Any]:
    await _role_or_404(role_id)
    await life_service.delete_role_course(runtime.db, int(role_id), int(course_id))
    return {"ok": True}


@router.get("/users/{user_id}/life")
async def get_user_life_api(user_id: int) -> dict[str, Any]:
    await _user_or_404(user_id)
    values = {}
    if runtime.plugins is not None and "life" in runtime.plugins.plugins:
        try:
            values = await runtime.plugins.user_plugin_values(int(user_id), "life")
        except Exception:  # noqa: BLE001
            values = {}
    return await life_service.get_user_life_snapshot(
        runtime.db,
        runtime.settings,
        int(user_id),
        enable_random_sleep=bool(values.get("random_sleep_enabled", True)),
    )


@router.put("/users/{user_id}/life/status")
async def put_user_life_status_api(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    body = payload or {}
    if bool(body.get("auto")):
        return await life_service.clear_status_override(
            runtime.db, runtime.settings, int(user_id)
        )
    try:
        return await life_service.set_user_status(
            runtime.db,
            runtime.settings,
            int(user_id),
            activity=str(body.get("activity") or ""),
            activity_type=str(body.get("activity_type") or "leisure"),
            place_name=str(body.get("place_name") or ""),
            detail=str(body.get("detail") or ""),
            duration_minutes=body.get("duration_minutes") or 60,
            sleep_state=str(body.get("sleep_state") or "awake"),
            is_override=True,
            source="admin",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/users/{user_id}/life/schedule/regenerate")
async def regenerate_user_schedule_api(
    user_id: int, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    await _user_or_404(user_id)
    body = payload if isinstance(payload, dict) else {}
    use_llm = bool(body.get("use_llm", False))
    enable_random = bool(body.get("enable_random_sleep", True))
    llm = await runtime.llm_for(int(user_id)) if use_llm else None
    await life_planner.ensure_daily_schedule(
        runtime.db,
        runtime.settings,
        int(user_id),
        llm=llm,
        use_llm=use_llm,
        enable_random_sleep=enable_random,
        force=True,
    )
    await life_service.clear_status_override(
        runtime.db, runtime.settings, int(user_id)
    )
    return await life_service.get_user_life_snapshot(
        runtime.db,
        runtime.settings,
        int(user_id),
        enable_random_sleep=enable_random,
    )


@router.post("/users/{user_id}/life/schedule/items")
async def add_user_schedule_item_api(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    try:
        item = await life_service.add_schedule_item(
            runtime.db,
            runtime.settings,
            int(user_id),
            payload or {},
            source="admin",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "item": item}


@router.put("/users/{user_id}/life/schedule/items/{item_id}")
async def update_user_schedule_item_api(
    user_id: int, item_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    try:
        item = await life_service.update_schedule_item(
            runtime.db,
            runtime.settings,
            int(user_id),
            int(item_id),
            payload or {},
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "item": item}


@router.delete("/users/{user_id}/life/schedule/items/{item_id}")
async def delete_user_schedule_item_api(
    user_id: int, item_id: int
) -> dict[str, Any]:
    await _user_or_404(user_id)
    await life_service.delete_schedule_item(
        runtime.db, int(user_id), int(item_id)
    )
    return {"ok": True}


@router.post("/users/{user_id}/life/logs")
async def add_user_life_log_api(
    user_id: int, payload: dict[str, Any]
) -> dict[str, Any]:
    await _user_or_404(user_id)
    body = payload or {}
    try:
        log_id = await life_service.append_life_log(
            runtime.db,
            runtime.settings,
            int(user_id),
            str(body.get("summary") or ""),
            kind=str(body.get("kind") or "manual"),
            place_name=str(body.get("place_name") or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "id": log_id}


# ---------------- owner announcements ----------------


@router.get("/announcements")
async def list_announcements_api(limit: int = 30) -> dict[str, Any]:
    owner_row = await users.owner(runtime.db)
    return {
        "items": await announcements.list_announcements(
            runtime.db, limit=limit
        ),
        "onebot_connected": bool(runtime.onebot.status().get("connected")),
        "owner": (
            {
                "id": owner_row.get("id"),
                "platform_id": owner_row.get("platform_id") or "",
                "display_name": owner_row.get("display_name") or "",
            }
            if owner_row is not None
            else None
        ),
    }


@router.get("/announcements/{announcement_id}")
async def get_announcement_api(announcement_id: int) -> dict[str, Any]:
    item = await announcements.get_announcement(
        runtime.db, int(announcement_id)
    )
    if item is None:
        raise HTTPException(status_code=404, detail="公告不存在")
    return {"announcement": item}


@router.post("/announcements")
async def create_announcement_api(payload: dict[str, Any]) -> dict[str, Any]:
    body = payload if isinstance(payload, dict) else {}
    raw_user_ids = body.get("user_ids")
    user_ids = raw_user_ids if isinstance(raw_user_ids, list) else None
    include_prefix = body.get("include_prefix", True)
    include_owner = body.get("include_owner", True)
    try:
        item = await announcements.send_announcement(
            runtime.db,
            runtime.onebot,
            runtime.engine.bus,
            content=str(body.get("content") or ""),
            title=str(body.get("title") or ""),
            sender_label=str(body.get("sender_label") or "Owner"),
            include_prefix=bool(include_prefix),
            scope=str(
                body.get("target_scope") or body.get("scope") or "active"
            ),
            include_owner=bool(include_owner),
            user_ids=user_ids,
            source="webui",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"ok": True, "announcement": item}


@router.post("/announcements/{announcement_id}/retry")
async def retry_announcement_api(announcement_id: int) -> dict[str, Any]:
    try:
        item = await announcements.retry_failed_deliveries(
            runtime.db,
            runtime.onebot,
            runtime.engine.bus,
            int(announcement_id),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"ok": True, "announcement": item}


@router.delete("/announcements/{announcement_id}")
async def delete_announcement_api(announcement_id: int) -> dict[str, Any]:
    removed = await announcements.delete_announcement(
        runtime.db, int(announcement_id)
    )
    if not removed:
        raise HTTPException(status_code=404, detail="公告不存在")
    return {"ok": True}


# ---------------- tests & logs ----------------



@router.post("/test/llm")
async def test_llm() -> dict[str, Any]:
    if runtime.settings.mock_llm:
        return {"ok": False, "error": "当前是 mock 模型（未配置 DEEPSEEK_API_KEY）"}
    started = time.time()
    try:
        response = await runtime.llm.chat(
            [{"role": "user", "content": "只回复两个字：正常"}]
        )
    except Exception as exc:  # noqa: BLE001 - surfaced to the UI
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "ok": bool(response.content),
        "reply": response.content,
        "model": runtime.settings.deepseek_model,
        "latency_ms": int((time.time() - started) * 1000),
    }


@router.post("/test/asr")
async def test_asr(audio: UploadFile = File(...)) -> dict[str, Any]:
    if runtime.asr is None:
        raise HTTPException(status_code=400, detail="ASR 未配置")
    data = await audio.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="音频不能超过 20 MB")
    suffix = Path(audio.filename or "").suffix.lower() or ".wav"
    target = runtime.settings.data_dir / "tmp" / f"webui_asr_{uuid.uuid4().hex}{suffix}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    try:
        text = await runtime.asr.transcribe(target)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"识别失败：{exc}") from exc
    finally:
        target.unlink(missing_ok=True)
    return {"ok": True, "text": text}


@router.get("/logs")
async def logs(lines: int = 200) -> dict[str, Any]:
    lines = max(10, min(2000, int(lines)))
    return {"text": "\n".join(_tail_log(runtime.settings, lines))}


def _tail_log(settings: Settings, lines: int) -> list[str]:
    path = settings.data_dir / "logs" / "raindrops.log"
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return content[-lines:]


def _dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total
