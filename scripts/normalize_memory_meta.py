#!/usr/bin/env python3
"""收尾：统一角色提示词、关系近况、记忆关键词里的称呼/代词。

在 deidentify_memory.py 之后运行。只处理两位主角的称呼和代词；
其他人物、事实和聊天原文不改。
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "private" / "raindrops.db"

ALIASES = (
    ("高雨潇", "我"),
    ("余长龙", "对方"),
    ("雨潇", "我"),
)
DOKI_RE = re.compile(r"(?i)doki")


def scrub_names(text: str) -> str:
    value = str(text or "")
    for old, new in ALIASES:
        value = value.replace(old, new)
    return DOKI_RE.sub("我", value)


def first_person(text: str) -> str:
    # 关系近况/复盘是角色的第一人称记录；这里只有两个主角，直接映射。
    value = scrub_names(text)
    value = re.sub(r"(?<!其)他(?!们)", "对方", value)
    value = re.sub(r"她(?!们)", "我", value)
    return value


def update_role_modules(conn: sqlite3.Connection) -> int:
    changed = 0
    for row in conn.execute("SELECT id,title,content FROM role_modules").fetchall():
        mid = int(row["id"])
        content = str(row["content"] or "")
        new = content
        if mid == 92:
            new = re.sub(r"(?m)^他：", "对方：", new)
            new = re.sub(r"(?m)^你：", "我：", new)
            note = "（示例里的“我/对方”是说话人标记；不要再用姓名或“他/她”指代两位主角。）"
            if note not in new:
                new = new.rstrip() + "\n\n" + note
        elif mid in {91, 95}:
            new = new.replace("她", "我")
        if new != content:
            conn.execute(
                "UPDATE role_modules SET content=?, updated_at=? WHERE id=?",
                (new, time.time(), mid),
            )
            changed += 1
    return changed


def update_state(conn: sqlite3.Connection) -> int:
    changed = 0
    for row in conn.execute(
        "SELECT user_id,key,value FROM state "
        "WHERE key IN ('relationship_notes','relationship_prompt')"
    ).fetchall():
        raw = str(row["value"] or "")
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw
        if isinstance(value, str):
            new_value = first_person(value)
        else:
            new_value = value
        new_raw = (
            json.dumps(new_value, ensure_ascii=False)
            if isinstance(new_value, (str, dict, list))
            else str(new_value)
        )
        if new_raw != raw:
            conn.execute(
                "UPDATE state SET value=?, updated_at=? "
                "WHERE user_id=? AND key=?",
                (new_raw, time.time(), int(row["user_id"]), row["key"]),
            )
            changed += 1
    return changed


def update_prompt_reviews(conn: sqlite3.Connection) -> int:
    changed = 0
    for row in conn.execute("SELECT * FROM prompt_reviews").fetchall():
        updates = {}
        for column in (
            "base_notes",
            "proposed_notes",
            "base_content",
            "proposed_content",
            "base_persona",
            "proposed_persona",
            "changes",
            "evidence",
        ):
            raw = str(row[column] or "")
            new = first_person(raw) if raw else raw
            if new != raw:
                updates[column] = new
        if updates:
            assignments = ",".join(f"{key}=?" for key in updates)
            conn.execute(
                f"UPDATE prompt_reviews SET {assignments} WHERE id=?",
                (*updates.values(), int(row["id"])),
            )
            changed += 1
    return changed


def update_keywords(conn: sqlite3.Connection) -> int:
    changed = 0
    rows = conn.execute(
        "SELECT id,user_id,keyword FROM memory_keywords"
    ).fetchall()
    for row in rows:
        old = str(row["keyword"] or "")
        new = scrub_names(old)
        if new == old:
            continue
        existing = conn.execute(
            "SELECT id FROM memory_keywords WHERE user_id=? AND keyword=?",
            (int(row["user_id"]), new),
        ).fetchone()
        if existing is None:
            conn.execute(
                "UPDATE memory_keywords SET keyword=?, updated_at=? WHERE id=?",
                (new, time.time(), int(row["id"])),
            )
        else:
            conn.execute(
                "INSERT OR IGNORE INTO memory_keyword_links"
                "(user_id,memory_id,keyword_id,weight) "
                "SELECT user_id,memory_id,?,weight FROM memory_keyword_links "
                "WHERE keyword_id=?",
                (int(existing["id"]), int(row["id"])),
            )
            conn.execute(
                "DELETE FROM memory_keyword_links WHERE keyword_id=?",
                (int(row["id"]),),
            )
            conn.execute(
                "DELETE FROM memory_keywords WHERE id=?",
                (int(row["id"]),),
            )
        changed += 1
    return changed


def update_edge_notes(conn: sqlite3.Connection) -> int:
    changed = 0
    for row in conn.execute("SELECT id,note FROM memory_edges"):
        raw = str(row["note"] or "")
        new = scrub_names(raw)
        if new != raw:
            conn.execute(
                "UPDATE memory_edges SET note=? WHERE id=?",
                (new, int(row["id"])),
            )
            changed += 1
    return changed


def set_address_prompts(conn: sqlite3.Connection) -> int:
    """把两位主角的称呼只放进每用户提示词，不写回记忆。"""
    rows = conn.execute(
        "SELECT id,platform_id FROM users WHERE status='active'"
    ).fetchall()
    changed = 0
    for row in rows:
        user_id = int(row["id"])
        platform_id = str(row["platform_id"] or "")
        if platform_id == "1253206845":
            text = (
                "你是 Doki，本名高雨潇；对方叫余长龙。"
                "自己常见的称呼：Doki、高雨潇、雨潇、高老师、小高老师；"
                "对方常见的称呼：余长龙、余老师、余博士、余教授、学长、龙哥。"
                "记忆里统一用“我/对方”，这些称呼只在这里出现。"
            )
        else:
            text = (
                "你是 Doki，本名高雨潇。记忆里统一用“我/对方”；"
                "对方的称呼按最近聊天自然来，不要套用别人的姓名或昵称。"
            )
        conn.execute(
            "INSERT INTO state(user_id,key,value,updated_at) "
            "VALUES(?,?,?,?) ON CONFLICT(user_id,key) DO UPDATE SET "
            "value=excluded.value, updated_at=excluded.updated_at",
            (
                user_id,
                "address_prompt",
                json.dumps(text, ensure_ascii=False),
                time.time(),
            ),
        )
        changed += 1
    return changed


def set_boundary_prompts(conn: sqlite3.Connection) -> int:
    """把已经说好的相处边界放回提示词，避免把忙时安静当成冷落。"""
    rows = conn.execute(
        "SELECT id,platform_id FROM users WHERE status='active'"
    ).fetchall()
    changed = 0
    for row in rows:
        if str(row["platform_id"] or "") != "1253206845":
            continue
        text = (
            "对方忙工作/标书时说过“各自忙”“别回我了”“快去吧”。"
            "不要每条消息都回，不要用待触发反复检查对方回没回，"
            "也不要把暂时安静理解成被冷落；等对方有具体新事或主动回来再聊。"
        )
        conn.execute(
            "INSERT INTO state(user_id,key,value,updated_at) "
            "VALUES(?,?,?,?) ON CONFLICT(user_id,key) DO UPDATE SET "
            "value=excluded.value, updated_at=excluded.updated_at",
            (
                int(row["id"]),
                "boundary_prompt",
                json.dumps(text, ensure_ascii=False),
                time.time(),
            ),
        )
        changed += 1
    return changed


def rebuild_memory_fts(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM memories_fts")
    conn.execute(
        "INSERT INTO memories_fts(memory_id,title,content,keywords) "
        "SELECT m.id,m.title,m.content,"
        "COALESCE(GROUP_CONCAT(k.keyword,' '),'') "
        "FROM memories m "
        "LEFT JOIN memory_keyword_links l ON l.memory_id=m.id "
        "LEFT JOIN memory_keywords k ON k.id=l.keyword_id "
        "GROUP BY m.id"
    )


def main() -> int:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        modules = update_role_modules(conn)
        states = update_state(conn)
        reviews = update_prompt_reviews(conn)
        keywords = update_keywords(conn)
        edges = update_edge_notes(conn)
        addresses = set_address_prompts(conn)
        boundaries = set_boundary_prompts(conn)
        rebuild_memory_fts(conn)
        conn.commit()
        print(
            f"role_modules={modules} state={states} "
            f"prompt_reviews={reviews} keywords={keywords} "
            f"edges={edges} address_prompts={addresses} "
            f"boundary_prompts={boundaries} fts=rebuilt"
        )
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
