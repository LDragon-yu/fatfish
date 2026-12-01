#!/usr/bin/env python3
"""把重建 staging 库里的聊天/记忆表合并进生产库，保留用户、角色、音色和设置。"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

TABLES = (
    "messages",
    "memories",
    "memory_keywords",
    "memory_keyword_links",
    "memory_edges",
    "memory_evidence",
    "memory_versions",
    "memory_layout",
)


def columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f"PRAGMA {schema}.table_info({table})")]


def count(conn: sqlite3.Connection, schema: str, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {schema}.{table}").fetchone()[0])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default=str(Path(__file__).resolve().parent.parent / "private" / "archive" / "rebuild.db"))
    parser.add_argument("--target", default=str(Path(__file__).resolve().parent.parent / "private" / "raindrops.db"))
    parser.add_argument("--user-id", type=int, default=1)
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()
    source = Path(args.source)
    target = Path(args.target)
    if not source.is_file():
        raise SystemExit(f"source 不存在：{source}")
    if not target.is_file():
        raise SystemExit(f"target 不存在：{target}")
    if not args.yes:
        print("这是预览；加 --yes 才会把聊天/记忆表合并进生产库。")
        print(f"source: {source}")
        print(f"target: {target}")
        return 0
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = target.parent / "backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"raindrops-pre-memory-rebuild-{stamp}.db"
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    try:
        with sqlite3.connect(backup) as bak:
            dst.backup(bak)
        dst.execute("ATTACH DATABASE ? AS staging", (str(source),))
        dst.execute("BEGIN")
        for table in TABLES:
            dst.execute(f"DELETE FROM main.{table}")
        dst.execute("DELETE FROM main.memories_fts")
        dst.execute("DELETE FROM main.messages")
        for table in TABLES:
            shared = [
                name
                for name in columns(dst, "main", table)
                if name in columns(dst, "staging", table)
            ]
            cols = ",".join(shared)
            dst.execute(
                f"INSERT INTO main.{table} ({cols}) "
                f"SELECT {cols} FROM staging.{table}"
            )
        dst.execute(
            "INSERT INTO main.memories_fts(memory_id,title,content,keywords) "
            "SELECT memory_id,title,content,keywords FROM staging.memories_fts"
        )
        row = dst.execute(
            "SELECT value FROM staging.state WHERE user_id=? AND key='relationship_notes'",
            (int(args.user_id),),
        ).fetchone()
        if row is not None:
            dst.execute(
                "INSERT OR REPLACE INTO main.state(user_id,key,value,updated_at) "
                "VALUES(?,?,?,?)",
                (int(args.user_id), "relationship_notes", str(row[0]), time.time()),
            )
        dst.commit()
        dst.execute("DETACH DATABASE staging")
        print("merged", {table: count(dst, "main", table) for table in TABLES})
        print("messages_fts", count(dst, "main", "messages_fts"))
        print("memories_fts", count(dst, "main", "memories_fts"))
        print("backup", backup)
        return 0
    except Exception:
        dst.rollback()
        raise
    finally:
        src.close()
        dst.close()


if __name__ == "__main__":
    raise SystemExit(main())
