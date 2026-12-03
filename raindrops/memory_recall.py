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
    core_limit: int = 0,
    recent_events: int = 0,
    recall_limit: int = 4,
    raw_limit: int = 2,
    max_lines: int = 5,
    include_notes: bool = True,
    recall_out: list[int] | None = None,
) -> list[str]:
    """构建 [关系近况] 与 [长期记忆]（默认按话题命中才注入，不硬塞无关记忆）。"""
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
            include_notes=include_notes,
            recall_out=recall_out,
        )
    from .memory_graph import _anchor_terms

    query_anchors = _anchor_terms(query) if query else []
    facts = (
        await db.search_facts(user_id, query, recall_limit)
        if query_anchors and recall_limit
        else []
    )
    raw = (
        await db.search_messages(user_id, query, raw_limit)
        if query_anchors and raw_limit
        else []
    )

    blocks: list[str] = []
    if include_notes:
        notes = str(await db.get_state(user_id, "relationship_notes", "") or "").strip()
        if notes:
            blocks.append("[关系近况]\n" + notes)

    lines: list[str] = []
    seen: set[int] = set()
    core_facts: list[dict[str, Any]] = []
    if core_limit > 0:
        all_facts = await db.list_facts(user_id, limit=80)
        core_facts = [
            fact
            for fact in all_facts
            if str(fact.get("kind") or "") in {"fact", "preference"}
            and int(fact.get("importance") or 0) >= 4
        ][: int(core_limit)]
    recent = (
        await db.recent_facts(user_id, "event", int(recent_events))
        if recent_events > 0
        else []
    )
    for fact in list(facts or []) + core_facts + recent:
        fact_id = int(fact.get("id") or 0)
        if fact_id and fact_id in seen:
            continue
        if fact_id:
            seen.add(fact_id)
        kind = str(fact.get("kind") or "fact")
        content = _clip(fact.get("content") or "", 140)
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
            row_text = str(row.get("text") or "").strip()
            if not row_text:
                continue
            if user_text and row_text == user_text.strip():
                continue
            if not any(term in row_text.lower() for term in query_anchors):
                continue
            who = "我" if row.get("role") == "assistant" else "对方"
            lines.append(
                f"- 原话（{_format_ts(row.get('ts'), settings)}，{who}）："
                f"{_clip(row_text, 100)}"
            )

    if lines:
        blocks.append("[长期记忆]\n" + "\n".join(lines[: max(1, int(max_lines))]))
    return blocks
