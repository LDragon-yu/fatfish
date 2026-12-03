from __future__ import annotations

import hashlib
import random
from datetime import datetime, timedelta, tzinfo
from typing import Any, Mapping

DEFAULT_SLEEP_PROFILE: dict[str, Any] = {
    "weekday_bedtime": "23:30",
    "weekday_wakeup": "07:50",
    "weekend_bedtime": "00:30",
    "weekend_wakeup": "09:15",
    "late_sleep_prob": 0.28,
    "night_wake_prob": 0.16,
    "early_wake_prob": 0.22,
    "oversleep_prob": 0.20,
    "nap_prob": 0.35,
}

SLEEP_STATE_LABELS: dict[str, str] = {
    "awake": "清醒",
    "drowsy": "犯困准备睡",
    "sleeping": "熟睡中",
    "night_awake": "半夜短暂醒了",
    "waking_up": "刚醒有点迷糊",
}

_LATE_REASONS = (
    "刷手机停不下来，顺手又翻了会儿论文和帖子",
    "晚上精神头还行，拖延着洗漱吹头发磨蹭晚了",
    "把白天卡住的一点实验细节想明白了，多看了会儿日志",
    "睡前看了半部片子，看完才舍得关灯",
)

_NIGHT_WAKE_REASONS = (
    "半夜口渴醒了，下床喝口水顺手瞄了一眼手机",
    "做了个挺奇怪的梦醒了一下，躺着缓神",
    "被走廊一点动静吵醒，翻个身看一眼几点",
    "起夜回来一时有点睡不着，发会儿呆再睡",
)

_EARLY_WAKE_REASONS = (
    "天刚亮就自然醒了，干脆早点起来",
    "心里记挂着白天的事，闹钟没响就醒了",
    "醒得比平时早一点，先在床上缓了几分钟",
)

_OVERSLEEP_REASONS = (
    "按掉了第一遍闹钟，迷迷糊糊又多赖了一会儿床",
    "昨晚睡得不算早，早上实在起不来多眯了会儿",
    "被窝太暖和了，赖床刷了会儿手机才爬起来",
)


def parse_hhmm(value: Any, default_minutes: int = 8 * 60) -> int:
    text = str(value or "").strip()
    if ":" not in text:
        return default_minutes
    try:
        hour_str, minute_str = text.split(":", 1)
        hour = int(hour_str)
        minute = int(minute_str)
    except (TypeError, ValueError):
        return default_minutes
    hour = max(0, min(29, hour))
    minute = max(0, min(59, minute))
    return hour * 60 + minute


def parse_bedtime(value: Any, default_minutes: int = 23 * 60 + 30) -> int:
    """把入睡时间归一化到当天时间轴（00:00–05:59 视为次日凌晨 24:00–29:59）。"""
    minutes = parse_hhmm(value, default_minutes)
    if minutes < 6 * 60:
        minutes += 24 * 60
    return max(20 * 60, min(28 * 60 + 30, minutes))


def format_hhmm(minutes: int) -> str:
    value = int(minutes) % (24 * 60)
    return f"{value // 60:02d}:{value % 60:02d}"


def normalize_sleep_profile(raw: Any) -> dict[str, Any]:
    out = dict(DEFAULT_SLEEP_PROFILE)
    if not isinstance(raw, Mapping):
        return out
    for key in (
        "weekday_bedtime",
        "weekday_wakeup",
        "weekend_bedtime",
        "weekend_wakeup",
    ):
        value = str(raw.get(key) or "").strip()
        if ":" in value:
            out[key] = format_hhmm(parse_hhmm(value, parse_hhmm(out[key])))
    for key in (
        "late_sleep_prob",
        "night_wake_prob",
        "early_wake_prob",
        "oversleep_prob",
        "nap_prob",
    ):
        if key in raw and raw[key] is not None:
            try:
                out[key] = max(0.0, min(0.95, float(raw[key])))
            except (TypeError, ValueError):
                pass
    return out


def _seeded_rng(user_id: int, day_date: str, salt: str = "sleep") -> random.Random:
    digest = hashlib.sha256(
        f"raindrops-life:{int(user_id)}:{day_date}:{salt}".encode("utf-8")
    ).digest()
    seed = int.from_bytes(digest[:8], "big")
    return random.Random(seed)


