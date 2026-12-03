from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from typing import Any, Mapping

from .. import state as rel_state
from .. import users
from ..character import mood as character_mood
from ..character import service as character_service
from ..character import virtue as character_virtue
from ..config import Settings
from ..db import Database
from .attention import ACTIVITY_META, compute_attention
from .planner import ensure_daily_schedule, sync_status
from .presets import BUPT_CLASS_PERIODS, PLACE_CATEGORIES, apply_bupt_preset
from .sleep import (
    SLEEP_STATE_LABELS,
    format_hhmm,
    next_awake_timestamp,
    normalize_sleep_profile,
    parse_bedtime,
    parse_hhmm,
)

WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

_PROFILE_QUERY_HINTS = (
    "吃", "饭", "食堂", "菜", "香锅", "凉面", "早饭", "午饭", "晚饭", "宵夜", "外卖",
    "咖啡", "奶茶", "瑞幸", "库迪", "哪", "在哪", "教三", "教四", "教二", "主楼",
    "科研楼", "图书馆", "宿舍", "学十", "操场", "游泳", "体育馆", "明光村", "小西天",
    "蓟门桥", "西土城", "课", "课表", "组会", "学校", "北邮", "校区", "逛",
)

_LIFE_CONTEXT_HINTS = (
    "干嘛", "做什么", "做啥", "忙啥", "忙吗", "忙不忙", "在忙", "在哪", "去哪", "到哪",
    "回宿舍", "宿舍", "实验室", "教室", "教三", "教四", "教二", "主楼", "图书馆",
    "操场", "游泳", "体育馆", "学校", "北邮", "校区", "明光村", "西土城", "出门",
    "吃饭", "吃啥", "吃什么", "吃了", "吃没", "早饭", "早餐", "午饭", "午餐", "晚饭",
    "晚餐", "宵夜", "夜宵", "饿", "食堂", "新一", "新二", "新三", "新四", "楼上楼",
    "学苑", "外卖", "奶茶", "咖啡", "麻辣香锅", "凉面", "包子", "吃饭没",
    "睡了", "睡没", "睡觉", "起床", "起晚", "赖床", "午休", "午睡", "熬夜", "通宵",
    "几点睡", "几点起", "困不困", "醒了", "早安", "晚安",
    "课表", "有课", "上课", "下课", "旁听", "组会", "例会", "日程", "安排", "计划",
    "有空", "今天干", "明天干", "待会", "一会儿", "等会", "下午干", "晚上干", "周末",
    "论文", "实验", "跑模型", "开会", "健身", "跑步", "锻炼", "运动",
)


def needs_life_context(text: str | None) -> bool:
    """仅当对话涉及“在干嘛/在哪/吃睡/课表日程/校园地点”时才检索并注入生活上下文。"""
    raw = str(text or "").strip().lower()
    if not raw:
        return False
    return any(hint in raw for hint in _LIFE_CONTEXT_HINTS)

_TOOL_FOOTPRINT_LABELS: dict[str, str] = {
    "browse_douyin": "刷了会儿抖音",
    "web_search": "上网查了资料",
    "web_fetch": "读了一篇网页资料",
    "ask_claude": "让 Claude 帮忙做研究/整理任务",
    "search_meme_wiki": "查了一个网络梗",
}


def _clean_text(value: Any, limit: int = 200) -> str:
    return " ".join(str(value or "").split()).strip()[:limit]


