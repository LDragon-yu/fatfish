from __future__ import annotations

import json
import re
import time
from typing import Any, Mapping

from ..db import Database
from . import behavior, mbti, mood, tarot, virtue

KEY_VIRTUE = "character.virtue"
KEY_MOOD = "character.mood"
KEY_MBTI = "character.mbti"
KEY_TAROT = "character.tarot"

SPECIAL_SENSITIVITY_KIND = {
    "吃醋": "anger",
    "被冷落的怨": "anger",
    "尴尬": "awkward",
    "非常尴尬": "awkward",
    "害怕": "fear",
    "非常恐惧": "fear",
    "无聊": "bored",
    "特别无聊": "bored",
    "动容": "moved",
    "感动": "moved",
    "心疼": "moved",
    "幸福": "happy",
    "得意": "happy",
    "害羞": "happy",
}

_EMOTION_SPECIAL = {
    "sad": ("委屈", "对方说的这件事让我心里发沉"),
    "shy": ("害羞", "被夸/被逗到了"),
    "lonely": ("思念", "隔了很久没怎么说话"),
    "bored": ("无聊", "没什么事发生"),
    "jealous": ("吃醋", "听到别人被偏疼"),
    "proud": ("得意", "自己的本事被看见了"),
    "worry": ("害怕", "有让人不安的事"),
}

_WARM = (
    "陪你", "我在", "别难过", "抱抱", "抱一下", "没事的", "辛苦了",
    "喜欢你", "想你", "别怕", "慢慢来",
)
_SOOTHE = (
    "我来了", "在呢", "刚忙完", "久等了", "抱歉让你等", "不怪你",
    "别自责", "原谅你", "说到做到", "补给你", "现在就陪你",
)

_BUSY_SIGNOFF = re.compile(
    r"(去忙|先忙|忙你的|忙你|各自忙|别回|不用回|真没回|我先去|"
    r"去睡|先睡|晚安|去吧|不打扰)"
)
_ACTIVE_BID = re.compile(
    r"([?？]|在吗|在不在|在干嘛|在做什么|干嘛呢|怎么样|吃了吗|"
    r"要不要|想不想|有空吗|睡了吗|想你|你.{0,6}吗)"
)
_RETURN_SKIP = re.compile(
    r"(改天|下次|再说|算了|不用了|没空|先忙|去忙|各自忙|别回|忙你的)"
)


async def _has_unanswered_bid(
    db: Database, user_id: int
) -> bool:
    """只有她明确抛出一个需要回应的问句时，才把沉默理解成冷落。"""
    try:
        rows = await db.recent_messages(int(user_id), 8)
    except Exception:  # noqa: BLE001
        return False
    if rows and str(rows[-1].get("role")) == "user":
        rows = rows[:-1]
    last_assistant = ""
    for row in reversed(rows):
        if str(row.get("role")) == "assistant":
            last_assistant = str(row.get("text") or "").strip()
            break
    if not last_assistant:
        return False
    if _BUSY_SIGNOFF.search(last_assistant):
        return False
    return bool(_ACTIVE_BID.search(last_assistant))

# 只把这些“具体行动”写进行为账本；send_text/send_voice/no_op 等日常发送不写。
_ACTION_TOOL_LEVELS: dict[str, int] = {
    "web_search": 1,
    "web_fetch": 1,
    "browse_douyin": 2,
    "send_sticker": 1,
    "check_claude_task": 1,
    "schedule_think": 1,
    "remember": 1,
    "update_tag": 1,
}


def _clip(value: str, limit: int = 240) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


async def _load_key(db: Database, user_id: int, key: str) -> Any:
    return await db.get_state(user_id, key)


async def _save_key(db: Database, user_id: int, key: str, value: Any) -> None:
    await db.set_state(user_id, key, value)


async def record_event(
    db: Database,
    user_id: int,
    kind: str,
    *,
    source: str = "",
    summary: str = "",
    meta: dict[str, Any] | None = None,
    ts: float | None = None,
    level: int = 1,
) -> int:
    return await db.add_character_event(
        int(user_id),
        kind,
        source=source,
        summary=_clip(summary, 500),
        meta=meta,
        ts=ts,
        level=level,
    )


