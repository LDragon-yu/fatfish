from __future__ import annotations

import asyncio
from datetime import datetime

from raindrops import roles, users
from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database
from raindrops.life import planner, presets, service
from raindrops.llm import MockLLM
from raindrops.plugins import PluginRegistry
from raindrops.tools import ToolExecutor


def test_daily_schedule_progress_footprints_and_context(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        registry = PluginRegistry(db, settings, MockLLM())
        await registry.start()
        try:
            role = await roles.create_role(db, name="北邮研二", bot_name="小雨")
            role_id = int(role["id"])
            await presets.apply_bupt_preset(db, role_id)
            user = await users.create_user(db, "10001", role="owner")
            user_id = int(user["id"])
            await users.update_profile(db, user_id, persona_role_id=role_id)

            tz = settings.tz
            # 周二 15:05（命中北邮周二 14:45-16:25 课题组每周例会）
            tue_meeting = datetime(2026, 12, 1, 15, 5, tzinfo=tz).timestamp()
            snap = await service.get_user_life_snapshot(
                db, settings, user_id, now=tue_meeting, enable_random_sleep=False
            )
            assert "课题组" in snap["status"]["activity"]
            assert snap["status"]["activity_type"] == "meeting"
            assert snap["attention"]["interruptibility"] in {"very_low", "low"}
            # 早饭/上午/午饭均已自动推进为 done 并沉淀足迹
            done_items = [it for it in snap["items"] if it["status"] == "done"]
            assert len(done_items) >= 2
            assert len(snap["logs"]) >= 2

            # 再次同步不产生重复足迹
            log_count_before = len(snap["logs"])
            snap_again = await service.get_user_life_snapshot(
                db, settings, user_id, now=tue_meeting + 120, enable_random_sleep=False
            )
            assert len(snap_again["logs"]) == log_count_before

            # 日常闲聊不硬塞生活块
            builder = ContextBuilder(db, settings)
            builder.plugins = registry
            casual_msgs = await builder.build(
                user_id, "user", user_text="知道啦"
            )
            casual_sys = casual_msgs[0]["content"]
            assert "[此刻状态与注意力]" not in casual_sys
            assert "[今日足迹与日程]" not in casual_sys
            assert "[生活档案锚点]" not in casual_sys

            # 问食堂/在干嘛时按需检索并注入生活块与真实食堂菜品
            messages = await builder.build(
                user_id, "user", user_text="你今天在哪个食堂吃的麻辣香锅？"
            )
            sys_prompt = messages[0]["content"]
            assert "[此刻状态与注意力]" in sys_prompt
            assert "[今日足迹与日程]" in sys_prompt
            assert "[生活档案锚点]" in sys_prompt
            assert "北京邮电大学" in sys_prompt
            assert "麻辣香锅" in sys_prompt
        finally:
            await registry.stop()
            await db.close()

    asyncio.run(scenario())


def test_life_tools_override_and_tool_footprints(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        registry = PluginRegistry(db, settings, MockLLM())
        await registry.start()
        try:
            role = await roles.create_role(db, name="北邮研二", bot_name="小雨")
            await presets.apply_bupt_preset(db, int(role["id"]))
            user = await users.create_user(db, "10001", role="owner")
            user_id = int(user["id"])
            await users.update_profile(db, user_id, persona_role_id=int(role["id"]))

            executor = ToolExecutor(
                db, settings, user_id, plugins=registry
            )
            tz = settings.tz
            now = datetime(2026, 12, 1, 17, 40, tzinfo=tz).timestamp()

            # 1) lookup_life_profile
            res_lookup = await executor.execute(
                "lookup_life_profile", {"query": "楼上楼"}, now=now
            )
            assert res_lookup["ok"] is True
            assert any("北邮凉面" in " ".join(p["items"]) for p in res_lookup["places"])

            # 2) get_daily_schedule (week / today / tomorrow)
            res_week = await executor.execute(
                "get_daily_schedule", {"day": "week"}, now=now
            )
            assert res_week["ok"] is True
            assert len(res_week["courses"]) == len(presets.BUPT_COURSES)

            res_tomorrow = await executor.execute(
                "get_daily_schedule", {"day": "tomorrow"}, now=now
            )
            assert res_tomorrow["ok"] is True
            assert len(res_tomorrow["items"]) > 0

            # 3) update_status 覆盖状态，且有效期内不被自动日程覆盖
            res_status = await executor.execute(
                "update_status",
                {
                    "activity": "去楼上楼吃北邮凉面",
                    "activity_type": "meal",
                    "place_name": "老食堂三层 · 楼上楼餐厅",
                    "detail": "加麻酱加醋再来个鸭馅饼",
                    "duration_minutes": 40,
                },
                now=now,
            )
            assert res_status["ok"] is True
            snap = await service.get_user_life_snapshot(
                db, settings, user_id, now=now + 600
            )
            assert snap["status"]["activity"] == "去楼上楼吃北邮凉面"
            assert snap["status"]["is_override"] == 1

            # 4) update_schedule add / skip
            res_add = await executor.execute(
                "update_schedule",
                {
                    "action": "add",
                    "title": "晚上一起看电影",
                    "start_time": "20:00",
                    "end_time": "22:00",
                    "activity_type": "leisure",
                    "place_name": "学十公寓",
                },
                now=now,
            )
            assert res_add["ok"] is True
            item_id = int(res_add["item"]["id"])
            res_skip = await executor.execute(
                "update_schedule",
                {"action": "skip", "item_id": item_id},
                now=now,
            )
            assert res_skip["ok"] is True
            assert res_skip["item"]["status"] == "skipped"

            # 5) 深夜聊天 on_turn 自动顺延入睡时间
            late_now = datetime(2026, 12, 1, 23, 25, tzinfo=tz).timestamp()
            await planner.ensure_daily_schedule(
                db, settings, user_id, late_now, enable_random_sleep=False, force=True
            )
            await registry.on_turn(user_id, late_now)
            sched_row = await db.fetchone(
                "SELECT planned_bedtime FROM user_daily_schedules WHERE user_id=? AND day_date='2026-12-01'",
                (user_id,),
            )
            assert sched_row is not None
            assert sched_row["planned_bedtime"] != "23:30"
        finally:
            await registry.stop()
            await db.close()

    asyncio.run(scenario())
