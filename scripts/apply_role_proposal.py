#!/usr/bin/env python3
"""从重建提案 JSON 应用角色模块和 character 基线（用于人工确认后的候选）。"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops import roles, state  # noqa: E402
from raindrops.character import mood, service, virtue  # noqa: E402
from raindrops.db import Database  # noqa: E402


async def main_async(args) -> int:
    payload = json.loads(Path(args.proposal).read_text(encoding="utf-8"))
    proposal = payload.get("proposal") or {}
    modules = proposal.get("modules") or []
    if not isinstance(modules, list) or not modules:
        raise SystemExit("提案没有 modules")
    db = Database(Path(args.db))
    await db.connect()
    try:
        backup_dir = ROOT / "private" / "backup"
        backup_dir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        backup = backup_dir / f"role-apply-{args.role_id}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        old_modules = await roles.list_modules(db, int(args.role_id))
        old_state = {}
        for key in (
            "character.virtue",
            "character.mood",
            "character.mbti",
            "character.tarot",
            "relationship",
            "relationship_notes",
        ):
            row = await db.fetchone(
                "SELECT value FROM state WHERE user_id=? AND key=?",
                (int(args.user_id), key),
            )
            old_state[key] = row["value"] if row else None
        backup.write_text(
            json.dumps(
                {"modules": old_modules, "character_state": old_state},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        try:
            os.chmod(backup, 0o600)
        except OSError:
            pass
        if not args.apply:
            print(json.dumps({"modules": len(modules), "backup": str(backup)}, ensure_ascii=False))
            print("预览；加 --apply 才写入。")
            return 0
        await roles.set_modules(db, int(args.role_id), modules)
        virtue_state = virtue.default_state(now)
        virtue_state["axes"] = {
            str(key): max(-10, min(10, int(value)))
            for key, value in (proposal.get("virtue") or {}).items()
            if key in virtue_state["axes"]
        }
        virtue_state["updated_at"] = now
        virtue_state["decay_at"] = now
        virtue_state["last_reason"] = "归档重建"
        mood_state = mood.default_state(now)
        mood_state["tier"] = max(0, min(6, int(proposal.get("mood_tier", 3))))
        mood_state["cause"] = "归档重建后的稳定基线"
        mood_state["since_at"] = now
        mood_state["updated_at"] = now
        relationship = state.default_relationship()
        for key, value in (proposal.get("relationship") or {}).items():
            if key in relationship:
                relationship[key] = max(0.0, min(100.0, float(value)))
        await db.set_state(int(args.user_id), "character.virtue", virtue_state)
        await db.set_state(int(args.user_id), "character.mood", mood_state)
        await db.set_state(int(args.user_id), "relationship", relationship)
        notes = str(proposal.get("relationship_notes") or "").strip()
        if notes:
            await db.set_state(int(args.user_id), "relationship_notes", notes[:300])
        await service.load_snapshot(db, int(args.user_id), now=now)
        await service.record_event(
            db,
            int(args.user_id),
            "role_rebuild",
            source="archive",
            summary="应用角色提示词候选与人格/关系基线",
            meta={"role_id": int(args.role_id), "modules": len(modules)},
            ts=now,
        )
        print(json.dumps({"ok": True, "modules": len(modules), "backup": str(backup)}, ensure_ascii=False))
        return 0
    finally:
        await db.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--proposal", required=True)
    parser.add_argument("--db", default=str(ROOT / "private" / "raindrops.db"))
    parser.add_argument("--role-id", type=int, default=1)
    parser.add_argument("--user-id", type=int, default=1)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
