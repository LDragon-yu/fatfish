from __future__ import annotations

import asyncio

from raindrops import roles, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.life import presets, service


def test_bupt_preset_idempotent_and_search(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            role = await roles.create_role(db, name="北邮研二", bot_name="小邮")
            role_id = int(role["id"])

            first = await presets.apply_bupt_preset(db, role_id, overwrite=False)
            assert first["places_inserted"] == len(presets.BUPT_PLACES)
            assert first["courses_inserted"] == len(presets.BUPT_COURSES)

            # 幂等再次导入不重复插入
            second = await presets.apply_bupt_preset(db, role_id, overwrite=False)
            assert second["places_inserted"] == 0
            assert second["courses_inserted"] == 0

            life = await service.get_role_life(db, role_id)
            assert life["profile"]["school_name"] == "北京邮电大学"
            assert "西土城" in life["profile"]["campus"]
            assert len(life["places"]) == len(presets.BUPT_PLACES)
            assert len(life["courses"]) == len(presets.BUPT_COURSES)

            # 精准检索食堂与招牌菜
            hotpot = await service.search_places(db, role_id, query="麻辣香锅")
            assert hotpot and "清真" in hotpot[0]["name"]

            noodle = await service.search_places(db, role_id, query="北邮凉面")
            assert noodle and "楼上楼" in noodle[0]["name"]

            lib = await service.search_places(db, role_id, query="OSI")
            assert lib and "图书馆" in lib[0]["name"]

            # CRUD
            added = await service.add_role_place(
                db,
                role_id,
                {
                    "category": "cafe",
                    "name": "测试独立咖啡馆",
                    "items": ["澳白", "拿铁"],
                    "tags": "安静,插座",
                },
            )
            assert added["name"] == "测试独立咖啡馆"
            updated = await service.update_role_place(
                db, role_id, int(added["id"]), {"notes": "手冲不错"}
            )
            assert updated["notes"] == "手冲不错"
            await service.delete_role_place(db, role_id, int(added["id"]))

            course = await service.add_role_course(
                db,
                role_id,
                {
                    "kind": "course",
                    "name": "测试密码学前沿",
                    "weekday": 4,
                    "start_time": "14:45",
                    "end_time": "16:25",
                    "location": "教三楼 101",
                },
            )
            assert course["name"] == "测试密码学前沿"
            await service.delete_role_course(db, role_id, int(course["id"]))
        finally:
            await db.close()

    asyncio.run(scenario())


def test_role_shared_static_vs_user_isolated_life_and_cleanup(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            role = await roles.create_role(db, name="共用角色", bot_name="小雨")
            role_id = int(role["id"])
            await presets.apply_bupt_preset(db, role_id)

            u1 = await users.create_user(db, "10001", role="owner")
            u2 = await users.create_user(db, "10002", role="user")
            await users.update_profile(db, int(u1["id"]), persona_role_id=role_id)
            await users.update_profile(db, int(u2["id"]), persona_role_id=role_id)

            # 两名用户共享同一份北邮静态档案，但各自状态独立
            s1 = await service.set_user_status(
                db,
                settings,
                int(u1["id"]),
                activity="在新四吃麻辣香锅",
                activity_type="meal",
                place_name="综合食堂（新食堂）四层 · 清真餐厅",
            )
            s2 = await service.set_user_status(
                db,
                settings,
                int(u2["id"]),
                activity="在图书馆读论文",
                activity_type="study",
                place_name="西土城校区图书馆",
            )
            assert s1["profile_summary"]["school_name"] == "北京邮电大学"
            assert s2["profile_summary"]["school_name"] == "北京邮电大学"
            assert s1["status"]["activity"] == "在新四吃麻辣香锅"
            assert s2["status"]["activity"] == "在图书馆读论文"

            # 删除非 owner 用户会清理其全部生活表，不影响角色档案与 u1
            deleted = await users.delete_user_data(db, settings, int(u2["id"]))
            assert deleted["counts"]["user_life_status"] == 1
            assert (
                await db.fetchone(
                    "SELECT * FROM user_life_status WHERE user_id=?",
                    (int(u2["id"]),),
                )
                is None
            )
            assert (
                await db.fetchone(
                    "SELECT * FROM user_life_status WHERE user_id=?",
                    (int(u1["id"]),),
                )
                is not None
            )

            # 解绑 u1 后删除角色，级联清理角色生活档案
            await users.update_profile(db, int(u1["id"]), persona_role_id=0)
            await roles.delete_role(db, role_id)
            assert (
                await db.fetchone(
                    "SELECT * FROM role_life_profiles WHERE role_id=?",
                    (role_id,),
                )
                is None
            )
            assert (
                await db.fetchall(
                    "SELECT * FROM role_life_places WHERE role_id=?",
                    (role_id,),
                )
                == []
            )
        finally:
            await db.close()

    asyncio.run(scenario())