def _parse_json_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [_clean_text(x, 120) for x in raw if _clean_text(x, 120)]
    text = str(raw or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return [_clean_text(x, 120) for x in data if _clean_text(x, 120)]
    except (TypeError, ValueError):
        pass
    return [_clean_text(part, 120) for part in text.replace("，", ",").replace("\n", ",").split(",") if _clean_text(part, 120)]


# ---------------- Role Static Life Profile CRUD ----------------


async def get_role_life(db: Database, role_id: int) -> dict[str, Any]:
    role_id = int(role_id)
    row = await db.fetchone(
        "SELECT * FROM role_life_profiles WHERE role_id=?", (role_id,)
    )
    profile = None
    if row is not None:
        profile = dict(row)
        try:
            sleep_raw = json.loads(str(profile.get("sleep_profile") or "{}"))
        except (TypeError, ValueError):
            sleep_raw = {}
        profile["sleep_profile"] = normalize_sleep_profile(sleep_raw)

    place_rows = await db.fetchall(
        "SELECT * FROM role_life_places WHERE role_id=? ORDER BY category, id",
        (role_id,),
    )
    places: list[dict[str, Any]] = []
    for item in place_rows:
        entry = dict(item)
        entry["items"] = _parse_json_list(entry.get("items"))
        entry["category_label"] = PLACE_CATEGORIES.get(
            str(entry.get("category") or ""), str(entry.get("category") or "")
        )
        places.append(entry)

    course_rows = await db.fetchall(
        "SELECT * FROM role_life_courses WHERE role_id=? ORDER BY weekday, start_time, id",
        (role_id,),
    )
    courses: list[dict[str, Any]] = []
    for item in course_rows:
        entry = dict(item)
        wd = int(entry.get("weekday") or 0)
        entry["weekday_label"] = WEEKDAY_NAMES[wd] if 0 <= wd < 7 else ""
        courses.append(entry)

    return {
        "role_id": role_id,
        "profile": profile,
        "places": places,
        "courses": courses,
        "categories": PLACE_CATEGORIES,
        "periods": BUPT_CLASS_PERIODS,
    }


async def upsert_role_profile(
    db: Database, role_id: int, payload: Mapping[str, Any]
) -> dict[str, Any]:
    role_id = int(role_id)
    now = time.time()
    existing = await db.fetchone(
        "SELECT * FROM role_life_profiles WHERE role_id=?", (role_id,)
    )
    current_sleep: dict[str, Any] = {}
    if existing and existing.get("sleep_profile"):
        try:
            current_sleep = json.loads(str(existing["sleep_profile"]))
        except (TypeError, ValueError):
            current_sleep = {}
    incoming_sleep = payload.get("sleep_profile")
    if isinstance(incoming_sleep, Mapping):
        merged_sleep = normalize_sleep_profile({**current_sleep, **incoming_sleep})
    else:
        merged_sleep = normalize_sleep_profile(current_sleep)

    def pick(key: str, limit: int = 120) -> str:
        if key in payload and payload[key] is not None:
            return _clean_text(payload[key], limit)
        return str((existing or {}).get(key) or "")

    await db.execute(
        "INSERT OR REPLACE INTO role_life_profiles("
        "role_id,school_name,campus,college,major_grade,dorm_name,lab_name,"
        "city,sleep_profile,habits_summary,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            role_id,
            pick("school_name", 80),
            pick("campus", 80),
            pick("college", 100),
            pick("major_grade", 100),
            pick("dorm_name", 80),
            pick("lab_name", 80),
            pick("city", 120),
            json.dumps(merged_sleep, ensure_ascii=False),
            pick("habits_summary", 1200),
            now,
        ),
    )
    return await get_role_life(db, role_id)


async def add_role_place(
    db: Database, role_id: int, payload: Mapping[str, Any]
) -> dict[str, Any]:
    name = _clean_text(payload.get("name"), 80)
    if not name:
        raise ValueError("地点名称不能为空")
    category = str(payload.get("category") or "canteen").strip()
    if category not in PLACE_CATEGORIES:
        category = "canteen"
    items = _parse_json_list(payload.get("items"))
    now = time.time()
    cursor = await db.execute(
        "INSERT INTO role_life_places("
        "role_id,category,name,short_name,location_hint,open_hours,items,tags,notes,active,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            int(role_id),
            category,
            name,
            _clean_text(payload.get("short_name"), 40) or name[:12],
            _clean_text(payload.get("location_hint"), 200),
            _clean_text(payload.get("open_hours"), 120),
            json.dumps(items, ensure_ascii=False),
            _clean_text(payload.get("tags"), 200),
            _clean_text(payload.get("notes"), 500),
            1 if payload.get("active", True) else 0,
            now,
        ),
    )
    row = await db.fetchone(
        "SELECT * FROM role_life_places WHERE id=?", (int(cursor.lastrowid or 0),)
    )
    assert row is not None
    out = dict(row)
    out["items"] = items
    return out


async def update_role_place(
    db: Database, role_id: int, place_id: int, payload: Mapping[str, Any]
) -> dict[str, Any]:
    existing = await db.fetchone(
        "SELECT * FROM role_life_places WHERE id=? AND role_id=?",
        (int(place_id), int(role_id)),
    )
    if existing is None:
        raise KeyError("地点不存在")
    name = _clean_text(payload.get("name"), 80) if "name" in payload else str(existing["name"])
    if not name:
        raise ValueError("地点名称不能为空")
    category = str(payload.get("category") or existing["category"]).strip()
    if category not in PLACE_CATEGORIES:
        category = str(existing["category"])
    items = (
        _parse_json_list(payload.get("items"))
        if "items" in payload
        else _parse_json_list(existing.get("items"))
    )
    await db.execute(
        "UPDATE role_life_places SET category=?, name=?, short_name=?, location_hint=?, "
        "open_hours=?, items=?, tags=?, notes=?, active=?, updated_at=? WHERE id=? AND role_id=?",
        (
            category,
            name,
            _clean_text(payload.get("short_name"), 40) if "short_name" in payload else str(existing["short_name"]),
            _clean_text(payload.get("location_hint"), 200) if "location_hint" in payload else str(existing["location_hint"]),
            _clean_text(payload.get("open_hours"), 120) if "open_hours" in payload else str(existing["open_hours"]),
            json.dumps(items, ensure_ascii=False),
            _clean_text(payload.get("tags"), 200) if "tags" in payload else str(existing["tags"]),
            _clean_text(payload.get("notes"), 500) if "notes" in payload else str(existing["notes"]),
            (1 if payload["active"] else 0) if "active" in payload else int(existing["active"]),
            time.time(),
            int(place_id),
            int(role_id),
        ),
    )
    row = await db.fetchone("SELECT * FROM role_life_places WHERE id=?", (int(place_id),))
    assert row is not None
    out = dict(row)
    out["items"] = items
    return out


