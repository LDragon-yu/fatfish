from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from . import users
from .db import Database
from .models import Outgoing, TurnResult

logger = logging.getLogger(__name__)

MAX_TITLE_CHARS = 80
MAX_CONTENT_CHARS = 2000
MAX_SENDER_LABEL_CHARS = 24
DEFAULT_SEND_DELAY = 0.35
VALID_SCOPES = {"active", "all_non_blocked", "selected"}

_OWNER_CMD_RE = re.compile(
    r"^\s*/(?:公告|广播|announce)([!！])?(?:$|\s+([\s\S]*))$",
    re.IGNORECASE,
)


def parse_owner_announcement_command(text: str) -> dict[str, Any] | None:
    """Parse an owner QQ slash command such as '/公告 内容' or '/公告! 内容'.

    Returns None if the text is not an announcement command.
    """
    raw = str(text or "")
    match = _OWNER_CMD_RE.match(raw)
    if match is None:
        return None
    bang = bool(match.group(1))
    body = str(match.group(2) or "").replace("\r\n", "\n").strip()
    return {
        "include_owner": bang,
        "content": body,
    }


def normalize_sender_label(sender_label: str | None) -> str:
    label = " ".join(str(sender_label or "").split()).strip()
    return (label or "Owner")[:MAX_SENDER_LABEL_CHARS]


def normalize_title(title: str | None) -> str:
    return " ".join(str(title or "").split()).strip()[:MAX_TITLE_CHARS]


def format_announcement_text(
    content: str,
    *,
    title: str = "",
    sender_label: str = "Owner",
    include_prefix: bool = True,
) -> str:
    body = str(content or "").replace("\r\n", "\n").strip()
    if not body:
        raise ValueError("公告内容不能为空")
    if len(body) > MAX_CONTENT_CHARS:
        raise ValueError(f"公告内容不能超过 {MAX_CONTENT_CHARS} 字")
    clean_title = normalize_title(title)
    if not include_prefix:
        return f"{clean_title}\n{body}" if clean_title else body
    label = normalize_sender_label(sender_label)
    sep = " " if (label[-1].isascii() and label[-1].isalnum()) else ""
    if clean_title:
        header = f"【{label}{sep}公告｜{clean_title}】"
    else:
        header = f"【{label}{sep}公告】"
    return f"{header}\n{body}"


