from __future__ import annotations

import sqlite3
import time
from typing import Any

from . import prompts
from .db import Database

MAX_MODULES = 30
MAX_MODULE_TITLE = 80
MAX_MODULE_CONTENT = 30000
AUTO_RELATIONSHIP_TITLE = "长期关系与相处"


def _clean_name(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        raise ValueError("角色名不能为空")
    if len(text) > 40:
        raise ValueError("角色名最多 40 字")
    return text


def _clean_text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split()).strip()[:limit]


def default_modules() -> list[dict[str, str]]:
    return [
        {"title": "人设", "content": prompts.DEFAULT_PERSONA},
        {"title": "行为原则", "content": prompts.DEFAULT_PRINCIPLES},
    ]


def _clean_modules(modules: Any) -> list[dict[str, str]]:
    if modules is None:
        return default_modules()
    if not isinstance(modules, list):
        raise ValueError("模块必须是数组")
    if len(modules) > MAX_MODULES:
        raise ValueError(f"角色最多 {MAX_MODULES} 个模块")
    cleaned: list[dict[str, str]] = []
    for index, item in enumerate(modules):
        if not isinstance(item, dict):
            continue
        title = _clean_text(item.get("title"), MAX_MODULE_TITLE)
        content = str(item.get("content") or "").strip()
        if len(content) > MAX_MODULE_CONTENT:
            raise ValueError(f"第 {index + 1} 个模块内容最多 {MAX_MODULE_CONTENT} 字")
        if not content:
            continue
        cleaned.append(
            {"title": title or f"模块 {index + 1}", "content": content}
        )
    return cleaned


async def list_roles(db: Database) -> list[dict[str, Any]]:
    rows = await db.fetchall(
        "SELECT r.*, "
        "(SELECT COUNT(*) FROM users u WHERE u.persona_role_id=r.id) AS user_count, "
        "(SELECT COUNT(*) FROM role_modules m WHERE m.role_id=r.id) AS module_count "
        "FROM roles r ORDER BY r.name COLLATE NOCASE, r.id"
    )
    return rows


async def get_role(db: Database, role_id: int) -> dict[str, Any] | None:
    return await db.fetchone(
        "SELECT r.*, "
        "(SELECT COUNT(*) FROM users u WHERE u.persona_role_id=r.id) AS user_count, "
        "(SELECT COUNT(*) FROM role_modules m WHERE m.role_id=r.id) AS module_count "
        "FROM roles r WHERE r.id=?",
        (int(role_id),),
    )


async def get_role_by_name(db: Database, name: str) -> dict[str, Any] | None:
    return await db.fetchone(
        "SELECT r.*, "
        "(SELECT COUNT(*) FROM users u WHERE u.persona_role_id=r.id) AS user_count, "
        "(SELECT COUNT(*) FROM role_modules m WHERE m.role_id=r.id) AS module_count "
        "FROM roles r WHERE r.name=? COLLATE NOCASE",
        (str(name),),
    )


async def list_modules(db: Database, role_id: int) -> list[dict[str, Any]]:
    rows = await db.fetchall(
        "SELECT * FROM role_modules WHERE role_id=? ORDER BY position, id",
        (int(role_id),),
    )
    return rows


async def find_module_by_title(
    db: Database, role_id: int, title: str
) -> dict[str, Any] | None:
    return await db.fetchone(
        "SELECT * FROM role_modules WHERE role_id=? AND title=? "
        "ORDER BY position, id LIMIT 1",
        (int(role_id), str(title)),
    )


async def upsert_module_content(
    db: Database,
    role_id: int,
    title: str,
    content: str,
) -> dict[str, Any]:
    """只新增/更新指定标题的模块，不触碰角色的人设和其他模块。"""
    content = str(content or "").strip()
    if not content:
        raise ValueError("模块内容不能为空")
    if len(content) > MAX_MODULE_CONTENT:
        raise ValueError(f"模块内容最多 {MAX_MODULE_CONTENT} 字")
    title = _clean_text(title, MAX_MODULE_TITLE) or "长期关系与相处"
    now = time.time()
    existing = await find_module_by_title(db, role_id, title)
    if existing is not None:
        await db.execute(
            "UPDATE role_modules SET content=?, updated_at=? WHERE id=?",
            (content, now, int(existing["id"])),
        )
        await db.execute(
            "UPDATE roles SET updated_at=? WHERE id=?", (now, int(role_id))
        )
        updated = await db.fetchone(
            "SELECT * FROM role_modules WHERE id=?", (int(existing["id"]),)
        )
        assert updated is not None
        return updated
    row = await db.fetchone(
        "SELECT COALESCE(MAX(position), -1) AS pos FROM role_modules WHERE role_id=?",
        (int(role_id),),
    )
    position = int(row["pos"] if row else -1) + 1
    cursor = await db.execute(
        "INSERT INTO role_modules(role_id,title,content,position,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?)",
        (int(role_id), title, content, position, now, now),
    )
    await db.execute(
        "UPDATE roles SET updated_at=? WHERE id=?", (now, int(role_id))
    )
    module = await db.fetchone(
        "SELECT * FROM role_modules WHERE id=?", (int(cursor.lastrowid or 0),)
    )
    assert module is not None
    return module