async def delete_role_place(db: Database, role_id: int, place_id: int) -> None:
    await db.execute(
        "DELETE FROM role_life_places WHERE id=? AND role_id=?",
        (int(place_id), int(role_id)),
    )


async def add_role_course(
    db: Database, role_id: int, payload: Mapping[str, Any]
) -> dict[str, Any]:
    name = _clean_text(payload.get("name"), 80)
    if not name:
        raise ValueError("课程或日程名称不能为空")
    kind = str(payload.get("kind") or "course").strip()
    if kind not in {"course", "meeting", "routine"}:
        kind = "course"
    weekday = max(0, min(6, int(payload.get("weekday") or 0)))
    start_time = format_hhmm(parse_hhmm(payload.get("start_time"), 9 * 60 + 50))
    end_time = format_hhmm(parse_hhmm(payload.get("end_time"), 11 * 60 + 25))
    interrupt = str(payload.get("interruptibility") or "low").strip()
    if interrupt not in {"very_low", "low", "medium", "high"}:
        interrupt = "low"
    importance = max(1, min(5, int(payload.get("importance") or 3)))
    cursor = await db.execute(
        "INSERT INTO role_life_courses("
        "role_id,kind,name,weekday,start_time,end_time,location,teacher_or_note,"
        "importance,interruptibility,active,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            int(role_id),
            kind,
            name,
            weekday,
            start_time,
            end_time,
            _clean_text(payload.get("location"), 80),
            _clean_text(payload.get("teacher_or_note"), 240),
            importance,
            interrupt,
            1 if payload.get("active", True) else 0,
            time.time(),
        ),
    )
    row = await db.fetchone(
        "SELECT * FROM role_life_courses WHERE id=?", (int(cursor.lastrowid or 0),)
    )
    assert row is not None
    return dict(row)


async def update_role_course(
    db: Database, role_id: int, course_id: int, payload: Mapping[str, Any]
) -> dict[str, Any]:
    existing = await db.fetchone(
        "SELECT * FROM role_life_courses WHERE id=? AND role_id=?",
        (int(course_id), int(role_id)),
    )
    if existing is None:
        raise KeyError("课程不存在")
    name = _clean_text(payload.get("name"), 80) if "name" in payload else str(existing["name"])
    if not name:
        raise ValueError("课程或日程名称不能为空")
    kind = str(payload.get("kind") or existing["kind"]).strip()
    if kind not in {"course", "meeting", "routine"}:
        kind = str(existing["kind"])
    weekday = max(0, min(6, int(payload.get("weekday", existing["weekday"]))))
    start_time = format_hhmm(
        parse_hhmm(payload.get("start_time", existing["start_time"]), 9 * 60 + 50)
    )
    end_time = format_hhmm(
        parse_hhmm(payload.get("end_time", existing["end_time"]), 11 * 60 + 25)
    )
    interrupt = str(payload.get("interruptibility") or existing["interruptibility"]).strip()
    if interrupt not in {"very_low", "low", "medium", "high"}:
        interrupt = str(existing["interruptibility"])
    importance = max(1, min(5, int(payload.get("importance", existing["importance"]))))
    await db.execute(
        "UPDATE role_life_courses SET kind=?, name=?, weekday=?, start_time=?, end_time=?, "
        "location=?, teacher_or_note=?, importance=?, interruptibility=?, active=?, updated_at=? "
        "WHERE id=? AND role_id=?",
        (
            kind,
            name,
            weekday,
            start_time,
            end_time,
            _clean_text(payload.get("location"), 80) if "location" in payload else str(existing["location"]),
            _clean_text(payload.get("teacher_or_note"), 240) if "teacher_or_note" in payload else str(existing["teacher_or_note"]),
            importance,
            interrupt,
            (1 if payload["active"] else 0) if "active" in payload else int(existing["active"]),
            time.time(),
            int(course_id),
            int(role_id),
        ),
    )
    row = await db.fetchone("SELECT * FROM role_life_courses WHERE id=?", (int(course_id),))
    assert row is not None
    return dict(row)


async def delete_role_course(db: Database, role_id: int, course_id: int) -> None:
    await db.execute(
        "DELETE FROM role_life_courses WHERE id=? AND role_id=?",
        (int(course_id), int(role_id)),
    )


