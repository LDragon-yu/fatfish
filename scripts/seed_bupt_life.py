"""为当前角色安全导入北京邮电大学（西土城校区）真实生活档案与课表，并初始化今日日程。

用法：
  python scripts/seed_bupt_life.py --dry-run
  python scripts/seed_bupt_life.py --yes
  python scripts/seed_bupt_life.py --role-id 1 --overwrite --yes
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops import roles, users  # noqa: E402
from raindrops.config import Settings  # noqa: E402
from raindrops.db import Database  # noqa: E402
from raindrops.life import planner, presets, service  # noqa: E402


async def run(args: argparse.Namespace) -> int:
    settings = Settings.load()
    db_path = Path(settings.db_path)
    if not db_path.exists():
        print(f"数据库不存在：{db_path}")
        return 1

    db = Database(db_path)
    await db.connect()
    try:
        target_role_id = args.role_id
        owner = await users.owner(db)
        if not target_role_id:
            if owner and owner.get("persona_role_id"):
                target_role_id = int(owner["persona_role_id"])
            else:
                all_roles = await roles.list_roles(db)
                if all_roles:
                    target_role_id = int(all_roles[0]["id"])

        if not target_role_id:
            print("未找到任何角色，请先在管理台创建一个角色或指定 --role-id。")
            return 1

        role = await roles.get_role(db, target_role_id)
        if role is None:
            print(f"角色 #{target_role_id} 不存在。")
            return 1

        existing = await service.get_role_life(db, target_role_id)
        print(
            f"目标角色：#{target_role_id}（{role['name']}）"
            f"，现有地点 {len(existing['places'])} 条，现有课程 {len(existing['courses'])} 条。"
        )
        print(
            f"预设：北京邮电大学 · 西土城路校区（地点 {len(presets.BUPT_PLACES)} 条，课程/习惯 {len(presets.BUPT_COURSES)} 条）"
        )
        if not args.yes:
            print("预览模式（未写入）。确认执行请加 --yes。")
            return 0

        backup_dir = settings.data_dir / "backup"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_path = backup_dir / f"pre-bupt-life-{stamp}.db"
        shutil.copy2(db_path, backup_path)
        print(f"已备份数据库到：{backup_path}")

        res = await presets.apply_bupt_preset(
            db, target_role_id, overwrite=bool(args.overwrite)
        )
        print(
            f"已写入北邮生活档案：新增地点 {res['places_inserted']} 条，新增课程 {res['courses_inserted']} 条。"
        )

        if owner is not None:
            await planner.ensure_daily_schedule(
                db, settings, int(owner["id"]), force=bool(args.overwrite)
            )
            snap = await service.get_user_life_snapshot(
                db, settings, int(owner["id"])
            )
            print(
                f"已初始化 owner 今日日程（{snap['day_date']}）："
                f"共 {len(snap['items'])} 项；此刻：{snap['status']['activity']} @ {snap['status']['place_name']}；"
                f"注意力：{snap['attention']['attention_label']}（专注 {snap['attention']['focus']:.0f} / 社交 {snap['attention']['social_bandwidth']:.0f}）"
            )
        return 0
    finally:
        await db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="导入北京邮电大学生活档案预设")
    parser.add_argument("--role-id", type=int, default=0, help="指定角色 ID，默认取 owner 角色")
    parser.add_argument("--overwrite", action="store_true", help="覆盖该角色已有的地点与周课表")
    parser.add_argument("--dry-run", action="store_true", help="仅预览，不写入")
    parser.add_argument("--yes", action="store_true", help="确认执行写入")
    args = parser.parse_args()
    if args.dry_run:
        args.yes = False
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
