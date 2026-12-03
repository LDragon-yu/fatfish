from __future__ import annotations

import time
from typing import Any, Mapping

# 每种活动类型的基础专注度、基础可打断度、中文标签
ACTIVITY_META: dict[str, dict[str, Any]] = {
    "sleep": {"label": "睡觉", "base_focus": 0, "base_interrupt": 5, "default_level": "asleep"},
    "nap": {"label": "午休小憩", "base_focus": 10, "base_interrupt": 22, "default_level": "low"},
    "wake_routine": {"label": "起床洗漱", "base_focus": 25, "base_interrupt": 58, "default_level": "medium"},
    "meeting": {"label": "开组会/讨论", "base_focus": 88, "base_interrupt": 15, "default_level": "very_low"},
    "class": {"label": "上课/研讨课", "base_focus": 78, "base_interrupt": 28, "default_level": "low"},
    "research": {"label": "科研/跑实验", "base_focus": 76, "base_interrupt": 38, "default_level": "low"},
    "study": {"label": "自习/读论文", "base_focus": 72, "base_interrupt": 42, "default_level": "medium"},
    "exercise": {"label": "运动锻炼", "base_focus": 62, "base_interrupt": 26, "default_level": "low"},
    "meal": {"label": "吃饭", "base_focus": 32, "base_interrupt": 76, "default_level": "high"},
    "commute": {"label": "在路上", "base_focus": 36, "base_interrupt": 62, "default_level": "medium"},
    "chores": {"label": "日常杂事", "base_focus": 42, "base_interrupt": 66, "default_level": "medium"},
    "leisure": {"label": "休闲放松", "base_focus": 28, "base_interrupt": 88, "default_level": "high"},
}

INTERRUPT_LABELS: dict[str, str] = {
    "asleep": "熟睡勿扰",
    "very_low": "几乎不可打断",
    "low": "手头较忙",
    "medium": "可抽空看手机",
    "high": "随时可聊",
}


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


def _interrupt_level(score: float, sleep_state: str) -> str:
    if sleep_state == "sleeping":
        return "asleep"
    if score < 24:
        return "very_low"
    if score < 46:
        return "low"
    if score < 70:
        return "medium"
    return "high"