async def search_places(
    db: Database,
    role_id: int | None,
    *,
    query: str = "",
    category: str = "",
    limit: int = 6,
) -> list[dict[str, Any]]:
    if not role_id:
        return []
    rows = await db.fetchall(
        "SELECT * FROM role_life_places WHERE role_id=? AND active=1 ORDER BY category, id",
        (int(role_id),),
    )
    q = str(query or "").strip().lower()
    cat = str(category or "").strip().lower()
    scored: list[tuple[int, dict[str, Any]]] = []
    for row in rows:
        if cat and str(row.get("category") or "").lower() != cat:
            continue
        items = _parse_json_list(row.get("items"))
        entry = {**dict(row), "items": items}
        if not q:
            scored.append((1, entry))
            continue
        haystack = " ".join(
            [
                str(entry.get("name") or ""),
                str(entry.get("short_name") or ""),
                str(entry.get("category") or ""),
                PLACE_CATEGORIES.get(str(entry.get("category") or ""), ""),
                str(entry.get("location_hint") or ""),
                str(entry.get("tags") or ""),
                str(entry.get("notes") or ""),
                " ".join(items),
            ]
        ).lower()
        score = 0
        if q in haystack:
            score += 6
        for token in [t for t in q.replace("，", " ").replace(",", " ").split() if t]:
            if token in haystack:
                score += 3
        for i in range(max(0, len(q) - 1)):
            gram = q[i : i + 2]
            if gram.strip() and gram in haystack:
                score += 1
        if score > 0:
            scored.append((score, entry))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [entry for _, entry in scored[: max(1, int(limit))]]


async def format_week_courses(db: Database, role_id: int | None) -> list[dict[str, Any]]:
    if not role_id:
        return []
    rows = await db.fetchall(
        "SELECT * FROM role_life_courses WHERE role_id=? AND active=1 "
        "ORDER BY weekday, start_time, id",
        (int(role_id),),
    )
    out = []
    for row in rows:
        wd = int(row.get("weekday") or 0)
        out.append(
            {
                "id": int(row["id"]),
                "weekday": wd,
                "weekday_label": WEEKDAY_NAMES[wd] if 0 <= wd < 7 else "",
                "kind": row.get("kind") or "course",
                "name": row.get("name") or "",
                "start_time": row.get("start_time") or "",
                "end_time": row.get("end_time") or "",
                "location": row.get("location") or "",
                "note": row.get("teacher_or_note") or "",
                "interruptibility": row.get("interruptibility") or "low",
            }
        )
    return out


# ---------------- User Dynamic Status, Schedule & Attention ----------------


