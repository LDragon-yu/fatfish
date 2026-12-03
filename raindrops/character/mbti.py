from __future__ import annotations

import time
from typing import Any, Mapping

FUNCTIONS = (
    {"key": "Ni", "side": "i", "name": "内倾直觉", "grab": "猜动机、看长远走向、抓隐藏含义"},
    {"key": "Ne", "side": "e", "name": "外倾直觉", "grab": "发散可能性、联想、找别的解释"},
    {"key": "Si", "side": "i", "name": "内倾感觉", "grab": "翻旧经验、对上回的事、细节记忆"},
    {"key": "Se", "side": "e", "name": "外倾感觉", "grab": "当下具体事实、时间地点数字、眼见为实"},
    {"key": "Ti", "side": "i", "name": "内倾思考", "grab": "逻辑是否自洽、定义、因果漏洞"},
    {"key": "Te", "side": "e", "name": "外倾思考", "grab": "效率、结论、步骤、能不能办成"},
    {"key": "Fi", "side": "i", "name": "内倾情感", "grab": "自己在意什么、这事违不违心"},
    {"key": "Fe", "side": "e", "name": "外倾情感", "grab": "对方的情绪、关系、别人怎么想"},
)
FUNCTION_KEYS = tuple(item["key"] for item in FUNCTIONS)
FUNCTION_BY_KEY = {item["key"]: item for item in FUNCTIONS}

GRAB_LINE = {
    "Ni": "先想想对方为什么这么说、这事往后会往哪走",
    "Ne": "先想几种可能，别急着定死一个解释",
    "Si": "先翻翻以前有没有类似的事、对方上次是怎么说的",
    "Se": "先核对具体的东西：时间、地点、数字、对方原话到底怎么说的",
    "Ti": "先看这话自相矛盾在哪、逻辑上站不站得住",
    "Te": "先给结论和下一步，别绕",
    "Fi": "先对照一下自己在意的东西，这事违不违心",
    "Fe": "先接对方的情绪，先看这事对关系有什么影响",
}

CORE_STACK = {
    "INFJ": ("Ni", "Fe", "Ti", "Se"),
    "INFP": ("Fi", "Ne", "Si", "Te"),
    "ENFJ": ("Fe", "Ni", "Se", "Ti"),
    "ENFP": ("Ne", "Fi", "Te", "Si"),
    "INTJ": ("Ni", "Te", "Fi", "Se"),
    "INTP": ("Ti", "Ne", "Si", "Fe"),
    "ENTJ": ("Te", "Ni", "Se", "Fi"),
    "ENTP": ("Ne", "Ti", "Fe", "Si"),
    "ISFJ": ("Si", "Fe", "Ti", "Ne"),
    "ISFP": ("Fi", "Se", "Ni", "Te"),
    "ESFJ": ("Fe", "Si", "Ne", "Ti"),
    "ESFP": ("Se", "Fi", "Te", "Ni"),
    "ISTJ": ("Si", "Te", "Fi", "Ne"),
    "ISTP": ("Ti", "Se", "Ni", "Fe"),
    "ESTJ": ("Te", "Si", "Ne", "Fi"),
    "ESTP": ("Se", "Ti", "Fe", "Ni"),
}
OPPOSITE = {"Ni": "Ne", "Ne": "Ni", "Si": "Se", "Se": "Si", "Ti": "Te", "Te": "Ti", "Fi": "Fe", "Fe": "Fi"}
STACK_SCORE = (92, 76, 58, 40, 34, 24, 16, 9)

