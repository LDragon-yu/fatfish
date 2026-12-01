from __future__ import annotations

from datetime import datetime
from typing import Any

from .config import Settings
from .db import Database


def _clip(text: Any, limit: int) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "…"


def _format_ts(ts: Any, settings: Settings) -> str:
    if not ts:
        return "未定"
    return datetime.fromtimestamp(float(ts), settings.tz).strftime("%m-%d %H:%M")


async def build_memory_blocks(
    db: Database,
    settings: Settings,
    user_id: int,
    query: str,
    user_text: str | None = None,
    *,
    core_limit: int = 10,
    recent_events: int = 2,
    recall_limit: int = 8,
    raw_limit: int = 6,
    max_lines: int = 14,
    recall_out: list[int] | None = None,
) -> list[str]:
    """构建 [关系近况] 与 [长期记忆]。记忆插件和测试回退共用。"""
    user_id = int(user_id)
    query = str(query or "").strip()
    if await db.count_memories(user_id, include_archived=True):
        from .memory_graph import build_memory_blocks as build_graph_blocks

        return await build_graph_blocks(
            db,
            settings,
            user_id,
            query,
            user_text,
            core_limit=core_limit,
            recent_events=recent_events,
            recall_limit=recall_limit,
            raw_limit=raw_limit,
            max_lines=max_lines,
            recall_out=recall_out,
        )
    facts = await db.search_facts(user_id, query, recall_limit) if query and recall_limit else []
    raw = await db.search_messages(user_id, query, raw_limit) if query and raw_limit else []

    blocks: list[str] = []
    notes = str(await db.get_state(user_id, "relationship_notes", "") or "").strip()
    if notes:
        blocks.append("[关系近况]\n" + notes)

    lines: list[str] = []
    seen: set[int] = set()
    all_facts = await db.list_facts(user_id, limit=80)
    core_facts = [
        fact
        for fact in all_facts
        if str(fact.get("kind") or "") in {"fact", "preference"}
        and int(fact.get("importance") or 0) >= 4
    ][: max(0, int(core_limit))]
    recent = (
        await db.recent_facts(user_id, "event", max(0, int(recent_events)))
        if recent_events
        else []
    )
    for fact in core_facts + recent + list(facts or []):
        fact_id = int(fact.get("id") or 0)
        if fact_id and fact_id in seen:
            continue
        if fact_id:
            seen.add(fact_id)
        kind = str(fact.get("kind") or "fact")
        content = _clip(fact.get("content") or "", 220)
        if not content:
            continue
        if kind in {"fact", "event", "impression"}:
            lines.append(f"- {content}")
        elif kind == "preference":
            lines.append(f"- 偏好：{content}")
        else:
            lines.append(f"- {kind}：{content}")

    if raw:
        for row in raw:
            if user_text and str(row.get("text") or "").strip() == user_text.strip():
                continue
            who = "我" if row.get("role") == "assistant" else "对方"
            lines.append(
                f"- 原话（{_format_ts(row.get('ts'), settings)}，{who}）："
                f"{_clip(row.get('text') or '', 160)}"
            )

    if lines:
        blocks.append("[长期记忆]\n" + "\n".join(lines[: max(1, int(max_lines))]))
    elif query:
        blocks.append("[长期记忆]\n（没有检索到相关记忆，不要编）")
    return blocks
