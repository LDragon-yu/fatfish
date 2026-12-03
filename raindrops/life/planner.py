from __future__ import annotations

import hashlib
import json
import logging
import random
import time
from datetime import datetime, timedelta
from typing import Any, Mapping

from .. import state as rel_state
from .. import users
from ..character import mood as character_mood
from ..config import Settings
from ..db import Database
from .attention import ACTIVITY_META
from .sleep import (
    evaluate_sleep_state,
    format_hhmm,
    normalize_sleep_profile,
    parse_bedtime,
    parse_hhmm,
    roll_daily_sleep,
)

logger = logging.getLogger(__name__)

_WEEKDAY_RESEARCH_TASKS = (
    "复现最近那篇大模型安全评测基线，顺便整理实验表格",
    "盯服务器上的评测脚本跑完，顺手把报错日志清干净",
    "在工位精读两篇新出的安全对齐 paper 并记笔记",
    "调一下防御实验的超参，准备画消融对比图",
    "写阶段实验代码，顺便跑几组对照 case",
)

_WEEKDAY_STUDY_TASKS = (
    "找个靠窗带插座的位置看论文和专业资料",
    "安静整理这周读过的文献要点和待验证想法",
    "看一会儿专业书，顺便翻两章闲书换换脑子",
)

_EVENING_LEISURE_TASKS = (
    "窝在宿舍刷会儿视频、听听歌放松一下",
    "洗完澡吹好头发，边敷面膜边翻翻手机",
    "找部评分不错的悬疑或纪录片看半集",
    "整理桌面、拆今天在菜鸟驿站取的快递，顺便歇会儿",
)

_WEEKEND_OUTING_TASKS = (
    "背着电脑换个环境，慢悠悠喝杯咖啡看看书",
    "去看看有没有想看的作者电影或老片展映，顺便散步",
    "出门转转买点日用品和零食，顺便透透气",
)


def _rng(user_id: int, day_date: str, salt: str) -> random.Random:
    digest = hashlib.sha256(
        f"raindrops-plan:{int(user_id)}:{day_date}:{salt}".encode("utf-8")
    ).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def _find_slot(
    occupied: list[tuple[int, int]],
    preferred_start: int,
    duration: int,
    window_start: int,
    window_end: int,
    step: int = 5,
) -> tuple[int, int] | None:
    """在 [window_start, window_end] 内尽量贴近 preferred_start 找一块空闲区间。"""
    window_start = max(0, int(window_start))
    window_end = min(24 * 60 + 240, int(window_end))
    if window_end - window_start < duration:
        return None
    candidates: list[int] = []
    pos = max(window_start, min(window_end - duration, preferred_start))
    candidates.append(pos)
    for offset in range(step, max(pos - window_start, window_end - duration - pos) + step, step):
        if pos + offset <= window_end - duration:
            candidates.append(pos + offset)
        if pos - offset >= window_start:
            candidates.append(pos - offset)
    for start in candidates:
        end = start + duration
        if not any(_overlaps(start, end, s, e) for s, e in occupied):
            return start, end
    return None