async def _behavior_counts(
    db: Database, user_id: int, now: float
) -> tuple[dict[str, int], dict[str, int]]:
    counts24 = await db.character_event_counts(user_id, since=now - 86400)
    counts7 = await db.character_event_counts(user_id, since=now - 7 * 86400)
    return counts24, counts7


def _closed_before(now: float, seconds: float) -> float:
    return now - seconds


async def load_snapshot(
    db: Database,
    user_id: int,
    *,
    now: float | None = None,
    last_owner_at: float = 0.0,
) -> dict[str, Any]:
    """Load all character state, applying lazy time decay and tarot daily draw."""
    now = time.time() if now is None else float(now)
    user_id = int(user_id)
    virtue_before = virtue.normalize(
        await _load_key(db, user_id, KEY_VIRTUE), now
    )
    virtue_state, virtue_moves = virtue.decay(virtue_before, now)
    if virtue_state != virtue_before or virtue_moves:
        await _save_key(db, user_id, KEY_VIRTUE, virtue_state)

    mood_before = mood.normalize(await _load_key(db, user_id, KEY_MOOD), now)
    mood_state = mood.tick(mood_before, now=now, last_owner_at=last_owner_at)
    if mood_state != mood_before:
        await _save_key(db, user_id, KEY_MOOD, mood_state)

    tarot_before = tarot.normalize(await _load_key(db, user_id, KEY_TAROT), now)
    tarot_state, drew = tarot.daily_tick(tarot_before, now=now)
    if drew:
        await _save_key(db, user_id, KEY_TAROT, tarot_state)
        await record_event(
            db,
            user_id,
            "tarot_draw",
            source="character",
            summary=f"{tarot_state['name']} · {tarot_state['orientation']}",
            meta={
                "name": tarot_state["name"],
                "orientation": tarot_state["orientation"],
            },
            ts=now,
        )

    mbti_before = mbti.normalize(await _load_key(db, user_id, KEY_MBTI), now)
    counts24, counts7 = await _behavior_counts(db, user_id, now)
    readout = mbti.readout(
        mbti_before,
        virtue_state["axes"],
        counts24h=counts24,
        counts7d=counts7,
        mood_tier=mood_state["tier"],
        special_ids=[item["id"] for item in mood_state["specials"]],
        now=now,
    )
    if readout["state"] != mbti_before:
        await _save_key(db, user_id, KEY_MBTI, readout["state"])

    return {
        "now": now,
        "virtue": virtue_state,
        "virtue_moves": virtue_moves,
        "mood": mood_state,
        "mbti": readout,
        "tarot": tarot_state,
        "counts24": counts24,
        "counts7": counts7,
    }


def _sensitivity(snapshot: Mapping[str, Any], special_id: str) -> float:
    kind = SPECIAL_SENSITIVITY_KIND.get(special_id)
    axes = snapshot["virtue"]["axes"]
    base = 1.0
    if kind == "anger":
        base = 1 - float(axes.get("耐心", 0)) / 10
    elif kind == "moved":
        base = 1 + float(axes.get("仁爱", 0)) / 10
    elif kind in {"fear", "awkward"}:
        base = 1 + float(axes.get("谦卑", 0)) / 10
    elif kind == "bored":
        base = 1 - float(axes.get("勤勉", 0)) / 10
    elif kind == "happy":
        base = 1 + float(axes.get("仁爱", 0)) / 10
    base = max(0.2, min(1.8, base))
    today = tarot.sensitivity(snapshot["tarot"], kind or "")
    return max(0.2, min(1.8, base * today))


def _apply_special(snapshot: dict[str, Any], special_id: str, cause: str) -> bool:
    sensitivity = _sensitivity(snapshot, special_id)
    strength = 1 if sensitivity < 1.15 else 2 if sensitivity < 1.45 else 3
    state, item = mood.apply_special(
        snapshot["mood"],
        special_id,
        cause=cause,
        now=snapshot["now"],
        strength=strength,
        duration_factor=sensitivity,
    )
    if item is None:
        return False
    snapshot["mood"] = state
    return True


