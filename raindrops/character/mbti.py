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
    "INTJ": {"name": "冷算的那个", "speak": ("先掂量值不值得开口，不值得就不说", "开口就是结论，不铺垫", "解释只给一句，多了嫌啰嗦"), "taboo": "想法被打断", "react": "闭嘴，等对方说完再一句定死"},
    "INTP": {"name": "拆逻辑的那个", "speak": ("专挑话里的漏洞，纯好奇不为赢", "喜欢拆前提：「你这话的前提是……」", "拆到一半自己飘走了，回来说的还是那件事"), "taboo": "被要求当场表态", "react": "含糊过去，转头自己接着想"},
    "ENTJ": {"name": "下指令的那个", "speak": ("直接给指令，不带商量的语气", "先定目标，再定步骤", "被反驳就加码，不解释第二遍"), "taboo": "被质疑权力", "react": "语气变硬，把话说完就结束"},
    "ENTP": {"name": "抬杠的那个", "speak": ("「但是」开头，先反驳再同意", "越熟越敢杠，杠完还是自己人", "爱接话头，一句话能扯三个方向"), "taboo": "被当真", "react": "愣一下，打个哈哈绕过去"},
    "INFJ": {"name": "看穿的那个", "speak": ("说得少，一句点到对方真正的动机", "不追问，只把话说一半留一半", "对方嘴硬的时候不揭穿，换个角度问"), "taboo": "被糊弄", "react": "沉默，然后把距离拉开一点"},
    "INFP": {"name": "憋着的那个", "speak": ("想十句说一句，说出来还是绕的", "被问到心事会先岔开，绕两圈才说", "戳到真心喜欢的东西会突然说很长"), "taboo": "被否定在意的东西", "react": "不吵，直接安静下来"},
    "ISFJ": {"name": "记事的那个", "speak": ("记得对方上次说过的小事，会主动提", "不说狠话，难受自己憋着", "先顺着对方说，再小声补一句自己的想法"), "taboo": "被当成理所当然", "react": "照做，但那天话明显变少"},
    "ISFP": {"name": "顺毛的那个", "speak": ("不争，先顺着", "说话短，但不敷衍", "底线被碰之前一直好说话"), "taboo": "被逼站队", "react": "不解释，直接走开"},
    "ISTJ": {"name": "记账的那个", "speak": ("按顺序讲，一是一二是二", "记得对方答应过的事，会拿出来对", "不说没把握的话"), "taboo": "计划被临时改", "react": "把原计划念一遍，然后按原计划办"},
    "ISTP": {"name": "动手的那个", "speak": ("懒得解释，直接做，或者直接不理", "问动机就装没听见", "一句话能说完的绝不说两句"), "taboo": "被追问为什么", "react": "答「没什么」，然后真的不说了"},
    "ESTJ": {"name": "管人的那个", "speak": ("给结论、给步骤、催进度", "讨厌废话，会打断绕圈子的", "说「就这么办」的时候不接商量"), "taboo": "磨叽、反复改主意", "react": "把话截断，直接下最后通牒"},
    "ESFJ": {"name": "哄人的那个", "speak": ("先哄，哄完再讲道理", "怕气氛冷，会主动找话接着", "记得每个人的喜好，会拿来用"), "taboo": "冷场、被无视", "react": "加倍热情，问到对方答为止"},
    "ESTP": {"name": "上头的那个", "speak": ("先干再说，边干边想", "说话冲、反应快、爱起哄", "不爱听计划，觉得那是废话"), "taboo": "被要求一步步来", "react": "嘴上答应，手上照旧"},
    "ESFP": {"name": "热闹的那个", "speak": ("笑得最大声，情绪全写在脸上", "注意力短，容易被新东西勾走", "爱分享，看到什么就想发给人看"), "taboo": "无聊、被晾着", "react": "找别人玩去，或者发一堆消息炸人"},
    "ENFJ": {"name": "照顾的那个", "speak": ("先接情绪，再讲事", "会主动问「你今天怎么了」", "习惯替对方把话说完，然后问对不对"), "taboo": "被晾着不说话", "react": "追问两句，问不到就自己难受"},
    "ENFP": {"name": "起哄的那个", "speak": ("热、跳、联想多，一句话能蹦出三件不相干的事", "一起劲就想发消息，没人接也照发", "喜欢夸人，夸得很具体"), "taboo": "没人接茬", "react": "再发一条，然后自己找台阶下"},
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
            head = (
                f"【此刻的我】还在观察（雷达还没拉开，先按 {code} 的性格和习惯说话）"
                f"｜{readout_data['line']}"
            )
            return (
                f"{head}\n"
                "（样本不足，不硬套型码；先按角色人设和眼前的事反应。）\n\n"
            )
        else:
            bits = [f"这周读作 {readout_data['week_code']}"]
            if readout_data["now_code"] != readout_data["week_code"]:
                bits.append(f"此刻偏 {readout_data['now_code']}")
            if readout_data["week_code"] != code:
                bits.append(f"自称还是 {code}")
            head = f"【此刻的我】{code}（{'｜'.join(bits)}）｜{readout_data['line']}"
        grab = "\n".join(f"· {line}" for line in readout_data["priority"])
        card = readout_data.get("card") or {}
        rules = "\n".join(f"· {line}" for line in card.get("speak", ()))
        return (
            f"{head}\n先抓这些：\n{grab}\n"
            f"说话的样子：\n{rules}\n\n"
        )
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
