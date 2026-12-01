from __future__ import annotations

import asyncio
import time

from raindrops import state, users
from raindrops.character import mbti, mood, service, tarot, virtue
from raindrops.config import Settings
from raindrops.db import Database


def test_virtue_events_caps_and_decay():
    now = time.time()
    state = virtue.default_state(now)
    state, changes = virtue.apply_text(state, "我错了，对不起", now=now)
    assert changes
    assert state["axes"]["诚实"] > 0
    # 同一根轴每天最多 ±2
    for _ in range(5):
        state, changes = virtue.apply_text(state, "我错了，对不起", now=now + 10)
    assert state["axes"]["诚实"] <= 2
    # 三天退一格
    state["axes"]["谦卑"] = 5
    state["decay_at"] = now - 3 * 24 * 3600
    state, moved = virtue.decay(state, now=now)
    assert state["axes"]["谦卑"] == 4
    assert moved
    block = virtue.tension_block(state)
    assert "【你此刻的样子】" in block


def test_mood_chain_timed_freeze_and_prompt():
    now = time.time()
    state = mood.default_state(now)
    state, item = mood.apply_special(state, "委屈", cause="冷战", now=now)
    assert item and item["id"] == "委屈"
    state = mood.tick(state, now=now + 6 * 3600 + 1)
    assert state["specials"][0]["id"] == "后悔"
    state = mood.tick(state, now=now + 18 * 3600 + 2)
    assert state["specials"][0]["id"] == "思念"
    # 思念不会靠时间自己消失
    state = mood.tick(state, now=now + 48 * 3600)
    assert state["specials"][0]["id"] == "思念"

    state2 = mood.default_state(now)
    state2, _ = mood.apply_special(state2, "害羞", now=now)
    state2 = mood.tick(state2, now=now + 20 * 60 + 1)
    assert state2["specials"] == []

    state3, _ = mood.apply_tier(
        mood.default_state(now), 5, cause="被夸", now=now
    )
    assert state3["tier"] == 4
    state3, change = mood.apply_tier(state3, 6, cause="继续夸", now=now + 60)
    assert change is None
    assert state3["tier"] == 4
    assert "【你现在的心情】" in mood.prompt_block(state3)


def test_mbti_radar_and_prompt():
    axes = {name: 0 for name in virtue.VIRTUES}
    axes["仁爱"] = 10
    axes["好奇"] = 8
    radar = mbti.derive_radar(axes, {"哄人": 3, "打了比方": 2})
    assert set(radar["radar"]) == set(mbti.FUNCTION_KEYS)
    assert all(0 <= value <= 100 for value in radar["radar"].values())
    readout = mbti.readout(
        mbti.default_state(),
        axes,
        counts24h={"哄人": 2},
        counts7d={"哄人": 3},
        mood_tier=4,
    )
    assert readout["code"] in mbti.CORE_STACK
    assert "【此刻的我】" in mbti.prompt_block(readout)


def test_tarot_daily_reroll_and_sensitivity():
    now = time.time()
    state = tarot.default_state(now)
    state, drew = tarot.daily_tick(state, now=now)
    assert drew
    assert state["name"]
    assert tarot.prompt_block(state, now=now)
    assert 0.7 <= tarot.sensitivity(state, "anger") <= 1.4
    rerolled = tarot.reroll(state, now=now)
    assert rerolled["name"]
    assert rerolled["rerolled"] is True


def test_character_service_and_behavior_ledger(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            now = time.time()
            snapshot = await service.on_user_message(
                db, user_id, "我错了，对不起", now=now
            )
            assert snapshot["virtue"]["axes"]["诚实"] > 0
            events = await db.list_character_events(user_id)
            assert not any(
                event["kind"] == "user_message" for event in events
            )
            assert any(
                event["kind"] == "virtue_change"
                and int(event["level"]) == 1
                for event in events
            )

            snapshot = await service.apply_emotion_deltas(
                db, user_id, {"worry": 2}, now=now + 1
            )
            assert any(
                item["id"] == "害怕" for item in snapshot["mood"]["specials"]
            )
            await service.on_assistant_message(
                db, user_id, "我在，别怕。", trigger="proactive", now=now + 2
            )
            events = await db.list_character_events(user_id)
            assert not any(
                event["kind"] == "assistant_message" for event in events
            )
            assert any(
                event["kind"] == "proactive_sent"
                and int(event["level"]) == 2
                for event in events
            )
            counts = await db.character_event_counts(user_id, since=0)
            assert counts.get("user_message", 0) == 0
            assert counts.get("主动开口", 0) >= 1

            await service.on_tool_call(
                db, user_id, "send_text", {"text": "普通消息"}, now=now + 3
            )
            await service.on_tool_call(
                db, user_id, "web_search", {"query": "AI"}, now=now + 4
            )
            await service.on_tool_call(
                db,
                user_id,
                "send_text",
                {"text": "失败消息"},
                ok=False,
                now=now + 5,
            )
            events = await db.list_character_events(user_id)
            tool_events = [
                event for event in events if event["kind"] == "tool_call"
            ]
            assert [event["summary"] for event in tool_events] == [
                "web_search"
            ]
            assert any(
                event["kind"] == "error"
                and "send_text" in event["summary"]
                for event in events
            )

            admin = await service.admin_snapshot(db, user_id)
            assert admin["mood"]["tier"] in range(7)
            assert admin["events"]
            assert all(
                int(event.get("level") or 0) >= 1
                for event in admin["events"]
            )
        finally:
            await db.close()

    asyncio.run(scenario())


def test_self_correction_does_not_trigger_lost_mood():
    from raindrops.character.emotion_triggers import detect_self_emotions

    corrected = detect_self_emotions("算了 我把这顿当早午饭一块儿吃")
    assert not any(item["id"] == "失落" for item in corrected)
    withdrawn = detect_self_emotions("算了 不用了")
    assert any(item["id"] == "失落" for item in withdrawn)


def test_ignored_mood_requires_an_unanswered_question(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            now = time.time()
            await db.add_message(
                user_id, "user", "我先去忙了", ts=now - 7200
            )
            await db.add_message(
                user_id, "assistant", "嗯 去了 （真没回）", ts=now - 7000
            )
            snapshot = await service.on_user_message(
                db,
                user_id,
                "我回来了",
                now=now,
                last_owner_at=now - 7200,
            )
            assert not any(
                item["id"] == "被冷落的怨"
                for item in snapshot["mood"]["specials"]
            )

            user2 = await users.create_user(db, "10002")
            user2_id = int(user2["id"])
            await state.ensure_ready(db, user2_id)
            await db.add_message(
                user2_id, "user", "在吗", ts=now - 7200
            )
            await db.add_message(
                user2_id, "assistant", "你在干嘛？", ts=now - 7000
            )
            snapshot2 = await service.on_user_message(
                db,
                user2_id,
                "刚看到",
                now=now,
                last_owner_at=now - 7200,
            )
            assert any(
                item["id"] == "被冷落的怨"
                for item in snapshot2["mood"]["specials"]
            )
        finally:
            await db.close()

    asyncio.run(scenario())
