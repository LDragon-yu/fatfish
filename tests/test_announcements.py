from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from raindrops import announcements, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.engine import EventBus
from raindrops.onebot import OneBotAdapter
from raindrops.runtime import runtime
from raindrops.web import app

ADMIN_HEADERS = {"X-Raindrops-Admin": "1"}


def test_format_and_parse_owner_announcement():
    assert (
        announcements.format_announcement_text("今晚维护")
        == "【Owner 公告】\n今晚维护"
    )
    assert (
        announcements.format_announcement_text("今晚维护", title="停机通知")
        == "【Owner 公告｜停机通知】\n今晚维护"
    )
    assert (
        announcements.format_announcement_text(
            "更新完成", title="版本升级", sender_label="管理员"
        )
        == "【管理员公告｜版本升级】\n更新完成"
    )
    assert (
        announcements.format_announcement_text("纯文本", include_prefix=False)
        == "纯文本"
    )

    with pytest.raises(ValueError):
        announcements.format_announcement_text("   ")

    assert announcements.parse_owner_announcement_command("/公告 今晚维护") == {
        "include_owner": False,
        "content": "今晚维护",
    }
    assert announcements.parse_owner_announcement_command("/公告! 测试\n第二行") == {
        "include_owner": True,
        "content": "测试\n第二行",
    }
    assert announcements.parse_owner_announcement_command("/ANNOUNCE！ hi") == {
        "include_owner": True,
        "content": "hi",
    }
    assert announcements.parse_owner_announcement_command("/广播") == {
        "include_owner": False,
        "content": "",
    }
    assert announcements.parse_owner_announcement_command("/公告栏在哪") is None
    assert announcements.parse_owner_announcement_command("普通聊天消息") is None