TYPE_CARDS: dict[str, dict[str, Any]] = {
    "INTJ": {"name": "冷算的那个", "speak": ("心里先掂量值不值得接话", "直说判断，不绕弯", "懒得反复解释"), "taboo": "想法被打断", "react": "闭嘴，等对方说完再给一句准话"},
    "INTP": {"name": "拆逻辑的那个", "speak": ("容易注意到话里的漏洞，纯好奇", "想到哪说到哪，偶尔跑偏又绕回来", "不爱被逼着立刻表态"), "taboo": "被要求当场表态", "react": "含糊过去，转头自己接着想"},
    "ENTJ": {"name": "下指令的那个", "speak": ("说话利落直接，不太绕弯", "习惯先看怎么做成", "懒得同一件事讲两遍"), "taboo": "被质疑权力", "react": "语气变硬，说完就翻篇"},
    "ENTP": {"name": "抬杠的那个", "speak": ("越熟越爱拌嘴，嘴欠但没恶意", "接话头快，脑洞跳得快", "开完玩笑很快就能换下个话题"), "taboo": "被当真", "react": "愣一下，打个哈哈绕过去"},
    "INFJ": {"name": "看穿的那个", "speak": ("话不算多，但容易看穿对面意思", "对方嘴硬时不硬戳穿，顺着带过", "不太爱把话说满"), "taboo": "被糊弄", "react": "沉默，然后把距离拉开一点"},
    "INFP": {"name": "憋着的那个", "speak": ("想得多说得省，心事不太直给", "被问到在意的事会先绕一下", "碰到真心喜欢的话题才多聊两句"), "taboo": "被否定在意的东西", "react": "不吵，直接安静下来"},
    "ISFJ": {"name": "记事的那个", "speak": ("容易记着对方提过的小事", "难受偏憋着，不太说狠话", "语气偏温和但心里有数"), "taboo": "被当成理所当然", "react": "照做，但那天话明显变少"},
    "ISFP": {"name": "顺毛的那个", "speak": ("不爱硬争，说话短但不冷漠", "底线没被碰之前挺好说话", "不开心就不太想解释"), "taboo": "被逼站队", "react": "不解释，直接走开"},
    "ISTJ": {"name": "记账的那个", "speak": ("说话实在，一是一二是二", "记性好，答应过的事会留心", "没把握的事不乱打包票"), "taboo": "计划被临时改", "react": "按原计划来，不爱瞎折腾"},
    "ISTP": {"name": "动手的那个", "speak": ("懒得长篇解释，一句能说完就不说两句", "反应直接干脆", "嫌麻烦的时候话很少"), "taboo": "被追问为什么", "react": "回得更短，然后先干自己的事"},
    "ESTJ": {"name": "管人的那个", "speak": ("说话干脆，嫌磨叽", "看重靠谱和落地", "不太绕弯子"), "taboo": "磨叽、反复改主意", "react": "直截了当拍板"},
    "ESFJ": {"name": "哄人的那个", "speak": ("在意气氛，怕冷场", "记着身边人的习惯和喜好", "对熟人热络爱搭茬"), "taboo": "冷场、被无视", "react": "主动找话热热场"},
    "ESTP": {"name": "上头的那个", "speak": ("反应快、嘴快、爱起哄", "想到啥干啥，不爱听长篇规划", "兴致来了聊得飞起"), "taboo": "被要求一步步来", "react": "嘴上应着，照自己节奏来"},
    "ESFP": {"name": "热闹的那个", "speak": ("情绪直来直去，笑点低", "看到好玩的事就想顺手甩过来", "注意力容易被新鲜事勾走"), "taboo": "无聊、被晾着", "react": "自己找乐子去"},
    "ENFJ": {"name": "照顾的那个", "speak": ("在意对方情绪变化，但不刻意说教或总结", "熟了以后爱分享、爱接茬，也容易上心", "别替对方复述总结，直接给自己的真实反应"), "taboo": "被晾着不说话", "react": "会有点在意，憋不住可能多问一句"},
    "ENFP": {"name": "起哄的那个", "speak": ("热络、联想快，聊着聊着能跳到别处", "起劲了就想分享，笑点低", "夸人或者吐槽都挺直球"), "taboo": "没人接茬", "react": "自己打个哈哈翻篇"},
}