async def get_user_life_snapshot(
    db: Database,
    settings: Settings,
    user_id: int,
    *,
    now: float | None = None,
    llm: Any = None,
    use_llm: bool = False,
    enable_random_sleep: bool = True,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    user_id = int(user_id)
    synced = await sync_status(
        db,
        settings,
        user_id,
        now,
        llm=llm,
        use_llm=use_llm,
        enable_random_sleep=enable_random_sleep,
    )
    mood_state = character_mood.normalize(
        await db.get_state(user_id, "character.mood"), now
    )
    virtue_state = character_virtue.normalize(
        await db.get_state(user_id, "character.virtue"), now
    )
    mood_legacy, rel = await rel_state.load_state(db, user_id)
    energy = float(mood_legacy.get("energy", 70.0))
    current_item = synced.get("current_item")
    attention = compute_attention(
        synced["status"],
        mood_state=mood_state,
        virtue_axes=virtue_state.get("axes"),
        energy=energy,
        relationship=rel,
        now=now,
        interrupt_override=(
            str(current_item.get("interruptibility"))
            if current_item and not int(synced["status"].get("is_override") or 0)
            else None
        ),
    )

    user = await users.get_user(db, user_id)
    role_id = user.get("persona_role_id") if user else None
    profile_row = (
        await db.fetchone(
            "SELECT school_name, campus, college, major_grade, dorm_name, lab_name, city "
            "FROM role_life_profiles WHERE role_id=?",
            (int(role_id),),
        )
        if role_id
        else None
    )

    items_out = []
    for it in synced["items"]:
        entry = dict(it)
        entry["start_time"] = format_hhmm(int(entry["start_min"]))
        entry["end_time"] = format_hhmm(int(entry["end_min"]))
        entry["activity_label"] = ACTIVITY_META.get(
            str(entry.get("activity_type") or ""), {}
        ).get("label", str(entry.get("activity_type") or ""))
        items_out.append(entry)

    status_out = dict(synced["status"])
    status_out["activity_label"] = ACTIVITY_META.get(
        str(status_out.get("activity_type") or ""), {}
    ).get("label", str(status_out.get("activity_type") or ""))
    status_out["sleep_state_label"] = SLEEP_STATE_LABELS.get(
        str(status_out.get("sleep_state") or "awake"), "清醒"
    )

    logs_out = []
    for lg in synced["logs"]:
        entry = dict(lg)
        entry["time_str"] = datetime.fromtimestamp(
            float(entry.get("ts") or now), settings.tz
        ).strftime("%H:%M")
        logs_out.append(entry)

    return {
        "user_id": user_id,
        "role_id": role_id,
        "day_date": synced["day_date"],
        "now": now,
        "profile_summary": dict(profile_row) if profile_row else None,
        "status": status_out,
        "attention": attention,
        "schedule": {
            "day_date": synced["day_date"],
            "wake_time": synced["schedule"].get("wake_time"),
            "planned_bedtime": synced["schedule"].get("planned_bedtime"),
            "day_theme": synced["schedule"].get("day_theme") or "",
            "generated_by": synced["schedule"].get("generated_by") or "rule",
            "sleep_events": synced["sleep_events"],
            "sleep_note": synced["sleep_note"],
        },
        "items": items_out,
        "logs": logs_out,
        "activity_meta": ACTIVITY_META,
    }


async def set_user_status(
    db: Database,
    settings: Settings,
    user_id: int,
    *,
    activity: str,
    activity_type: str = "leisure",
    place_name: str = "",
    detail: str = "",
    duration_minutes: float | None = 45.0,
    sleep_state: str = "awake",
    is_override: bool = True,
    source: str = "model",
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    user_id = int(user_id)
    now_dt = datetime.fromtimestamp(now, settings.tz)
    day_date = now_dt.strftime("%Y-%m-%d")

    activity = _clean_text(activity, 120)
    if not activity:
        raise ValueError("activity 不能为空")
    if activity_type not in ACTIVITY_META:
        activity_type = "leisure"
    if sleep_state not in SLEEP_STATE_LABELS:
        sleep_state = "sleeping" if activity_type == "sleep" else "awake"
    if activity_type == "sleep" and sleep_state == "awake":
        sleep_state = "sleeping"

    place_name = _clean_text(place_name, 80)
    detail = _clean_text(detail, 240)
    dur = max(5.0, min(600.0, float(duration_minutes or 45.0)))
    expected_end_at = now + dur * 60.0

    await db.execute(
        "INSERT OR REPLACE INTO user_life_status("
        "user_id,activity,activity_type,place_name,detail,schedule_item_id,"
        "started_at,expected_end_at,is_override,sleep_state,updated_at) "
        "VALUES(?,?,?,?,?,NULL,?,?,?,?,?)",
        (
            user_id,
            activity,
            activity_type,
            place_name,
            detail,
            now,
            expected_end_at,
            1 if is_override else 0,
            sleep_state,
            now,
        ),
    )

    summary = activity
    if detail and detail not in summary:
        summary = f"{activity}：{detail}"
    log_kind = (
        "meal"
        if activity_type == "meal"
        else ("sleep_event" if activity_type == "sleep" or sleep_state != "awake" else "status_change")
    )
    await db.execute(
        "INSERT INTO user_life_logs(user_id,day_date,ts,kind,place_name,summary,meta) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            user_id,
            day_date,
            now,
            log_kind,
            place_name,
            summary[:240],
            json.dumps(
                {
                    "source": source,
                    "activity_type": activity_type,
                    "sleep_state": sleep_state,
                    "duration_minutes": dur,
                },
                ensure_ascii=False,
            ),
        ),
    )
    try:
        await character_service.record_event(
            db,
            user_id,
            "life_status",
            source=source,
            summary=f"{place_name + ' · ' if place_name else ''}{activity}",
            meta={"activity_type": activity_type, "sleep_state": sleep_state},
            ts=now,
            level=1,
        )
    except Exception:  # noqa: BLE001
        pass
    return await get_user_life_snapshot(db, settings, user_id, now=now)


async def clear_status_override(
    db: Database, settings: Settings, user_id: int, *, now: float | None = None
) -> dict[str, Any]:
    await db.execute(
        "UPDATE user_life_status SET is_override=0, expected_end_at=0 WHERE user_id=?",
        (int(user_id),),
    )
    return await get_user_life_snapshot(db, settings, int(user_id), now=now)


async def add_schedule_item(
    db: Database,
    settings: Settings,
    user_id: int,
    payload: Mapping[str, Any],
    *,
    day_date: str | None = None,
    source: str = "manual",
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    user_id = int(user_id)
    now_dt = datetime.fromtimestamp(now, settings.tz)
    day_date = day_date or now_dt.strftime("%Y-%m-%d")
    await ensure_daily_schedule(db, settings, user_id, now, day_date=day_date)

    title = _clean_text(payload.get("title"), 100)
    if not title:
        raise ValueError("日程标题不能为空")
    start_min = parse_hhmm(payload.get("start_time"), now_dt.hour * 60 + now_dt.minute)
    end_min = parse_hhmm(payload.get("end_time"), start_min + 45)
    if end_min <= start_min:
        end_min = start_min + 30
    activity_type = str(payload.get("activity_type") or "leisure").strip()
    if activity_type not in ACTIVITY_META:
        activity_type = "leisure"
    interrupt = str(
        payload.get("interruptibility")
        or ACTIVITY_META[activity_type]["default_level"]
    ).strip()
    status_val = str(payload.get("status") or "planned").strip()
    if status_val not in {"planned", "active", "done", "skipped"}:
        status_val = "planned"

    cursor = await db.execute(
        "INSERT INTO user_schedule_items("
        "user_id,day_date,start_min,end_min,title,activity_type,place_name,detail,"
        "status,source,interruptibility,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            user_id,
            day_date,
            start_min,
            end_min,
            title,
            activity_type,
            _clean_text(payload.get("place_name"), 80),
            _clean_text(payload.get("detail"), 240),
            status_val,
            source,
            interrupt,
            now,
            now,
        ),
    )
    row = await db.fetchone(
        "SELECT * FROM user_schedule_items WHERE id=?", (int(cursor.lastrowid or 0),)
    )
    assert row is not None
    out = dict(row)
    out["start_time"] = format_hhmm(int(out["start_min"]))
    out["end_time"] = format_hhmm(int(out["end_min"]))
    return out


async def update_schedule_item(
    db: Database,
    settings: Settings,
    user_id: int,
    item_id: int,
    payload: Mapping[str, Any],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    existing = await db.fetchone(
        "SELECT * FROM user_schedule_items WHERE id=? AND user_id=?",
        (int(item_id), int(user_id)),
    )
    if existing is None:
        raise KeyError("日程项不存在")
    title = _clean_text(payload.get("title"), 100) if "title" in payload else str(existing["title"])
    if not title:
        raise ValueError("日程标题不能为空")
    start_min = (
        parse_hhmm(payload.get("start_time"), int(existing["start_min"]))
        if "start_time" in payload
        else int(existing["start_min"])
    )
    end_min = (
        parse_hhmm(payload.get("end_time"), int(existing["end_min"]))
        if "end_time" in payload
        else int(existing["end_min"])
    )
    if end_min <= start_min:
        end_min = start_min + 30
    activity_type = str(payload.get("activity_type") or existing["activity_type"]).strip()
    if activity_type not in ACTIVITY_META:
        activity_type = str(existing["activity_type"])
    status_val = str(payload.get("status") or existing["status"]).strip()
    if status_val not in {"planned", "active", "done", "skipped"}:
        status_val = str(existing["status"])
    interrupt = str(payload.get("interruptibility") or existing["interruptibility"]).strip()

    await db.execute(
        "UPDATE user_schedule_items SET start_min=?, end_min=?, title=?, activity_type=?, "
        "place_name=?, detail=?, status=?, interruptibility=?, updated_at=? "
        "WHERE id=? AND user_id=?",
        (
            start_min,
            end_min,
            title,
            activity_type,
            _clean_text(payload.get("place_name"), 80) if "place_name" in payload else str(existing["place_name"]),
            _clean_text(payload.get("detail"), 240) if "detail" in payload else str(existing["detail"]),
            status_val,
            interrupt,
            now,
            int(item_id),
            int(user_id),
        ),
    )
    if status_val in {"done", "skipped"} and status_val != existing["status"]:
        kind = "schedule_done" if status_val == "done" else "schedule_skip"
        prefix = "完成" if status_val == "done" else "临时跳过"
        await db.execute(
            "INSERT INTO user_life_logs(user_id,day_date,ts,kind,place_name,summary,meta) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                int(user_id),
                str(existing["day_date"]),
                now,
                kind,
                _clean_text(payload.get("place_name", existing["place_name"]), 80),
                f"{prefix}：{title}"[:240],
                json.dumps({"schedule_item_id": int(item_id)}, ensure_ascii=False),
            ),
        )

    row = await db.fetchone("SELECT * FROM user_schedule_items WHERE id=?", (int(item_id),))
    assert row is not None
    out = dict(row)
    out["start_time"] = format_hhmm(int(out["start_min"]))
    out["end_time"] = format_hhmm(int(out["end_min"]))
    return out


async def delete_schedule_item(db: Database, user_id: int, item_id: int) -> None:
    await db.execute(
        "DELETE FROM user_schedule_items WHERE id=? AND user_id=?",
        (int(item_id), int(user_id)),
    )


async def append_life_log(
    db: Database,
    settings: Settings,
    user_id: int,
    summary: str,
    *,
    kind: str = "manual",
    place_name: str = "",
    meta: dict[str, Any] | None = None,
    now: float | None = None,
) -> int:
    now = time.time() if now is None else float(now)
    day_date = datetime.fromtimestamp(now, settings.tz).strftime("%Y-%m-%d")
    summary = _clean_text(summary, 240)
    if not summary:
        raise ValueError("足迹摘要不能为空")
    cursor = await db.execute(
        "INSERT INTO user_life_logs(user_id,day_date,ts,kind,place_name,summary,meta) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            int(user_id),
            day_date,
            now,
            kind,
            _clean_text(place_name, 80),
            summary,
            json.dumps(meta or {}, ensure_ascii=False),
        ),
    )
    return int(cursor.lastrowid or 0)


