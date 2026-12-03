from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from .config import Settings
from .db import Database

_USER_SELECT = (
    "SELECT u.*, "
    "r.name AS persona_role_name, "
    "COALESCE(NULLIF(r.bot_name, ''), r.name) AS persona_role_bot_name, "
    "v.name AS voice_profile_name "
    "FROM users u "
    "LEFT JOIN roles r ON r.id = u.persona_role_id "
    "LEFT JOIN voice_profiles v ON v.id = u.voice_profile_id"
)


def _row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    data["platform_id"] = str(data.get("platform_id") or "")
    data["bot_name"] = str(data.get("bot_name") or "")
    data["display_name"] = str(data.get("display_name") or "")
    data["persona_role_id"] = (
        int(data["persona_role_id"])
        if data.get("persona_role_id") is not None
        else None
    )
    data["voice_profile_id"] = (
        int(data["voice_profile_id"])
        if data.get("voice_profile_id") is not None
        else None
    )
    data["persona_role_name"] = str(data.get("persona_role_name") or "")
    data["persona_role_bot_name"] = str(
        data.get("persona_role_bot_name") or ""
    )
    data["voice_profile_name"] = str(data.get("voice_profile_name") or "")
    return data


async def get_user(db: Database, user_id: int) -> dict[str, Any] | None:
    return _row(
        await db.fetchone(
            f"{_USER_SELECT} WHERE u.id=?", (int(user_id),)
        )
    )


async def resolve(
    db: Database, platform: str, platform_id: str
) -> dict[str, Any] | None:
    return _row(
        await db.fetchone(
            f"{_USER_SELECT} WHERE u.platform=? AND u.platform_id=?",
            (platform, str(platform_id)),
        )
    )


async def owner(db: Database) -> dict[str, Any] | None:
    return _row(
        await db.fetchone(
            f"{_USER_SELECT} WHERE u.role='owner' AND u.status='active' "
            "ORDER BY u.id ASC LIMIT 1"
        )
    )


async def active_users(db: Database) -> list[dict[str, Any]]:
    rows = await db.fetchall(
        f"{_USER_SELECT} WHERE u.status='active' ORDER BY u.id ASC"
    )
    return [_row(row) for row in rows]  # type: ignore[misc]


async def ensure_owner(db: Database, settings: Settings) -> dict[str, Any] | None:
    platform_id = settings.owner_qq.strip()
    if not platform_id:
        return None
    row = await resolve(db, "qq", platform_id)
    now = time.time()
    if row is None:
        cursor = await db.execute(
            "INSERT INTO users(platform,platform_id,display_name,role,status,bot_name,"
            "created_at,updated_at,last_contact_at) VALUES('qq',?,?,?,?,?,?,?,?)",
            (
                platform_id,
                "",
                "owner",
                "active",
                settings.bot_name,
                now,
                now,
                now,
            ),
        )
        return await get_user(db, int(cursor.lastrowid or 0))
    await db.execute(
        "UPDATE users SET role='owner', status='active', updated_at=? "
        "WHERE id=?",
        (now, int(row["id"])),
    )
    return await get_user(db, int(row["id"]))


async def update_profile(
    db: Database,
    user_id: int,
    *,
    bot_name: str | None = None,
    display_name: str | None = None,
    persona_role_id: int | None = None,
    voice_profile_id: int | None = None,
) -> dict[str, Any]:
    user = await get_user(db, user_id)
    if user is None:
        raise KeyError("用户不存在")
    updates: dict[str, Any] = {"updated_at": time.time()}
    if bot_name is not None:
        updates["bot_name"] = str(bot_name).strip()[:32]
    if display_name is not None:
        updates["display_name"] = str(display_name).strip()[:64]
    if persona_role_id is not None:
        if int(persona_role_id) <= 0:
            updates["persona_role_id"] = None
        else:
            role = await db.fetchone(
                "SELECT id FROM roles WHERE id=?", (int(persona_role_id),)
            )
            if role is None:
                raise ValueError("角色不存在")
            updates["persona_role_id"] = int(persona_role_id)
    if voice_profile_id is not None:
        if int(voice_profile_id) <= 0:
            updates["voice_profile_id"] = None
        else:
            profile = await db.fetchone(
                "SELECT id, archived FROM voice_profiles WHERE id=?",
                (int(voice_profile_id),),
            )
            if profile is None:
                raise ValueError("音色不存在")
            if int(profile.get("archived") or 0):
                raise ValueError("已归档的音色不能分配")
            updates["voice_profile_id"] = int(voice_profile_id)
    assignments = ",".join(f"{key}=?" for key in updates)
    await db.execute(
        f"UPDATE users SET {assignments} WHERE id=?",
        (*updates.values(), int(user_id)),
    )
    updated = await get_user(db, user_id)
    assert updated is not None
    return updated