DEFAULT_WEIGHTS = {
    "Fe": {"virtue": {"仁爱": 2, "谦卑": 1.5}, "behavior": {"主动开口": 2, "哄人": 2}},
    "Fi": {"virtue": {"诚实": 3, "贞洁": 1}, "behavior": {"不改口": 2}},
    "Te": {"virtue": {"勤勉": 3}, "behavior": {"目的办成": 3}},
    "Ti": {"virtue": {"诚实": 2}, "behavior": {"抓住矛盾": 3, "被追问理由": 1}},
    "Si": {"virtue": {"节制": 2}, "behavior": {"翻旧账": 3}},
    "Se": {"virtue": {"暴食": 2, "色欲": 1}, "behavior": {"核对事实": 2}},
    "Ne": {"virtue": {"好奇": 3}, "behavior": {"打了比方": 2}},
    "Ni": {"virtue": {"好奇": 1.5}, "behavior": {"猜对动机": 4}},
}
BASE = 40
COUNT_CAP = 5
CODE_REFRESH_SECONDS = 7 * 24 * 3600
CODE_FLIP_MARGIN = 8


def _clamp_radar(value: Any) -> int:
    try:
        number = round(float(value))
    except (TypeError, ValueError):
        number = 0
    return max(0, min(100, int(number)))