async def record_tool_footprint(
    db: Database,
    settings: Settings,
    user_id: int,
    tool_name: str,
    args: Mapping[str, Any] | None = None,
    *,
    now: float | None = None,
) -> None:
    """把真实发生的外部行为（刷抖音、查资料、给 Claude 提任务等）自动沉淀为今日足迹。"""
    label = _TOOL_FOOTPRINT_LABELS.get(str(tool_name or ""))
    if not label:
        return
    now = time.time() if now is None else float(now)
    args = dict(args or {})
    extra = ""
    if tool_name == "web_search" and args.get("query"):
        extra = f"（搜「{_clean_text(args['query'], 40)}」）"
    elif tool_name == "web_fetch" and args.get("url"):
        extra = f"（{_clean_text(args['url'], 60)}）"
    elif tool_name == "ask_claude" and args.get("title"):
        extra = f"（{_clean_text(args['title'], 50)}）"
    elif tool_name == "search_meme_wiki" and args.get("query"):
        extra = f"（{_clean_text(args['query'], 30)}）"
    status_row = await db.fetchone(
        "SELECT place_name FROM user_life_status WHERE user_id=?", (int(user_id),)
    )
    place = str((status_row or {}).get("place_name") or "")
    await append_life_log(
        db,
        settings,
        int(user_id),
        f"{label}{extra}",
        kind="tool_action",
        place_name=place,
        meta={"tool": tool_name},
        now=now,
    )