async def resolve_recipients(
    db: Database,
    *,
    scope: str = "active",
    include_owner: bool = True,
    user_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    scope_name = str(scope or "active").strip().lower()
    if scope_name not in VALID_SCOPES:
        raise ValueError(
            "target_scope 只能是 active / all_non_blocked / selected"
        )

    rows = await db.fetchall("SELECT * FROM users ORDER BY id ASC")
    selected_ids: set[int] = set()
    if scope_name == "selected":
        for raw in user_ids or []:
            try:
                selected_ids.add(int(raw))
            except (TypeError, ValueError):
                continue
        if not selected_ids:
            return []

    recipients: list[dict[str, Any]] = []
    for row in rows:
        platform = str(row.get("platform") or "").strip().lower()
        platform_id = str(row.get("platform_id") or "").strip()
        status = str(row.get("status") or "").strip().lower()
        role = str(row.get("role") or "user").strip().lower()
        if platform != "qq" or not platform_id.isdigit():
            continue
        if status == "blocked":
            continue
        if scope_name == "active":
            if status != "active":
                continue
            if not include_owner and role == "owner":
                continue
        elif scope_name == "all_non_blocked":
            if status not in {"active", "pending"}:
                continue
            if not include_owner and role == "owner":
                continue
        elif scope_name == "selected":
            if int(row["id"]) not in selected_ids:
                continue
        recipients.append(dict(row))
    return recipients


def _serialize_delivery(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "announcement_id": int(row["announcement_id"]),
        "user_id": int(row["user_id"]),
        "platform": str(row.get("platform") or "qq"),
        "platform_id": str(row.get("platform_id") or ""),
        "display_name": str(row.get("display_name") or ""),
        "status": str(row.get("status") or "pending"),
        "error": str(row.get("error") or ""),
        "sent_at": row.get("sent_at"),
    }


def _serialize_announcement(
    row: dict[str, Any],
    deliveries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    item = {
        "id": int(row["id"]),
        "title": str(row.get("title") or ""),
        "content": str(row.get("content") or ""),
        "sender_label": str(row.get("sender_label") or "Owner"),
        "rendered_text": str(row.get("rendered_text") or ""),
        "target_scope": str(row.get("target_scope") or "active"),
        "include_owner": bool(int(row.get("include_owner") or 0)),
        "source": str(row.get("source") or "webui"),
        "created_by_user_id": row.get("created_by_user_id"),
        "created_at": float(row.get("created_at") or 0.0),
        "total_targets": int(row.get("total_targets") or 0),
        "sent_count": int(row.get("sent_count") or 0),
        "failed_count": int(row.get("failed_count") or 0),
    }
    if deliveries is not None:
        item["deliveries"] = [_serialize_delivery(d) for d in deliveries]
    return item


async def list_announcements(
    db: Database, limit: int = 30
) -> list[dict[str, Any]]:
    capped = max(1, min(100, int(limit or 30)))
    rows = await db.fetchall(
        "SELECT * FROM announcements ORDER BY created_at DESC, id DESC LIMIT ?",
        (capped,),
    )
    if not rows:
        return []
    ids = [int(r["id"]) for r in rows]
    placeholders = ",".join("?" for _ in ids)
    delivery_rows = await db.fetchall(
        f"SELECT * FROM announcement_deliveries "
        f"WHERE announcement_id IN ({placeholders}) ORDER BY id ASC",
        tuple(ids),
    )
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in delivery_rows:
        grouped.setdefault(int(row["announcement_id"]), []).append(row)
    return [
        _serialize_announcement(row, grouped.get(int(row["id"]), []))
        for row in rows
    ]


async def get_announcement(
    db: Database, announcement_id: int
) -> dict[str, Any] | None:
    row = await db.fetchone(
        "SELECT * FROM announcements WHERE id=?", (int(announcement_id),)
    )
    if row is None:
        return None
    deliveries = await db.fetchall(
        "SELECT * FROM announcement_deliveries "
        "WHERE announcement_id=? ORDER BY id ASC",
        (int(announcement_id),),
    )
    return _serialize_announcement(row, deliveries)


async def delete_announcement(db: Database, announcement_id: int) -> bool:
    row = await db.fetchone(
        "SELECT id FROM announcements WHERE id=?", (int(announcement_id),)
    )
    if row is None:
        return False
    async with db.transaction() as conn:
        await conn.execute(
            "DELETE FROM announcement_deliveries WHERE announcement_id=?",
            (int(announcement_id),),
        )
        await conn.execute(
            "DELETE FROM announcements WHERE id=?",
            (int(announcement_id),),
        )
    return True


def _publish_web_notice(
    bus: Any,
    user_id: int,
    rendered_text: str,
    *,
    announcement_id: int,
    sender_label: str,
    title: str,
) -> None:
    if bus is None:
        return
    try:
        bus.publish(
            TurnResult(
                trigger="announcement",
                user_id=int(user_id),
                outgoing=[
                    Outgoing(
                        kind="text",
                        text=rendered_text,
                        meta={
                            "announcement_id": int(announcement_id),
                            "sender_label": sender_label,
                            "title": title,
                        },
                    )
                ],
            )
        )
    except Exception:  # noqa: BLE001 - web notice must not break broadcast
        logger.exception(
            "推送公告 WebChat 通知失败 announcement=%s user=%s",
            announcement_id,
            user_id,
        )


async def send_announcement(
    db: Database,
    onebot: Any,
    bus: Any = None,
    *,
    content: str,
    title: str = "",
    sender_label: str = "Owner",
    include_prefix: bool = True,
    scope: str = "active",
    include_owner: bool = True,
    user_ids: list[int] | None = None,
    source: str = "webui",
    created_by_user_id: int | None = None,
    send_delay: float = DEFAULT_SEND_DELAY,
) -> dict[str, Any]:
    clean_body = str(content or "").replace("\r\n", "\n").strip()
    clean_title = normalize_title(title)
    clean_label = normalize_sender_label(sender_label)
    rendered = format_announcement_text(
        clean_body,
        title=clean_title,
        sender_label=clean_label,
        include_prefix=include_prefix,
    )
    scope_name = str(scope or "active").strip().lower()
    recipients = await resolve_recipients(
        db,
        scope=scope_name,
        include_owner=include_owner,
        user_ids=user_ids,
    )
    if not recipients:
        raise ValueError("没有可发送的目标用户")
    if onebot is None or not onebot.status().get("connected"):
        raise ConnectionError("OneBot 未连接，无法向 QQ 发送公告")

    if created_by_user_id is None:
        owner_row = await users.owner(db)
        if owner_row is not None:
            created_by_user_id = int(owner_row["id"])

    now = time.time()
    async with db.transaction() as conn:
        cur = await conn.execute(
            "INSERT INTO announcements("
            "title,content,sender_label,rendered_text,target_scope,"
            "include_owner,source,created_by_user_id,created_at,"
            "total_targets,sent_count,failed_count"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,0,0)",
            (
                clean_title,
                clean_body,
                clean_label if include_prefix else "",
                rendered,
                scope_name,
                1 if include_owner else 0,
                str(source or "webui")[:32],
                int(created_by_user_id)
                if created_by_user_id is not None
                else None,
                now,
                len(recipients),
            ),
        )
        ann_id = int(cur.lastrowid or 0)
        for target in recipients:
            await conn.execute(
                "INSERT INTO announcement_deliveries("
                "announcement_id,user_id,platform,platform_id,display_name,status"
                ") VALUES(?,?,?,?,?,'pending')",
                (
                    ann_id,
                    int(target["id"]),
                    str(target.get("platform") or "qq"),
                    str(target.get("platform_id") or ""),
                    str(target.get("display_name") or ""),
                ),
            )

    sent_count = 0
    failed_count = 0
    delay = max(0.0, float(send_delay or 0.0))
    for idx, target in enumerate(recipients):
        if idx > 0 and delay > 0:
            await asyncio.sleep(delay)
        uid = int(target["id"])
        try:
            ok, err = await onebot.send_direct_text(target, rendered)
        except Exception as exc:  # noqa: BLE001 - isolate per-user failures
            ok, err = False, str(exc) or type(exc).__name__
        if ok:
            sent_count += 1
            await db.execute(
                "UPDATE announcement_deliveries "
                "SET status='sent', error='', sent_at=? "
                "WHERE announcement_id=? AND user_id=?",
                (time.time(), ann_id, uid),
            )
            _publish_web_notice(
                bus,
                uid,
                rendered,
                announcement_id=ann_id,
                sender_label=clean_label,
                title=clean_title,
            )
        else:
            failed_count += 1
            await db.execute(
                "UPDATE announcement_deliveries "
                "SET status='failed', error=? "
                "WHERE announcement_id=? AND user_id=?",
                (str(err or "发送失败")[:300], ann_id, uid),
            )

    await db.execute(
        "UPDATE announcements SET sent_count=?, failed_count=? WHERE id=?",
        (sent_count, failed_count, ann_id),
    )
    logger.info(
        "Owner 公告 #%s 发送完成 source=%s total=%s sent=%s failed=%s",
        ann_id,
        source,
        len(recipients),
        sent_count,
        failed_count,
    )
    result = await get_announcement(db, ann_id)
    assert result is not None
    return result


async def retry_failed_deliveries(
    db: Database,
    onebot: Any,
    bus: Any = None,
    announcement_id: int = 0,
    *,
    send_delay: float = DEFAULT_SEND_DELAY,
) -> dict[str, Any]:
    ann = await get_announcement(db, int(announcement_id))
    if ann is None:
        raise KeyError("公告不存在")
    if onebot is None or not onebot.status().get("connected"):
        raise ConnectionError("OneBot 未连接，无法重试发送")

    pending_or_failed = [
        d for d in ann.get("deliveries") or [] if d.get("status") != "sent"
    ]
    if not pending_or_failed:
        return {**ann, "retried": 0, "newly_sent": 0}

    rendered = str(ann["rendered_text"])
    delay = max(0.0, float(send_delay or 0.0))
    newly_sent = 0
    for idx, delivery in enumerate(pending_or_failed):
        if idx > 0 and delay > 0:
            await asyncio.sleep(delay)
        uid = int(delivery["user_id"])
        user = await users.get_user(db, uid)
        if user is None or str(user.get("status") or "") == "blocked":
            await db.execute(
                "UPDATE announcement_deliveries "
                "SET status='failed', error=? "
                "WHERE announcement_id=? AND user_id=?",
                ("用户已删除或已禁用", int(announcement_id), uid),
            )
            continue
        try:
            ok, err = await onebot.send_direct_text(user, rendered)
        except Exception as exc:  # noqa: BLE001 - isolate per-user failures
            ok, err = False, str(exc) or type(exc).__name__
        if ok:
            newly_sent += 1
            await db.execute(
                "UPDATE announcement_deliveries "
                "SET status='sent', error='', sent_at=? "
                "WHERE announcement_id=? AND user_id=?",
                (time.time(), int(announcement_id), uid),
            )
            _publish_web_notice(
                bus,
                uid,
                rendered,
                announcement_id=int(announcement_id),
                sender_label=str(ann.get("sender_label") or "Owner"),
                title=str(ann.get("title") or ""),
            )
        else:
            await db.execute(
                "UPDATE announcement_deliveries "
                "SET status='failed', error=? "
                "WHERE announcement_id=? AND user_id=?",
                (str(err or "发送失败")[:300], int(announcement_id), uid),
            )

    counts = await db.fetchone(
        "SELECT "
        "SUM(CASE WHEN status='sent' THEN 1 ELSE 0 END) AS sent_n, "
        "SUM(CASE WHEN status!='sent' THEN 1 ELSE 0 END) AS failed_n "
        "FROM announcement_deliveries WHERE announcement_id=?",
        (int(announcement_id),),
    )
    sent_n = int((counts or {}).get("sent_n") or 0)
    failed_n = int((counts or {}).get("failed_n") or 0)
    await db.execute(
        "UPDATE announcements SET sent_count=?, failed_count=? WHERE id=?",
        (sent_n, failed_n, int(announcement_id)),
    )
    updated = await get_announcement(db, int(announcement_id))
    assert updated is not None
    return {
        **updated,
        "retried": len(pending_or_failed),
        "newly_sent": newly_sent,
    }
