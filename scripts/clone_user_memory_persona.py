#!/usr/bin/env python3
"""把某个用户的长期记忆、人格和关系数值克隆给另一个用户。

用法：
    python scripts/clone_user_memory_persona.py --from-user 1 --to-user 5          # 预览
    python scripts/clone_user_memory_persona.py --from-user 1 --to-user 5 --yes    # 备份并写入
    python scripts/clone_user_memory_persona.py --from-user 1 --to-user 5 --yes --state-only

克隆范围：
- memories / memory_keywords / memory_keyword_links / memory_edges /
  memory_evidence / memory_versions / memory_layout；
- state 里的 character.virtue / character.mood / character.mbti / character.tarot
  和 relationship（亲密/信任等数值）。

不会克隆：称呼/边界提示词、聊天记录、行为账本、学习笔记、标签话题。
目标用户已有记忆时默认拒绝；确认覆盖需加 --replace。
--state-only 只覆盖人格和关系数值，不动记忆。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops.config import Settings  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

STATE_KEYS = (
    "character.virtue",
    "character.mood",
    "character.mbti",
    "character.tarot",
    "relationship",
)

MEMORY_TABLES = (
    "memories",
    "memory_keywords",
    "memory_keyword_links",
    "memory_edges",
    "memory_evidence",
    "memory_versions",
    "memory_layout",
)


def _counts(conn: sqlite3.Connection, user_id: int) -> dict[str, int]:
    result: dict[str, int] = {}
    for table in MEMORY_TABLES:
        result[table] = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE user_id=?", (user_id,)
        ).fetchone()[0]
    result["state_keys"] = conn.execute(
        "SELECT COUNT(*) FROM state WHERE user_id=? AND key IN "
        f"({','.join('?' for _ in STATE_KEYS)})",
        (user_id, *STATE_KEYS),
    ).fetchone()[0]
    return result


def _user_row(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT id, platform_id, role, status FROM users WHERE id=?", (user_id,)
    ).fetchone()


def _backup(conn: sqlite3.Connection, data_dir: Path, source: int, target: int) -> Path:
    folder = data_dir / "backup"
    folder.mkdir(parents=True, exist_ok=True)
    name = (
        f"clone-user{source}-to-user{target}-"
        f"{time.strftime('%Y%m%d-%H%M%S')}.db"
    )
    path = folder / name
    dest = sqlite3.connect(path)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    return path


def _clear_target(conn: sqlite3.Connection, target: int) -> None:
    for table in MEMORY_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE user_id=?", (target,))


def _clone_memories(conn: sqlite3.Connection, source: int, target: int) -> dict[str, int]:
    conn.row_factory = sqlite3.Row
    memory_map: dict[int, int] = {}
    added = {table: 0 for table in MEMORY_TABLES}

    rows = conn.execute(
        "SELECT * FROM memories WHERE user_id=? ORDER BY id", (source,)
    ).fetchall()
    for row in rows:
        cur = conn.execute(
            "INSERT INTO memories("
            "user_id,type,title,content,importance,strength,confidence,status,"
            "source,source_message_id,happened_at,created_at,updated_at,"
            "last_activated_at,activation_count,legacy_fact_id,meta,decayed_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                target,
                row["type"],
                row["title"],
                row["content"],
                row["importance"],
                row["strength"],
                row["confidence"],
                row["status"],
                row["source"],
                None,
                row["happened_at"],
                row["created_at"],
                row["updated_at"],
                row["last_activated_at"],
                row["activation_count"],
                None,
                row["meta"],
                row["decayed_at"],
            ),
        )
        memory_map[int(row["id"])] = int(cur.lastrowid)
        added["memories"] += 1

    keyword_map: dict[int, int] = {}
    for row in conn.execute(
        "SELECT * FROM memory_keywords WHERE user_id=? ORDER BY id", (source,)
    ).fetchall():
        existing = conn.execute(
            "SELECT id FROM memory_keywords WHERE user_id=? AND keyword=?",
            (target, row["keyword"]),
        ).fetchone()
        if existing is not None:
            keyword_map[int(row["id"])] = int(existing["id"])
            continue
        cur = conn.execute(
            "INSERT INTO memory_keywords(user_id,keyword,kind,layer,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?)",
            (
                target,
                row["keyword"],
                row["kind"],
                row["layer"],
                row["created_at"],
                row["updated_at"],
            ),
        )
        keyword_map[int(row["id"])] = int(cur.lastrowid)
        added["memory_keywords"] += 1

    for row in conn.execute(
        "SELECT * FROM memory_keyword_links WHERE user_id=?", (source,)
    ).fetchall():
        new_memory = memory_map.get(int(row["memory_id"]))
        new_keyword = keyword_map.get(int(row["keyword_id"]))
        if new_memory is None or new_keyword is None:
            continue
        cur = conn.execute(
            "INSERT OR IGNORE INTO memory_keyword_links"
            "(user_id,memory_id,keyword_id,weight) VALUES(?,?,?,?)",
            (target, new_memory, new_keyword, row["weight"]),
        )
        added["memory_keyword_links"] += int(cur.rowcount or 0)

    for row in conn.execute(
        "SELECT * FROM memory_edges WHERE user_id=?", (source,)
    ).fetchall():
        new_source = memory_map.get(int(row["source_id"]))
        new_target = memory_map.get(int(row["target_id"]))
        if new_source is None or new_target is None:
            continue
        cur = conn.execute(
            "INSERT OR IGNORE INTO memory_edges"
            "(user_id,source_id,target_id,kind,weight,note,created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                target,
                new_source,
                new_target,
                row["kind"],
                row["weight"],
                row["note"],
                row["created_at"],
            ),
        )
        added["memory_edges"] += int(cur.rowcount or 0)

    for row in conn.execute(
        "SELECT * FROM memory_evidence WHERE user_id=?", (source,)
    ).fetchall():
        new_memory = memory_map.get(int(row["memory_id"]))
        if new_memory is None:
            continue
        cur = conn.execute(
            "INSERT INTO memory_evidence"
            "(user_id,memory_id,message_id,role,quote,ts,created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                target,
                new_memory,
                None,
                row["role"],
                row["quote"],
                row["ts"],
                row["created_at"],
            ),
        )
        added["memory_evidence"] += int(cur.rowcount or 0)

    for row in conn.execute(
        "SELECT * FROM memory_versions WHERE user_id=?", (source,)
    ).fetchall():
        new_memory = memory_map.get(int(row["memory_id"]))
        if new_memory is None:
            continue
        cur = conn.execute(
            "INSERT INTO memory_versions("
            "user_id,memory_id,ts,reason,old_type,old_title,old_content,"
            "old_importance,old_confidence,old_status,new_content,meta"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                target,
                new_memory,
                row["ts"],
                row["reason"],
                row["old_type"],
                row["old_title"],
                row["old_content"],
                row["old_importance"],
                row["old_confidence"],
                row["old_status"],
                row["new_content"],
                row["meta"],
            ),
        )
        added["memory_versions"] += int(cur.rowcount or 0)

    for row in conn.execute(
        "SELECT * FROM memory_layout WHERE user_id=?", (source,)
    ).fetchall():
        node = str(row["node_id"])
        if node.startswith("memory:"):
            old_id = node.split(":", 1)[1]
            try:
                new_id = memory_map.get(int(old_id))
            except ValueError:
                new_id = None
            if new_id is not None:
                node = f"memory:{new_id}"
        cur = conn.execute(
            "INSERT OR REPLACE INTO memory_layout"
            "(user_id,node_id,x,y,z,updated_at) VALUES(?,?,?,?,?,?)",
            (
                target,
                node,
                row["x"],
                row["y"],
                row["z"],
                row["updated_at"],
            ),
        )
        added["memory_layout"] += int(cur.rowcount or 0)

    return added


def _clone_state(conn: sqlite3.Connection, source: int, target: int) -> int:
    copied = 0
    for key in STATE_KEYS:
        row = conn.execute(
            "SELECT value, updated_at FROM state WHERE user_id=? AND key=?",
            (source, key),
        ).fetchone()
        if row is None:
            continue
        conn.execute(
            "INSERT OR REPLACE INTO state(user_id,key,value,updated_at)"
            " VALUES(?,?,?,?)",
            (target, key, row["value"], row["updated_at"]),
        )
        copied += 1
    return copied


def main() -> int:
    parser = argparse.ArgumentParser(
        description="克隆用户的长期记忆和人格状态给另一个用户"
    )
    parser.add_argument("--from-user", type=int, required=True, help="来源用户 id")
    parser.add_argument("--to-user", type=int, required=True, help="目标用户 id")
    parser.add_argument("--yes", action="store_true", help="真正写入（默认只预览）")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="目标已有记忆时先清空目标记忆再克隆",
    )
    parser.add_argument(
        "--state-only",
        action="store_true",
        help="只克隆人格和关系数值，不复制记忆",
    )
    args = parser.parse_args()

    settings = Settings.load()
    if not settings.db_path.exists():
        print(f"数据库不存在：{settings.db_path}")
        return 1
    if args.from_user == args.to_user:
        print("来源和目标不能是同一个用户")
        return 1

    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        source = _user_row(conn, args.from_user)
        target = _user_row(conn, args.to_user)
        if source is None or target is None:
            print("用户不存在，先确认 id：")
            for row in conn.execute(
                "SELECT id, platform_id, role, status FROM users ORDER BY id"
            ):
                print(
                    f"  id={row['id']} QQ={row['platform_id']} "
                    f"role={row['role']} status={row['status']}"
                )
            return 1

        source_counts = _counts(conn, args.from_user)
        target_counts = _counts(conn, args.to_user)
        print(
            f"来源 user={source['id']} QQ={source['platform_id']} "
            f"({source['role']} / {source['status']})"
        )
        print(
            f"目标 user={target['id']} QQ={target['platform_id']} "
            f"({target['role']} / {target['status']})"
        )
        for table, count in source_counts.items():
            print(f"  来源 {table}: {count}")
        for table, count in target_counts.items():
            if count:
                print(f"  目标已有 {table}: {count}")

        if args.state_only:
            if not args.yes:
                print(
                    "\n预览（仅状态）：将覆盖目标的人格和关系数值，"
                    f"共 {len(STATE_KEYS)} 项。确认后加 --yes。"
                )
                return 0
            backup = _backup(conn, settings.data_dir, args.from_user, args.to_user)
            print(f"\n已备份数据库：{backup}")
            with conn:
                copied_state = _clone_state(conn, args.from_user, args.to_user)
            print(f"\n状态克隆完成：{copied_state}/{len(STATE_KEYS)} 项")
            return 0

        if not args.yes:
            print(
                "\n预览完成，未写入。确认后加 --yes；"
                "目标已有记忆时还需要 --replace。"
            )
            return 0

        if target_counts["memories"] and not args.replace:
            print(
                "\n目标用户已经有记忆。确认要替换请加 --replace，"
                "脚本会先清空目标的记忆图再克隆。"
            )
            return 1

        backup = _backup(conn, settings.data_dir, args.from_user, args.to_user)
        print(f"\n已备份数据库：{backup}")

        with conn:
            if args.replace:
                _clear_target(conn, args.to_user)
            added = _clone_memories(conn, args.from_user, args.to_user)
            copied_state = _clone_state(conn, args.from_user, args.to_user)

        print("\n克隆完成：")
        for table, count in added.items():
            print(f"  {table}: +{count}")
        print(f"  人格状态: {copied_state}/{len(STATE_KEYS)} 项")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