async def record_contact(
    db: Database, platform: str, platform_id: str
) -> dict[str, Any] | None:
    """Record an unknown/pending contact without storing the message body."""
    now = time.time()
    row = await resolve(db, platform, str(platform_id))
    if row is None:
        cursor = await db.execute(
            "INSERT INTO users(platform,platform_id,display_name,role,status,bot_name,"
            "created_at,updated_at,last_contact_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (platform, str(platform_id), "", "user", "pending", "", now, now, now),
        )
        return await get_user(db, int(cursor.lastrowid or 0))
    await db.execute(
        "UPDATE users SET last_contact_at=?, updated_at=? WHERE id=?",
        (now, now, int(row["id"])),
    )
    return row


async def list_users(db: Database) -> list[dict[str, Any]]:
    rows = await db.fetchall(
        f"{_USER_SELECT} "
        "WHERE 1=1 "
        "ORDER BY CASE u.status WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, "
        "u.id ASC"
    )
    result: list[dict[str, Any]] = []
    for row in rows:
        item = _row(row)
        if item is None:
            continue
        counts = await db.fetchone(
            "SELECT "
            "(SELECT COUNT(*) FROM messages m WHERE m.user_id=?) AS messages, "
            "(SELECT COUNT(*) FROM scheduled_thoughts t "
            " WHERE t.user_id=? AND t.status='pending') AS thoughts",
            (int(item["id"]), int(item["id"])),
        )
        item["message_count"] = int(counts["messages"]) if counts else 0
        item["pending_thoughts"] = int(counts["thoughts"]) if counts else 0
        result.append(item)
    return result


async def create_user(
    db: Database,
    platform_id: str,
    *,
    display_name: str = "",
    role: str = "user",
    status: str = "active",
    bot_name: str = "",
) -> dict[str, Any]:
    platform_id = str(platform_id).strip()
    if not platform_id:
        raise ValueError("platform_id 不能为空")
    existing = await resolve(db, "qq", platform_id)
    if existing is not None:
        return existing
    now = time.time()
    cursor = await db.execute(
        "INSERT INTO users(platform,platform_id,display_name,role,status,bot_name,"
        "created_at,updated_at) VALUES('qq',?,?,?,?,?,?,?)",
        (platform_id, display_name, role, status, bot_name, now, now),
    )
    created = await get_user(db, int(cursor.lastrowid or 0))
    assert created is not None
    return created


async def set_status(
    db: Database, user_id: int, status: str
) -> dict[str, Any]:
    if status not in {"pending", "active", "blocked"}:
        raise ValueError("status 只能是 pending/active/blocked")
    user = await get_user(db, user_id)
    if user is None:
        raise KeyError("用户不存在")
    if user["role"] == "owner" and status != "active":
        raise ValueError("不能禁用 owner")
    await db.execute(
        "UPDATE users SET status=?, updated_at=? WHERE id=?",
        (status, time.time(), int(user_id)),
    )
    updated = await get_user(db, user_id)
    assert updated is not None
    return updated


def is_active(user: dict[str, Any] | None) -> bool:
    return bool(user) and user.get("status") == "active"


def bot_name_for(user: dict[str, Any] | None, settings: Settings) -> str:
    if user and user.get("persona_role_bot_name"):
        return str(user["persona_role_bot_name"])
    if user and user.get("bot_name"):
        return str(user["bot_name"])
    return settings.bot_name

_USER_DATA_TABLES = (
    "messages",
    "facts",
    "memories",
    "memory_keywords",
    "memory_keyword_links",
    "memory_edges",
    "memory_evidence",
    "memory_versions",
    "memory_layout",
    "tags",
    "topics",
    "scheduled_thoughts",
    "state",
    "stats",
    "decisions",
    "knowledge_notes",
    "user_plugins",
    "user_settings",
    "user_plugin_settings",
    "token_usage",
    "character_events",
    "prompt_reviews",
    "agent_tasks",
    "onebot_seen",
    "user_daily_schedules",
    "user_schedule_items",
    "user_life_status",
    "user_life_logs",
    "announcement_deliveries",
)