def roll_daily_sleep(
    user_id: int,
    day_date: str,
    weekday: int,
    profile: Mapping[str, Any] | None = None,
    *,
    has_early_class_today: bool = False,
    has_early_class_tomorrow: bool = False,
    mood_tier: int = 3,
    special_moods: list[str] | None = None,
    energy: float = 70.0,
    enable_random: bool = True,
    salt: str = "sleep",
) -> dict[str, Any]:
    """为某一天生成拟真的起床、入睡、晚睡/熬夜、半夜醒来与早醒/赖床事件。"""
    cfg = normalize_sleep_profile(profile)
    is_weekend = weekday >= 5
    tomorrow_weekend = weekday in {4, 5}
    base_wake = parse_hhmm(
        cfg["weekend_wakeup"] if is_weekend else cfg["weekday_wakeup"],
        9 * 60 + 15 if is_weekend else 7 * 60 + 50,
    )
    if has_early_class_today:
        base_wake = min(base_wake, 7 * 60 + 15)
    base_bed = parse_bedtime(
        cfg["weekend_bedtime"] if tomorrow_weekend else cfg["weekday_bedtime"],
        24 * 60 + 30 if tomorrow_weekend else 23 * 60 + 30,
    )
    if has_early_class_tomorrow:
        base_bed = min(base_bed, 23 * 60 + 25)

    specials = set(special_moods or [])
    events: dict[str, Any] = {
        "base_wake": format_hhmm(base_wake),
        "base_bed": format_hhmm(base_bed),
        "wake_shift_mins": 0,
        "wake_note": "",
        "late_sleep_mins": 0,
        "late_reason": "",
        "night_wake": None,
        "nap_planned": False,
        "chat_extended_mins": 0,
    }
    if not enable_random:
        return {
            "wake_min": base_wake,
            "bed_min": base_bed,
            "wake_time": format_hhmm(base_wake),
            "planned_bedtime": format_hhmm(base_bed),
            "sleep_events": events,
        }

    rng = _seeded_rng(user_id, day_date, salt=salt)

    # 1) 早醒 / 赖床判定
    early_prob = float(cfg["early_wake_prob"]) + (0.12 if has_early_class_today else 0.0)
    oversleep_prob = float(cfg["oversleep_prob"]) + (0.16 if is_weekend else 0.0)
    if has_early_class_today:
        oversleep_prob *= 0.35
    if energy < 45:
        oversleep_prob += 0.12

    wake_roll = rng.random()
    wake_shift = 0
    if wake_roll < min(0.65, early_prob):
        wake_shift = -rng.randint(15, 45)
        events["wake_note"] = rng.choice(_EARLY_WAKE_REASONS)
    elif wake_roll < min(0.88, early_prob + oversleep_prob):
        wake_shift = rng.randint(15, 55 if is_weekend else 32)
        events["wake_note"] = rng.choice(_OVERSLEEP_REASONS)
    else:
        wake_shift = rng.randint(-8, 10)
    wake_min = max(6 * 60, min(11 * 60 + 15, base_wake + wake_shift))
    if has_early_class_today:
        wake_min = min(wake_min, 7 * 60 + 38)
    events["wake_shift_mins"] = wake_min - base_wake

    # 2) 晚睡 / 熬夜判定
    late_prob = float(cfg["late_sleep_prob"])
    if tomorrow_weekend:
        late_prob += 0.18
    if has_early_class_tomorrow:
        late_prob *= 0.45
    if mood_tier >= 5 or bool(specials & {"开心", "兴奋", "思念", "委屈", "失落", "吃醋"}):
        late_prob += 0.14
    if energy < 35:
        late_prob *= 0.5

    late_mins = 0
    if rng.random() < min(0.75, late_prob):
        late_mins = rng.randint(25, 110 if tomorrow_weekend else 75)
        events["late_reason"] = rng.choice(_LATE_REASONS)
    else:
        late_mins = rng.randint(-15, 15)
    bed_min = max(22 * 60 + 15, min(26 * 60 + 45, base_bed + late_mins))
    events["late_sleep_mins"] = bed_min - base_bed

    # 3) 半夜短暂醒来（凌晨 01:30–04:30 之间 10–25 分钟窗口，归属清晨前的这一夜）
    night_prob = float(cfg["night_wake_prob"])
    if bool(specials & {"害怕", "委屈", "失落", "思念", "被冷落的怨"}):
        night_prob += 0.12
    if rng.random() < min(0.5, night_prob):
        # 仅在起床时间至少在 05:30 之后时安排凌晨醒来窗口
        start_min = rng.randint(1 * 60 + 25, min(4 * 60 + 35, max(2 * 60, wake_min - 90)))
        duration = rng.randint(10, 24)
        events["night_wake"] = {
            "start_min": start_min,
            "end_min": start_min + duration,
            "start": format_hhmm(start_min),
            "end": format_hhmm(start_min + duration),
            "reason": rng.choice(_NIGHT_WAKE_REASONS),
        }

    # 4) 午休概率
    nap_prob = float(cfg["nap_prob"]) + (0.15 if wake_shift <= -15 or energy < 55 else 0.0)
    events["nap_planned"] = rng.random() < min(0.75, nap_prob)

    return {
        "wake_min": wake_min,
        "bed_min": bed_min,
        "wake_time": format_hhmm(wake_min),
        "planned_bedtime": format_hhmm(bed_min),
        "sleep_events": events,
    }