async def on_user_message(
    db: Database,
    user_id: int,
    text: str,
    *,
    now: float | None = None,
    last_owner_at: float = 0.0,
    is_owner: bool = True,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    user_id = int(user_id)
    snapshot = await load_snapshot(
        db, user_id, now=now, last_owner_at=last_owner_at
    )
    value = str(text or "")
    existing_specials = {
        str(item.get("id") or "")
        for item in snapshot["mood"]["specials"]
    }

    virtue_state, virtue_changes = virtue.apply_text(
        snapshot["virtue"], value, now=now
    )
    snapshot["virtue"] = virtue_state
    if virtue_changes:
        await _save_key(db, user_id, KEY_VIRTUE, virtue_state)
        await record_event(
            db,
            user_id,
            "virtue_change",
            source="user",
            summary="、".join(
                f"{item['name']} {item['from']}→{item['to']}" for item in virtue_changes
            ),
            meta={"changes": virtue_changes},
            ts=now,
            level=1,
        )

    from .emotion_triggers import detect_emotion_triggers, detect_soothing_clears

    # 被晾太久的怨：只在我回来之前触发一次。
    gap = now - float(last_owner_at or 0)
    has_ignored = any(
        item["id"] == "被冷落的怨" for item in snapshot["mood"]["specials"]
    )
    if (
        last_owner_at
        and gap >= 90 * 60
        and not has_ignored
        and await _has_unanswered_bid(db, user_id)
    ):
        if _apply_special(snapshot, "被冷落的怨", "等了很久都没人理我"):
            await _save_key(db, user_id, KEY_MOOD, snapshot["mood"])
            await record_event(
                db,
                user_id,
                "mood_change",
                source="time",
                summary="被冷落的怨",
                ts=now,
            )

    triggers = detect_emotion_triggers(value, is_owner=is_owner)
    for trigger in triggers:
        if _apply_special(snapshot, trigger["id"], trigger["cause"]):
            await _save_key(db, user_id, KEY_MOOD, snapshot["mood"])
            await record_event(
                db,
                user_id,
                "mood_change",
                source="user",
                summary=f"{trigger['id']}：{trigger['cause']}",
                meta={"special": trigger["id"]},
                ts=now,
            )

    has = [item["id"] for item in snapshot["mood"]["specials"]]
    if "思念" in has:
        state, changed = mood.clear_special(snapshot["mood"], "思念", now=now)
        if changed:
            snapshot["mood"] = state
            await _save_key(db, user_id, KEY_MOOD, state)
            await record_event(
                db,
                user_id,
                "mood_change",
                source="user",
                summary="思念：对方回来了",
                meta={"cleared": "思念"},
                ts=now,
            )
    clears = detect_soothing_clears(
        value, is_owner=is_owner, has=has
    )
    for clear in clears:
        state, changed = mood.clear_special(
            snapshot["mood"], clear["id"], now=now
        )
        if changed:
            snapshot["mood"] = state
            await _save_key(db, user_id, KEY_MOOD, state)
            await record_event(
                db,
                user_id,
                "mood_change",
                source="user",
                summary=f"{clear['id']}：{clear['why']}",
                meta={"cleared": clear["id"]},
                ts=now,
            )

    if len(value.strip()) >= 2 and not _RETURN_SKIP.search(value):
        current_has = {
            str(item.get("id") or "")
            for item in snapshot["mood"]["specials"]
        }
        for special_id in ("被冷落的怨", "失落"):
            if special_id not in existing_specials or special_id not in current_has:
                continue
            state, changed = mood.clear_special(
                snapshot["mood"], special_id, now=now
            )
            if changed:
                snapshot["mood"] = state
                await _save_key(db, user_id, KEY_MOOD, state)
                await record_event(
                    db,
                    user_id,
                    "mood_change",
                    source="user",
                    summary=f"{special_id}：对方回来了",
                    meta={"cleared": special_id},
                    ts=now,
                )

    if any(word in value for word in _WARM) or any(
        word in value for word in _SOOTHE
    ):
        softened, change = mood.soften(
            snapshot["mood"], cause="被哄了一点", now=now
        )
        if change:
            snapshot["mood"] = softened
            await _save_key(db, user_id, KEY_MOOD, softened)
            await record_event(
                db,
                user_id,
                "mood_change",
                source="user",
                summary=f"{change['from']}→{change['to']}：被哄了一点",
                ts=now,
            )

    snapshot["mood"] = mood.mark_activity(snapshot["mood"], now=now)
    await _save_key(db, user_id, KEY_MOOD, snapshot["mood"])
    return snapshot


_SELF_WARM = ("陪你", "我在", "别难过", "抱抱", "抱一下", "没事", "别怕", "辛苦了")
_SELF_OLD = ("你上次", "之前说", "上次说", "上回", "你那时候")
_SELF_METAPHOR = ("比如", "就像", "好比", "像那种")


async def on_assistant_message(
    db: Database,
    user_id: int,
    text: str,
    *,
    trigger: str = "user",
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    user_id = int(user_id)
    snapshot = await load_snapshot(db, user_id, now=now)
    value = str(text or "")

    from .emotion_triggers import detect_self_emotions

    for item in detect_self_emotions(value):
        if _apply_special(snapshot, item["id"], item["cause"]):
            await _save_key(db, user_id, KEY_MOOD, snapshot["mood"])
            await record_event(
                db,
                user_id,
                "mood_change",
                source="self",
                summary=f"{item['id']}：{item['cause']}",
                meta={"special": item["id"]},
                ts=now,
            )

    if trigger == "proactive":
        await record_event(
            db,
            user_id,
            "proactive_sent",
            source="scheduler",
            summary=_clip(value, 300),
            ts=now,
            level=2,
        )
    if any(word in value for word in _SELF_WARM):
        await record_event(
            db,
            user_id,
            "哄人",
            source="self",
            summary=_clip(value, 160),
            ts=now,
        )
    if any(word in value for word in _SELF_OLD):
        await record_event(
            db,
            user_id,
            "翻旧账",
            source="self",
            summary=_clip(value, 160),
            ts=now,
        )
    if any(word in value for word in _SELF_METAPHOR):
        await record_event(
            db,
            user_id,
            "打了比方",
            source="self",
            summary=_clip(value, 160),
            ts=now,
        )
    return snapshot


async def on_tool_call(
    db: Database,
    user_id: int,
    name: str,
    args: Mapping[str, Any] | None,
    *,
    ok: bool = True,
    now: float | None = None,
) -> None:
    now = time.time() if now is None else float(now)
    summary = str(name or "")
    if not ok:
        # 失败是值得看的；普通发送失败也不要静默。
        await record_event(
            db,
            int(user_id),
            "error",
            source="tool",
            summary=f"工具失败：{summary}",
            meta={"tool": summary},
            ts=now,
            level=2,
        )
        return
    level = _ACTION_TOOL_LEVELS.get(summary)
    if level is None:
        # 发消息、切话题、更新内部状态等日常工具不写行为账本。
        return
    payload: dict[str, Any] = {"tool": summary, "ok": bool(ok)}
    if args:
        try:
            payload["args"] = json.dumps(
                args, ensure_ascii=False, default=str
            )[:500]
        except (TypeError, ValueError):
            payload["args"] = str(args)[:300]
    await record_event(
        db,
        int(user_id),
        "tool_call",
        source="tool",
        summary=summary,
        meta=payload,
        ts=now,
        level=level,
    )


async def apply_emotion_deltas(
    db: Database,
    user_id: int,
    deltas: Mapping[str, Any] | None,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    user_id = int(user_id)
    snapshot = await load_snapshot(db, user_id, now=now)
    values: dict[str, float] = {}
    for key, raw in (deltas or {}).items():
        try:
            values[str(key)] = float(raw)
        except (TypeError, ValueError):
            continue
    if not values:
        return snapshot

    positive = sum(value for key, value in values.items() if key in {"joy", "arousal", "proud"})
    negative = sum(
        -value for key, value in values.items() if key in {"anger", "annoyed", "sad", "grumpy"}
    )
    tier_delta = 0
    if positive > negative and positive >= 2:
        tier_delta = 1
    elif negative > positive and negative >= 2:
        tier_delta = -1
    if tier_delta:
        state, change = mood.apply_tier(
            snapshot["mood"],
            snapshot["mood"]["tier"] + tier_delta,
            cause="模型记录的即时情绪",
            now=now,
        )
        if change:
            snapshot["mood"] = state
            await _save_key(db, user_id, KEY_MOOD, state)
            await record_event(
                db,
                user_id,
                "mood_change",
                source="tool",
                summary=f"{change['from']}→{change['to']}",
                ts=now,
            )

    for key, (special_id, cause) in _EMOTION_SPECIAL.items():
        if abs(values.get(key, 0)) < 2:
            continue
        state, item = mood.apply_special(
            snapshot["mood"],
            special_id,
            cause=cause,
            now=now,
            strength=1,
            duration_factor=1.0,
        )
        if item:
            snapshot["mood"] = state
            await _save_key(db, user_id, KEY_MOOD, state)
            await record_event(
                db,
                user_id,
                "mood_change",
                source="tool",
                summary=f"{special_id}：{cause}",
                meta={"special": special_id},
                ts=now,
            )
    return snapshot


async def prompt_blocks(
    db: Database,
    user_id: int,
    *,
    now: float | None = None,
) -> list[str]:
    snapshot = await load_snapshot(db, user_id, now=now)
    # 日常提示词只保留简洁真实的 [情绪] 状态；美德轴与每日牌灵留在后台调节情绪敏感度，不向聊天灌输 RPG 标签。
    mood_state = snapshot["mood"]
    specials = mood_state.get("specials") or []
    special_id = specials[0]["id"] if specials else ""
    tier = int(mood_state.get("tier", mood.MOOD_CALM))
    if not special_id and tier == mood.MOOD_CALM:
        return ["[情绪]\n平静轻松"]
    label_text = special_id or mood.MOOD_TIERS[tier]
    style_text = mood.style_for(special_id, tier)
    line = f"{label_text}（{style_text}）"
    cause = str(
        (specials[0].get("cause") if specials else mood_state.get("cause")) or ""
    ).strip()
    if cause and cause not in mood._INTERNAL_CAUSES:
        line += f"；原因：{cause}"
    others = [item["id"] for item in specials[1:]]
    if others:
        line += f"；略带{'、'.join(others)}"
    return [f"[情绪]\n{line}"]


async def admin_snapshot(
    db: Database, user_id: int, *, event_min_level: int = 1
) -> dict[str, Any]:
    snapshot = await load_snapshot(db, user_id)
    events = await db.list_character_events(
        user_id, limit=80, min_level=event_min_level
    )
    decision_rows = await db.recent_decisions(user_id, limit=30)
    decisions: list[dict[str, Any]] = []
    for row in decision_rows:
        try:
            payload = json.loads(str(row.get("decision") or "{}"))
        except (TypeError, ValueError):
            payload = {}
        decisions.append(
            {
                "id": row.get("id"),
                "ts": row.get("ts"),
                "trigger": row.get("trigger"),
                "summary": row.get("summary") or "",
                "model": row.get("model") or "",
                "reasoning": row.get("reasoning") or "",
                "decision": payload,
            }
        )
    knowledge = await db.list_knowledge_notes(user_id, 5)
    return {
        "virtue": virtue.state_for_api(snapshot["virtue"]),
        "mood": mood.state_for_api(snapshot["mood"]),
        "mbti": mbti.state_for_api(snapshot["mbti"]),
        "tarot": tarot.state_for_api(snapshot["tarot"]),
        "events": [behavior.serialize_event(row) for row in events],
        "decisions": decisions,
        "knowledge": knowledge,
        "definitions": {
            "virtue_axes": [
                {
                    "virtue": virtue_name,
                    "sin": sin_name,
                    "description": virtue.DESCRIPTIONS.get(virtue_name, ""),
                    "sin_description": virtue.DESCRIPTIONS.get(sin_name, ""),
                    "scene": virtue.SCENES.get(virtue_name, ""),
                }
                for virtue_name, sin_name in virtue.AXES
            ],
            "mood_tiers": [
                {"value": index, "label": label, "style": mood.TIER_STYLES[index]}
                for index, label in enumerate(mood.MOOD_TIERS)
            ],
            "mood_specials": [
                {
                    "id": special_id,
                    "kind": spec.get("kind"),
                    "after_seconds": spec.get("after", 0),
                    "style": spec.get("style", ""),
                    "hint": spec.get("hint", ""),
                }
                for special_id, spec in mood.SPECIALS.items()
            ],
            "mbti_functions": [
                {"key": item["key"], "name": item["name"], "grab": item["grab"]}
                for item in mbti.FUNCTIONS
            ],
            "behavior_labels": list(behavior.EVENT_LABELS.items()),
        },
    }


async def set_virtue_axes(
    db: Database, user_id: int, axes: Mapping[str, Any]
) -> dict[str, Any]:
    now = time.time()
    state = virtue.apply_admin_axes(
        await _load_key(db, user_id, KEY_VIRTUE), axes, now=now
    )
    await _save_key(db, user_id, KEY_VIRTUE, state)
    await record_event(
        db,
        user_id,
        "admin_edit",
        source="admin",
        summary="修改性格轴",
        meta={"axes": state["axes"]},
        ts=now,
        level=2,
    )
    return await admin_snapshot(db, user_id)


async def set_mood(
    db: Database,
    user_id: int,
    *,
    tier: int | None = None,
    cause: str = "",
    special: str = "",
    clear_special: str = "",
    clear_all: bool = False,
) -> dict[str, Any]:
    now = time.time()
    state = mood.normalize(await _load_key(db, user_id, KEY_MOOD), now)
    if clear_all:
        state = mood.clear_all_specials(state, now=now)
    if clear_special:
        state, _ = mood.clear_special(state, clear_special, now=now)
    if special:
        state, _ = mood.apply_special(
            state, special, cause=cause, now=now, strength=1
        )
    if tier is not None:
        state, _ = mood.apply_tier(
            state, int(tier), cause=cause, now=now, force=True
        )
    state["updated_at"] = now
    await _save_key(db, user_id, KEY_MOOD, state)
    await record_event(
        db,
        user_id,
        "admin_edit",
        source="admin",
        summary="修改心情",
        meta={"tier": state["tier"], "specials": [x["id"] for x in state["specials"]]},
        ts=now,
        level=2,
    )
    return await admin_snapshot(db, user_id)


async def reroll_tarot(db: Database, user_id: int) -> dict[str, Any]:
    now = time.time()
    state = tarot.reroll(await _load_key(db, user_id, KEY_TAROT), now=now)
    await _save_key(db, user_id, KEY_TAROT, state)
    await record_event(
        db,
        user_id,
        "tarot_draw",
        source="admin",
        summary=f"{state['name']} · {state['orientation']}（手动重抽）",
        meta={"name": state["name"], "orientation": state["orientation"]},
        ts=now,
    )
    return await admin_snapshot(db, user_id)


async def set_tarot_enabled(db: Database, user_id: int, enabled: bool) -> dict[str, Any]:
    now = time.time()
    state = tarot.set_enabled(
        await _load_key(db, user_id, KEY_TAROT), bool(enabled), now=now
    )
    await _save_key(db, user_id, KEY_TAROT, state)
    return await admin_snapshot(db, user_id)


async def reset_character(db: Database, user_id: int) -> dict[str, Any]:
    now = time.time()
    await _save_key(db, user_id, KEY_VIRTUE, virtue.default_state(now))
    await _save_key(db, user_id, KEY_MOOD, mood.default_state(now))
    await _save_key(db, user_id, KEY_MBTI, mbti.default_state(now))
    await _save_key(db, user_id, KEY_TAROT, tarot.default_state(now))
    await record_event(
        db,
        user_id,
        "admin_edit",
        source="admin",
        summary="重置人格与心情",
        ts=now,
        level=2,
    )
    return await admin_snapshot(db, user_id)


async def list_events(
    db: Database,
    user_id: int,
    *,
    limit: int = 100,
    kind: str = "",
    min_level: int = 1,
    before_ts: float | None = None,
    before_id: int | None = None,
) -> list[dict[str, Any]]:
    rows = await db.list_character_events(
        user_id,
        limit=limit,
        kind=kind,
        min_level=min_level,
        before_ts=before_ts,
        before_id=before_id,
    )
    return [behavior.serialize_event(row) for row in rows]
