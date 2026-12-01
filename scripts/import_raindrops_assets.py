#!/usr/bin/env python3
"""把 Raindrops（AstrBot 版）的人格与长期记忆导入当前项目。

数据来源默认在 ``private/merge/astrbot/``：
- ``memory.json``：fatfish_memory 插件导出的 core / memories / notes
- ``personas/persona_db_default.txt`` / ``persona_db_friend.txt``：AstrBot 里保存的人格
- ``bot_name.txt``：可选，角色名；没有就用 ``--bot-name``

用法：
    python scripts/import_raindrops_assets.py            # 预览
    python scripts/import_raindrops_assets.py --yes      # 执行（自动备份数据库）
    python scripts/import_raindrops_assets.py --yes --replace
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops.config import Settings  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

_TAG_WEIGHT = {"吵架", "感情", "礼物", "家人", "健康", "约定"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit].strip()


def _parse_ts(value: Any, tz) -> tuple[str, float]:
    text = str(value or "").strip()[:10]
    if _DATE.match(text):
        try:
            day = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=tz)
            return text, day.replace(hour=12).timestamp()
        except ValueError:
            pass
    now = datetime.now(tz)
    return now.strftime("%Y-%m-%d"), now.timestamp()


def _render_event(day: str, who: str, text: str) -> str:
    pronoun = {"她": "你", "他": "他", "共同": "你们"}.get(who, "你们")
    body = text
    if who == "她" and body.startswith("她"):
        body = body[1:]
    elif who == "共同" and body.startswith(("他们", "两人")):
        body = body[2:]
    body = body.lstrip("：: ，,")
    return f"{day} · {pronoun}：{body}"


def _memory_tables_ready(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'"
    ).fetchone()
    return row is not None


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def _clear_memories(conn: sqlite3.Connection, user_id: int) -> None:
    if not _memory_tables_ready(conn):
        return
    ids = [
        int(row[0])
        for row in conn.execute(
            "SELECT id FROM memories WHERE user_id=?", (user_id,)
        ).fetchall()
    ]
    if ids:
        placeholders = ",".join("?" for _ in ids)
        conn.execute(
            f"DELETE FROM memories_fts WHERE memory_id IN ({placeholders})",
            ids,
        )
    for table in (
        "memory_keyword_links",
        "memory_edges",
        "memory_evidence",
        "memory_versions",
        "memory_keywords",
    ):
        if _table_exists(conn, table):
            conn.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
    if _table_exists(conn, "memory_layout"):
        conn.execute("DELETE FROM memory_layout WHERE user_id=?", (user_id,))
    conn.execute("DELETE FROM memories WHERE user_id=?", (user_id,))


def _add_memory(
    conn: sqlite3.Connection,
    user_id: int,
    memory_type: str,
    title: str,
    content: str,
    *,
    importance: int,
    ts: float,
    keywords: list[str],
) -> None:
    if not _memory_tables_ready(conn):
        return
    columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(memories)")
    }
    if "decayed_at" not in columns:
        conn.execute("ALTER TABLE memories ADD COLUMN decayed_at REAL")
    now = time.time()
    clean_keywords: list[str] = []
    for keyword in keywords:
        clean = " ".join(str(keyword or "").split()).strip().lower()[:24]
        if clean and clean not in clean_keywords:
            clean_keywords.append(clean)
    cursor = conn.execute(
        "INSERT INTO memories"
        "(user_id,type,title,content,importance,strength,confidence,status,source,"
        "happened_at,created_at,updated_at,decayed_at,meta) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            user_id,
            memory_type,
            title[:80],
            content,
            max(1, min(5, int(importance))),
            min(100.0, 46.0 + importance * 8 + 8),
            0.9,
            "active",
            "import",
            ts,
            now,
            now,
            now,
            "{}",
        ),
    )
    memory_id = int(cursor.lastrowid or 0)
    if not memory_id:
        return
    for keyword in clean_keywords:
        conn.execute(
            "INSERT OR IGNORE INTO memory_keywords"
            "(user_id,keyword,kind,layer,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (user_id, keyword, "theme", 3, now, now),
        )
        row = conn.execute(
            "SELECT id FROM memory_keywords WHERE user_id=? AND keyword=?",
            (user_id, keyword),
        ).fetchone()
        if row is not None:
            conn.execute(
                "INSERT OR IGNORE INTO memory_keyword_links"
                "(user_id,memory_id,keyword_id,weight) VALUES(?,?,?,?)",
                (user_id, memory_id, int(row[0]), 1.0),
            )
    conn.execute(
        "INSERT INTO memories_fts(memory_id,title,content,keywords) VALUES(?,?,?,?)",
        (memory_id, title[:80], content, " ".join(clean_keywords)),
    )


def _qq_from_umo(umo: str) -> str:
    return str(umo or "").rsplit(":", 1)[-1].strip()


def _user_map(conn: sqlite3.Connection) -> dict[str, int]:
    result: dict[str, int] = {}
    for row in conn.execute("SELECT id, platform_id FROM users"):
        result[str(row[1])] = int(row[0])
    return result


def _owner_user(conn: sqlite3.Connection) -> int | None:
    row = conn.execute(
        "SELECT id FROM users WHERE role='owner' ORDER BY id ASC LIMIT 1"
    ).fetchone()
    return int(row[0]) if row else None


def _existing_contents(conn: sqlite3.Connection, user_id: int) -> set[str]:
    return {
        _clean(row[0], 300)
        for row in conn.execute(
            "SELECT content FROM facts WHERE user_id=? AND active=1", (user_id,)
        )
        if row[0]
    }


def _write_persona(
    settings: Settings, user_id: int, source: Path, *, dossier: Path | None, yes: bool
) -> tuple[bool, str]:
    if not source.exists():
        return False, f"missing {source.name}"
    target_dir = settings.data_dir / "users" / str(user_id) / "prompts"
    target = target_dir / "persona.md"
    if not yes:
        return True, f"would write {target}"
    target_dir.mkdir(parents=True, exist_ok=True)
    if target.exists():
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(target, target.with_name(f"persona.md.bak-{stamp}"))
    text = source.read_text(encoding="utf-8").strip() + "\n"
    target.write_text(text, encoding="utf-8")
    try:
        target.chmod(0o600)
    except OSError:
        pass
    if dossier is not None and dossier.exists():
        d = target_dir / "persona_dossier.md"
        shutil.copy2(dossier, d)
        try:
            d.chmod(0o600)
        except OSError:
            pass
    return True, f"wrote {target}"


def _set_notes(conn: sqlite3.Connection, user_id: int, notes: str, now: float) -> None:
    value = json.dumps(notes[:300], ensure_ascii=False)
    conn.execute(
        "INSERT INTO state(user_id,key,value,updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (user_id, "relationship_notes", value, now),
    )


def _set_relationship(
    conn: sqlite3.Connection, user_id: int, relationship: dict[str, float], now: float
) -> None:
    value = json.dumps(relationship, ensure_ascii=False)
    conn.execute(
        "INSERT INTO state(user_id,key,value,updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (user_id, "relationship", value, now),
    )


def _backup(conn: sqlite3.Connection, settings: Settings) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = settings.data_dir / "backup" / f"import-raindrops-{stamp}.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as dest:
        conn.backup(dest)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="导入 Raindrops 的人格与长期记忆")
    parser.add_argument(
        "--memory",
        default=str(ROOT / "private" / "merge" / "astrbot" / "memory.json"),
    )
    parser.add_argument(
        "--personas",
        default=str(ROOT / "private" / "merge" / "astrbot" / "personas"),
    )
    parser.add_argument("--bot-name", default="")
    parser.add_argument("--db", default="")
    parser.add_argument("--yes", action="store_true", help="真正写入")
    parser.add_argument("--replace", action="store_true", help="先清空对应用户的旧 facts/tags")
    parser.add_argument("--no-persona", action="store_true")
    parser.add_argument("--no-memory", action="store_true")
    args = parser.parse_args()

    settings = Settings.load()
    db_path = Path(args.db) if args.db else settings.db_path
    if not db_path.exists():
        print(f"数据库不存在：{db_path}")
        return 1
    memory_path = Path(args.memory)
    personas_dir = Path(args.personas)
    if not args.no_memory and not memory_path.exists():
        print(f"记忆文件不存在：{memory_path}")
        return 1

    bot_name = args.bot_name.strip()
    bot_file = ROOT / "private" / "merge" / "astrbot" / "bot_name.txt"
    if not bot_name and bot_file.exists():
        bot_name = bot_file.read_text(encoding="utf-8").strip()
    if not bot_name:
        bot_name = "Raindrops"

    memory: dict[str, Any] = {}
    if not args.no_memory:
        memory = json.loads(memory_path.read_text(encoding="utf-8"))
        if not isinstance(memory, dict):
            print("记忆文件格式不正确")
            return 1

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    users = _user_map(conn)
    owner_id = _owner_user(conn)
    now = time.time()
    tz = settings.tz

    plan: list[tuple[int, str, dict[str, Any], str]] = []
    for umo, entry in memory.items():
        qq = _qq_from_umo(umo)
        user_id = users.get(qq)
        if user_id is None:
            print(f"跳过未登记 QQ：{qq}")
            continue
        if not isinstance(entry, dict):
            continue
        plan.append((user_id, qq, entry, str(umo)))

    print(f"数据库：{db_path}")
    print(f"角色名：{bot_name}")
    print(f"可导入会话：{len(plan)}")
    for user_id, qq, entry, _ in plan:
        core = entry.get("core") if isinstance(entry.get("core"), list) else []
        memories = entry.get("memories") if isinstance(entry.get("memories"), list) else []
        notes = str(entry.get("notes") or "")
        print(
            f"  user_id={user_id} qq={qq} core={len(core)} "
            f"memories={len(memories)} notes={len(notes)}"
        )

    if not args.yes:
        print("\n这是预览。加 --yes 才会写库、写人格文件。")
        return 0

    backup = _backup(conn, settings)
    print(f"已备份数据库：{backup}")

    created_facts = 0
    for user_id, qq, entry, _ in plan:
        if args.replace:
            conn.execute("DELETE FROM facts WHERE user_id=?", (user_id,))
            conn.execute("DELETE FROM tags WHERE user_id=?", (user_id,))
            _clear_memories(conn, user_id)
        existing = _existing_contents(conn, user_id)
        core = entry.get("core") if isinstance(entry.get("core"), list) else []
        memories = entry.get("memories") if isinstance(entry.get("memories"), list) else []
        notes = _clean(entry.get("notes"), 300)

        for index, text in enumerate(core):
            content = _clean(text, 300)
            if not content or content in existing:
                continue
            conn.execute(
                "INSERT INTO facts(user_id,ts,kind,topic,content,importance,source_message_id,active) "
                "VALUES(?,?,?,?,?,?,?,1)",
                (user_id, now - index, "fact", "", content, 5, None),
            )
            _add_memory(
                conn,
                user_id,
                "semantic",
                content[:28],
                content,
                importance=5,
                ts=now - index,
                keywords=[],
            )
            existing.add(content)
            created_facts += 1

        for item in memories:
            if not isinstance(item, dict):
                continue
            text = _clean(item.get("t"), 200)
            if len(text) < 2:
                continue
            who = str(item.get("who") or "共同").strip()
            if who not in {"他", "她", "共同"}:
                who = "共同"
            day, ts = _parse_ts(item.get("d"), tz)
            tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            tags = [_clean(tag, 12) for tag in tags[:3] if _clean(tag, 12)]
            rendered = _render_event(day, who, text)
            if rendered in existing:
                continue
            importance = 4 if _TAG_WEIGHT.intersection(tags) else 3
            conn.execute(
                "INSERT INTO facts(user_id,ts,kind,topic,content,importance,source_message_id,active) "
                "VALUES(?,?,?,?,?,?,?,1)",
                (user_id, ts, "event", ",".join(tags), rendered, importance, None),
            )
            _add_memory(
                conn,
                user_id,
                "episodic",
                text[:28],
                rendered,
                importance=importance,
                ts=ts,
                keywords=tags,
            )
            existing.add(rendered)
            created_facts += 1

        if notes:
            _set_notes(conn, user_id, notes, now)
        conn.execute("UPDATE users SET bot_name=?, updated_at=? WHERE id=?", (bot_name, now, user_id))

        if user_id == owner_id:            _set_relationship(
                conn,
                user_id,
                {
                    "intimacy": 62,
                    "trust": 70,
                    "familiar": 85,
                    "interest": 88,
                    "reliance": 30,
                    "grudge": 0,
                },
                now,
            )
        else:
            _set_relationship(
                conn,
                user_id,
                {
                    "intimacy": 8,
                    "trust": 32,
                    "familiar": 12,
                    "interest": 55,
                    "reliance": 0,
                    "grudge": 0,
                },
                now,
            )

    if not args.no_persona:
        targets = sorted({uid for uid, _, _, _ in plan} | ({owner_id} if owner_id else set()))
        for user_id in targets:
            source = personas_dir / (
                "persona_db_default.txt" if user_id == owner_id else "persona_db_friend.txt"
            )
            dossier = (
                personas_dir / "persona_dossier.md" if user_id == owner_id else None
            )
            ok, message = _write_persona(
                settings, user_id, source, dossier=dossier, yes=True
            )
            print(
                f"  user_id={user_id} persona: "
                f"{message if ok else '跳过（' + message + '）'}"
            )
        if owner_id is not None:
            conn.execute(
                "UPDATE users SET bot_name=?, updated_at=? WHERE id=?",
                (bot_name, now, owner_id),
            )

    conn.commit()
    conn.close()
    print(f"完成：新增/补入 {created_facts} 条记忆。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