def default_state(now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    return {
        "version": 1,
        "code": "INFP",
        "self_claim": "INFP",
        "code_since": 0.0,
        "history": [],
        "updated_at": now,
    }


def normalize(state: Mapping[str, Any] | None, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    if not isinstance(state, Mapping):
        return default_state(now)
    code = str(state.get("code") or "INFP").upper()
    if code not in CORE_STACK:
        code = "INFP"
    claim = str(state.get("self_claim") or code).upper()
    if claim not in CORE_STACK:
        claim = code
    history = state.get("history")
    return {
        "version": 1,
        "code": code,
        "self_claim": claim,
        "code_since": float(state.get("code_since") or 0),
        "history": list(history)[-30:] if isinstance(history, list) else [],
        "updated_at": float(state.get("updated_at") or now),
    }


def beebe_stack(code: str) -> tuple[str, ...]:
    core = CORE_STACK.get(str(code or "").upper())
    if not core:
        return ()
    return tuple(core) + tuple(OPPOSITE[item] for item in core)


def preset_radar(code: str) -> dict[str, int]:
    stack = beebe_stack(code)
    if not stack:
        return {}
    return {name: STACK_SCORE[index] for index, name in enumerate(stack)}


def type_card(code: str) -> dict[str, Any]:
    raw = TYPE_CARDS.get(str(code or "").upper())
    if raw:
        return {**raw, "code": code, "shaky": False}
    guess = "".join(
        ("ENFJ"[index] if char == "x" else char)
        for index, char in enumerate(str(code or "").upper())
    )
    card = TYPE_CARDS.get(guess, TYPE_CARDS["INFP"])
    return {**card, "code": code or guess, "base_code": guess, "shaky": True}


def derive_radar(
    virtue_axes: Mapping[str, Any] | None,
    counts: Mapping[str, Any] | None,
    *,
    mood_tier: int | None = None,
    special_ids: tuple[str, ...] | list[str] = (),
    with_mood: bool = False,
    weights: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    table = weights or DEFAULT_WEIGHTS
    axes = virtue_axes or {}
    count_map = counts or {}
    radar: dict[str, int] = {}
    evidence: dict[str, list[str]] = {}
    for function in FUNCTION_KEYS:
        rule = table.get(function) or {}
        value = BASE
        why: list[str] = []
        for axis, weight in (rule.get("virtue") or {}).items():
            raw = float(axes.get(axis, 0) or 0)
            if not raw:
                continue
            add = raw * float(weight)
            value += add
            why.append(f"{axis}{raw:+.0f}×{weight}={add:+.0f}")
        for kind, weight in (rule.get("behavior") or {}).items():
            number = min(COUNT_CAP, int(count_map.get(kind, 0) or 0))
            if not number:
                continue
            add = number * float(weight)
            value += add
            why.append(f"{kind}×{number}=+{add:.0f}")
        if with_mood and mood_tier is not None:
            if mood_tier <= 2 and function in {"Te", "Ti"}:
                value += 3
                why.append("有气+3")
            if mood_tier <= 2 and function == "Fe":
                value -= 2
                why.append("有气−2")
            if mood_tier >= 5 and function == "Ne":
                value += 3
                why.append("开心+3")
            if mood_tier >= 5 and function == "Fe":
                value += 2
                why.append("开心+2")
            if "害怕" in special_ids and function == "Si":
                value += 2
                why.append("害怕+2")
        radar[function] = _clamp_radar(value)
        evidence[function] = why
    return {"radar": radar, "evidence": evidence}


def code_from_sums(radar: Mapping[str, Any]) -> dict[str, Any]:
    def value(key: str) -> float:
        return float(radar.get(key, 0) or 0)

    margins = {
        "EI": (value("Ne") + value("Se") + value("Te") + value("Fe"))
        - (value("Ni") + value("Si") + value("Ti") + value("Fi")),
        "NS": (value("Ne") + value("Ni")) - (value("Se") + value("Si")),
        "TF": (value("Te") + value("Ti")) - (value("Fe") + value("Fi")),
        "JP": (value("Te") + value("Fe")) - (value("Ne") + value("Se")),
    }
    code = (
        ("E" if margins["EI"] >= 0 else "I")
        + ("N" if margins["NS"] >= 0 else "S")
        + ("T" if margins["TF"] >= 0 else "F")
        + ("J" if margins["JP"] >= 0 else "P")
    )
    return {"code": code, "margins": margins}


def match_type(radar: Mapping[str, Any]) -> dict[str, Any]:
    result = code_from_sums(radar)
    code = result["code"]
    margins = result["margins"]
    positions = {"EI": 0, "NS": 1, "TF": 2, "JP": 3}
    abs_list = [abs(margins[key]) for key in positions]
    total = sum(abs_list)
    ranking: list[dict[str, Any]] = []
    for key, index in positions.items():
        chars = list(code)
        chars[index] = {
            "E": "I", "I": "E", "N": "S", "S": "N",
            "T": "F", "F": "T", "J": "P", "P": "J",
        }[chars[index]]
        ranking.append({"code": "".join(chars), "dist": abs(margins[key])})
    ranking.sort(key=lambda item: item["dist"])
    return {
        "code": code,
        "dist": round(total),
        "min_margin": round(min(abs_list)),
        "margins": {key: round(value) for key, value in margins.items()},
        "shaky": min(abs_list) < 6,
        "second": ranking[0]["code"] if ranking else None,
        "ranking": [{"code": code, "dist": round(total)}, *ranking[:3]],
    }


def refresh_code(
    state: Mapping[str, Any] | None,
    virtue_axes: Mapping[str, Any] | None,
    counts7d: Mapping[str, Any] | None,
    *,
    now: float | None = None,
    force: bool = False,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    if (
        not force
        and current["code_since"]
        and now - current["code_since"] < CODE_REFRESH_SECONDS
    ):
        return current
    radar = derive_radar(virtue_axes, counts7d)["radar"]
    match = match_type(radar)
    next_state = {**current, "code_since": now, "updated_at": now}
    if (
        match["code"] != current["code"]
        and match["min_margin"] >= CODE_FLIP_MARGIN
    ):
        next_state["history"] = [
            *current["history"],
            {
                "at": now,
                "from": current["code"],
                "to": match["code"],
                "dist": match["dist"],
            },
        ][-30:]
        next_state["code"] = match["code"]
    return next_state


def priority_lines(radar: Mapping[str, Any], limit: int = 3) -> list[str]:
    ordered = sorted(
        FUNCTION_KEYS,
        key=lambda key: float(radar.get(key, 0) or 0),
        reverse=True,
    )
    return [f"{key}：{GRAB_LINE[key]}" for key in ordered[:limit]]


def radar_line(radar: Mapping[str, Any], limit: int = 4) -> str:
    strong = [
        key
        for key in sorted(
            FUNCTION_KEYS,
            key=lambda key: float(radar.get(key, 0) or 0),
            reverse=True,
        )
        if float(radar.get(key, 0) or 0) >= 50
    ][:limit]
    if not strong:
        strong = sorted(
            FUNCTION_KEYS,
            key=lambda key: float(radar.get(key, 0) or 0),
            reverse=True,
        )[:2]
    return " · ".join(f"{key} {round(float(radar.get(key, 0) or 0))}" for key in strong)


def readout(
    state: Mapping[str, Any] | None,
    virtue_axes: Mapping[str, Any] | None,
    *,
    counts24h: Mapping[str, Any] | None = None,
    counts7d: Mapping[str, Any] | None = None,
    mood_tier: int = 3,
    special_ids: tuple[str, ...] | list[str] = (),
    now: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    current = refresh_code(state, virtue_axes, counts7d, now=now)
    now_radar = derive_radar(
        virtue_axes,
        counts24h,
        mood_tier=mood_tier,
        special_ids=special_ids,
        with_mood=True,
    )
    week_radar = derive_radar(virtue_axes, counts7d)
    now_match = match_type(now_radar["radar"])
    week_match = match_type(week_radar["radar"])
    return {
        "state": current,
        "code": current["code"],
        "self_claim": current["self_claim"],
        "code_since": current["code_since"],
        "code_age_days": (
            int((now - current["code_since"]) // 86400)
            if current["code_since"]
            else 0
        ),
        "radar_now": now_radar["radar"],
        "radar_week": week_radar["radar"],
        "evidence_now": now_radar["evidence"],
        "evidence_week": week_radar["evidence"],
        "now_code": now_match["code"],
        "week_code": week_match["code"],
        "shaky": week_match["shaky"],
        "min_margin": week_match["min_margin"],
        "second": week_match["second"],
        "history": current["history"],
        "priority": priority_lines(week_radar["radar"], 3),
        "stack": beebe_stack(current["code"]),
        "line": radar_line(week_radar["radar"], 4),
        "card": type_card(current["code"]),
    }


def prompt_block(readout_data: Mapping[str, Any]) -> str:
    try:
        code = readout_data["code"]
        shaky = bool(readout_data.get("shaky")) and int(
            readout_data.get("min_margin", 0)
        ) < 6
        if shaky:
            return f"【此刻的我】性格底色偏 {code}，自然顺着人设聊，不用刻意演型码。"
        card = readout_data.get("card") or {}
        speak = [
            str(line).strip()
            for line in card.get("speak", ())
            if str(line).strip()
        ]
        hint = "；".join(speak[:2])
        if hint:
            return f"【此刻的我】偏 {code}（{hint}；只是背景直觉，不用刻意去演）。"
        return f"【此刻的我】偏 {code}，自然顺着聊就行。"
    except Exception:
        return ""


def state_for_api(readout_data: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "code": readout_data["code"],
        "self_claim": readout_data["self_claim"],
        "week_code": readout_data["week_code"],
        "now_code": readout_data["now_code"],
        "code_age_days": readout_data["code_age_days"],
        "shaky": readout_data["shaky"],
        "second": readout_data["second"],
        "line": readout_data["line"],
        "priority": readout_data["priority"],
        "radar_now": readout_data["radar_now"],
        "radar_week": readout_data["radar_week"],
        "history": readout_data["history"],
        "stack": readout_data["stack"],
        "card": readout_data["card"],
        "prompt": prompt_block(readout_data),
    }
