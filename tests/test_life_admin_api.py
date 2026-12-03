from __future__ import annotations

import asyncio

import httpx

from raindrops import roles, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.llm import MockLLM
from raindrops.plugins import PluginRegistry
from raindrops.runtime import runtime
from raindrops.web import app

ADMIN_HEADERS = {"X-Raindrops-Admin": "1"}


def test_life_admin_api_and_refactored_webui(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        registry = PluginRegistry(db, settings, MockLLM())
        await registry.start()

        old_settings = runtime.settings
        old_db = runtime.db
        old_plugins = runtime.plugins
        old_life = getattr(runtime, "life", None)
        runtime.settings = settings
        runtime.db = db
        runtime.plugins = registry
        runtime.life = registry.get("life")

        try:
            role = await roles.create_role(db, name="北邮研二", bot_name="小雨")
            role_id = int(role["id"])
            owner = await users.create_user(db, "10001", display_name="主人", role="owner")
            user_id = int(owner["id"])
            await users.update_profile(db, user_id, persona_role_id=role_id)

            transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1:8080"
            ) as client:
                # 1) 重构后的前端入口与模块化静态资源全部可达
                idx = await client.get("/")
                assert idx.status_code == 200
                assert "globalUserSelect" in idx.text
                assert "#/life" in idx.text
                assert "/static/js/main.js" in idx.text

                for asset in (
                    "/static/css/tokens.css",
                    "/static/css/layout.css",
                    "/static/css/components.css",
                    "/static/css/pages.css",
                    "/static/js/main.js",
                    "/static/js/store.js",
                    "/static/js/pages/chat.js",
                    "/static/js/pages/life.js",
                    "/static/js/pages/mind.js",
                    "/static/js/pages/roles.js",
                ):
                    resp = await client.get(asset)
                    assert resp.status_code == 200, asset

                # 2) 插件列表包含 life
                plugins_resp = await client.get("/api/admin/plugins")
                assert plugins_resp.status_code == 200
                plugin_ids = {item["id"] for item in plugins_resp.json()["items"]}
                assert "life" in plugin_ids

                # 3) 导入北邮预设 + 读写角色地点与周课表
                preset_resp = await client.post(
                    f"/api/admin/roles/{role_id}/life/preset/bupt",
                    json={"overwrite": False},
                    headers=ADMIN_HEADERS,
                )
                assert preset_resp.status_code == 200
                body = preset_resp.json()
                assert body["ok"] is True
                assert body["life"]["profile"]["school_name"] == "北京邮电大学"
                assert len(body["life"]["places"]) >= 15
                assert len(body["life"]["courses"]) >= 5

                place_resp = await client.post(
                    f"/api/admin/roles/{role_id}/life/places",
                    json={
                        "category": "cafe",
                        "name": "测试咖啡馆",
                        "items": ["生椰拿铁", "美式"],
                    },
                    headers=ADMIN_HEADERS,
                )
                assert place_resp.status_code == 200
                place_id = place_resp.json()["place"]["id"]
                assert (
                    await client.delete(
                        f"/api/admin/roles/{role_id}/life/places/{place_id}",
                        headers=ADMIN_HEADERS,
                    )
                ).status_code == 200

                # 4) 用户实时状态、注意力、日程项 CRUD 与足迹
                ulife = await client.get(f"/api/admin/users/{user_id}/life")
                assert ulife.status_code == 200
                ujson = ulife.json()
                assert ujson["profile_summary"]["school_name"] == "北京邮电大学"
                assert "focus" in ujson["attention"]
                assert len(ujson["items"]) >= 3

                ov = await client.put(
                    f"/api/admin/users/{user_id}/life/status",
                    json={
                        "activity": "在学一餐厅买杂粮煎饼",
                        "activity_type": "meal",
                        "place_name": "老食堂一层 · 学一餐厅",
                        "duration_minutes": 30,
                    },
                    headers=ADMIN_HEADERS,
                )
                assert ov.status_code == 200
                assert ov.json()["status"]["activity"] == "在学一餐厅买杂粮煎饼"
                assert ov.json()["status"]["is_override"] == 1

                # /api/state 返回 life 与 character_mood 供聊天双栏侧栏使用
                st_resp = await client.get(f"/api/state?user_id={user_id}")
                assert st_resp.status_code == 200
                st_json = st_resp.json()
                assert st_json["life"]["status"]["activity"] == "在学一餐厅买杂粮煎饼"
                assert "tier_label" in st_json["character_mood"]

                # 新增日程项、重排、追加足迹、恢复自动推进
                add_item = await client.post(
                    f"/api/admin/users/{user_id}/life/schedule/items",
                    json={
                        "title": "去操场夜跑",
                        "start_time": "20:00",
                        "end_time": "20:45",
                        "activity_type": "exercise",
                        "place_name": "田径场",
                    },
                    headers=ADMIN_HEADERS,
                )
                assert add_item.status_code == 200
                item_id = add_item.json()["item"]["id"]
                assert (
                    await client.put(
                        f"/api/admin/users/{user_id}/life/schedule/items/{item_id}",
                        json={"status": "done"},
                        headers=ADMIN_HEADERS,
                    )
                ).status_code == 200

                log_resp = await client.post(
                    f"/api/admin/users/{user_id}/life/logs",
                    json={"summary": "在学一喝了热豆浆", "place_name": "老食堂一层 · 学一餐厅"},
                    headers=ADMIN_HEADERS,
                )
                assert log_resp.status_code == 200

                auto_resp = await client.put(
                    f"/api/admin/users/{user_id}/life/status",
                    json={"auto": True},
                    headers=ADMIN_HEADERS,
                )
                assert auto_resp.status_code == 200
                assert auto_resp.json()["status"]["is_override"] == 0

                regen = await client.post(
                    f"/api/admin/users/{user_id}/life/schedule/regenerate",
                    json={"use_llm": False, "enable_random_sleep": True},
                    headers=ADMIN_HEADERS,
                )
                assert regen.status_code == 200
        finally:
            runtime.settings = old_settings
            runtime.db = old_db
            runtime.plugins = old_plugins
            runtime.life = old_life
            await registry.stop()
            await db.close()

    asyncio.run(scenario())