def _parse_items_json(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    try:
        data = json.loads(str(raw or "[]"))
    except (TypeError, ValueError):
        return []
    if isinstance(data, list):
        return [str(x).strip() for x in data if str(x).strip()]
    return []


def _pick_place(
    places: list[dict[str, Any]],
    categories: tuple[str, ...],
    rng: random.Random,
    *,
    tag_hint: str = "",
) -> dict[str, Any] | None:
    pool = [p for p in places if p.get("category") in categories and int(p.get("active", 1))]
    if not pool:
        return None
    if tag_hint:
        tagged = [
            p for p in pool
            if tag_hint in str(p.get("tags") or "")
            or tag_hint in str(p.get("notes") or "")
            or any(tag_hint in item for item in _parse_items_json(p.get("items")))
        ]
        if tagged:
            pool = tagged
    return rng.choice(pool)


def _pick_meal_desc(place: dict[str, Any] | None, meal_name: str, rng: random.Random) -> tuple[str, str]:
    if place is None:
        return "食堂", f"随便吃点{meal_name}"
    place_name = str(place.get("name") or place.get("short_name") or "食堂")
    dishes = _parse_items_json(place.get("items"))
    if meal_name == "早饭":
        breakfast_dishes = [
            d for d in dishes
            if any(k in d for k in ("早", "煎饼", "饼", "豆浆", "抄手", "包子", "粥", "灌饼", "面"))
        ]
        if breakfast_dishes:
            dishes = breakfast_dishes
    if dishes:
        dish = rng.choice(dishes)
        return place_name, f"吃{dish}"
    return place_name, f"去{place.get('short_name') or place_name}吃{meal_name}"


async def _load_role_assets(
    db: Database, role_id: int | None
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[dict[str, Any]]]:
    if not role_id:
        return None, [], []
    profile = await db.fetchone(
        "SELECT * FROM role_life_profiles WHERE role_id=?", (int(role_id),)
    )
    places = await db.fetchall(
        "SELECT * FROM role_life_places WHERE role_id=? AND active=1 ORDER BY category, id",
        (int(role_id),),
    )
    courses = await db.fetchall(
        "SELECT * FROM role_life_courses WHERE role_id=? AND active=1 ORDER BY weekday, start_time, id",
        (int(role_id),),
    )
    return profile, places, courses


def _build_rule_schedule(
    user_id: int,
    day_date: str,
    weekday: int,
    profile: dict[str, Any] | None,
    places: list[dict[str, Any]],
    courses: list[dict[str, Any]],
    *,
    mood_tier: int = 3,
    special_moods: list[str] | None = None,
    energy: float = 70.0,
    enable_random_sleep: bool = True,
    salt: str = "sleep",
) -> dict[str, Any]:
    """用角色档案、固定课表和拟真随机作息构造一整天无冲突的真实日程。"""
    rng = _rng(user_id, day_date, salt)
    is_weekend = weekday >= 5
    today_courses = [c for c in courses if int(c.get("weekday", -1)) == weekday]
    tomorrow_courses = [
        c for c in courses if int(c.get("weekday", -1)) == ((weekday + 1) % 7)
    ]
    has_early_today = any(
        parse_hhmm(c.get("start_time"), 999) <= 8 * 60 + 30 for c in today_courses
    )
    has_early_tomorrow = any(
        parse_hhmm(c.get("start_time"), 999) <= 8 * 60 + 30 for c in tomorrow_courses
    )

    sleep_cfg = None
    if profile and profile.get("sleep_profile"):
        try:
            sleep_cfg = json.loads(str(profile["sleep_profile"]))
        except (TypeError, ValueError):
            sleep_cfg = None
    sleep_plan = roll_daily_sleep(
        user_id,
        day_date,
        weekday,
        sleep_cfg,
        has_early_class_today=has_early_today,
        has_early_class_tomorrow=has_early_tomorrow,
        mood_tier=mood_tier,
        special_moods=special_moods,
        energy=energy,
        enable_random=enable_random_sleep,
        salt=salt,
    )
    wake_min: int = sleep_plan["wake_min"]
    bed_min: int = sleep_plan["bed_min"]
    sleep_events: dict[str, Any] = sleep_plan["sleep_events"]

    dorm_name = str((profile or {}).get("dorm_name") or "宿舍")
    lab_name = str((profile or {}).get("lab_name") or "实验室")
    lib_place = _pick_place(places, ("library",), rng)
    lib_name = str((lib_place or {}).get("name") or "图书馆")
    cafe_place = _pick_place(places, ("nearby", "cafe"), rng, tag_hint="咖啡")
    sports_place = _pick_place(places, ("sports",), rng)
    sports_name = str((sports_place or {}).get("name") or "操场/体育馆")

    items: list[dict[str, Any]] = []
    occupied: list[tuple[int, int]] = []

    def add_item(
        start_min: int,
        end_min: int,
        title: str,
        activity_type: str,
        place_name: str,
        detail: str,
        *,
        source: str = "daily_plan",
        interruptibility: str | None = None,
    ) -> None:
        if end_min <= start_min:
            return
        level = interruptibility or ACTIVITY_META.get(activity_type, {}).get(
            "default_level", "medium"
        )
        items.append(
            {
                "start_min": int(start_min),
                "end_min": int(end_min),
                "title": title,
                "activity_type": activity_type,
                "place_name": place_name,
                "detail": detail,
                "status": "planned",
                "source": source,
                "interruptibility": level,
            }
        )
        occupied.append((int(start_min), int(end_min)))

    # 1) 固定周课表 / 组会 / 固定运动（最高优先级）
    course_titles: list[str] = []
    for course in today_courses:
        start_m = parse_hhmm(course.get("start_time"), 9 * 60 + 50)
        end_m = parse_hhmm(course.get("end_time"), start_m + 95)
        if end_m <= start_m:
            end_m = start_m + 60
        kind = str(course.get("kind") or "course")
        if kind == "meeting":
            act_type = "meeting"
        elif kind == "routine":
            act_type = (
                "exercise"
                if any(k in str(course.get("name") or "") for k in ("跑", "游", "球", "运动", "锻炼"))
                else "research"
            )
        else:
            act_type = "class"
        title = str(course.get("name") or "课程")
        course_titles.append(title)
        add_item(
            start_m,
            end_m,
            title,
            act_type,
            str(course.get("location") or lab_name),
            str(course.get("teacher_or_note") or ""),
            source="weekly_template",
            interruptibility=str(course.get("interruptibility") or "low"),
        )

    # 2) 起床洗漱
    wake_end = min(wake_min + 22, 12 * 60)
    if not any(_overlaps(wake_min, wake_end, s, e) for s, e in occupied):
        wake_detail = str(sleep_events.get("wake_note") or "起床洗漱整理")
        add_item(
            wake_min,
            wake_end,
            "起床洗漱",
            "wake_routine",
            dorm_name,
            wake_detail,
            interruptibility="medium",
        )

    # 3) 早饭（10:00 前起床才有早饭，否则跳过直接等早午饭）
    if wake_min < 9 * 60 + 45:
        slot = _find_slot(
            occupied,
            wake_end + 5,
            25,
            wake_end,
            min(10 * 60 + 15, wake_min + 70),
        )
        if slot:
            bf_place = _pick_place(places, ("canteen",), rng, tag_hint="早餐")
            place_name, detail = _pick_meal_desc(bf_place, "早饭", rng)
            add_item(
                slot[0],
                slot[1],
                f"吃早饭（{bf_place.get('short_name') if bf_place else '食堂'}）",
                "meal",
                place_name,
                detail,
                interruptibility="high",
            )

    # 4) 午饭（优先错峰 11:10–12:45）
    lunch_pref = 11 * 60 + rng.choice([15, 25, 40, 55, 70])
    if wake_min >= 10 * 60:
        lunch_pref = max(lunch_pref, wake_min + 65)
    lunch_slot = _find_slot(occupied, lunch_pref, 40, 11 * 60 + 5, 13 * 60 + 25)
    if lunch_slot:
        lunch_cats = ("canteen", "food_outside") if is_weekend and rng.random() < 0.35 else ("canteen",)
        lunch_place = _pick_place(places, lunch_cats, rng)
        place_name, detail = _pick_meal_desc(lunch_place, "午饭", rng)
        short = (lunch_place or {}).get("short_name") or "食堂"
        add_item(
            lunch_slot[0],
            lunch_slot[1],
            f"吃午饭（{short}）",
            "meal",
            place_name,
            detail,
            interruptibility="high",
        )

    # 5) 午休（根据拟真睡眠判定）
    if sleep_events.get("nap_planned"):
        nap_start = (lunch_slot[1] + 15) if lunch_slot else 12 * 60 + 50
        nap_slot = _find_slot(occupied, nap_start, 40, 12 * 60 + 20, 14 * 60 + 30)
        if nap_slot:
            add_item(
                nap_slot[0],
                nap_slot[1],
                "回宿舍午休一会儿",
                "nap",
                dorm_name,
                "吃完饭有点犯困，回宿舍眯四十分钟",
                interruptibility="low",
            )

    # 6) 晚饭（17:20–19:15）
    dinner_pref = 17 * 60 + rng.choice([30, 45, 60, 75])
    dinner_slot = _find_slot(occupied, dinner_pref, 45, 17 * 60 + 10, 19 * 60 + 30)
    if dinner_slot:
        dinner_cats = (
            ("food_outside", "canteen")
            if (is_weekend or weekday == 4) and rng.random() < 0.42
            else ("canteen",)
        )
        dinner_place = _pick_place(places, dinner_cats, rng)
        place_name, detail = _pick_meal_desc(dinner_place, "晚饭", rng)
        short = (dinner_place or {}).get("short_name") or "食堂"
        add_item(
            dinner_slot[0],
            dinner_slot[1],
            f"吃晚饭（{short}）",
            "meal",
            place_name,
            detail,
            interruptibility="high",
        )

    # 7) 填充白天主要活动（上午、下午、晚间）
    # 上午主块
    morning_slot = _find_slot(occupied, max(wake_min + 55, 9 * 60 + 10), 100, wake_end + 15, 11 * 60 + 45)
    if morning_slot is None:
        morning_slot = _find_slot(occupied, max(wake_min + 55, 9 * 60 + 10), 65, wake_end + 15, 11 * 60 + 45)
    if morning_slot:
        if is_weekend:
            add_item(
                morning_slot[0],
                morning_slot[1],
                "上午慢悠悠休整/刷会儿手机",
                "leisure",
                dorm_name,
                "周末没早课，在宿舍喝杯水整理下东西，顺便看会儿手机",
                interruptibility="high",
            )
        else:
            add_item(
                morning_slot[0],
                morning_slot[1],
                "实验室跑实验与读论文",
                "research",
                lab_name,
                rng.choice(_WEEKDAY_RESEARCH_TASKS),
                interruptibility="low",
            )

    # 下午主块（可切分或一整段）
    aft_start_window = 13 * 60 + 30
    aft_slot = _find_slot(occupied, 14 * 60 + 15, 150, aft_start_window, 17 * 60 + 20)
    if aft_slot is None:
        aft_slot = _find_slot(occupied, 14 * 60 + 30, 90, aft_start_window, 17 * 60 + 25)
    if aft_slot:
        if is_weekend:
            if cafe_place and rng.random() < 0.55:
                place_name = str(cafe_place.get("name") or lib_name)
                add_item(
                    aft_slot[0],
                    aft_slot[1],
                    f"去{cafe_place.get('short_name') or '咖啡馆'}坐一下午",
                    "study",
                    place_name,
                    rng.choice(_WEEKEND_OUTING_TASKS),
                    interruptibility="medium",
                )
            else:
                add_item(
                    aft_slot[0],
                    aft_slot[1],
                    "去图书馆看书/补一点实验思路",
                    "study",
                    lib_name,
                    rng.choice(_WEEKDAY_STUDY_TASKS),
                    interruptibility="medium",
                )
        else:
            use_lib = rng.random() < 0.32
            if use_lib:
                add_item(
                    aft_slot[0],
                    aft_slot[1],
                    "在图书馆读论文与写笔记",
                    "study",
                    lib_name,
                    rng.choice(_WEEKDAY_STUDY_TASKS),
                    interruptibility="medium",
                )
            else:
                add_item(
                    aft_slot[0],
                    aft_slot[1],
                    "实验室写代码调实验",
                    "research",
                    lab_name,
                    rng.choice(_WEEKDAY_RESEARCH_TASKS),
                    interruptibility="low",
                )

    # 晚间学习 / 运动 / 休闲
    eve_start = (dinner_slot[1] + 20) if dinner_slot else 19 * 60
    if not is_weekend and rng.random() < 0.65:
        eve_work = _find_slot(occupied, eve_start, 105, 18 * 60 + 45, 21 * 60 + 30)
        if eve_work:
            add_item(
                eve_work[0],
                eve_work[1],
                "晚上收尾实验与看资料",
                "research",
                lab_name if rng.random() < 0.7 else lib_name,
                "把白天的实验结果跑完收个尾，顺便回消息",
                interruptibility="medium",
            )
    elif rng.random() < 0.35 and not any(it["activity_type"] == "exercise" for it in items):
        ex_slot = _find_slot(occupied, eve_start + 15, 55, 19 * 60, 21 * 60)
        if ex_slot:
            add_item(
                ex_slot[0],
                ex_slot[1],
                "晚上去操场散步/慢跑",
                "exercise",
                sports_name,
                "坐了一天去活动一下肩颈，绕操场跑几圈",
                interruptibility="low",
            )

    # 睡前宿舍休闲与洗漱（到 bed_min）
    wind_down_end = min(bed_min, 24 * 60)
    wind_down_start = max(21 * 60, wind_down_end - 90)
    if wind_down_end - wind_down_start >= 35:
        relax_slot = _find_slot(
            occupied, wind_down_start, wind_down_end - wind_down_start, 20 * 60 + 30, wind_down_end
        )
        if relax_slot is None:
            relax_slot = _find_slot(occupied, wind_down_start, 45, 20 * 60 + 30, wind_down_end)
        if relax_slot:
            extra = (
                f"；今晚有点晚睡倾向（{sleep_events['late_reason']}）"
                if sleep_events.get("late_reason")
                else ""
            )
            add_item(
                relax_slot[0],
                relax_slot[1],
                "回宿舍洗漱与睡前放松",
                "leisure",
                dorm_name,
                rng.choice(_EVENING_LEISURE_TASKS) + extra,
                interruptibility="high",
            )

    items.sort(key=lambda item: (item["start_min"], item["end_min"]))
    if course_titles:
        theme = f"今天有「{'、'.join(course_titles[:2])}」，其余时间按节奏科研和休息"
    elif is_weekend:
        theme = "周末没有固定课，睡个好觉，慢节奏安排吃饭、看书和放松"
    else:
        theme = "今天没排课，重心放在教三楼实验室推进实验，抽空好好吃饭休息"

    return {
        "wake_min": wake_min,
        "bed_min": bed_min,
        "wake_time": sleep_plan["wake_time"],
        "planned_bedtime": sleep_plan["planned_bedtime"],
        "sleep_events": sleep_events,
        "day_theme": theme,
        "items": items,
        "generated_by": "rule",
    }


async def _optional_llm_enrich(
    llm: Any,
    plan: dict[str, Any],
    profile: dict[str, Any] | None,
    places: list[dict[str, Any]],
    topics: list[dict[str, Any]],
    day_date: str,
) -> dict[str, Any]:
    """可选使用 LLM 润色当日主题和非固定块的细节描述（严格不改地点与课表）。"""
    if llm is None:
        return plan
    editable = [
        {"idx": idx, "time": f"{format_hhmm(it['start_min'])}-{format_hhmm(it['end_min'])}", "title": it["title"], "place": it["place_name"], "detail": it["detail"]}
        for idx, it in enumerate(plan["items"])
        if it.get("source") != "weekly_template"
    ]
    if not editable:
        return plan
    topic_text = "、".join(str(t.get("name") or "") for t in topics[:5] if t.get("name")) or "无"
    school = str((profile or {}).get("school_name") or "")
    prompt = (
        f"日期：{day_date}；学校：{school}；最近关注话题：{topic_text}。\n"
        f"以下是今天已按真实地点生成的日程草案，请轻微润色 day_theme 和部分项的 detail，使口吻更自然有生活感。\n"
        f"规则：严禁更改时间、严禁更改 place、严禁编造不在原草案里的食堂或课程。\n"
        f"草案：{json.dumps(editable, ensure_ascii=False)}\n"
        f'只输出 JSON：{{"day_theme":"...","details":{{"0":"润色后的细节"}}}}'
    )
    try:
        resp = await llm.chat(
            [
                {"role": "system", "content": "你是日程细节润色器，只输出 JSON，不编造新地点。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.6,
            max_tokens=450,
        )
        content = str(resp.content or "").strip()
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return plan
        payload = json.loads(content[start : end + 1])
        if isinstance(payload.get("day_theme"), str) and payload["day_theme"].strip():
            plan["day_theme"] = payload["day_theme"].strip()[:120]
        details = payload.get("details")
        if isinstance(details, dict):
            for key, value in details.items():
                try:
                    idx = int(key)
                except (TypeError, ValueError):
                    continue
                if (
                    0 <= idx < len(plan["items"])
                    and plan["items"][idx].get("source") != "weekly_template"
                    and isinstance(value, str)
                    and value.strip()
                ):
                    plan["items"][idx]["detail"] = value.strip()[:160]
        plan["generated_by"] = "llm"
    except Exception as exc:  # noqa: BLE001 - LLM enrich is best effort
        logger.warning("日程 LLM 润色失败，沿用规则规划：%s", exc)
    return plan


async def ensure_daily_schedule(
    db: Database,
    settings: Settings,
    user_id: int,
    now: float | None = None,
    *,
    llm: Any = None,
    use_llm: bool = False,
    enable_random_sleep: bool = True,
    force: bool = False,
    day_date: str | None = None,
    salt: str = "sleep",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """确保指定日期（默认今天）的用户日程存在；不存在或 force=True 时重新生成。"""
    now = time.time() if now is None else float(now)
    user_id = int(user_id)
    now_dt = datetime.fromtimestamp(now, settings.tz)
    if day_date is None:
        day_date = now_dt.strftime("%Y-%m-%d")
        weekday = now_dt.weekday()
    else:
        weekday = datetime.strptime(day_date, "%Y-%m-%d").weekday()

    existing = await db.fetchone(
        "SELECT * FROM user_daily_schedules WHERE user_id=? AND day_date=?",
        (user_id, day_date),
    )
    if existing is not None and not force:
        items = await db.fetchall(
            "SELECT * FROM user_schedule_items WHERE user_id=? AND day_date=? "
            "ORDER BY start_min, id",
            (user_id, day_date),
        )
        return existing, items

    user = await users.get_user(db, user_id)
    role_id = user.get("persona_role_id") if user else None
    profile, places, courses = await _load_role_assets(db, role_id)

    mood_raw = await db.get_state(user_id, "character.mood")
    mood_state = character_mood.normalize(mood_raw, now)
    mood_tier = int(mood_state.get("tier", 3))
    specials = [str(s.get("id") or "") for s in mood_state.get("specials") or []]
    mood_legacy, _ = await rel_state.load_state(db, user_id)
    energy = float(mood_legacy.get("energy", 70.0))

    plan = _build_rule_schedule(
        user_id,
        day_date,
        weekday,
        profile,
        places,
        courses,
        mood_tier=mood_tier,
        special_moods=specials,
        energy=energy,
        enable_random_sleep=enable_random_sleep,
        salt=salt if not force else f"regen-{int(now)}",
    )
    if use_llm and llm is not None and not settings.mock_llm:
        topics = await db.list_topics(user_id, ("open", "waiting"))
        plan = await _optional_llm_enrich(llm, plan, profile, places, topics, day_date)

    async with db.transaction() as conn:
        await conn.execute(
            "DELETE FROM user_schedule_items WHERE user_id=? AND day_date=?",
            (user_id, day_date),
        )
        await conn.execute(
            "INSERT OR REPLACE INTO user_daily_schedules("
            "user_id,day_date,role_id,wake_time,planned_bedtime,actual_sleep_at,"
            "actual_wake_at,sleep_events,day_theme,generated_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                user_id,
                day_date,
                role_id,
                plan["wake_time"],
                plan["planned_bedtime"],
                None,
                None,
                json.dumps(plan["sleep_events"], ensure_ascii=False),
                plan["day_theme"],
                plan["generated_by"],
                now,
                now,
            ),
        )
        for item in plan["items"]:
            await conn.execute(
                "INSERT INTO user_schedule_items("
                "user_id,day_date,start_min,end_min,title,activity_type,place_name,"
                "detail,status,source,interruptibility,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    user_id,
                    day_date,
                    int(item["start_min"]),
                    int(item["end_min"]),
                    item["title"],
                    item["activity_type"],
                    item["place_name"],
                    item["detail"],
                    item["status"],
                    item["source"],
                    item["interruptibility"],
                    now,
                    now,
                ),
            )

    schedule = await db.fetchone(
        "SELECT * FROM user_daily_schedules WHERE user_id=? AND day_date=?",
        (user_id, day_date),
    )
    items = await db.fetchall(
        "SELECT * FROM user_schedule_items WHERE user_id=? AND day_date=? "
        "ORDER BY start_min, id",
        (user_id, day_date),
    )
    assert schedule is not None
    return schedule, items


async def _has_item_log(db: Database, user_id: int, day_date: str, item_id: int) -> bool:
    row = await db.fetchone(
        "SELECT id FROM user_life_logs WHERE user_id=? AND day_date=? "
        "AND meta LIKE ? LIMIT 1",
        (int(user_id), day_date, f'%"schedule_item_id": {int(item_id)}%'),
    )
    return row is not None


async def sync_status(
    db: Database,
    settings: Settings,
    user_id: int,
    now: float | None = None,
    *,
    llm: Any = None,
    use_llm: bool = False,
    enable_random_sleep: bool = True,
) -> dict[str, Any]:
    """按当前真实时间推进日程项、沉淀客观足迹、并更新此刻状态。"""
    now = time.time() if now is None else float(now)
    user_id = int(user_id)
    now_dt = datetime.fromtimestamp(now, settings.tz)
    day_date = now_dt.strftime("%Y-%m-%d")
    now_min = now_dt.hour * 60 + now_dt.minute
    day_start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)

    schedule, items = await ensure_daily_schedule(
        db,
        settings,
        user_id,
        now,
        llm=llm,
        use_llm=use_llm,
        enable_random_sleep=enable_random_sleep,
    )

    # 昨日是否晚睡跨零点
    prev_date = (now_dt - timedelta(days=1)).strftime("%Y-%m-%d")
    prev_sched = await db.fetchone(
        "SELECT planned_bedtime FROM user_daily_schedules WHERE user_id=? AND day_date=?",
        (user_id, prev_date),
    )
    prev_bed_min = (
        parse_bedtime(prev_sched["planned_bedtime"])
        if prev_sched is not None
        else None
    )

    wake_min = parse_hhmm(schedule.get("wake_time"), 8 * 60)
    bed_min = parse_bedtime(schedule.get("planned_bedtime"), 23 * 60 + 30)
    try:
        sleep_events = json.loads(str(schedule.get("sleep_events") or "{}"))
    except (TypeError, ValueError):
        sleep_events = {}

    behavior = await rel_state.get_behavior(db, user_id)
    last_chat_ts = max(
        float(behavior.get("last_user_ts") or 0),
        float(behavior.get("last_assistant_ts") or 0),
    )
    sleep_state, sleep_note = evaluate_sleep_state(
        now_dt,
        wake_min,
        bed_min,
        sleep_events,
        prev_bed_min=prev_bed_min,
        last_chat_ts=last_chat_ts,
        now_ts=now,
    )

    # 推进已结束的日程块为 done，并幂等写入今日足迹
    current_item: dict[str, Any] | None = None
    for item in items:
        status_str = str(item.get("status") or "planned")
        start_m = int(item["start_min"])
        end_m = int(item["end_min"])
        item_id = int(item["id"])
        if status_str == "skipped":
            continue
        if end_m <= now_min:
            if status_str in {"planned", "active"}:
                await db.execute(
                    "UPDATE user_schedule_items SET status='done', updated_at=? WHERE id=?",
                    (now, item_id),
                )
                item["status"] = "done"
                if not await _has_item_log(db, user_id, day_date, item_id):
                    log_ts = (day_start + timedelta(minutes=end_m)).timestamp()
                    kind = "meal" if item.get("activity_type") == "meal" else "schedule_done"
                    detail = str(item.get("detail") or "").strip()
                    summary = str(item.get("title") or "")
                    if detail and detail not in summary:
                        summary = f"{summary}：{detail}"
                    await db.execute(
                        "INSERT INTO user_life_logs(user_id,day_date,ts,kind,place_name,summary,meta) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (
                            user_id,
                            day_date,
                            min(now, log_ts),
                            kind,
                            str(item.get("place_name") or ""),
                            summary[:240],
                            json.dumps({"schedule_item_id": item_id}, ensure_ascii=False),
                        ),
                    )
        elif start_m <= now_min < end_m:
            if status_str == "planned":
                await db.execute(
                    "UPDATE user_schedule_items SET status='active', updated_at=? WHERE id=?",
                    (now, item_id),
                )
                item["status"] = "active"
            if current_item is None and item["status"] == "active":
                current_item = item

    # 检查是否存在未过期的手动/模型覆盖状态
    existing_status = await db.fetchone(
        "SELECT * FROM user_life_status WHERE user_id=?", (user_id,)
    )
    keep_override = False
    if existing_status is not None and int(existing_status.get("is_override") or 0) == 1:
        exp = existing_status.get("expected_end_at")
        if exp is None or float(exp) > now:
            keep_override = True

    if keep_override and existing_status is not None:
        status_row = dict(existing_status)
    else:
        user = await users.get_user(db, user_id)
        role_id = user.get("persona_role_id") if user else None
        profile = (
            await db.fetchone(
                "SELECT dorm_name, lab_name FROM role_life_profiles WHERE role_id=?",
                (int(role_id),),
            )
            if role_id
            else None
        )
        dorm_name = str((profile or {}).get("dorm_name") or "宿舍")

        if sleep_state == "sleeping":
            activity = "正在睡觉"
            activity_type = "sleep"
            place_name = dorm_name
            detail = sleep_note
            sched_item_id = None
            started_at = (
                day_start.timestamp()
                if now_min < wake_min
                else (day_start + timedelta(minutes=min(bed_min, 24 * 60))).timestamp()
            )
            expected_end_at = (
                (day_start + timedelta(minutes=wake_min)).timestamp()
                if now_min < wake_min
                else (day_start + timedelta(days=1, minutes=wake_min)).timestamp()
            )
        elif sleep_state == "night_awake":
            activity = "半夜醒了一会儿"
            activity_type = "leisure"
            place_name = dorm_name
            detail = sleep_note
            sched_item_id = None
            nw = sleep_events.get("night_wake") or {}
            nw_start = int(nw.get("start_min") or now_min)
            nw_end = int(nw.get("end_min") or (now_min + 15))
            started_at = (day_start + timedelta(minutes=nw_start)).timestamp()
            expected_end_at = (day_start + timedelta(minutes=nw_end)).timestamp()
        elif current_item is not None:
            activity = str(current_item.get("title") or "忙碌中")
            activity_type = str(current_item.get("activity_type") or "leisure")
            place_name = str(current_item.get("place_name") or dorm_name)
            detail = str(current_item.get("detail") or "")
            sched_item_id = int(current_item["id"])
            started_at = (day_start + timedelta(minutes=int(current_item["start_min"]))).timestamp()
            expected_end_at = (day_start + timedelta(minutes=int(current_item["end_min"]))).timestamp()
        else:
            # 两个日程块之间的自然过渡空闲
            next_item = next(
                (it for it in items if int(it["start_min"]) > now_min and it.get("status") == "planned"),
                None,
            )
            if sleep_state == "drowsy":
                activity = "在宿舍犯困准备睡觉"
                activity_type = "leisure"
                place_name = dorm_name
                detail = sleep_note
            elif now_min < wake_min:
                activity = "熬夜刷手机还没睡"
                activity_type = "leisure"
                place_name = dorm_name
                detail = sleep_note
            else:
                activity = "课间/日程间隙，暂时空闲"
                activity_type = "leisure"
                place_name = dorm_name if now_min >= 20 * 60 + 30 or now_min < 8 * 60 + 40 else str((profile or {}).get("lab_name") or dorm_name)
                detail = (
                    f"等会儿 {format_hhmm(int(next_item['start_min']))} 准备：{next_item['title']}"
                    if next_item
                    else "暂时没什么急事，刷刷手机歇着"
                )
            sched_item_id = None
            started_at = (
                float(existing_status["started_at"])
                if existing_status and existing_status.get("activity") == activity
                else now
            )
            expected_end_at = (
                (day_start + timedelta(minutes=int(next_item["start_min"]))).timestamp()
                if next_item
                else now + 45 * 60
            )

        await db.execute(
            "INSERT OR REPLACE INTO user_life_status("
            "user_id,activity,activity_type,place_name,detail,schedule_item_id,"
            "started_at,expected_end_at,is_override,sleep_state,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,0,?,?)",
            (
                user_id,
                activity,
                activity_type,
                place_name,
                detail,
                sched_item_id,
                started_at,
                expected_end_at,
                sleep_state,
                now,
            ),
        )
        status_row = {
            "user_id": user_id,
            "activity": activity,
            "activity_type": activity_type,
            "place_name": place_name,
            "detail": detail,
            "schedule_item_id": sched_item_id,
            "started_at": started_at,
            "expected_end_at": expected_end_at,
            "is_override": 0,
            "sleep_state": sleep_state,
            "updated_at": now,
        }

    logs = await db.fetchall(
        "SELECT * FROM user_life_logs WHERE user_id=? AND day_date=? "
        "ORDER BY ts DESC, id DESC LIMIT 30",
        (user_id, day_date),
    )
    return {
        "day_date": day_date,
        "schedule": schedule,
        "sleep_events": sleep_events,
        "sleep_note": sleep_note,
        "items": items,
        "status": status_row,
        "logs": logs,
        "current_item": current_item,
    }
