"""定期关系复盘：只更新关系近况和自动维护的「长期关系与相处」模块。

核心人设、行为原则和边界永远不在自动更新范围内。
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from typing import Any, Awaitable, Callable

from . import memory_graph, roles, state, users
from .character import service as character_service
from .config import Settings
from .db import Database

logger = logging.getLogger(__name__)

AUTO_MODULE_TITLE = roles.AUTO_RELATIONSHIP_TITLE
AUTO_PERSONA_TITLE = "近期人设"
DEFAULT_INTERVAL_DAYS = 14
DEFAULT_MIN_MESSAGES = 40
MAX_NOTES_CHARS = 300
MAX_MODULE_CHARS = 1200
MAX_PERSONA_CHARS = 400

_REVIEW_PROMPT = """你是长期关系编辑。下面是你们最近的聊天、最近记忆和当前的关系近况。

最近聊天：
{conversation}

最近记忆：
{memories}

当前关系近况：
{notes}

当前自动维护的「长期关系与相处」模块：
{module}

当前「近期人设」补充：
{persona}

请只总结【稳定下来的相处模式和关系变化】，并更新这三块内容：
1. 关系近况：120 字以内，描述最近一段时间的整体状态；
2. 长期关系与相处：300–700 字，写角色和对方现在怎么相处、对方在意什么、哪些边界需要记住、最近稳定下来的变化；
3. 近期人设：100–300 字，只写角色最近稳定出现的新变化或补充（说话方式、兴趣、情绪习惯），不要重写核心人设，没有就留空。