def evaluate_sleep_state(
    now_dt: datetime,
    wake_min: int,
    bed_min: int,
    sleep_events: Mapping[str, Any] | None = None,
    *,
    prev_bed_min: int | None = None,
    last_chat_ts: float = 0.0,
    now_ts: float | None = None,
) -> tuple[str, str]:
    """根据当前时刻、今日起床/入睡点与昨晚是否熬夜过零点，推算拟真睡眠状态。

    返回 (sleep_state, human_note)。
    """
    now_ts = now_dt.timestamp() if now_ts is None else float(now_ts)
    now_min = now_dt.hour * 60 + now_dt.minute
    events = dict(sleep_events or {})
    recently_chatting = bool(last_chat_ts and (now_ts - float(last_chat_ts)) <= 15 * 60)

    # 凌晨阶段（00:00 到起床前）
    if now_min < wake_min:
        # 如果昨天晚睡过午夜（例如 prev_bed_min = 24*60+45 = 1485 -> 00:45），
        # 在 prev_bed_min - 1440 之前属于熬夜还没睡
        prev_carry = max(0, (prev_bed_min or 0) - 24 * 60)
        if prev_carry > 0 and now_min < prev_carry:
            if prev_carry - now_min <= 20:
                return "drowsy", f"熬夜到快 {format_hhmm(prev_carry)} 了，正犯困准备关灯睡"
            return "awake", "熬夜中，还没睡"
        if recently_chatting and now_min < min(wake_min - 60, max(prev_carry + 75, 2 * 60 + 30)):
            return "drowsy", "本来该睡了，但刚聊上头还没放下手机，有点犯困"

        night_wake = events.get("night_wake")
        if isinstance(night_wake, Mapping):
            nw_start = int(night_wake.get("start_min") or 0)
            nw_end = int(night_wake.get("end_min") or 0)
            if nw_start <= now_min < nw_end:
                reason = str(night_wake.get("reason") or "半夜醒了一会儿")
                return "night_awake", reason
        return "sleeping", f"正在睡觉（预计 {format_hhmm(wake_min)} 左右醒）"

    # 刚起床 20 分钟内
    if now_min < wake_min + 20:
        note = str(events.get("wake_note") or "刚醒还在缓神洗漱")
        return "waking_up", note

    # 夜间接近或超过入睡点（当天 20:00–23:59）
    # 注意 bed_min 可能 > 1440（即过了零点才睡）
    if now_min >= bed_min:
        if recently_chatting and (now_min - bed_min) <= 75:
            return "drowsy", "到了本来想睡的点，但还在跟对方聊着，有点困"
        return "sleeping", f"已经睡下了（今晚 {format_hhmm(bed_min)} 左右睡的）"

    if bed_min - now_min <= 25:
        return "drowsy", f"快到睡觉点了（预计 {format_hhmm(bed_min)} 左右睡），有点犯困"

    return "awake", "清醒"


def next_awake_timestamp(
    now_dt: datetime,
    wake_min: int,
    tz: tzinfo,
) -> float:
    """计算如果此刻睡着了，下一次自然醒来的时间戳。"""
    now_min = now_dt.hour * 60 + now_dt.minute
    day_start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if now_min < wake_min:
        target = day_start + timedelta(minutes=wake_min)
    else:
        target = day_start + timedelta(days=1, minutes=wake_min)
    return target.timestamp()