def _message_media_paths(row: dict[str, Any]) -> set[str]:
    paths: set[str] = set()
    try:
        meta = json.loads(str(row.get("meta") or "{}"))
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        return paths
    for item in meta.get("media") or []:
        if not isinstance(item, dict):
            continue
        value = str(item.get("path") or "").strip()
        if value:
            paths.add(value)
        for frame in item.get("frames") or []:
            value = str(frame or "").strip()
            if value:
                paths.add(value)
    audio = str(meta.get("audio_path") or "").strip()
    if audio:
        paths.add(audio)
    return paths


def _safe_delete_media(settings: Settings, paths: set[str]) -> int:
    roots = [
        (settings.data_dir / "media").resolve(),
        (settings.data_dir / "voice" / "out" / "tts").resolve(),
    ]
    removed = 0
    for raw in paths:
        path = Path(raw)
        if not path.is_absolute():
            path = settings.data_dir / path
        try:
            resolved = path.resolve()
            if not any(
                resolved == root or root in resolved.parents
                for root in roots
            ):
                continue
        except OSError:
            continue
        try:
            if resolved.is_file():
                resolved.unlink()
                removed += 1
        except OSError:
            pass
    return removed


async def delete_user_data(
    db: Database, settings: Settings, user_id: int
) -> dict[str, Any]:
    """归档后彻底删除用户及其聊天、记忆、知识笔记和用户级配置。"""
    user = await get_user(db, user_id)
    if user is None:
        raise KeyError("用户不存在")
    if user.get("role") == "owner":
        raise ValueError("不能删除 owner 用户；请先转移 owner 身份")
    user_id = int(user["id"])
    data: dict[str, list[dict[str, Any]]] = {}
    for table in _USER_DATA_TABLES:
        data[table] = await db.fetchall(
            f"SELECT * FROM {table} WHERE user_id=?", (user_id,)
        )
    media_paths: set[str] = set()
    for row in data["messages"]:
        media_paths.update(_message_media_paths(row))

    prompt_files: dict[str, str] = {}
    prompt_root = settings.data_dir / "users" / str(user_id)
    if prompt_root.is_dir():
        for path in sorted(prompt_root.rglob("*")):
            if not path.is_file():
                continue
            try:
                prompt_files[
                    path.relative_to(prompt_root).as_posix()
                ] = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

    stamp = time.strftime("%Y%m%d-%H%M%S")
    archive_dir = settings.data_dir / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    try:
        archive_dir.chmod(0o700)
    except OSError:
        pass
    archive_path = (
        archive_dir / f"deleted-user-{user_id}-{stamp}.json"
    )
    payload = {
        "exported_at": time.time(),
        "reason": "admin delete user",
        "user": user,
        "counts": {table: len(rows) for table, rows in data.items()},
        "tables": data,
        "prompt_files": prompt_files,
        "media_paths": sorted(media_paths),
    }
    archive_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    try:
        archive_path.chmod(0o600)
    except OSError:
        pass

    async with db.transaction() as conn:
        await conn.execute(
            "DELETE FROM memories_fts WHERE memory_id IN "
            "(SELECT id FROM memories WHERE user_id=?)",
            (user_id,),
        )
        for table in _USER_DATA_TABLES:
            await conn.execute(
                f"DELETE FROM {table} WHERE user_id=?", (user_id,)
            )
        await conn.execute("DELETE FROM users WHERE id=?", (user_id,))

    removed_media = _safe_delete_media(settings, media_paths)
    removed_prompts = 0
    if prompt_root.is_dir():
        try:
            shutil.rmtree(prompt_root)
            removed_prompts = len(prompt_files)
        except OSError:
            pass
    return {
        "user_id": user_id,
        "platform_id": user.get("platform_id") or "",
        "counts": {table: len(rows) for table, rows in data.items()},
        "archive_path": str(archive_path),
        "removed_media": removed_media,
        "removed_prompt_files": removed_prompts,
    }

