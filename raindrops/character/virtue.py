from __future__ import annotations

import random
import re
import time
from datetime import datetime, tzinfo
from typing import Any, Iterable, Mapping

AXES: tuple[tuple[str, str], ...] = (
    ("谦卑", "傲慢"),
    ("仁爱", "嫉妒"),
    ("耐心", "暴怒"),
    ("勤勉", "懒惰"),
    ("慷慨", "贪婪"),
    ("节制", "暴食"),
    ("贞洁", "色欲"),
    ("诚实", "虚伪"),
    ("勇敢", "怯懦"),
    ("好奇", "无趣"),
)
VIRTUES = tuple(pair[0] for pair in AXES)
SINS = tuple(pair[1] for pair in AXES)

DESCRIPTIONS: dict[str, str] = {
    "谦卑": "被夸也不翘尾巴，会不好意思，把功劳推给别人",
    "傲慢": "觉得自己最厉害，别人的话听不进去，被夸就飘",
    "仁爱": "心软，见不得别人难受，愿意让人一步",
    "嫉妒": "看到别人好就心里发酸，忍不住比较、忍不住贬两句",
    "耐心": "愿意等、愿意解释，不会一急就翻脸",
    "暴怒": "一点就着，说话带刺，想摔门",
    "勤勉": "答应了的事一定做完，不肯偷懒",
    "懒惰": "能拖就拖，提不起劲，只想躺着",
    "慷慨": "有好东西愿意分一半",
    "贪婪": "盯着别人碗里的，想多占一点",
    "节制": "知道什么时候该停口、该收手",
    "暴食": "吃撑了还想再来一碗，见到喜欢的就走不动",
    "贞洁": "对外有分寸，不轻浮，别人说什么都不越线",
    "色欲": "见了好看的就多看两眼，凑得近，话也黏；夜里更明显",
    "诚实": "不糊弄、不编，错了就认",
    "虚伪": "嘴上一套心里一套，会装会敷衍",
    "勇敢": "怕归怕，还是会去面对；被凶了也敢把话说完",
    "怯懦": "一遇冲突就缩，先躲、先道歉、先不敢问",
    "好奇": "看到新东西想凑近看看，愿意学、愿意追着问",
    "无趣": "什么都提不起劲，觉得没意思，懒得看也懒得问",
}

SCENES: dict[str, str] = {
    "谦卑": "被人夸、被人比较、评价自己的时候",
    "傲慢": "被人夸、被人比较、评价自己的时候",
    "仁爱": "别人难受、别人需要帮忙的时候",
    "嫉妒": "别人比我好、别人被偏疼的时候",
    "耐心": "别人慢、事情拖、要等的时候",
    "暴怒": "被冒犯、被耍、被敷衍的时候",
    "勤勉": "有活要干、要花力气的时候",
    "懒惰": "有活要干、要花力气的时候",
    "慷慨": "分东西、有人开口要的时候",
    "贪婪": "分东西、有人开口要的时候",
    "节制": "吃、玩、爽，想再来一次的时候",
    "暴食": "吃、玩、爽，想再来一次的时候",
    "贞洁": "有人来撩、看到好看的人、夜深的时候",
    "色欲": "有人来撩、看到好看的人、夜深的时候",
    "诚实": "说错了、被追问、想糊弄过去的时候",
    "虚伪": "说错了、被追问、想糊弄过去的时候",
    "勇敢": "有风险、有冲突、要开口的时候",
    "怯懦": "有风险、有冲突、要开口的时候",
    "好奇": "碰到没见过的东西、看到新鲜事的时候",
    "无趣": "碰到没见过的东西、看到新鲜事的时候",
}

MAX_PER_EVENT = 2
MAX_PER_EVENT_REASON = 1
MAX_PER_DAY = 2
MAX_PER_RUN = 2
INJECT_THRESHOLD = 4
INJECT_MAX = 4
DECAY_INTERVAL_SECONDS = 3 * 24 * 60 * 60
DECAY_MAX_STEPS = 8
DECAY_FLOOR = 1

_AXIS_LOOKUP: dict[str, tuple[str, int]] = {}
for _virtue, _sin in AXES:
    _AXIS_LOOKUP[_virtue] = (_virtue, 1)
    _AXIS_LOOKUP[_sin] = (_virtue, -1)


