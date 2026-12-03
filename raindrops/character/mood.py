from __future__ import annotations

import time
from typing import Any, Mapping

MOOD_TIERS = (
    "非常愤怒",
    "生气",
    "有点生气",
    "平静",
    "有点小开心",
    "开心",
    "十分开心",
)
MOOD_CALM = 3
MAX_SPECIALS = 3
FREEZE_SECONDS = 20 * 60
MINUTE = 60
HOUR = 60 * MINUTE

TIER_STYLES = (
    "冷战期：话极少，懒得解释也不太接茬",
    "在气头上：语气冲，容易顶嘴或直接怼回去",
    "有点不爽：口气偏硬偏短，带点小刺",
    "平常心，按平时说话习惯自然聊",
    "心情还不错，语气轻快放松一点",
    "挺开心的，话多一点、爱接梗和发表情包",
    "特别开心，语气活泼直球，偶尔撒点娇",
)

# kind: timed = 到点自己散；chain = 按时间进入下一个状态
# next: 链式下一个；after: 持续秒数；after_tier: 到点后至少回到哪个档（None=不动）
SPECIALS: dict[str, dict[str, Any]] = {
    "动容": {"kind": "chain", "next": "感动", "after": 5 * MINUTE, "style": "被戳到了有点缓不过来，话会突然少一点，别写动作旁白。", "hint": "听到/看到戳心的东西，还没缓过来"},
    "感动": {"kind": "timed", "after": 40 * MINUTE, "after_tier": None, "style": "语气软下来，肯说软话，不写眼眶热了之类的旁白。", "hint": "被某件事或某句话实打实地打动了"},
    "心疼": {"kind": "timed", "after": 30 * MINUTE, "after_tier": None, "style": "语气偏软，替对方难受，不讲大道理。", "hint": "看到可怜/揪心的事，替人家难过"},
    "委屈": {"kind": "chain", "next": "后悔", "after": 6 * HOUR, "style": "话变短、有点闷，不解说自己有多委屈，只按真实情绪回。", "hint": "冷战过了半小时、对方还是没来——怒气沉下来变成了委屈"},
    "后悔": {"kind": "chain", "next": "思念", "after": 12 * HOUR, "style": "嘴上还硬但语气软了点，试探着缓和，不硬端着。", "hint": "自己先绷不住了，有点后悔刚才那样对对方"},
    "思念": {"kind": "chain", "next": None, "after": 0, "until_contact": True, "style": "有点想对方，语气偏黏偏软，别写旁白。", "hint": "太久了，气早就变成想对方了"},
    "幸福": {"kind": "timed", "after": 2 * HOUR, "after_tier": 5, "style": "语气软和松弛，安安静静的满足感，别写旁白。", "hint": "开心到尽头，变成一种安安静静的满足"},
    "尴尬": {"kind": "timed", "after": 15 * MINUTE, "after_tier": None, "style": "有点别扭，可能打岔或发个表情糊过去；对方越界就明确叫停。", "hint": "有人说了不尊重的话，尴尬又不想把事闹大"},
    "非常尴尬": {"kind": "timed", "after": 25 * MINUTE, "after_tier": None, "style": "明显不舒服，直接让对方停下，不陪笑也不接茬。", "hint": "已经提醒过了对方还继续，忍不了"},
    "害怕": {"kind": "timed", "after": 20 * MINUTE, "after_tier": None, "style": "有点没底、想找人靠着，别写声音发抖之类的旁白。", "hint": "被吓到了"},
    "非常恐惧": {"kind": "timed", "after": 40 * MINUTE, "after_tier": None, "style": "很慌，句子短而急，想确认对方在，不写旁白。", "hint": "吓狠了"},
    "无聊": {"kind": "timed", "after": 24 * HOUR, "after_tier": None, "style": "有点闲，可能随口找点事聊，语气懒散随意。", "hint": "一整天没跟主人说过话了"},
    "特别无聊": {"kind": "timed", "after": 48 * HOUR, "after_tier": None, "style": "闲到发慌，想找点乐子或者问对方在干嘛。", "hint": "两天没人说话，闲到发慌了"},
    "吃醋": {"kind": "timed", "after": 45 * MINUTE, "after_tier": None, "style": "话变短、语气有点酸但不至于翻脸，哄两句就能缓。", "hint": "主人跟别人热络，我被晾在一边"},
    "得意": {"kind": "timed", "after": 25 * MINUTE, "after_tier": None, "style": "有点小得意、等着被夸，嘴硬但语气轻快。", "hint": "我刚做成了一件事，正等着被夸"},
    "失落": {"kind": "timed", "after": 2 * HOUR, "after_tier": None, "style": "兴致低一点、回得短，不主动铺话头，也别解说自己难过。", "hint": "期待的事没等到，落空了"},
    "愧疚": {"kind": "timed", "after": 40 * MINUTE, "after_tier": None, "style": "有点不好意思，态度软一点，顺着当下聊就行，别反复道歉演戏。", "hint": "自己意识到做错了、说错了"},
    "害羞": {"kind": "timed", "after": 20 * MINUTE, "after_tier": None, "style": "有点不好意思，可能转移话题或嘴硬一下，但心里是暖的。", "hint": "被夸到不好意思，心里是暖的"},
    "被冷落的怨": {"kind": "timed", "after": 90 * MINUTE, "after_tier": None, "style": "带点小刺但不算真吵架，等对方好好搭话就能软下来。", "hint": "等了很久都没人理我"},
}

