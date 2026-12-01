from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops import prompts, roles, users
from raindrops.config import Settings
from raindrops.db import Database


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="把 owner 现有提示词迁移成模块化角色，并分配给 owner"
    )
    parser.add_argument("--name", default="doki")
    parser.add_argument("--bot-name", default="doki")
    parser.add_argument("--yes", action="store_true", help="真的写库")
    args = parser.parse_args()

    settings = Settings.load()
    db = Database(settings.db_path)
    await db.connect()
    try:
        owner = await users.owner(db)
        if owner is None:
            raise SystemExit("找不到 active owner 用户")
        owner_id = int(owner["id"])
        existing = await roles.get_role_by_name(db, args.name)
        if existing is not None:
            print(
                f"角色已存在：{existing['name']} id={existing['id']} "
                f"模块={existing.get('module_count', 0)}"
            )
            if owner.get("persona_role_id") != existing["id"]:
                print(f"owner {owner_id} 当前未分配该角色。")
                if args.yes:
                    await users.update_profile(
                        db,
                        owner_id,
                        persona_role_id=int(existing["id"]),
                    )
                    print("已把该角色分配给 owner。")
            return

        persona = prompts.read_prompt(
            settings, "persona", owner_id
        ).strip()
        principles = prompts.read_prompt(
            settings, "principles", owner_id
        ).strip()
        persona = persona.replace("高雨潇", args.bot_name)
        principles = principles.replace("高雨潇", args.bot_name)
        modules = [
            {"title": "人设", "content": persona},
            {"title": "行为原则", "content": principles},
        ]
        print(
            f"准备创建角色 {args.name}（显示名 {args.bot_name}），"
            f"模块 {len(modules)} 个，分配给 owner {owner_id}"
        )
        if not args.yes:
            print("这是预览；确认后加 --yes 执行。")
            return
        role = await roles.create_role(
            db,
            name=args.name,
            bot_name=args.bot_name,
            description="从 owner 原提示词迁移",
            modules=modules,
        )
        await users.update_profile(
            db,
            owner_id,
            persona_role_id=int(role["id"]),
            bot_name="",
        )
        print(
            f"已创建角色 id={role['id']}，模块 {role.get('module_count', 0)} 个，"
            "并分配给 owner。"
        )
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
