from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops.config import Settings
from raindrops.db import Database

# 旧版情绪/关系 tick 与新人格数值；关系表不在这里，保留给后续导入。
STATE_KEYS = (
    "mood",
    "last_tick",
    "character.virtue",
    "character.mood",
    "character.mbti",
    "character.tarot",
)


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="清空旧情绪/新人格数值与行为账本；关系、记忆和聊天记录保留。"
    )
    parser.add_argument("--yes", action="store_true", help="真正执行；不加只预览")
    args = parser.parse_args()

    settings = Settings.load()
    db = Database(settings.db_path)
    await db.connect()
    try:
        placeholders = ",".join("?" for _ in STATE_KEYS)
        rows = await db.fetchall(
            f"SELECT user_id, key FROM state WHERE key IN ({placeholders})",
            STATE_KEYS,
        )
        per_key = Counter(str(row["key"]) for row in rows)
        event_row = await db.fetchone(
            "SELECT COUNT(*) AS n FROM character_events"
        )
        events = int(event_row["n"]) if event_row else 0
        print(f"数据库：{settings.db_path}")
        print(f"将清理 state 行：{len(rows)} 条")
        for key in STATE_KEYS:
            print(f"  {key}: {per_key.get(key, 0)}")
        print(f"将清理行为账本：{events} 条")
        print("保留：关系数值、长期记忆、标签、话题、待触发、聊天记录。")
        if not args.yes:
            print("预览模式；加 --yes 执行。")
            return 0
        async with db.transaction() as conn:
            await conn.execute(
                f"DELETE FROM state WHERE key IN ({placeholders})",
                STATE_KEYS,
            )
            await conn.execute("DELETE FROM character_events")
        print("已清理。")
        return 0
    finally:
        await db.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