def test_send_announcement_scopes_retry_and_no_chat_pollution(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            owner = await users.create_user(
                db, "10001", display_name="主人", role="owner", status="active"
            )
            alice = await users.create_user(
                db, "10002", display_name="小艾", role="user", status="active"
            )
            bob = await users.create_user(
                db, "10003", display_name="阿博", role="user", status="active"
            )
            pending_u = await users.create_user(
                db, "10004", display_name="待审", role="user", status="pending"
            )
            blocked_u = await users.create_user(
                db, "10005", display_name="黑名单", role="user", status="blocked"
            )

            sent_log: list[tuple[str, str]] = []
            fail_pids = {"10003"}

            class FakeOneBot:
                def status(self):
                    return {"enabled": True, "connected": True}

                async def send_direct_text(self, user, text, *, timeout=15.0):
                    pid = str(user["platform_id"])
                    if pid in fail_pids:
                        return False, "发送超时"
                    sent_log.append((pid, text))
                    return True, ""

            bus = EventBus()
            q = bus.subscribe()

            # 1) active + include_owner=True -> owner, alice, bob (bob fails first)
            ann = await announcements.send_announcement(
                db,
                FakeOneBot(),
                bus,
                title="维护提醒",
                content="今晚 23:00 重启 5 分钟",
                scope="active",
                include_owner=True,
                send_delay=0.0,
            )
            assert ann["total_targets"] == 3
            assert ann["sent_count"] == 2
            assert ann["failed_count"] == 1
            assert [pid for pid, _ in sent_log] == ["10001", "10002"]
            assert sent_log[0][1] == "【Owner 公告｜维护提醒】\n今晚 23:00 重启 5 分钟"

            # Never writes to messages table (zero AI persona/context pollution)
            assert await db.count_all_messages() == 0

            # WebChat bus receives announcement TurnResult for delivered users
            events = []
            while not q.empty():
                events.append(q.get_nowait())
            assert [(e.trigger, e.user_id) for e in events] == [
                ("announcement", int(owner["id"])),
                ("announcement", int(alice["id"])),
            ]

            # 2) Retry failed delivery only sends to bob
            fail_pids.clear()
            retried = await announcements.retry_failed_deliveries(
                db, FakeOneBot(), bus, int(ann["id"]), send_delay=0.0
            )
            assert retried["retried"] == 1
            assert retried["newly_sent"] == 1
            assert retried["sent_count"] == 3
            assert retried["failed_count"] == 0
            assert sent_log[-1][0] == "10003"

            # 3) all_non_blocked without owner includes alice, bob, pending (not owner, not blocked)
            sent_log.clear()
            ann2 = await announcements.send_announcement(
                db,
                FakeOneBot(),
                bus,
                content="欢迎新朋友",
                scope="all_non_blocked",
                include_owner=False,
                send_delay=0.0,
            )
            assert [pid for pid, _ in sent_log] == ["10002", "10003", "10004"]
            assert str(blocked_u["platform_id"]) not in [p for p, _ in sent_log]
            assert ann2["sent_count"] == 3

            # 4) selected ignores blocked user even if ID is passed
            sent_log.clear()
            ann3 = await announcements.send_announcement(
                db,
                FakeOneBot(),
                bus,
                content="定向通知",
                scope="selected",
                user_ids=[int(pending_u["id"]), int(blocked_u["id"])],
                send_delay=0.0,
            )
            assert [pid for pid, _ in sent_log] == ["10004"]
            assert ann3["total_targets"] == 1

            # 5) Deleting user cleans up announcement_deliveries too
            await users.delete_user_data(db, settings, int(bob["id"]))
            remaining = await db.fetchall(
                "SELECT * FROM announcement_deliveries WHERE user_id=?",
                (int(bob["id"]),),
            )
            assert remaining == []
        finally:
            await db.close()

    asyncio.run(scenario())


def test_onebot_owner_qq_command_and_non_owner_isolation(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            owner = await users.create_user(
                db, "10001", display_name="主人", role="owner", status="active"
            )
            alice = await users.create_user(
                db, "10002", display_name="小艾", role="user", status="active"
            )
            bob = await users.create_user(
                db, "10003", display_name="阿博", role="user", status="active"
            )

            chat_calls: list[tuple[int, str]] = []

            async def fake_handle(uid, text, **kwargs):
                chat_calls.append((uid, text))

            bus = EventBus()
            engine = SimpleNamespace(
                db=db,
                settings=settings,
                bus=bus,
                handle_user_message=fake_handle,
            )
            adapter = OneBotAdapter(engine, settings, asr=None)  # type: ignore[arg-type]
            adapter._active = object()  # type: ignore[assignment]

            sent_actions: list[dict] = []

            async def fake_call(action, params, timeout=30.0):
                sent_actions.append({"action": action, "params": params})
                return {"retcode": 0, "status": "ok"}

            adapter._call_action = fake_call  # type: ignore[method-assign]

            # 1) Owner sends '/公告 大家好' -> broadcasts to alice & bob, receipts owner
            await adapter._handle_message(
                {
                    "post_type": "message",
                    "message_type": "private",
                    "user_id": 10001,
                    "message_id": 9001,
                    "message": [{"type": "text", "data": {"text": "/公告 大家好"}}],
                }
            )
            # Let background announcement task finish
            await asyncio.sleep(0.5)

            assert chat_calls == []
            assert not adapter._batches
            assert await db.onebot_seen(int(owner["id"]), "9001") is True

            targets_and_texts = [
                (
                    a["params"]["user_id"],
                    a["params"]["message"][0]["data"]["text"],
                )
                for a in sent_actions
                if a["action"] == "send_private_msg"
            ]
            assert (10002, "【Owner 公告】\n大家好") in targets_and_texts
            assert (10003, "【Owner 公告】\n大家好") in targets_and_texts
            # Owner gets receipt, not a duplicate broadcast
            owner_msgs = [t for uid, t in targets_and_texts if uid == 10001]
            assert len(owner_msgs) == 1
            assert "公告回执" in owner_msgs[0]
            assert "2/2" in owner_msgs[0]

            # 2) Bare '/公告' returns usage help without creating announcement
            sent_actions.clear()
            await adapter._handle_message(
                {
                    "post_type": "message",
                    "message_type": "private",
                    "user_id": 10001,
                    "message_id": 90015,
                    "message": [{"type": "text", "data": {"text": "/公告"}}],
                }
            )
            await asyncio.sleep(0.15)
            assert len(sent_actions) == 1
            assert sent_actions[0]["params"]["user_id"] == 10001
            assert "公告用法" in sent_actions[0]["params"]["message"][0]["data"]["text"]

            # 3) _forward_loop ignores trigger='announcement' (never double-sends via OneBot)
            sent_actions.clear()
            adapter._queue = bus.subscribe()
            fwd_task = asyncio.create_task(adapter._forward_loop())
            try:
                from raindrops.models import Outgoing, TurnResult

                bus.publish(
                    TurnResult(
                        trigger="announcement",
                        user_id=int(alice["id"]),
                        outgoing=[Outgoing(kind="text", text="【Owner 公告】\n不应重发")],
                    )
                )
                await asyncio.sleep(0.1)
                assert sent_actions == []
            finally:
                fwd_task.cancel()
                try:
                    await fwd_task
                except asyncio.CancelledError:
                    pass
                bus.unsubscribe(adapter._queue)
                adapter._queue = None

            # 4) Non-owner sending '/公告 冒充' MUST NOT broadcast; goes into normal batch
            sent_actions.clear()
            await adapter._handle_message(
                {
                    "post_type": "message",
                    "message_type": "private",
                    "user_id": 10002,
                    "message_id": 9002,
                    "message": [{"type": "text", "data": {"text": "/公告 冒充"}}],
                }
            )
            await asyncio.sleep(0.1)
            assert sent_actions == []
            assert int(alice["id"]) in adapter._batches
            for task in list(adapter._batch_tasks.values()):
                task.cancel()

            # 3) _catch_up_user never replays offline owner '/公告' commands
            async def fake_history(action, params, timeout=15.0):
                return {
                    "retcode": 0,
                    "data": {
                        "messages": [
                            {
                                "post_type": "message",
                                "message_type": "private",
                                "user_id": 10001,
                                "sender": {"user_id": 10001},
                                "message_id": 9099,
                                "time": 9999999999,
                                "message": [
                                    {
                                        "type": "text",
                                        "data": {"text": "/公告 离线旧命令"},
                                    }
                                ],
                            }
                        ]
                    },
                }

            adapter._call_action = fake_history  # type: ignore[method-assign]
            await adapter._catch_up_user(owner, 0.0)
            assert chat_calls == []
            assert await db.onebot_seen(int(owner["id"]), "9099") is True
            assert int(bob["id"]) > 0
        finally:
            await db.close()

    asyncio.run(scenario())


def test_announcements_admin_api(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()

        old_settings = runtime.settings
        old_db = runtime.db
        old_onebot = runtime.onebot

        sent_records: list[tuple[str, str]] = []
        connected = {"value": False}

        class FakeOneBot:
            def status(self):
                return {
                    "enabled": True,
                    "connected": connected["value"],
                    "self_id": "99999",
                    "owner_qq": "10001",
                }

            async def send_direct_text(self, user, text, *, timeout=15.0):
                sent_records.append((str(user["platform_id"]), text))
                return True, ""

        runtime.settings = settings
        runtime.db = db
        runtime.onebot = FakeOneBot()  # type: ignore[assignment]

        try:
            await users.create_user(
                db, "10001", display_name="主人", role="owner", status="active"
            )
            await users.create_user(
                db, "10002", display_name="用户甲", role="user", status="active"
            )

            transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50001))
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1:8080"
            ) as client:
                # WebUI entry includes broadcast button & announcements tab
                idx = await client.get("/")
                assert idx.status_code == 200
                assert "broadcastBtn" in idx.text
                assert 'data-utab="announcements"' in idx.text

                # Disconnected -> 503
                resp_503 = await client.post(
                    "/api/admin/announcements",
                    json={"content": "测试广播"},
                    headers=ADMIN_HEADERS,
                )
                assert resp_503.status_code == 503

                # Connected -> sends to all active users
                connected["value"] = True
                resp_ok = await client.post(
                    "/api/admin/announcements",
                    json={
                        "title": "系统公告",
                        "content": "新功能上线了",
                        "sender_label": "Owner",
                        "target_scope": "active",
                        "include_owner": True,
                    },
                    headers=ADMIN_HEADERS,
                )
                assert resp_ok.status_code == 200
                ann = resp_ok.json()["announcement"]
                assert ann["sent_count"] == 2
                assert ann["failed_count"] == 0
                assert len(ann["deliveries"]) == 2
                assert [pid for pid, _ in sent_records] == ["10001", "10002"]

                # List & detail
                listing = await client.get("/api/admin/announcements")
                assert listing.status_code == 200
                assert listing.json()["onebot_connected"] is True
                assert len(listing.json()["items"]) == 1

                detail = await client.get(
                    f"/api/admin/announcements/{ann['id']}"
                )
                assert detail.status_code == 200
                assert detail.json()["announcement"]["id"] == ann["id"]

                # Retry (0 failed -> no-op)
                retry_resp = await client.post(
                    f"/api/admin/announcements/{ann['id']}/retry",
                    json={},
                    headers=ADMIN_HEADERS,
                )
                assert retry_resp.status_code == 200
                assert retry_resp.json()["announcement"]["retried"] == 0

                # Delete
                del_resp = await client.delete(
                    f"/api/admin/announcements/{ann['id']}",
                    headers=ADMIN_HEADERS,
                )
                assert del_resp.status_code == 200
                assert (
                    await client.get(f"/api/admin/announcements/{ann['id']}")
                ).status_code == 404
        finally:
            runtime.settings = old_settings
            runtime.db = old_db
            runtime.onebot = old_onebot
            await db.close()

    asyncio.run(scenario())