规则：
- 只写有证据的稳定观察；不要把最近一次情绪、玩笑或争吵写成性格。
- 不写核心人设、不写身份设定、不写新的价值观；不写用户画像标签。
- 近期人设只做增量和微调，不覆盖原有「人设」「行为原则」；不写用户隐私。
- 用自然的中文，条目式也可以；不要复述聊天原文，不要编造。
- 没有足够的新信息时，对应字段留空。
- 只输出 JSON：{{"relationship_notes":"...","module_content":"...","persona_patch":"...","changes":["新增/微调了什么"],"evidence":["依据的记忆或聊天片段"],"confidence":0.0}}
"""


def _clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split()).strip()[:limit]


def _clean_block(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:limit].strip()


def _format_ts(ts: float, settings: Settings) -> str:
    return datetime.fromtimestamp(float(ts), settings.tz).strftime("%m-%d %H:%M")


async def _chat_json(llm: Any, messages: list[dict[str, Any]], max_tokens: int = 4000):
    try:
        return await llm.chat(messages, temperature=0.2, max_tokens=max_tokens)
    except TypeError:
        return await llm.chat(messages, temperature=0.2)


async def _collect_context(
    db: Database,
    settings: Settings,
    user_id: int,
    *,
    role_id: int,
    interval_days: int,
    min_messages: int,
    now: float,
) -> dict[str, Any] | None:
    since = now - max(1, interval_days) * 86400
    rows = await db.messages_since(user_id, since, limit=200)
    rows = [
        row
        for row in rows
        if str(row.get("role")) in {"user", "assistant"}
        and str(row.get("text") or "").strip()
    ]
    if len(rows) < max(1, min_messages):
        return None
    conversation = []
    for row in rows[-120:]:
        who = "对方" if row.get("role") == "user" else "我"
        conversation.append(f"{who}（{_format_ts(float(row['ts']), settings)}）：{_clean(row.get('text'), 240)}")
    memories = await db.list_memories(user_id, limit=40)
    memory_lines = [
        f"- {_clean(item.get('content') or item.get('title'), 180)}"
        for item in memories
        if str(item.get("content") or item.get("title") or "").strip()
    ]
    notes = str(await db.get_state(user_id, "relationship_notes", "") or "")
    module_content = str(
        await db.get_state(user_id, "relationship_prompt", "") or ""
    )
    persona_module = await roles.find_module_by_title(
        db, role_id, AUTO_PERSONA_TITLE
    )
    return {
        "rows": rows,
        "conversation": "\n".join(conversation),
        "memories": "\n".join(memory_lines[:20]) or "（还没有）",
        "notes": notes[:MAX_NOTES_CHARS] or "（还没有）",
        "module_content": module_content,
        "persona_content": str(persona_module.get("content") or "")
        if persona_module
        else "",
    }


async def run_for_user(
    db: Database,
    settings: Settings,
    llm: Any,
    user_id: int,
    *,
    role_id: int | None = None,
    interval_days: int = DEFAULT_INTERVAL_DAYS,
    min_messages: int = DEFAULT_MIN_MESSAGES,
    auto_notes: bool = True,
    auto_module: bool = False,
    auto_persona: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    user_id = int(user_id)
    user = await users.get_user(db, user_id)
    if user is None:
        return {"ok": False, "reason": "用户不存在"}
    role_id = int(role_id or user.get("persona_role_id") or 0)
    if not role_id:
        return {"ok": False, "reason": "没有分配角色"}
    now = time.time()
    if not force:
        last = float(await db.get_stat(user_id, "prompt_review_at", 0) or 0)
        if now - last < max(1, interval_days) * 86400:
            return {"ok": False, "reason": "还没到复盘间隔"}
    context = await _collect_context(
        db,
        settings,
        user_id,
        role_id=role_id,
        interval_days=interval_days,
        min_messages=min_messages,
        now=now,
    )
    if context is None:
        return {"ok": False, "reason": "最近聊天太少"}
    prompt = _REVIEW_PROMPT.format(
        conversation=context["conversation"],
        memories=context["memories"],
        notes=context["notes"],
        module=context["module_content"][:2500] or "（还没有）",
        persona=context["persona_content"][:1200] or "（还没有）",
    )
    try:
        response = await _chat_json(
            llm,
            [
                {"role": "system", "content": "你是长期关系编辑，只输出合法 JSON。"},
                {"role": "user", "content": prompt},
            ],
            max_tokens=4000,
        )
        payload = memory_graph.parse_json_payload(str(getattr(response, "content", "") or ""))
    except Exception as exc:  # noqa: BLE001 - review must not break chat
        logger.warning("关系复盘调用失败 user=%s：%s", user_id, exc)
        await db.set_stat(user_id, "prompt_review_at", now)
        return {"ok": False, "reason": f"调用失败：{exc}"}
    if payload is None:
        await db.set_stat(user_id, "prompt_review_at", now)
        return {"ok": False, "reason": "返回无法解析"}
    proposed_notes = _clean(payload.get("relationship_notes"), MAX_NOTES_CHARS)
    proposed_module = _clean_block(payload.get("module_content"), MAX_MODULE_CHARS)
    proposed_persona = _clean_block(payload.get("persona_patch"), MAX_PERSONA_CHARS)
    if auto_persona and await roles.user_count(db, role_id) > 1:
        # 「近期人设」是共享角色模块；多用户共用时只生成建议，避免互相覆盖。
        auto_persona = False
    changes = payload.get("changes") if isinstance(payload.get("changes"), list) else []
    evidence = payload.get("evidence") if isinstance(payload.get("evidence"), list) else []
    changes = [_clean(item, 160) for item in changes[:8] if _clean(item, 160)]
    evidence = [_clean(item, 180) for item in evidence[:8] if _clean(item, 180)]
    try:
        confidence = max(0.0, min(1.0, float(payload.get("confidence") or 0)))
    except (TypeError, ValueError):
        confidence = 0.0
    if not proposed_notes and not proposed_module and not proposed_persona:
        await db.set_stat(user_id, "prompt_review_at", now)
        return {"ok": False, "reason": "没有新的稳定内容"}

    base_notes = str(context["notes"] if context["notes"] != "（还没有）" else "")
    base_content = str(context["module_content"] or "")
    base_persona = str(context["persona_content"] or "")
    applied_notes = False
    if auto_notes and proposed_notes and proposed_notes != base_notes:
        await db.set_state(user_id, "relationship_notes", proposed_notes)
        applied_notes = True
    applied_module = bool(proposed_module and auto_module)
    applied_persona = False
    if applied_module:
        try:
            await db.set_state(user_id, "relationship_prompt", proposed_module)
        except Exception as exc:  # noqa: BLE001
            logger.warning("自动关系模块更新失败 user=%s：%s", user_id, exc)
            applied_module = False
    if proposed_persona and auto_persona:
        try:
            await roles.upsert_module_content(
                db, role_id, AUTO_PERSONA_TITLE, proposed_persona
            )
            applied_persona = True
        except Exception as exc:  # noqa: BLE001
            logger.warning("自动近期人设更新失败 user=%s：%s", user_id, exc)
    pending_module = bool(proposed_module and not applied_module)
    pending_persona = bool(proposed_persona and not applied_persona)
    if pending_module or pending_persona:
        status = "pending"
    elif applied_module or applied_persona:
        status = "applied_auto"
    elif applied_notes:
        status = "notes_applied"
    else:
        status = "pending"
    applied_at: float | None = now if status in {"applied_auto", "notes_applied"} else None
    review_id = await db.add_prompt_review(
        user_id,
        role_id=role_id,
        status=status,
        base_notes=base_notes,
        proposed_notes=proposed_notes,
        module_title=AUTO_MODULE_TITLE,
        module_id=None,
        base_content=base_content,
        proposed_content=proposed_module,
        persona_title=AUTO_PERSONA_TITLE,
        base_persona=base_persona,
        proposed_persona=proposed_persona,
        changes=changes,
        evidence=evidence,
        confidence=confidence,
        model=getattr(settings, "deepseek_model", ""),
    )
    await db.set_stat(user_id, "prompt_review_at", now)
    try:
        await character_service.record_event(
            db,
            user_id,
            "prompt_review",
            source="prompt_review",
            summary=f"关系复盘：{'、'.join(changes)[:180] or '更新关系近况'}",
            meta={
                "review_id": review_id,
                "status": status,
                "confidence": confidence,
            },
            ts=now,
            level=2,
        )
    except Exception:  # noqa: BLE001 - audit is best effort
        pass
    return {
        "ok": True,
        "review_id": review_id,
        "status": status,
        "notes_applied": applied_notes,
        "module_proposed": bool(proposed_module),
        "changes": changes,
        "confidence": confidence,
    }


async def apply_review(
    db: Database, review: dict[str, Any]
) -> dict[str, Any]:
    user_id = int(review["user_id"])
    proposed_notes = str(review.get("proposed_notes") or "").strip()
    if proposed_notes:
        await db.set_state(
            user_id, "relationship_notes", proposed_notes[:MAX_NOTES_CHARS]
        )
    proposed_content = str(review.get("proposed_content") or "").strip()
    if proposed_content:
        await db.set_state(
            user_id, "relationship_prompt", proposed_content[:MAX_MODULE_CHARS]
        )
    proposed_persona = str(review.get("proposed_persona") or "").strip()
    if proposed_persona:
        role_id = int(review.get("role_id") or 0)
        if not role_id:
            user = await users.get_user(db, user_id)
            role_id = int((user or {}).get("persona_role_id") or 0)
        if not role_id:
            raise ValueError("用户没有分配角色，不能应用近期人设")
        await roles.upsert_module_content(
            db, role_id, AUTO_PERSONA_TITLE, proposed_persona
        )
    await db.update_prompt_review_status(
        int(review["id"]), "applied", applied_at=time.time()
    )
    return {"ok": True}


async def run_due(
    db: Database,
    *,
    settings_for: Callable[[int], Awaitable[Settings]],
    llm_for: Callable[[int], Awaitable[Any]],
    values_for: Callable[[int, str], Awaitable[dict[str, Any]]] | None = None,
    enabled_for: Callable[[int, str], Awaitable[bool]] | None = None,
    now: float | None = None,
) -> dict[str, int]:
    now = time.time() if now is None else float(now)
    runs = 0
    skipped = 0
    for user in await users.active_users(db):
        user_id = int(user["id"])
        if enabled_for is not None and not await enabled_for(user_id, "role"):
            skipped += 1
            continue
        values = await values_for(user_id, "role") if values_for else {}
        if not bool(values.get("prompt_review_enabled", True)):
            skipped += 1
            continue
        try:
            interval_days = max(1, int(values.get("prompt_review_interval_days", DEFAULT_INTERVAL_DAYS)))
        except (TypeError, ValueError):
            interval_days = DEFAULT_INTERVAL_DAYS
        try:
            min_messages = max(1, int(values.get("prompt_review_min_messages", DEFAULT_MIN_MESSAGES)))
        except (TypeError, ValueError):
            min_messages = DEFAULT_MIN_MESSAGES
        settings = await settings_for(user_id)
        llm = await llm_for(user_id)
        try:
            result = await run_for_user(
                db,
                settings,
                llm,
                user_id,
                interval_days=interval_days,
                min_messages=min_messages,
                auto_notes=bool(values.get("prompt_review_auto_notes", True)),
                auto_module=bool(values.get("prompt_review_auto_module", False)),
                auto_persona=bool(values.get("prompt_review_auto_persona", True)),
                force=False,
            )
        except Exception as exc:  # noqa: BLE001 - one user must not stop others
            logger.exception("关系复盘失败 user=%s：%s", user_id, exc)
            skipped += 1
            continue
        if result.get("ok"):
            runs += 1
        else:
            skipped += 1
    return {"runs": runs, "skipped": skipped}