async def extend_bedtime_for_late_chat(
    db: Database, settings: Settings, user_id: int, now: float | None = None
) -> None:
    """深夜和对方真实聊天时，自然小幅顺延今晚入睡点，避免一边聊一边状态显示睡着了。"""
    now = time.time() if now is None else float(now)
    now_dt = datetime.fromtimestamp(now, settings.tz)
    now_min = now_dt.hour * 60 + now_dt.minute
    if not (now_min >= 22 * 60 + 30 or now_min < 2 * 60 + 30):
        return
    # 凌晨 00:00–02:30 归属于昨天那一晚的入睡时间
    target_dt = now_dt - timedelta(days=1) if now_min < 2 * 60 + 30 else now_dt
    target_date = target_dt.strftime("%Y-%m-%d")
    sched = await db.fetchone(
        "SELECT * FROM user_daily_schedules WHERE user_id=? AND day_date=?",
        (int(user_id), target_date),
    )
    if sched is None:
        return
    bed_min = parse_bedtime(sched.get("planned_bedtime"), 23 * 60 + 30)
    effective_now_min = now_min + (24 * 60 if now_min < 2 * 60 + 30 else 0)
    if effective_now_min < bed_min - 15:
        return
    new_bed = min(26 * 60 + 30, effective_now_min + 25)
    if new_bed <= bed_min:
        return
    try:
        events = json.loads(str(sched.get("sleep_events") or "{}"))
    except (TypeError, ValueError):
        events = {}
    events["chat_extended_mins"] = int(events.get("chat_extended_mins") or 0) + (new_bed - bed_min)
    await db.execute(
        "UPDATE user_daily_schedules SET planned_bedtime=?, sleep_events=?, updated_at=? "
        "WHERE id=?",
        (
            format_hhmm(new_bed),
            json.dumps(events, ensure_ascii=False),
            now,
            int(sched["id"]),
        ),
    )


async def is_sleeping_for_proactive(
    db: Database,
    settings: Settings,
    user_id: int,
    now: float | None = None,
    *,
    enable_random_sleep: bool = True,
) -> tuple[bool, float]:
    """供调度器检查：当前是否真睡着了；若是则返回 (True, 下次自然醒来时间戳)。

    注意：半夜随机醒来 (night_awake) 和犯困未睡 (drowsy) 不视为熟睡锁死。
    """
    now = time.time() if now is None else float(now)
    snapshot = await get_user_life_snapshot(
        db,
        settings,
        int(user_id),
        now=now,
        enable_random_sleep=enable_random_sleep,
    )
    sleep_state = str(snapshot["status"].get("sleep_state") or "awake")
    if sleep_state != "sleeping":
        return False, now
    now_dt = datetime.fromtimestamp(now, settings.tz)
    wake_min = parse_hhmm(snapshot["schedule"].get("wake_time"), 8 * 60)
    return True, next_awake_timestamp(now_dt, wake_min, settings.tz)


# ---------------- Context Block Rendering ----------------