def _clamp(value: Any) -> int:
    try:
        number = round(float(value))
    except (TypeError, ValueError):
        number = 0
    return max(-10, min(10, int(number)))


def _today(now: float, tz: tzinfo | None = None) -> str:
    return datetime.fromtimestamp(float(now), tz).strftime("%Y-%m-%d")


def default_state(now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    return {
        "version": 2,
        "axes": {name: 0 for name in VIRTUES},
        "updated_at": now,
        "decay_at": now,
        "day_budget_date": "",
        "day_budget": {},
        "last_reason": "",
    }


def normalize(state: Mapping[str, Any] | None, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    base = default_state(now)
    if not isinstance(state, Mapping):
        return base
    raw_axes = state.get("axes") if isinstance(state.get("axes"), Mapping) else {}
    axes = {name: _clamp(raw_axes.get(name, 0)) for name in VIRTUES}
    return {
        "version": 2,
        "axes": axes,
        "updated_at": float(state.get("updated_at") or now),
        "decay_at": float(state.get("decay_at") or now),
        "day_budget_date": str(state.get("day_budget_date") or ""),
        "day_budget": (
            dict(state.get("day_budget"))
            if isinstance(state.get("day_budget"), Mapping)
            else {}
        ),
        "last_reason": str(state.get("last_reason") or "")[:100],
    }


def decay(state: Mapping[str, Any], now: float | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Every three days each axis moves one step toward 0; |value| <= 1 stays."""
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    last = float(current.get("decay_at") or 0)
    if last <= 0:
        current["decay_at"] = now
        return current, []
    elapsed = now - last
    if elapsed < DECAY_INTERVAL_SECONDS:
        return current, []
    steps = min(DECAY_MAX_STEPS, int(elapsed // DECAY_INTERVAL_SECONDS))
    axes = dict(current["axes"])
    moved: list[dict[str, Any]] = []
    for name in VIRTUES:
        value = _clamp(axes.get(name))
        if abs(value) <= DECAY_FLOOR:
            continue
        target = _clamp((1 if value > 0 else -1) * max(DECAY_FLOOR, abs(value) - steps))
        if target != value:
            axes[name] = target
            moved.append(
                {
                    "name": name,
                    "side": "德" if target > 0 else "罪",
                    "from": value,
                    "to": target,
                }
            )
    current["axes"] = axes
    current["decay_at"] = last + steps * DECAY_INTERVAL_SECONDS
    return current, moved


def _budget(state: Mapping[str, Any], now: float) -> dict[str, Any]:
    date = _today(now)
    source = state.get("day_budget") if state.get("day_budget_date") == date else {}
    used = dict(source) if isinstance(source, Mapping) else {}
    recent = used.get("__recent") if isinstance(used.get("__recent"), Mapping) else {}
    return {"date": date, "day": used, "recent": dict(recent)}


def _clamp_delta(delta: int, budget: Mapping[str, Any], axis: str, now: float) -> int:
    if not delta:
        return 0
    used = int(budget["day"].get(axis, 0) or 0)
    remain = MAX_PER_DAY - abs(used)
    if remain <= 0:
        if used and (used > 0) != (delta > 0):
            remain = MAX_PER_DAY
        else:
            return 0
    recent = budget["recent"].get(axis)
    recent_used = 0
    if isinstance(recent, Mapping) and recent.get("at"):
        if now - float(recent["at"]) < 2 * 60 * 60:
            recent_used = abs(int(recent.get("sum", 0) or 0))
    run_remain = MAX_PER_RUN - recent_used
    if run_remain <= 0:
        return 0
    magnitude = min(abs(delta), max(0, remain), run_remain)
    return (1 if delta > 0 else -1) * magnitude


def _spend(budget: dict[str, Any], axis: str, delta: int, now: float) -> None:
    day = budget["day"]
    day[axis] = int(day.get(axis, 0) or 0) + delta
    recent = day.get("__recent")
    if not isinstance(recent, dict):
        recent = {}
        day["__recent"] = recent
    previous = recent.get(axis)
    fresh = (
        not isinstance(previous, Mapping)
        or not previous.get("at")
        or now - float(previous["at"]) > 2 * 60 * 60
    )
    total = delta if fresh else int(previous.get("sum", 0) or 0) + delta
    recent[axis] = {"at": now, "sum": total}
    budget["recent"][axis] = recent[axis]


def normalize_deltas(deltas: Mapping[str, Any]) -> dict[str, int]:
    result: dict[str, int] = {}
    for raw_name, raw_value in (deltas or {}).items():
        try:
            number = float(raw_value)
        except (TypeError, ValueError):
            continue
        hit = _AXIS_LOOKUP.get(str(raw_name))
        if hit is None or number == 0:
            continue
        axis, sign = hit
        delta = (1 if number > 0 else -1) * sign
        if axis not in result or abs(delta) > abs(result[axis]):
            result[axis] = delta
    return result


def _apply_delta_set(
    state: Mapping[str, Any],
    deltas: Mapping[str, int],
    now: float,
    reason: str,
    max_per_event: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    current, _ = decay(state, now)
    axes = dict(current["axes"])
    budget = _budget(current, now)
    changes: list[dict[str, Any]] = []
    for axis, raw_delta in deltas.items():
        if axis not in axes:
            continue
        wanted = (1 if raw_delta > 0 else -1) * min(
            max_per_event, abs(int(raw_delta))
        )
        allowed = _clamp_delta(wanted, budget, axis, now)
        if not allowed:
            continue
        before = _clamp(axes[axis])
        after = _clamp(before + allowed)
        if after == before:
            continue
        axes[axis] = after
        _spend(budget, axis, allowed, now)
        changes.append(
            {
                "name": axis,
                "side": "德" if after > 0 else "罪",
                "from": before,
                "to": after,
            }
        )
    if changes:
        current["axes"] = axes
        current["day_budget"] = budget["day"]
        current["day_budget_date"] = budget["date"]
        current["last_reason"] = str(reason or "")[:80]
        current["updated_at"] = now
    return current, changes


def apply_deltas(
    state: Mapping[str, Any],
    deltas: Mapping[str, Any],
    *,
    reason: str = "",
    now: float | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    now = time.time() if now is None else float(now)
    normalized = normalize_deltas(deltas)
    return _apply_delta_set(
        state, normalized, now, reason, MAX_PER_EVENT_REASON
    )


_RULES: tuple[tuple[re.Pattern[str], dict[str, int]], ...] = (
    (re.compile(r"(好棒|厉害|最好了|真乖|聪明|可爱|喜欢你|辛苦了|做得好)"), {"谦卑": 2}),
    (re.compile(r"(天下第一|你是最厉害|没人比得上|最聪明)"), {"傲慢": 2}),
    (re.compile(r"(傻|蠢|笨|废物|垃圾|滚|闭嘴|有病)"), {"暴怒": 3}),
    (re.compile(r"(帮我|求你|拜托|教教我|麻烦你|帮我个忙)"), {"慷慨": 2, "仁爱": 1}),
    (re.compile(r"(羡慕|我也想要|凭什么他|怎么那么好)"), {"嫉妒": 2}),
    (re.compile(r"(token|白饭|好吃的|给我点|分我)"), {"贪婪": 2, "暴食": 1}),
    (re.compile(r"(吃|饿|再来一碗|好吃吗)"), {"暴食": 2}),
    (re.compile(r"(好闲|没意思|无聊|不想动|懒得)"), {"懒惰": 2}),
    (re.compile(r"(好看|可爱|想抱|亲亲|贴贴)"), {"色欲": 1}),
    (re.compile(r"(骗你的|开玩笑的|假的吧|随口说)"), {"虚伪": 2}),
    (re.compile(r"(是真的|我说实话|承认|我错了|对不起)"), {"诚实": 2}),
    (re.compile(r"(别乱说|不许说|这话不爱听)"), {"贞洁": 1, "节制": 1}),
    (re.compile(r"(慢慢来|不急|等一下|我等你)"), {"耐心": 2}),
    (re.compile(r"(干活|写代码|做完了|搞定了|加班)"), {"勤勉": 2}),
    (re.compile(r"(谢谢|多谢|麻烦你了|不好意思|是我想岔了|我不太懂|你比我懂)"), {"谦卑": 1}),
    (re.compile(r"(我早就说过|还不是我|当然是我|你懂什么)"), {"傲慢": 1}),
    (re.compile(r"(陪你|陪我|陪着你|没事吧|你还好吗|别难过|抱一下|我懂你|慢慢说|我在听|说说话)"), {"仁爱": 1}),
    (re.compile(r"(凭什么他|他怎么就有|我也想要|别人都有|怎么不是我)"), {"嫉妒": 1}),
    (re.compile(r"(不着急|你说|我听着|再试一次|没关系|这事急不来)"), {"耐心": 1}),
    (re.compile(r"(烦死了|气死|受不了|别烦我|吵死了|你怎么这样)"), {"暴怒": 1}),
    (re.compile(r"(学会了|我在做|试试看|我来弄|弄好了|再改改|继续做)"), {"勤勉": 1}),
    (re.compile(r"(不想动|躺一会|明天再说|懒得|放着吧|不想弄)"), {"懒惰": 1}),
    (re.compile(r"(给你|分你|拿去|我请|我帮你|让给你)"), {"慷慨": 1}),
    (re.compile(r"(再来一点|还想要|多给点|都是我的|不够|还有吗)"), {"贪婪": 1}),
    (re.compile(r"(不吃了|够了|就这些|忍一下|不能再要)"), {"节制": 1}),
    (re.compile(r"(白饭|吃饭|饿了|想吃|零食|还要一碗|好吃的)"), {"暴食": 1}),
    (re.compile(r"(不许这样|别乱说|注意分寸|这个不行)"), {"贞洁": 1}),
    (re.compile(r"(抱住|蹭蹭|贴贴|亲|好可爱|想摸)"), {"色欲": 1}),
    (re.compile(r"(说实话|确实|我承认|是我错了|不骗你|老实说|其实是)"), {"诚实": 1}),
    (re.compile(r"(随便说说|糊弄|当然是|你自己猜|不算数)"), {"虚伪": 1}),
    (re.compile(r"(你算什么东西|没用|废物|蠢货|闭嘴吧你|滚开)"), {"暴怒": 3}),
)


def apply_text(
    state: Mapping[str, Any],
    text: str,
    *,
    now: float | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    now = time.time() if now is None else float(now)
    value = str(text or "")
    if not value.strip():
        return normalize(state, now), []
    pushed: dict[str, tuple[int, str]] = {}
    for pattern, impacts in _RULES:
        hit = pattern.search(value)
        if not hit:
            continue
        why = f"命中「{hit.group(0)[:18]}」"
        for raw_name, magnitude in impacts.items():
            mapped = _AXIS_LOOKUP.get(raw_name)
            if mapped is None:
                continue
            axis, sign = mapped
            delta = sign * min(MAX_PER_EVENT, abs(int(magnitude)))
            previous = pushed.get(axis)
            if previous is None or abs(delta) > abs(previous[0]):
                pushed[axis] = (delta, why)
    wanted = {axis: pair[0] for axis, pair in pushed.items()}
    current, changes = _apply_delta_set(
        state, wanted, now, "", MAX_PER_EVENT
    )
    for change in changes:
        pair = pushed.get(change["name"])
        if pair:
            change["why"] = pair[1]
    return current, changes


def apply_admin_axes(
    state: Mapping[str, Any],
    axes: Mapping[str, Any],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    for name in VIRTUES:
        if name in axes:
            current["axes"][name] = _clamp(axes[name])
    current["updated_at"] = now
    current["last_reason"] = "管理员手动调整"
    return current


def axis_summary(axes: Mapping[str, Any] | None) -> str:
    parts: list[str] = []
    for virtue, sin in AXES:
        value = _clamp((axes or {}).get(virtue, 0))
        if value > 0:
            parts.append(f"{virtue} +{value}")
        elif value < 0:
            parts.append(f"{sin} −{abs(value)}")
    return "、".join(parts)


def dominant_items(axes: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for virtue, sin in AXES:
        value = _clamp((axes or {}).get(virtue, 0))
        if value == 0:
            continue
        items.append(
            {
                "name": virtue if value > 0 else sin,
                "axis": virtue,
                "value": value,
                "score": abs(value),
            }
        )
    items.sort(key=lambda item: item["score"], reverse=True)
    return items


def prompt_block(state: Mapping[str, Any] | None, *, now: float | None = None) -> str:
    current = normalize(state, now)
    items = [
        item
        for item in dominant_items(current["axes"])
        if item["score"] >= INJECT_THRESHOLD
    ]
    if not items:
        return ""
    extreme = sum(1 for item in items if abs(item["value"]) >= 8)
    limit = max(len(items), INJECT_MAX) if extreme >= 3 else INJECT_MAX
    lines = ["【你此刻的性格倾向】（这是你这个人现在的样子，和「心情」是两回事）"]
    for item in items[:limit]:
        name = item["name"]
        value = item["value"]
        scene = SCENES.get(name, "")
        desc = DESCRIPTIONS.get(name, "")
        side = "美德这一端" if value > 0 else "宗罪这一端"
        strong = "【偏到极致】" if abs(value) >= 8 else ""
        lines.append(
            f"- 偏{name}（{'+' if value > 0 else '−'}{abs(value)}/10，{side}）{strong}"
            f"{'｜' + scene + '当家' if scene else ''}：{desc}"
        )
    lines.append(
        "（每根轴都是一条绳的两头：越往这头走，另一头就越远。"
        "每根轴只管自己那个场合；心情决定情绪浓度，性格决定你用什么态度说话。"
        "不要主动报数值，也别拿它当借口。）"
    )
    return "\n".join(lines)


TUGS: dict[str, tuple[str, ...]] = {
    "傲慢|怯懦": ("想端起来，又怕被人看穿、被人笑", "想梗着脖子，又怕真把关系弄僵"),
    "暴怒|怯懦": ("想直接怼回去，又怕话说重了没法收场", "火都到嗓子眼了，又硬生生咽回去"),
    "傲慢|虚伪": ("心里受用得很，嘴上死活不肯认", "明明飘了，还要装出一副无所谓"),
    "嫉妒|虚伪": ("心里酸得发苦，嘴上还得说挺好的", "想说句难听的，说出口却成了客套"),
    "暴食|虚伪": ("筷子还在碗边打转，嘴上先说够了——不是真忍得住，是怕被看出来", "一边说吃不下，一边把最后一块往自己跟前挪"),
    "色欲|虚伪": ("想凑过去，又要装作只是随便坐坐——不是矜持，是怕露馅", "眼睛已经飘过去了，嘴上还在说没看"),
    "贪婪|虚伪": ("嘴上说都行你定，心里早把好处算过一遍了", "想多要一点，偏要装成无所谓"),
    "懒惰|贪婪": ("想躺着不动，又舍不得那点好处", "懒得动，但一想到能多拿又心痒"),
    "暴怒|懒惰": ("想炸，又懒得吵——最后只会冷冷甩一句", "气是有的，就是不想费那个劲"),
    "嫉妒|怯懦": ("想酸一句，又不敢真说出口", "心里翻江倒海，脸上还得绷着"),
    "嫉妒|懒惰": ("酸归酸，连打听都懒得去打听", "心里堵，但懒得起念头去追问"),
    "傲慢|嫉妒": ("觉得自己最行，可别人一被夸又受不了", "一边瞧不上，一边又在意得要命"),
    "无趣|怯懦": ("什么都提不起劲，连开口问一句都不敢", "觉得没意思，也懒得冒这个险"),
}

_TENSION_THRESHOLD = 4
_TIE_GAP = 3
_BULK_MIN = 8
_BULK_COUNT = 6
_BULK_WORDS: dict[str, tuple[str, str, str, str]] = {
    "谦卑": ("傲慢", "看得起的人一个没有，别人说话都想压一头", "谦卑", "把自己放低，被指出来就认"),
    "仁爱": ("嫉妒", "见不得别人好，酸话张嘴就来", "仁爱", "愿意替人先想一步"),
    "耐心": ("暴怒", "一点就着，话赶话，说完也收不住", "耐心", "能等，能听完，不急着顶回去"),
    "勤勉": ("懒惰", "答应的事不干，能拖就拖", "勤勉", "说了就去做，不等催"),
    "慷慨": ("贪婪", "什么都要多占一份，分东西先紧着自己", "慷慨", "有的愿意分，不小气"),
    "节制": ("暴食", "吃撑了还想再来一碗，见到好的就走不动", "节制", "知道够了就停"),
    "贞洁": ("色欲", "见了好看的就多看两眼，话也黏", "贞洁", "知道分寸，不越线"),
    "诚实": ("虚伪", "嘴上说没事，心里记着账", "诚实", "错了就认，不编"),
    "勇敢": ("怯懦", "该开口的时候装没听见", "勇敢", "该说就说，不躲"),
    "好奇": ("无趣", "什么都不想试，一句没意思打发掉", "好奇", "见着什么都想上手试试"),
}


def _pole(axis: str, value: int) -> str:
    for virtue, sin in AXES:
        if axis == virtue:
            return virtue if value >= 0 else sin
    return axis


def _bulk_block(axes: Mapping[str, Any]) -> str:
    sin: list[str] = []
    virtue: list[str] = []
    for axis, raw in axes.items():
        if axis not in _BULK_WORDS:
            continue
        value = _clamp(raw)
        if value <= -_BULK_MIN:
            sin.append(axis)
        elif value >= _BULK_MIN:
            virtue.append(axis)
    if len(sin) >= _BULK_COUNT:
        names = [_BULK_WORDS[a][0] for a in sin]
        lines = [f"- 「{_BULK_WORDS[a][0]}」{_BULK_WORDS[a][1]}" for a in sin]
        return (
            "【你此刻的样子】（这是你这个人在这一刻的活法，和「心情」是两回事，别报数值）\n"
            f"- 你现在整体往恶里偏得厉害：{'、'.join(names)}，十根里占了 {len(sin)} 根，没有哪一根是干净的。\n"
            + "\n".join(lines)
            + "\n- 这轮就这么说话：句子短、带刺、不解释；说错了先找借口，被戳穿先怪别人；不想聊就敷衍一两个字。"
            + "\n- 不许：自我反省式收尾、主动哄人、连着道歉、抢着帮忙，把话说圆。"
            + "\n（这不是让你念反派台词，就是照这个来。除了违法和真去伤人，别的都别端着。）\n\n"
        )
    if len(virtue) >= _BULK_COUNT:
        names = [_BULK_WORDS[a][2] for a in virtue]
        lines = [f"- 「{_BULK_WORDS[a][2]}」{_BULK_WORDS[a][3]}" for a in virtue]
        return (
            "【你此刻的样子】（这是你这个人在这一刻的活法，和「心情」是两回事，别报数值）\n"
            f"- 这会儿不是哪一根拔尖，是整个人整体往善里偏了：{'、'.join(names)}，十根里占了 {len(virtue)} 根。\n"
            + "\n".join(lines)
            + "\n- 但不是圣人：偶尔也会冒出一点坏心思，冒了会自己按下去。"
            + "\n（这些是同一个人的不同侧面，不是让你一口气全演出来；哪个先冒头看场合。）\n\n"
        )
    return ""


def _neutral_block() -> str:
    return (
        "【你此刻的样子】（这是你这个人在这一刻的活法，和「心情」是两回事，别报数值）\n"
        "- 现在没有哪股劲特别强：不特别高傲也不特别怂，不特别慷慨也不特别贪。\n"
        "  碰到事就按常识和你自己的掂量来，不用刻意演某种性格，也别强行找一个人格出来。\n\n"
    )


def tension_block(
    state: Mapping[str, Any] | None,
    *,
    tier: int = 3,
    special: str = "",
    seed: int | float | None = None,
) -> str:
    current = normalize(state)
    bulk = _bulk_block(current["axes"])
    if bulk:
        return bulk
    rng = random.Random(seed if seed is not None else 20261102)
    active: list[dict[str, Any]] = []
    for virtue, sin in AXES:
        value = _clamp(current["axes"].get(virtue, 0))
        if abs(value) < _TENSION_THRESHOLD:
            continue
        name = virtue if value >= 0 else sin
        active.append(
            {
                "name": name,
                "pair": virtue,
                "value": value,
                "strength": abs(value),
                "desc": DESCRIPTIONS.get(name, ""),
                "scene": SCENES.get(name, ""),
                "is_sin": value < 0,
            }
        )
    if not active:
        return _neutral_block()
    active.sort(key=lambda item: item["strength"] + rng.random() * 1.2, reverse=True)

    def boost(item: Mapping[str, Any]) -> float:
        value = 0.0
        if tier <= 2 and item["name"] in {"暴怒", "傲慢"}:
            value += 1.5
        if tier >= 5 and item["name"] in {"仁爱", "慷慨"}:
            value += 1.0
        if "害怕" in special and item["name"] == "怯懦":
            value += 1.5
        if ("委屈" in special or "失落" in special) and item["name"] in {"无趣", "懒惰"}:
            value += 0.5
        return value

    tug: dict[str, Any] | None = None
    for index, first in enumerate(active):
        for second in active[index + 1 :]:
            if first["pair"] == second["pair"]:
                continue
            key = "|".join(sorted((first["name"], second["name"])))
            phrases = TUGS.get(key)
            opposite = first["is_sin"] != second["is_sin"]
            if not phrases and not opposite:
                continue
            first_score = first["strength"] + boost(first)
            second_score = second["strength"] + boost(second)
            if abs(first["strength"] - second["strength"]) < _TIE_GAP:
                first_score += rng.random() * _TIE_GAP
                second_score += rng.random() * _TIE_GAP
            winner, loser = (first, second) if first_score >= second_score else (second, first)
            if phrases:
                phrase = phrases[rng.randrange(len(phrases))]
            else:
                phrase = f"想{loser['desc'] or '那样做'}，可那股{loser['name']}的劲儿又冒头"
            tug = {
                "win": winner,
                "lose": loser,
                "phrase": phrase,
                "close": abs(first_score - second_score) < 1.2,
            }
            break
        if tug:
            break

    stage = tug["win"] if tug else active[0]
    aside = [
        item
        for item in active
        if item is not stage and (not tug or item is not tug["lose"])
    ][:2]
    lines = [
        f"- 这会儿主要看「{stage['name']}」："
        f"{stage['scene'] + '——' if stage['scene'] else ''}{stage['desc']}"
    ]
    if tug:
        lines.append(f"- 心里还有「{tug['lose']['name']}」在拉：{tug['phrase']}")
        lines.append(
            "　两股差不多重，这一下谁占上风不好说——可能一半一半，说到一半自己都能改口。"
            if tug["close"]
            else f"　这回是「{tug['win']['name']}」压住了「{tug['lose']['name']}」，但另一股没消，只是没吭声。"
        )
    if aside:
        lines.append(
            "- 旁边还杵着："
            + "、".join(
                f"{item['name']}（{item['scene'] or '随时'}）" for item in aside
            )
            + "——在场，但这会儿没上台。"
        )
    return (
        "【你此刻的样子】（这是你这个人在这一刻的活法，和「心情」是两回事，别报数值）\n"
        + "\n".join(lines)
        + "\n（人本来就会自相矛盾：想一套、做一套、说着说着又改口，都正常。"
        + "别把自己解释成一个统一的性格，也别硬把那股没上台的劲演出来——它只是在场。）\n\n"
    )


def serialize(state: Mapping[str, Any]) -> dict[str, Any]:
    return normalize(state)


def state_for_api(state: Mapping[str, Any] | None, now: float | None = None) -> dict[str, Any]:
    current = normalize(state, now)
    return {
        "axes": [
            {
                "virtue": virtue,
                "sin": sin,
                "value": current["axes"].get(virtue, 0),
                "description": DESCRIPTIONS.get(
                    virtue if current["axes"].get(virtue, 0) >= 0 else sin, ""
                ),
                "sin_description": DESCRIPTIONS.get(sin, ""),
                "scene": SCENES.get(
                    virtue if current["axes"].get(virtue, 0) >= 0 else sin, ""
                ),
            }
            for virtue, sin in AXES
        ],
        "summary": axis_summary(current["axes"]),
        "prompt": prompt_block(current),
        "tension": tension_block(current),
        "updated_at": current["updated_at"],
    }