async def set_modules(
    db: Database, role_id: int, modules: Any
) -> list[dict[str, Any]]:
    role = await get_role(db, role_id)
    if role is None:
        raise KeyError("角色不存在")
    cleaned = _clean_modules(modules)
    now = time.time()
    await db.execute(
        "DELETE FROM role_modules WHERE role_id=?", (int(role_id),)
    )
    for index, module in enumerate(cleaned):
        await db.execute(
            "INSERT INTO role_modules(role_id,title,content,position,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                int(role_id),
                module["title"],
                module["content"],
                index,
                now,
                now,
            ),
        )
    await db.execute(
        "UPDATE roles SET updated_at=? WHERE id=?", (now, int(role_id))
    )
    return await list_modules(db, role_id)


async def create_role(
    db: Database,
    *,
    name: str,
    bot_name: str = "",
    description: str = "",
    modules: Any = None,
) -> dict[str, Any]:
    clean_name = _clean_name(name)
    clean_bot = _clean_text(bot_name, 32) or clean_name
    clean_desc = _clean_text(description, 300)
    now = time.time()
    try:
        cursor = await db.execute(
            "INSERT INTO roles(name,bot_name,description,created_at,updated_at) "
            "VALUES(?,?,?,?,?)",
            (clean_name, clean_bot, clean_desc, now, now),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("角色名已存在") from exc
    role_id = int(cursor.lastrowid or 0)
    await set_modules(db, role_id, modules)
    role = await get_role(db, role_id)
    assert role is not None
    return role


async def update_role(
    db: Database, role_id: int, **fields: Any
) -> dict[str, Any]:
    role = await get_role(db, role_id)
    if role is None:
        raise KeyError("角色不存在")
    updates: dict[str, Any] = {}
    if "name" in fields and fields["name"] is not None:
        updates["name"] = _clean_name(fields["name"])
    if "bot_name" in fields and fields["bot_name"] is not None:
        updates["bot_name"] = _clean_text(fields["bot_name"], 32) or str(role["name"])
    if "description" in fields and fields["description"] is not None:
        updates["description"] = _clean_text(fields["description"], 300)
    if updates:
        updates["updated_at"] = time.time()
        assignments = ",".join(f"{key}=?" for key in updates)
        try:
            await db.execute(
                f"UPDATE roles SET {assignments} WHERE id=?",
                (*updates.values(), int(role_id)),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("角色名已存在") from exc
    if "modules" in fields and fields["modules"] is not None:
        await set_modules(db, role_id, fields["modules"])
    updated = await get_role(db, role_id)
    assert updated is not None
    return updated


async def user_count(db: Database, role_id: int) -> int:
    row = await db.fetchone(
        "SELECT COUNT(*) AS n FROM users WHERE persona_role_id=?",
        (int(role_id),),
    )
    return int(row["n"]) if row else 0


async def delete_role(db: Database, role_id: int) -> None:
    role = await get_role(db, role_id)
    if role is None:
        raise KeyError("角色不存在")
    count = await user_count(db, role_id)
    if count:
        raise ValueError(f"还有 {count} 个用户使用这个角色，先改派再删除")
    await db.execute(
        "DELETE FROM role_modules WHERE role_id=?", (int(role_id),)
    )
    for table in (
        "role_life_profiles",
        "role_life_places",
        "role_life_courses",
    ):
        await db.execute(f"DELETE FROM {table} WHERE role_id=?", (int(role_id),))
    await db.execute("DELETE FROM roles WHERE id=?", (int(role_id),))


def render_modules(
    modules: list[dict[str, Any]], *, bot_name: str, user_name: str
) -> str:
    parts: list[str] = []
    for module in modules:
        content = str(module.get("content") or "").strip()
        if not content:
            continue
        content = content.replace("{bot_name}", str(bot_name or ""))
        content = content.replace("{user_name}", str(user_name or ""))
        parts.append(content.strip())
    return "\n\n".join(parts)