async def render_context_blocks(
    db: Database,
    settings: Settings,
    user_id: int,
    *,
    query: str = "",
    now: float | None = None,
    llm: Any = None,
    use_llm: bool = False,
    enable_random_sleep: bool = True,
    compact: bool = False,
) -> list[str]:
    """生成注入给模型的真实状态、注意力、今日足迹日程与生活档案块。"""
    now = time.time() if now is None else float(now)
    snap = await get_user_life_snapshot(
        db,
        settings,
        user_id,
        now=now,
        llm=llm,
        use_llm=use_llm,
        enable_random_sleep=enable_random_sleep,
    )
    status = snap["status"]
    att = snap["attention"]
    sched = snap["schedule"]
    now_dt = datetime.fromtimestamp(now, settings.tz)
    now_min = now_dt.hour * 60 + now_dt.minute

    # 1) [此刻状态与注意力]
    place_part = f"在{status['place_name']}，" if status.get("place_name") else ""
    detail_part = f"（{status['detail']}）" if status.get("detail") else ""
    elapsed = att["elapsed_minutes"]
    elapsed_str = f"已约 {elapsed} 分钟" if elapsed >= 1 else "刚开始"
    exp_part = ""
    if status.get("expected_end_at"):
        exp_str = datetime.fromtimestamp(float(status["expected_end_at"]), settings.tz).strftime("%H:%M")
        exp_part = f"，预计到 {exp_str}"
    if compact:
        status_lines = [
            f"- 此刻：{place_part}正在「{status['activity']}」{detail_part}（{elapsed_str}{exp_part}）",
            f"- 状态：{status['sleep_state_label']}｜{att['attention_label']}；{att['guidance']}",
        ]
    else:
        state_bits = [status["sleep_state_label"]]
        if att["attention_label"] and att["attention_label"] not in state_bits:
            state_bits.append(att["attention_label"])
        unique_factors = [
            f for f in (att.get("factors") or []) if f and f not in state_bits
        ]
        factor_str = f"（{'、'.join(unique_factors)}）" if unique_factors else ""
        status_lines = [
            f"- 此刻：{place_part}正在「{status['activity']}」{detail_part}（{elapsed_str}{exp_part}）",
            f"- 状态：{'｜'.join(state_bits)}（{att['interruptibility_label']}）{factor_str}｜今日起睡 {sched.get('wake_time')}–{sched.get('planned_bedtime')}",
            f"- 提示：{att['guidance']}（以此处与今日日程为准，不瞎编。）",
        ]
    blocks = ["[此刻状态与注意力]\n" + "\n".join(status_lines)]

    # 2) [今日足迹与日程]
    day_lines: list[str] = []
    if not compact and sched.get("day_theme"):
        day_lines.append(f"- 今日主线：{sched['day_theme']}")
    events = sched.get("sleep_events") or {}
    sleep_bits: list[str] = []
    if events.get("wake_note"):
        sleep_bits.append(f"今早：{events['wake_note']}")
    if isinstance(events.get("night_wake"), Mapping) and now_min >= parse_hhmm(sched.get("wake_time"), 480):
        nw = events["night_wake"]
        sleep_bits.append(f"凌晨 {nw.get('start')} 左右醒过一会儿")
    if events.get("late_reason") and not compact:
        sleep_bits.append(f"今晚可能晚睡：{events['late_reason']}")
    if sleep_bits:
        day_lines.append("- 作息：" + "；".join(sleep_bits))

    logs = snap["logs"]
    if logs:
        recent_logs = list(reversed(logs[: (3 if compact else 5)]))
        log_parts = [
            f"{lg['time_str']} {('[' + lg['place_name'] + '] ') if lg.get('place_name') else ''}{lg['summary']}"
            for lg in recent_logs
        ]
        day_lines.append("- 今天已做：" + "；".join(log_parts))
    else:
        day_lines.append("- 今天已做：暂无其他记录，别虚构已吃过饭或去过哪。")

    upcoming = [
        it for it in snap["items"]
        if it.get("status") in {"planned", "active"} and int(it["end_min"]) > now_min
    ][: (2 if compact else 3)]
    if upcoming:
        up_parts = [
            f"{it['start_time']}-{it['end_time']} {it['title']}"
            + (f"@{it['place_name']}" if it.get("place_name") else "")
            for it in upcoming
        ]
        day_lines.append("- 接下来：" + "；".join(up_parts))
    blocks.append("[今日足迹与日程]\n" + "\n".join(day_lines))

    # 3) [生活档案锚点]（仅在问及吃喝地点/课表/校园或非精简模式时注入）
    prof = snap.get("profile_summary")
    q = str(query or "").strip()
    wants_profile = bool(q and any(hint in q for hint in _PROFILE_QUERY_HINTS))
    if prof and (wants_profile or not compact):
        anchor_lines = [
            f"- 校园：{prof.get('school_name')}（{prof.get('campus')}），宿舍 {prof.get('dorm_name')}，实验室 {prof.get('lab_name')}",
        ]
        if wants_profile:
            matched_places = await search_places(db, snap.get("role_id"), query=q, limit=2)
            if matched_places:
                for p in matched_places:
                    items_txt = "、".join(p.get("items")[:5])
                    anchor_lines.append(
                        f"- 【{p['name']}】({p.get('open_hours') or '常规开放'})：{items_txt}"
                        + (f"；{p['notes']}" if p.get("notes") else "")
                    )
        blocks.append("[生活档案锚点]\n" + "\n".join(anchor_lines))

    return blocks