def compute_attention(
    status: Mapping[str, Any] | None,
    *,
    mood_state: Mapping[str, Any] | None = None,
    virtue_axes: Mapping[str, Any] | None = None,
    energy: float = 70.0,
    relationship: Mapping[str, Any] | None = None,
    now: float | None = None,
    interrupt_override: str | None = None,
) -> dict[str, Any]:
    """在情绪、十轴、精力与当前生活状态基础上实时推导注意力系统快照。

    采用软驱动设计：不硬锁回复，而是给出真实的专注度、社交精力、可打断度与
    行为倾向上下文，让模型自行决定专心忙完、短回一句、摸鱼还是切去做别的事。
    """
    now = time.time() if now is None else float(now)
    status = dict(status or {})
    activity_type = str(status.get("activity_type") or "leisure")
    meta = ACTIVITY_META.get(activity_type, ACTIVITY_META["leisure"])
    sleep_state = str(status.get("sleep_state") or "awake")
    started_at = float(status.get("started_at") or now)
    elapsed_min = max(0.0, (now - started_at) / 60.0)

    mood_state = dict(mood_state or {})
    mood_tier = int(mood_state.get("tier", 3))
    specials = [
        str(item.get("id") or "")
        for item in (mood_state.get("specials") or [])
        if isinstance(item, Mapping) and item.get("id")
    ]
    special_set = set(specials)
    axes = dict(virtue_axes or {})
    diligence = float(axes.get("勤勉", 0.0))
    patience = float(axes.get("耐心", 0.0))
    rel = dict(relationship or {})
    intimacy = float(rel.get("intimacy", 50.0))
    reliance = float(rel.get("reliance", 25.0))
    energy = _clamp(energy)

    factors: list[str] = []

    # 1) 专注度（focus）：活动基底 + 心流/走神曲线 + 勤勉 + 情绪 + 精力
    focus = float(meta["base_focus"])
    if sleep_state == "sleeping":
        focus = 0.0
        factors.append("熟睡中")
    elif sleep_state == "night_awake":
        focus = 18.0
        factors.append("半夜醒着意识有点飘")
    elif sleep_state == "drowsy":
        focus = max(10.0, focus * 0.55)
        factors.append("犯困注意力下降")
    elif sleep_state == "waking_up":
        focus = max(12.0, focus * 0.6)
        factors.append("刚醒还在开机")
    else:
        if activity_type in {"research", "study", "class", "meeting"}:
            if 15 <= elapsed_min <= 55:
                focus += 8.0
                factors.append("进入状态/心流中")
            elif elapsed_min > 75:
                drift = min(22.0, (elapsed_min - 75.0) * 0.35)
                focus -= drift
                factors.append(f"连续忙了 {int(elapsed_min)} 分钟有点坐不住想摸鱼")
        focus += diligence * 1.1 + patience * 0.4
        if energy < 40:
            focus -= (40.0 - energy) * 0.45
            factors.append("精力偏低")
        if special_set & {"无聊", "特别无聊", "思念"}:
            focus -= 14.0
            factors.append("心里有点惦记/无聊容易走神")
        if special_set & {"烦躁", "委屈", "失落", "吃醋", "害怕", "非常恐惧"}:
            focus -= 16.0
            factors.append("情绪波动不太静得下心")
        if mood_tier <= 1:
            focus -= 12.0
            factors.append("气头上手头事看不进去")
        elif "得意" in special_set:
            focus += 6.0
    focus = _clamp(focus)

    # 2) 社交带宽 / 回复意愿（social_bandwidth）：精力 + 心情 + 特殊情绪 + 睡眠态
    social = 52.0 + (energy - 50.0) * 0.42 + (mood_tier - 3) * 6.5
    if intimacy >= 60:
        social += (intimacy - 60.0) * 0.25
    if reliance >= 35:
        social += (reliance - 35.0) * 0.15
    if special_set & {"思念", "无聊", "特别无聊", "得意", "幸福"}:
        social += 14.0
        factors.append("挺想找对方说话")
    if special_set & {"委屈", "失落", "被冷落的怨"}:
        social -= 16.0
        factors.append("心里发闷说话兴致不高")
    if special_set & {"尴尬", "非常尴尬", "吃醋"}:
        social -= 12.0
    if mood_tier == 0:
        social -= 28.0
    elif mood_tier == 1:
        social -= 10.0

    if sleep_state == "sleeping":
        social = 8.0
    elif sleep_state == "night_awake":
        social = _clamp(social * 0.55, 18.0, 55.0)
    elif sleep_state == "drowsy":
        social = _clamp(social * 0.72, 20.0, 75.0)
    elif sleep_state == "waking_up":
        social = _clamp(social * 0.75, 25.0, 78.0)
    social = _clamp(social)

    # 3) 可打断度（interruptibility_score）
    interrupt = float(meta["base_interrupt"])
    if interrupt_override == "very_low":
        interrupt = min(interrupt, 18.0)
    elif interrupt_override == "low":
        interrupt = min(interrupt, 36.0)
    elif interrupt_override == "high":
        interrupt = max(interrupt, 74.0)

    # 专注度越高越不容易分神；亲密高时更愿意瞄手机
    interrupt = interrupt * 0.65 + (100.0 - focus) * 0.35
    interrupt += (intimacy - 50.0) * 0.16
    if sleep_state == "sleeping":
        interrupt = 6.0
    elif sleep_state == "night_awake":
        interrupt = 44.0
    elif sleep_state == "drowsy":
        interrupt = _clamp(interrupt * 0.8)
    interrupt = _clamp(interrupt)
    level = _interrupt_level(interrupt, sleep_state)

    # 4) 可读注意力标签
    if sleep_state == "sleeping":
        label = "熟睡中"
    elif sleep_state == "night_awake":
        label = "半夜醒了会儿"
    elif sleep_state == "drowsy":
        label = "犯困想睡"
    elif sleep_state == "waking_up":
        label = "刚醒缓神中"
    elif focus >= 78:
        label = "高度专注"
    elif focus >= 60:
        label = "手头忙着"
    elif focus >= 38:
        label = "节奏轻松"
    else:
        label = "空闲可摸鱼"

    # 5) 软驱动行为提示（交给模型自主判断，不硬锁）
    if sleep_state == "sleeping":
        guidance = (
            "正在睡觉，没看手机；除非决定被吵醒，否则用 no_op 继续睡。"
            "真要醒来回一句，先调 update_status 改醒，语气迷糊简短。"
        )
    elif sleep_state == "night_awake":
        guidance = (
            "半夜刚短暂醒了一会儿，迷糊短回一两句就行，不想聊就 no_op 继续睡。"
        )
    elif sleep_state == "drowsy":
        guidance = (
            "有点困了，短聊两句或直接说去睡并调 update_status 切睡觉。"
        )
    elif level in {"very_low", "low"}:
        guidance = (
            "手头正忙，不太方便长聊：可以专心忙完用 no_op 暂不回，也可以简短回一句晚点聊；"
            "真想摸鱼或换事做，先调 update_status 再聊。"
        )
    elif level == "medium":
        guidance = (
            "手头事能抽空看手机，自然聊就行；真换件事做时顺手调 update_status。"
        )
    else:
        guidance = (
            "这会儿比较空闲，自然聊；临时去吃饭或换地方时顺手调 update_status / update_schedule。"
        )

    return {
        "focus": round(focus, 1),
        "social_bandwidth": round(social, 1),
        "interruptibility_score": round(interrupt, 1),
        "interruptibility": level,
        "interruptibility_label": INTERRUPT_LABELS.get(level, level),
        "attention_label": label,
        "sleep_state": sleep_state,
        "elapsed_minutes": int(elapsed_min),
        "factors": factors[:4],
        "guidance": guidance,
    }
