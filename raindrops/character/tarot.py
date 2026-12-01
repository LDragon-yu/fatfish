from __future__ import annotations

import json
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

DATA_FILE = Path(__file__).resolve().parent / "data" / "tarot_cards.json"
DAY_START_HOUR = 6
COOLDOWN_DAYS = 3

_CARDS: list[dict[str, Any]] | None = None


def cards() -> list[dict[str, Any]]:
    global _CARDS
    if _CARDS is None:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        _CARDS = list(data.get("cards") or [])
    return _CARDS


def day_key(now: float | None = None) -> str:
    now = time.time() if now is None else float(now)
    moment = datetime.fromtimestamp(now - DAY_START_HOUR * 3600)
    return moment.strftime("%Y-%m-%d")


def default_state(now: float | None = None, enabled: bool = True) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    return {
        "date": "",
        "enabled": bool(enabled),
        "at": 0.0,
        "id": None,
        "name": "",
        "title": "",
        "orientation": "",
        "today": "",
        "how": [],
        "still": "",
        "pool_size": 0,
        "history": [],
        "updated_at": now,
    }


def normalize(state: Mapping[str, Any] | None, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    if not isinstance(state, Mapping):
        return default_state(now)
    return {
        "date": str(state.get("date") or ""),
        "enabled": state.get("enabled") is not False,
        "at": float(state.get("at") or 0),
        "id": state.get("id"),
        "name": str(state.get("name") or ""),
        "title": str(state.get("title") or ""),
        "orientation": str(state.get("orientation") or ""),
        "today": str(state.get("today") or ""),
        "how": list(state.get("how") or []) if isinstance(state.get("how"), list) else [],
        "still": str(state.get("still") or ""),
        "pool_size": int(state.get("pool_size") or 0),
        "history": list(state.get("history") or [])[-30:]
        if isinstance(state.get("history"), list)
        else [],
        "updated_at": float(state.get("updated_at") or now),
    }


def pick_card(
    *,
    history: list[Mapping[str, Any]] | None = None,
    now: float | None = None,
    rng: random.Random | None = None,
    cooldown: bool = True,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    rng = rng or random.Random()
    all_cards = cards()
    if not all_cards:
        raise RuntimeError("塔罗牌库为空")
    pool: list[tuple[dict[str, Any], str]] = []
    if cooldown:
        cutoff = now - COOLDOWN_DAYS * 86400
        seen = {
            f"{item.get('name')}|{item.get('orientation')}"
            for item in (history or [])
            if float(item.get("at") or 0) >= cutoff
        }
        for card in all_cards:
            if f"{card['name']}|正位" not in seen:
                pool.append((card, "正位"))
            if f"{card['name']}|逆位" not in seen:
                pool.append((card, "逆位"))
    if not pool:
        card = all_cards[rng.randrange(len(all_cards))]
        orientation = "正位" if rng.random() >= 0.5 else "逆位"
        return {"card": card, "orientation": orientation, "pool_size": len(all_cards) * 2}
    card, orientation = pool[rng.randrange(len(pool))]
    return {"card": card, "orientation": orientation, "pool_size": len(pool)}


def _side(card: Mapping[str, Any], orientation: str) -> dict[str, Any]:
    return dict(card.get("rev" if orientation == "逆位" else "pos") or {})


def _record(
    card: Mapping[str, Any],
    orientation: str,
    pool_size: int,
    *,
    now: float,
    history: list[Mapping[str, Any]],
    rerolled: bool = False,
) -> dict[str, Any]:
    side = _side(card, orientation)
    return {
        "date": day_key(now),
        "enabled": True,
        "at": now,
        "id": card.get("id"),
        "name": str(card.get("name") or ""),
        "title": str(card.get("title") or ""),
        "orientation": orientation,
        "today": str(side.get("today") or ""),
        "how": list(side.get("how") or []),
        "still": str(side.get("still") or ""),
        "pool_size": int(pool_size or 0),
        "rerolled": bool(rerolled),
        "history": [
            *list(history or []),
            {
                "at": now,
                "date": day_key(now),
                "name": card.get("name"),
                "orientation": orientation,
            },
        ][-30:],
        "updated_at": now,
    }


def daily_tick(
    state: Mapping[str, Any] | None,
    *,
    now: float | None = None,
    rng: random.Random | None = None,
) -> tuple[dict[str, Any], bool]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    if current["enabled"] is False:
        return current, False
    key = day_key(now)
    if current["date"] == key and current["name"]:
        return current, False
    pick = pick_card(history=current["history"], now=now, rng=rng)
    return (
        _record(
            pick["card"],
            pick["orientation"],
            pick["pool_size"],
            now=now,
            history=current["history"],
        ),
        True,
    )


def reroll(
    state: Mapping[str, Any] | None,
    *,
    now: float | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    if current["enabled"] is False:
        return current
    pick = pick_card(history=current["history"], now=now, rng=rng, cooldown=False)
    return _record(
        pick["card"],
        pick["orientation"],
        pick["pool_size"],
        now=now,
        history=current["history"],
        rerolled=True,
    )


def set_enabled(
    state: Mapping[str, Any] | None, enabled: bool, *, now: float | None = None
) -> dict[str, Any]:
    now = time.time() if now is None else float(now)
    current = normalize(state, now)
    current["enabled"] = bool(enabled)
    current["updated_at"] = now
    return current


def current_card(state: Mapping[str, Any] | None) -> dict[str, Any] | None:
    current = normalize(state)
    if not current["name"]:
        return None
    for card in cards():
        if card.get("name") == current["name"]:
            return card
    return None


def sensitivity(
    state: Mapping[str, Any] | None,
    kind: str,
) -> float:
    """How strongly a mood trigger lands today; 1.0 means neutral."""
    current = normalize(state)
    if not current["name"] or current["enabled"] is False:
        return 1.0
    card = current_card(current)
    if card is None:
        return 1.0
    mapping = {
        "anger": ("耐心", -0.25),
        "moved": ("仁爱", 0.25),
        "happy": ("仁爱", 0.15),
        "fear": ("谦卑", 0.25),
        "awkward": ("谦卑", 0.15),
        "bored": ("勤勉", -0.2),
    }
    row = mapping.get(str(kind))
    if row is None:
        return 1.0
    axis, weight = row
    signature = card.get("reverse" if current["orientation"] == "逆位" else "virtue") or {}
    value = float(signature.get(axis, 0) or 0) / 10.0
    return max(0.7, min(1.4, 1 + value * weight * 4))


def prompt_block(
    state: Mapping[str, Any] | None, *, now: float | None = None
) -> str:
    current = normalize(state, now)
    if current["enabled"] is False or not current["name"]:
        return ""
    card = current_card(current)
    if card is None:
        return ""
    side = _side(card, current["orientation"])
    inject = str(side.get("inject") or f"今天你像{current['name']}。")
    stale = "" if current["date"] == day_key(now) else "（这是上次的牌，还没换新的）"
    return (
        f"【今日牌灵】{current['name']} · {current['orientation']}\n"
        f"{stale}{inject}\n"
        "牌子只决定你怎么说话、对什么更敏感，不决定你高不高兴，也不改你的性格。"
    )


def state_for_api(
    state: Mapping[str, Any] | None, *, now: float | None = None
) -> dict[str, Any]:
    current = normalize(state, now)
    card = current_card(current)
    side = _side(card, current["orientation"]) if card else {}
    return {
        "date": current["date"],
        "enabled": current["enabled"],
        "name": current["name"],
        "title": current["title"],
        "orientation": current["orientation"],
        "today": current["today"] or str(side.get("today") or ""),
        "how": current["how"] or list(side.get("how") or []),
        "still": current["still"] or str(side.get("still") or ""),
        "keywords": str(side.get("keywords") or ""),
        "history": current["history"][-10:],
        "prompt": prompt_block(current, now=now),
    }
