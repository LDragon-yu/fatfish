from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from raindrops import users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.life import attention, sleep
from raindrops.plugins.builtin.life import LifePlugin
from raindrops.plugins.base import PluginContext


def test_realistic_sleep_roll_and_states():
    tz = ZoneInfo("Asia/Shanghai")
    # 确定性种子：同一天同一用户多次生成一致
    r1 = sleep.roll_daily_sleep(1, "2026-12-01", 1, enable_random=True)
    r2 = sleep.roll_daily_sleep(1, "2026-12-01", 1, enable_random=True)
    assert r1 == r2
    assert 360 <= r1["wake_min"] <= 700
    assert 1335 <= r1["bed_min"] <= 1605

    # 多天抽样应覆盖晚睡、半夜醒、早醒或赖床等拟真波动
    saw_late = False
    saw_night_wake = False
    saw_wake_shift = False
    for day in range(1, 31):
        res = sleep.roll_daily_sleep(
            7, f"2026-11-{day:02d}", (day - 1) % 7, enable_random=True
        )
        ev = res["sleep_events"]
        if ev["late_reason"]:
            saw_late = True
        if ev["night_wake"] is not None:
            saw_night_wake = True
        if ev["wake_note"]:
            saw_wake_shift = True
    assert saw_late and saw_night_wake and saw_wake_shift

    # 凌晨熟睡 vs 半夜醒来窗口 vs 深夜聊天犯困
    events = {
        "night_wake": {
            "start_min": 2 * 60 + 30,
            "end_min": 2 * 60 + 50,
            "start": "02:30",
            "end": "02:50",
            "reason": "起夜喝水看了一眼手机",
        }
    }
    dt_sleep = datetime(2026, 12, 1, 1, 40, tzinfo=tz)
    st, _ = sleep.evaluate_sleep_state(dt_sleep, 8 * 60, 23 * 60 + 30, events)
    assert st == "sleeping"

    dt_night = datetime(2026, 12, 1, 2, 35, tzinfo=tz)
    st, note = sleep.evaluate_sleep_state(dt_night, 8 * 60, 23 * 60 + 30, events)
    assert st == "night_awake"
    assert "喝水" in note

    # 昨天熬夜到 00:45，凌晨 00:20 还是清醒/熬夜中
    dt_late = datetime(2026, 12, 1, 0, 20, tzinfo=tz)
    st, _ = sleep.evaluate_sleep_state(
        dt_late, 8 * 60, 23 * 60 + 30, {}, prev_bed_min=24 * 60 + 45
    )
    assert st in {"awake", "drowsy"}

    # 过了本来想睡的点但 5 分钟前刚聊天 → drowsy 而非硬切 sleeping
    dt_chat = datetime(2026, 12, 1, 23, 50, tzinfo=tz)
    st, _ = sleep.evaluate_sleep_state(
        dt_chat,
        8 * 60,
        23 * 60 + 30,
        {},
        last_chat_ts=dt_chat.timestamp() - 300,
        now_ts=dt_chat.timestamp(),
    )
    assert st == "drowsy"


def test_emotion_driven_attention_computation():
    now = 1_796_100_000.0
    # 1) 组会中 + 专注 30 分钟 → 高度专注、极低可打断度
    att_meeting = attention.compute_attention(
        {
            "activity": "课题组例会",
            "activity_type": "meeting",
            "started_at": now - 30 * 60,
            "sleep_state": "awake",
        },
        mood_state={"tier": 3, "specials": []},
        virtue_axes={"勤勉": 4, "耐心": 2},
        energy=78.0,
        relationship={"intimacy": 60.0, "reliance": 30.0},
        now=now,
        interrupt_override="very_low",
    )
    assert att_meeting["focus"] >= 85
    assert att_meeting["interruptibility"] in {"very_low", "low"}
    assert "no_op" in att_meeting["guidance"]

    # 2) 科研连续 110 分钟 + 思念特殊情绪 → 专注下滑、社交精力上升
    att_drift = attention.compute_attention(
        {
            "activity": "写代码跑实验",
            "activity_type": "research",
            "started_at": now - 110 * 60,
            "sleep_state": "awake",
        },
        mood_state={"tier": 4, "specials": [{"id": "思念"}]},
        virtue_axes={"勤勉": 0},
        energy=65.0,
        relationship={"intimacy": 80.0, "reliance": 50.0},
        now=now,
    )
    assert att_drift["focus"] < att_meeting["focus"]
    assert att_drift["social_bandwidth"] > att_meeting["social_bandwidth"]

    # 3) 熟睡中 → asleep
    att_sleep = attention.compute_attention(
        {
            "activity": "正在睡觉",
            "activity_type": "sleep",
            "started_at": now - 120 * 60,
            "sleep_state": "sleeping",
        },
        now=now,
    )
    assert att_sleep["interruptibility"] == "asleep"
    assert att_sleep["focus"] == 0.0

    # 4) 半夜短暂醒来 → night_awake，不是 asleep
    att_nw = attention.compute_attention(
        {
            "activity": "半夜醒了会儿",
            "activity_type": "leisure",
            "started_at": now - 5 * 60,
            "sleep_state": "night_awake",
        },
        now=now,
    )
    assert att_nw["interruptibility"] != "asleep"
    assert att_nw["attention_label"] == "半夜醒了会儿"


def test_sleep_defer_for_scheduler(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001", role="owner")
            user_id = int(user["id"])
            plugin = LifePlugin()
            await plugin.start(
                PluginContext(
                    db=db,
                    settings=settings,
                    values={
                        "random_sleep_enabled": False,
                        "pause_proactive_when_sleeping": True,
                    },
                )
            )
            tz = settings.tz
            # 凌晨 03:00 应处于熟睡态 → 顺延到 07:50 起床
            deep_night = datetime(2026, 12, 1, 3, 0, tzinfo=tz).timestamp()
            defer_at = await plugin.sleep_defer_until(user_id, deep_night)
            assert defer_at is not None and defer_at > deep_night + 3 * 3600

            # 关闭护栏开关 → 不顺延
            defer_off = await plugin.sleep_defer_until(
                user_id,
                deep_night,
                {"random_sleep_enabled": False, "pause_proactive_when_sleeping": False},
            )
            assert defer_off is None

            # 白天 14:00 → 不顺延
            afternoon = datetime(2026, 12, 1, 14, 0, tzinfo=tz).timestamp()
            assert await plugin.sleep_defer_until(user_id, afternoon) is None
        finally:
            await db.close()

    asyncio.run(scenario())