SPECIAL_FAMILY = {
    "动容": "moved", "感动": "moved", "心疼": "moved",
    "委屈": "cold", "后悔": "cold", "思念": "cold", "被冷落的怨": "cold",
    "幸福": "happy", "得意": "happy",
    "尴尬": "awkward", "非常尴尬": "awkward",
    "害怕": "fear", "非常恐惧": "fear",
    "无聊": "bored", "特别无聊": "bored",
    "吃醋": "jealous",
    "失落": "lost",
    "愧疚": "guilt",
    "害羞": "shy",
}
SPECIAL_CONFLICTS = (
    ("moved", "cold"),
    ("happy", "fear"),
    ("moved", "awkward"),
    ("cold", "happy"),
    ("jealous", "happy"),
)


def _clamp_tier(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return MOOD_CALM
    return max(0, min(6, number))


def _clamp_strength(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 1
    return max(1, min(3, number))


def _normalize_special(raw: Any, fallback_since: float = 0) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    special_id = str(raw.get("id") or "")
    spec = SPECIALS.get(special_id)
    if spec is None:
        return None
    since_at = float(raw.get("since_at") or fallback_since or 0)
    return {
        "id": special_id,
        "cause": str(raw.get("cause") or ""),
        "since_at": since_at,
        "first_at": float(raw.get("first_at") or since_at or 0),
        "until": float(raw.get("until") or 0),
        "hits": max(0, int(raw.get("hits") or 0)),
        "strength": _clamp_strength(raw.get("strength")),
    }


def _family(special_id: str) -> str:
    return SPECIAL_FAMILY.get(str(special_id), str(special_id))


def _conflict(first: str, second: str) -> bool:
    a, b = _family(first), _family(second)
    if a == b:
        return True
    return any((x == a and y == b) or (x == b and y == a) for x, y in SPECIAL_CONFLICTS)


def specials_of(state: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(state, Mapping):
        return []
    raw_list = state.get("specials")
    if not isinstance(raw_list, list):
        raw = state.get("special")
        raw_list = [raw] if isinstance(raw, Mapping) else []
    result: list[dict[str, Any]] = []
    for raw in raw_list:
        item = _normalize_special(raw, float(state.get("since_at") or 0))
        if item is None:
            continue
        for index in range(len(result) - 1, -1, -1):
            if _conflict(result[index]["id"], item["id"]):
                if result[index]["strength"] >= item["strength"]:
                    item = None
                    break
                result.pop(index)
        if item is not None:
            result.append(item)
    result.sort(key=lambda x: (x["strength"], x["since_at"]), reverse=True)
    return result[:MAX_SPECIALS]


def _with_specials(state: Mapping[str, Any], specials: list[dict[str, Any]]) -> dict[str, Any]:
    current = dict(state)
    current["specials"] = specials[:MAX_SPECIALS]
    current["special"] = current["specials"][0] if current["specials"] else None
    return current


def default_state(now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    return {
        "version": 1,
        "tier": MOOD_CALM,
        "cause": "",
        "since_at": now,
        "frozen_until": 0.0,
        "specials": [],
        "special": None,
        "last_activity_at": 0.0,
        "last_session": None,
        "updated_at": now,
    }


def normalize(state: Mapping[str, Any] | None, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    if not isinstance(state, Mapping):
        return default_state(now)
    current = {
        "version": 1,
        "tier": _clamp_tier(state.get("tier", MOOD_CALM)),
        "cause": str(state.get("cause") or ""),
        "since_at": float(state.get("since_at") or now),
        "frozen_until": float(state.get("frozen_until") or 0),
        "last_activity_at": float(state.get("last_activity_at") or 0),
        "last_session": (
            dict(state["last_session"])
            if isinstance(state.get("last_session"), Mapping)
            else None
        ),
        "updated_at": float(state.get("updated_at") or now),
    }
    return _with_specials(current, specials_of(state))


def _timed_until(spec: Mapping[str, Any], now: float, factor: float = 1.0) -> float:
    after = float(spec.get("after") or 0)
    if spec.get("kind") == "timed" and after > 0:
        return now + after * max(0.5, min(2.0, factor))
    return 0.0


def tick(
    state: Mapping[str, Any] | None,
    *,
    now: float | None = None,
    last_owner_at: float = 0.0,
) -> dict[str, Any]:
    """Advance timed/chain specials and let the temperature drift back to calm."""
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    specials = list(current["specials"])
    kept: list[dict[str, Any]] = []
    changed = False
    for item in specials:
        spec = SPECIALS[item["id"]]
        if item["until"] and now >= item["until"]:
            changed = True
            after_tier = spec.get("after_tier")
            if after_tier is not None:
                current["tier"] = max(current["tier"], _clamp_tier(after_tier))
                current["since_at"] = now
            continue
        if spec.get("kind") == "chain" and spec.get("next") and spec.get("after", 0) > 0:
            if now - item["since_at"] >= float(spec["after"]):
                next_id = str(spec["next"])
                next_spec = SPECIALS[next_id]
                replaced = {
                    **item,
                    "id": next_id,
                    "since_at": now,
                    "until": _timed_until(next_spec, now),
                    "hits": item["hits"] + 1,
                }
                if next_spec.get("kind") == "chain" and not next_spec.get("until_contact"):
                    replaced["until"] = 0.0
                kept.append(replaced)
                changed = True
                continue
        if spec.get("until_contact") and not last_owner_at:
            # 思念不靠时间消失，只能等对方开口或手动清掉
            pass
        kept.append(item)
    current = _with_specials(current, kept)

    if not current["specials"] and now >= float(current["frozen_until"] or 0):
        elapsed = max(0.0, (now - current["since_at"]) / MINUTE)
        tier = current["tier"]
        target = tier
        if tier < MOOD_CALM:
            if elapsed >= 120:
                target = min(MOOD_CALM, tier + 2)
            elif elapsed >= 30:
                target = min(MOOD_CALM, tier + 1)
        elif tier > MOOD_CALM:
            if elapsed >= 60:
                target = max(MOOD_CALM, tier - 2)
            elif elapsed >= 30:
                target = max(MOOD_CALM, tier - 1)
        if target != tier:
            current["tier"] = target
            current["cause"] = "情绪自然回落"
            current["since_at"] = now
            changed = True
    if changed:
        current["updated_at"] = now
    return current


def apply_tier(
    state: Mapping[str, Any] | None,
    target: int,
    *,
    cause: str = "",
    now: float | None = None,
    force: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    target = _clamp_tier(target)
    if not force and now < float(current["frozen_until"] or 0):
        return current, None
    delta = max(-1, min(1, target - current["tier"])) if not force else target - current["tier"]
    after = _clamp_tier(current["tier"] + delta)
    if after == current["tier"]:
        return current, None
    change = {
        "from": current["tier"],
        "to": after,
        "cause": str(cause or ""),
    }
    current["tier"] = after
    current["cause"] = str(cause or "")[:100]
    current["since_at"] = now
    current["frozen_until"] = now + FREEZE_SECONDS
    current["updated_at"] = now
    return current, change


def apply_special(
    state: Mapping[str, Any] | None,
    special_id: str,
    *,
    cause: str = "",
    now: float | None = None,
    strength: int = 1,
    duration_factor: float = 1.0,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    spec = SPECIALS.get(str(special_id))
    if spec is None:
        return current, None
    item = {
        "id": str(special_id),
        "cause": str(cause or "")[:120],
        "since_at": now,
        "first_at": now,
        "until": _timed_until(spec, now, duration_factor),
        "hits": 1,
        "strength": _clamp_strength(strength),
    }
    existing = next((x for x in current["specials"] if x["id"] == item["id"]), None)
    if existing:
        item["first_at"] = existing["first_at"]
        item["hits"] = existing["hits"] + 1
        item["strength"] = max(existing["strength"], item["strength"])
        item["until"] = existing["until"] or item["until"]
    specials = [x for x in current["specials"] if x["id"] != item["id"]]
    specials.append(item)
    current = _with_specials(current, specials)
    current["updated_at"] = now
    return current, item


def clear_special(
    state: Mapping[str, Any] | None,
    special_id: str,
    *,
    now: float | None = None,
) -> tuple[dict[str, Any], bool]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    kept = [item for item in current["specials"] if item["id"] != str(special_id)]
    changed = len(kept) != len(current["specials"])
    current = _with_specials(current, kept)
    if changed:
        current["updated_at"] = now
    return current, changed


def clear_all_specials(
    state: Mapping[str, Any] | None, *, now: float | None = None
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    current = _with_specials(current, [])
    current["updated_at"] = now
    return current


def soften(
    state: Mapping[str, Any] | None, *, cause: str = "", now: float | None = None
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    if current["tier"] < MOOD_CALM:
        return apply_tier(
            current,
            min(MOOD_CALM, current["tier"] + 1),
            cause=cause or "被哄了一点",
            now=now,
            force=True,
        )
    return current, None


def mark_activity(state: Mapping[str, Any] | None, *, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    current["last_activity_at"] = now
    return current


def close_session(state: Mapping[str, Any] | None, *, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    current["last_session"] = {
        "tier": current["tier"],
        "cause": current["cause"],
        "at": now,
    }
    current["last_activity_at"] = now
    return current


def label(state: Mapping[str, Any] | None, *, now: float | None = None) -> str:
    current = tick(state, now=now)
    if current["specials"]:
        return current["specials"][0]["id"]
    return MOOD_TIERS[current["tier"]]


def style_for(special_id: str | None, tier: int) -> str:
    if special_id and special_id in SPECIALS:
        return str(SPECIALS[special_id]["style"])
    return TIER_STYLES[_clamp_tier(tier)]


_INTERNAL_CAUSES = {"归档重建后的稳定基线", "情绪自然回落", "管理员手动调整"}


def prompt_block(state: Mapping[str, Any] | None, *, now: float | None = None) -> str:
    current = tick(state, now=now)
    special_id = current["specials"][0]["id"] if current["specials"] else ""
    label_text = special_id or MOOD_TIERS[current["tier"]]
    if not special_id and current["tier"] == MOOD_CALM:
        return "【你现在的心情】平静，照平时状态自然聊就行。"
    lines = [f"【你现在的心情】{label_text}（{style_for(special_id, current['tier'])}）"]
    cause = str(
        (current["specials"][0]["cause"] if current["specials"] else current["cause"])
        or ""
    ).strip()
    if cause and cause not in _INTERNAL_CAUSES:
        lines.append(f"- 起因：{cause}")
    others = [item["id"] for item in current["specials"][1:]]
    if others:
        lines.append(f"- 隐约还带点：{'、'.join(others)}，自然带过即可。")
    return "\n".join(lines)


def state_for_api(state: Mapping[str, Any] | None, *, now: float | None = None) -> dict[str, Any]:
    current = tick(state, now=now)
    special_id = current["specials"][0]["id"] if current["specials"] else ""
    return {
        "tier": current["tier"],
        "label": special_id or MOOD_TIERS[current["tier"]],
        "cause": current["specials"][0]["cause"] if current["specials"] else current["cause"],
        "since_at": current["specials"][0]["since_at"] if current["specials"] else current["since_at"],
        "frozen_until": current["frozen_until"],
        "style": style_for(special_id, current["tier"]),
        "specials": current["specials"],
        "others": [item["id"] for item in current["specials"][1:]],
        "prompt": prompt_block(current, now=now),
    }
