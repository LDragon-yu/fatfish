#!/usr/bin/env python3
"""把长期记忆里两位主角的姓名/昵称改写成“我/对方”。

- 记忆内容用 DeepSeek 做一次严格改写，保留其他人物和事实；
- 证据里的原话只替换完整姓名/Doki，不改写用户原话；
- 先备份数据库；默认 dry-run，确认后加 --yes 执行。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "private" / "raindrops.db"
BACKUP_DIR = ROOT / "private" / "backup"

ALIASES = (
    ("高雨潇", "我"),
    ("余长龙", "对方"),
    ("雨潇", "我"),
)
DOKI_RE = re.compile(r"(?i)doki")
MAIN_NAMES = ("高雨潇", "余长龙", "Doki", "doki", "雨潇")


def scrub_names(text: str) -> str:
    value = str(text or "")
    for old, new in ALIASES:
        value = value.replace(old, new)
    value = DOKI_RE.sub("我", value)
    return value


def has_main_name(text: str) -> bool:
    value = str(text or "")
    return any(name in value for name in MAIN_NAMES)


def backup_db() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"pre-deidentify-{time.strftime('%Y%m%d-%H%M%S')}.db"
    source = sqlite3.connect(DB_PATH)
    dest = sqlite3.connect(target)
    try:
        source.backup(dest)
    finally:
        dest.close()
        source.close()
    return target


def load_settings():
    import sys

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from raindrops.config import Settings

    return Settings.load()


SYSTEM_PROMPT = """你是 Raindrops 的长期记忆脱敏改写器。只改写称呼和代词，不改事实。
每条记忆是角色 Doki 的第一人称记忆：
- 用“我”指代 Doki（高雨潇/Doki/雨潇/高老师等称呼）；
- 用“对方”指代聊天对象（余长龙/余老师等称呼）；
- 把明确指代这两位主角的“他/她”按语义改成“对方/我”；
- 删除这两位主角的姓名和专属昵称；不要保留高雨潇、余长龙、Doki、雨潇；
- 其他人物（朋友、老师、明星等）的姓名、称呼和代词保持原样；如果“余老师/高老师”明显是在说其他人物，也不要改；
- 不要改时间、地点、数字、事实、情绪、语气和直接引语的意思；
- 只输出合法 JSON：{"items":[{"id":"原id","title":"改后的标题","content":"改后的内容"}]}。
不要解释，不要省略任何 id。"""


async def rewrite_batch(
    client: httpx.AsyncClient,
    settings,
    batch: list[dict[str, Any]],
) -> dict[str, dict[str, str]]:
    lines = []
    for row in batch:
        lines.append(
            json.dumps(
                {
                    "id": row["key"],
                    "title": row.get("title") or "",
                    "content": row["content"],
                },
                ensure_ascii=False,
            )
        )
    prompt = SYSTEM_PROMPT + "\n\n待改写：\n" + "\n".join(lines)
    response = await client.post(
        str(settings.deepseek_base_url).rstrip("/") + "/chat/completions",
        headers={
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": settings.deepseek_model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
            "max_tokens": 8000,
        },
    )
    response.raise_for_status()
    payload = response.json()
    text = str(payload["choices"][0]["message"]["content"] or "").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON")
    data = json.loads(text[start : end + 1])
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("模型 JSON 缺少 items")
    result: dict[str, dict[str, str]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("id") or "")
        if not key:
            continue
        result[key] = {
            "title": str(item.get("title") or ""),
            "content": str(item.get("content") or ""),
        }
    return result


async def rewrite_rows(
    *,
    rows: list[dict[str, Any]],
    settings,
    dry_run: bool,
    limit: int | None,
    label: str,
) -> list[tuple[str, str, str]]:
    if limit:
        rows = rows[:limit]
    batch_size = 20
    batches = [
        rows[offset : offset + batch_size]
        for offset in range(0, len(rows), batch_size)
    ]
    updates: list[tuple[str, str, str]] = []
    semaphore = asyncio.Semaphore(8)

    async with httpx.AsyncClient(timeout=180.0) as client:
        async def process(batch: list[dict[str, Any]], index: int):
            async with semaphore:
                rewritten = {}
                last_exc: Exception | None = None
                for attempt in range(3):
                    try:
                        rewritten = await rewrite_batch(
                            client, settings, batch
                        )
                        last_exc = None
                        break
                    except Exception as exc:  # noqa: BLE001
                        last_exc = exc
                        if attempt < 2:
                            await asyncio.sleep(1.5 * (attempt + 1))
                if last_exc is not None:
                    print(
                        f"{label} batch {index} 失败："
                        f"{type(last_exc).__name__}，使用姓名替换兜底",
                        flush=True,
                    )
            local = []
            for row in batch:
                key = row["key"]
                content = row["content"]
                title = row.get("title") or ""
                candidate = rewritten.get(key) or {}
                new_content = str(candidate.get("content") or "").strip()
                new_title = str(candidate.get("title") or "").strip()
                valid = (
                    bool(new_content)
                    and not has_main_name(new_content)
                    and not has_main_name(new_title)
                    and 0.4
                    <= len(new_content) / max(1, len(content))
                    <= 2.2
                )
                if not valid:
                    new_content = scrub_names(content)
                    new_title = scrub_names(title)
                else:
                    new_content = scrub_names(new_content)
                    new_title = scrub_names(new_title)
                if new_content != content or new_title != title:
                    local.append((key, new_title, new_content))
            print(
                f"{label} batch {index}/{len(batches)} 完成",
                flush=True,
            )
            return local

        results = await asyncio.gather(
            *[
                process(batch, index + 1)
                for index, batch in enumerate(batches)
            ]
        )
    for result in results:
        updates.extend(result)
    return updates


def apply_updates(conn: sqlite3.Connection, updates: list[tuple[str, str, str]]) -> None:
    for key, title, content in updates:
        table, raw_id = key.split(":", 1)
        if table == "memories":
            conn.execute(
                "UPDATE memories SET title=?, content=?, updated_at=? WHERE id=?",
                (title, content, time.time(), int(raw_id)),
            )
        elif table == "facts":
            conn.execute(
                "UPDATE facts SET content=? WHERE id=?",
                (content, int(raw_id)),
            )
    conn.commit()


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--yes", action="store_true", help="实际写库")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 条")
    args = parser.parse_args()
    if not DB_PATH.is_file():
        raise SystemExit(f"数据库不存在：{DB_PATH}")
    settings = load_settings()
    if not settings.deepseek_api_key:
        raise SystemExit("没有 DEEPSEEK_API_KEY")

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    write = bool(args.yes and not args.dry_run)
    backup: Path | None = None
    try:
        if write:
            backup = backup_db()
            print(f"备份：{backup}")
        memories = [
            {
                "key": f"memories:{row['id']}",
                "title": row["title"],
                "content": row["content"],
            }
            for row in conn.execute(
                "SELECT id,title,content FROM memories ORDER BY id"
            )
        ]
        facts = [
            {
                "key": f"facts:{row['id']}",
                "title": "",
                "content": row["content"],
            }
            for row in conn.execute(
                "SELECT id,content FROM facts ORDER BY id"
            )
        ]
        print(f"memories={len(memories)} facts={len(facts)}")
        updates = await rewrite_rows(
            rows=memories,
            settings=settings,
            dry_run=args.dry_run,
            limit=args.limit or None,
            label="memories",
        )
        updates += await rewrite_rows(
            rows=facts,
            settings=settings,
            dry_run=args.dry_run,
            limit=args.limit or None,
            label="facts",
        )

        # 证据、版本、行为摘要等不交给模型：只去掉完整姓名/Doki，保留原话。
        for table, columns in (
            ("memory_evidence", ("quote",)),
            ("memory_versions", ("old_title", "old_content", "new_content")),
            ("prompt_reviews", (
                "base_notes",
                "proposed_notes",
                "base_content",
                "proposed_content",
                "evidence",
                "base_persona",
                "proposed_persona",
            )),
            ("character_events", ("summary", "meta")),
            ("knowledge_notes", ("title", "summary", "content")),
        ):
            for column in columns:
                rows = conn.execute(
                    f"SELECT id,{column} AS value FROM {table}"
                ).fetchall()
                for row in rows:
                    raw = str(row["value"] or "")
                    cleaned = scrub_names(raw)
                    if cleaned != raw and write:
                        conn.execute(
                            f"UPDATE {table} SET {column}=? WHERE id=?",
                            (cleaned, int(row["id"])),
                        )

        # 关系近况/关系提示是记忆状态，单独做一次姓名替换。
        for row in conn.execute(
            "SELECT user_id,key,value FROM state "
            "WHERE key IN ('relationship_notes','relationship_prompt')"
        ).fetchall():
            raw = str(row["value"] or "")
            cleaned = scrub_names(raw)
            if cleaned != raw and write:
                conn.execute(
                    "UPDATE state SET value=?, updated_at=? "
                    "WHERE user_id=? AND key=?",
                    (cleaned, time.time(), int(row["user_id"]), row["key"]),
                )

        if write:
            apply_updates(conn, updates)
            conn.commit()
            print(f"已更新 memories/facts：{len(updates)} 条")
        else:
            print(f"dry-run：memories/facts 待更新 {len(updates)} 条")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
