from __future__ import annotations

import asyncio
import html
import logging
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

API_BASE = "https://cnmeme.wiki/api/v1/public/memes"
PAGE_SIZE = 30
LIST_DELAY = 0.12
DETAIL_DELAY = 0.25
MAX_PAGES = 2000
SOURCE = "cnmeme.wiki /api/v1/public/memes"

_BLOCK_RE = re.compile(
    r"<(p|ul|ol|blockquote|pre)\b[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL
)
_LIST_ITEM_RE = re.compile(r"<li\b[^>]*>(.*?)</li>", re.IGNORECASE | re.DOTALL)
_H2_RE = re.compile(
    r"<h2\b[^>]*>(.*?)</h2>(.*?)(?=<h2\b|$)", re.IGNORECASE | re.DOTALL
)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


def _inline(fragment: Any) -> str:
    text = _BR_RE.sub("\n", str(fragment or ""))
    text = _TAG_RE.sub("", text)
    text = html.unescape(text).replace(" ", " ")
    lines = [line.rstrip(" \t") for line in text.splitlines()]
    return "\n".join(lines).strip()


def _blocks(fragment: Any) -> str:
    out: list[str] = []
    for match in _BLOCK_RE.finditer(str(fragment or "")):
        tag = match.group(1).lower()
        inner = match.group(2)
        if tag in {"ul", "ol"}:
            items: list[str] = []
            for item in _LIST_ITEM_RE.finditer(inner):
                text = re.sub(r"\s*\n\s*", " ", _inline(item.group(1))).strip()
                if text:
                    items.append("- " + text)
            if items:
                out.append("\n\n".join(items))
        elif tag == "blockquote":
            nested = _blocks(inner) or _inline(inner)
            if nested:
                out.append(nested)
        else:
            text = _inline(inner)
            if text:
                out.append(text)
    return "\n\n".join(out)


def _sections(content_html: Any) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    for match in _H2_RE.finditer(str(content_html or "")):
        title = _inline(match.group(1)).strip()
        content = _blocks(match.group(2)).strip()
        if title:
            sections.append((title, content))
    return sections


def to_row(item: dict[str, Any]) -> dict[str, str]:
    """把 cnmeme.wiki 的词条转成 memes 表的一行。"""
    sections = _sections(item.get("content_html"))

    def pick(name: str) -> str:
        for title, content in sections:
            if title == name:
                return content.strip()
        return ""

    other = "\n\n".join(
        (f"{title}\n{content}" if content else title)
        for title, content in sections
        if title not in {"来源", "用法"}
    )
    tags = item.get("tags")
    aliases = item.get("aliases")

    def text(value: Any) -> str:
        return "" if value is None else str(value)

    return {
        "title": text(item.get("title")).strip(),
        "slug": text(item.get("slug")).strip() or text(item.get("title")).strip(),
        "tags": "、".join(text(tag) for tag in tags)
        if isinstance(tags, list)
        else text(tags),
        "usage": pick("用法"),
        "origin": pick("来源"),
        "other": other,
        "summary": text(item.get("summary")),
        "aliases": ",".join(text(alias) for alias in aliases)
        if isinstance(aliases, list)
        else text(aliases),
    }


def _parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        parsed = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return parsed.astimezone(timezone.utc)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _meta_get(conn: sqlite3.Connection, key: str) -> str:
    if not _table_exists(conn, "meta"):
        return ""
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return str(row[0]) if row is not None else ""


def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, value)
    )


class MemeWikiSyncer:
    """把 cnmeme.wiki 的公开词库同步到本地 memes.db。

    只新增和更新；站点已下架的词条保留在本地。人工改过的词条记录在
    local_overrides 表里，同步会跳过它们，避免覆盖本地编辑。
    """

    def __init__(
        self,
        db_path: Path,
        *,
        api_base: str = API_BASE,
        transport: httpx.AsyncBaseTransport | None = None,
        list_delay: float = LIST_DELAY,
        detail_delay: float = DETAIL_DELAY,
        detail_concurrency: int = 4,
    ) -> None:
        self.db_path = Path(db_path)
        self.api_base = str(api_base).rstrip("/")
        self.transport = transport
        self.list_delay = max(0.0, float(list_delay))
        self.detail_delay = max(0.0, float(detail_delay))
        self.detail_concurrency = max(1, min(8, int(detail_concurrency)))
        self.state: dict[str, Any] = {}

    async def run(
        self, *, mode: str = "incremental", dry_run: bool = False, state: dict[str, Any]
    ) -> None:
        self.state = state
        started = datetime.now()
        state.update(
            status="running",
            mode=mode,
            dry_run=dry_run,
            phase="starting",
            message="正在读取本地词库…",
            started_at=started.strftime("%Y-%m-%d %H:%M:%S"),
            finished_at="",
            pages=0,
            scanned=0,
            new_count=0,
            update_count=0,
            details_done=0,
            details_total=0,
            added=0,
            updated=0,
            skipped_manual=0,
            failed=0,
            before=0,
            after=0,
            removed=0,
            backup="",
            errors=[],
            warnings=[],
        )
        local = await asyncio.to_thread(self._load_local)
        if not local["has_memes"]:
            raise RuntimeError("词库里没有 memes 表")
        state["before"] = local["count"]

        state.update(phase="listing", message="正在扫描 cnmeme.wiki 公开词条…")
        async with httpx.AsyncClient(
            timeout=20.0,
            follow_redirects=True,
            headers={"user-agent": "raindrops-memewiki-sync"},
            transport=self.transport,
        ) as client:
            site_items, complete = await self._scan(client)
            site_slugs = {
                item["slug"] for item in site_items if item.get("slug")
            }
            state["removed"] = (
                len(
                    {
                        slug
                        for slug in local["slugs"]
                        if slug and slug not in site_slugs
                    }
                )
                if complete
                else 0
            )

            new_targets, update_targets = self._targets(
                site_items, local, mode=mode
            )
            state["new_count"] = len(new_targets)
            state["update_count"] = len(update_targets)
            state["skipped_manual"] = int(state.get("skipped_manual") or 0)

            targets = new_targets + update_targets
            state["details_total"] = len(targets)
            state["phase"] = "details"
            state["message"] = (
                f"正在拉取词条详情（0/{len(targets)}）"
                if targets
                else "没有需要新增或更新的词条"
            )
            rows, failures = await self._fetch_details(client, targets)
            state["failed"] = failures

        state["phase"] = "writing"
        state["message"] = (
            "试运行，不写库" if dry_run else "正在写入词库…"
        )
        result = await asyncio.to_thread(
            self._write,
            rows,
            local,
            mode,
            dry_run,
            complete,
            failures,
            started,
        )
        result["skipped_manual"] = int(
            state.get("skipped_manual") or 0
        ) + int(result.get("skipped_manual") or 0)
        state.update(result)
        state["status"] = "done"
        state["phase"] = "done"
        state["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if dry_run:
            state["message"] = (
                f"试运行：将新增 {state['added']} 条，更新 {state['updated']} 条"
            )
        else:
            tail = ""
            if state["skipped_manual"]:
                tail += f"，跳过本地修改 {state['skipped_manual']} 条"
            if failures:
                tail += f"，失败 {failures} 条"
            if not complete:
                tail += "，列表未扫完"
            state["message"] = (
                f"同步完成：新增 {state['added']} 条，更新 {state['updated']} 条{tail}"
            )

    async def _scan(
        self, client: httpx.AsyncClient
    ) -> tuple[list[dict[str, str]], bool]:
        items: list[dict[str, str]] = []
        offset = 0
        pages = 0
        complete = True
        while True:
            data = await self._get_json(
                client, f"?limit={PAGE_SIZE}&offset={offset}"
            )
            batch = data.get("items")
            if not isinstance(batch, list):
                raise RuntimeError("接口返回格式异常：items 不是数组")
            if not batch:
                break
            for raw in batch:
                if not isinstance(raw, dict):
                    continue
                title = str(raw.get("title") or "").strip()
                slug = str(raw.get("slug") or "").strip()
                updated_at = str(raw.get("updated_at") or "").strip()
                if not title and not slug:
                    continue
                items.append(
                    {"title": title, "slug": slug, "updated_at": updated_at}
                )
            offset += len(batch)
            pages += 1
            self.state["pages"] = pages
            self.state["scanned"] = len(items)
            self.state["message"] = f"已扫描 {len(items)} 条公开词条…"
            if data.get("has_more") is False:
                break
            if pages >= MAX_PAGES:
                complete = False
                self.state["errors"].append("列表页数超过上限，未扫完")
                break
            await asyncio.sleep(self.list_delay)
        return items, complete

    def _targets(
        self,
        site_items: list[dict[str, str]],
        local: dict[str, Any],
        *,
        mode: str,
    ) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        titles: set[str] = local["titles"]
        slugs: set[str] = local["slugs"]
        slug_to_title: dict[str, str] = local["slug_to_title"]
        overrides: set[str] = local["overrides"]
        force: set[str] = local["force"]
        built_at = _parse_time(local["built_at"])

        new_targets: list[dict[str, str]] = []
        update_targets: list[dict[str, str]] = []
        skipped_manual = 0
        for item in site_items:
            title = item["title"]
            slug = item["slug"]
            local_title = ""
            if title and title in titles:
                local_title = title
            elif slug and slug in slug_to_title:
                local_title = slug_to_title[slug]
            elif slug and slug in slugs:
                local_title = title

            if local_title:
                if title in overrides or local_title in overrides:
                    skipped_manual += 1
                    continue
                if mode == "new":
                    continue
                forced = title in force or local_title in force
                if forced:
                    update_targets.append({**item, "local_title": local_title})
                    continue
                if built_at is None:
                    continue
                updated_at = _parse_time(item["updated_at"])
                if updated_at is not None and updated_at > built_at:
                    update_targets.append({**item, "local_title": local_title})
            else:
                if (title and title in overrides) or (
                    slug and slug in overrides
                ):
                    skipped_manual += 1
                    continue
                new_targets.append({**item, "local_title": ""})
        self.state["skipped_manual"] = skipped_manual
        return new_targets, update_targets

    async def _fetch_details(
        self, client: httpx.AsyncClient, targets: list[dict[str, str]]
    ) -> tuple[list[tuple[dict[str, str], dict[str, str]]], int]:
        if not targets:
            return [], 0
        results: list[tuple[int, dict[str, str], dict[str, str]]] = []
        failures = 0
        done = 0
        sem = asyncio.Semaphore(self.detail_concurrency)
        total = len(targets)

        async def one(index: int, target: dict[str, str]) -> None:
            nonlocal failures, done
            slug = target.get("slug") or target.get("title") or ""
            try:
                async with sem:
                    data = await self._get_json(
                        client, "/" + quote(slug, safe="")
                    )
                detail = data.get("item")
                if not isinstance(detail, dict):
                    detail = data
                row = to_row(detail)
                if not row["title"]:
                    raise RuntimeError("详情没有标题")
                results.append((index, target, row))
            except Exception as exc:  # noqa: BLE001 - one bad entry must not stop the sync
                failures += 1
                errors = self.state.setdefault("errors", [])
                errors.append(f"{target.get('title') or slug}：{exc}")
                del errors[:-5]
            finally:
                done += 1
                self.state["details_done"] = done
                self.state["message"] = f"正在拉取词条详情（{done}/{total}）"
                await asyncio.sleep(self.detail_delay)

        tasks = [
            asyncio.create_task(one(index, target))
            for index, target in enumerate(targets)
        ]
        await asyncio.gather(*tasks)
        results.sort(key=lambda item: item[0])
        return [(target, row) for _, target, row in results], failures

    async def _get_json(
        self, client: httpx.AsyncClient, path: str
    ) -> dict[str, Any]:
        url = self.api_base + path
        last_error: Exception | None = None
        for attempt in range(4):
            try:
                response = await client.get(url)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt == 3:
                    break
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            if response.status_code == 429 or response.status_code >= 500:
                last_error = RuntimeError(f"HTTP {response.status_code}")
                if attempt == 3:
                    break
                wait = min(15.0, 1.5 * (2**attempt))
                self.state["message"] = (
                    f"接口返回 {response.status_code}，{wait:.0f} 秒后重试…"
                )
                await asyncio.sleep(wait)
                continue
            if response.status_code >= 400:
                raise RuntimeError(f"HTTP {response.status_code}")
            try:
                data = response.json()
            except ValueError as exc:
                raise RuntimeError("接口返回的 JSON 无法解析") from exc
            if not isinstance(data, dict):
                raise RuntimeError("接口返回格式异常")
            return data
        raise RuntimeError(f"重试次数用尽：{last_error}") from last_error

    def _load_local(self) -> dict[str, Any]:
        if not self.db_path.is_file():
            raise RuntimeError("词库文件不存在")
        uri = self.db_path.as_posix()
        conn = sqlite3.connect(f"file:{uri}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            has_memes = _table_exists(conn, "memes")
            titles: set[str] = set()
            slug_to_title: dict[str, str] = {}
            slug_values: set[str] = set()
            count = 0
            built_at = ""
            overrides: set[str] = set()
            force: set[str] = set()
            if has_memes:
                for row in conn.execute("SELECT title, slug FROM memes"):
                    title = str(row["title"] or "")
                    slug = str(row["slug"] or "")
                    if title:
                        titles.add(title)
                    if slug:
                        slug_values.add(slug)
                        if title:
                            slug_to_title[slug] = title
                count = int(
                    conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0]
                )
                built_at = _meta_get(conn, "built_at")
            if _table_exists(conn, "local_overrides"):
                overrides = {
                    str(row[0])
                    for row in conn.execute(
                        "SELECT title FROM local_overrides"
                    )
                }
            if _table_exists(conn, "sync_force"):
                force = {
                    str(row[0])
                    for row in conn.execute("SELECT title FROM sync_force")
                }
            return {
                "has_memes": has_memes,
                "count": count,
                "titles": titles,
                "slugs": slug_values,
                "slug_to_title": slug_to_title,
                "built_at": built_at,
                "overrides": overrides,
                "force": force,
            }
        finally:
            conn.close()

    def _backup(self) -> str:
        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        target = self.db_path.with_name(f"memes.db.bak-{stamp}")
        suffix = 2
        while target.exists():
            target = self.db_path.with_name(f"memes.db.bak-{stamp}-{suffix}")
            suffix += 1
        try:
            shutil.copy2(self.db_path, target)
        except OSError as exc:
            raise RuntimeError(f"同步前备份失败：{exc}") from exc
        return str(target)

    def _write(
        self,
        rows: list[tuple[dict[str, str], dict[str, str]]],
        local: dict[str, Any],
        mode: str,
        dry_run: bool,
        scan_complete: bool,
        failures: int,
        started: datetime,
    ) -> dict[str, Any]:
        if dry_run:
            added = sum(
                1 for target, _ in rows if not target.get("local_title")
            )
            return {
                "added": added,
                "updated": len(rows) - added,
                "after": local["count"],
                "backup": "",
                "warnings": [],
            }

        backup = self._backup() if rows else ""
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=8000")
        warnings: list[str] = []
        added = 0
        updated = 0
        skipped_manual = 0
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS local_overrides("
                "title TEXT PRIMARY KEY, updated_at TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS sync_force(title TEXT PRIMARY KEY)"
            )
            conn.execute("BEGIN IMMEDIATE")
            overrides = {
                str(row[0])
                for row in conn.execute("SELECT title FROM local_overrides")
            }
            for target, row in rows:
                final_title = str(row.get("title") or "").strip()
                if not final_title:
                    warnings.append("跳过没有标题的详情")
                    continue
                local_title = str(target.get("local_title") or "")
                if not local_title:
                    found = conn.execute(
                        "SELECT title FROM memes WHERE title=?",
                        (final_title,),
                    ).fetchone()
                    if found is not None:
                        local_title = str(found[0])
                if local_title:
                    if local_title in overrides or final_title in overrides:
                        skipped_manual += 1
                        continue
                    old = conn.execute(
                        "SELECT * FROM memes WHERE title=?", (local_title,)
                    ).fetchone()
                    if old is None and row.get("slug"):
                        old = conn.execute(
                            "SELECT * FROM memes WHERE slug=? LIMIT 1",
                            (row["slug"],),
                        ).fetchone()
                        if old is not None:
                            local_title = str(old["title"])
                    if old is not None:
                        merged = {
                            key: row.get(key) or old[key] or ""
                            for key in (
                                "slug",
                                "tags",
                                "usage",
                                "origin",
                                "other",
                                "summary",
                            )
                        }
                        merged["aliases"] = (
                            old["aliases"] or row.get("aliases") or ""
                        )
                        changed = final_title != local_title or any(
                            str(old[key] or "") != str(merged.get(key) or "")
                            for key in merged
                        )
                        if not changed:
                            self._clear_force(conn, final_title, local_title)
                            continue
                        if final_title != local_title:
                            conflict = conn.execute(
                                "SELECT title FROM memes WHERE title=?",
                                (final_title,),
                            ).fetchone()
                            if conflict is not None:
                                warnings.append(
                                    f"{local_title} → {final_title} 重名，跳过"
                                )
                                continue
                        conn.execute(
                            "UPDATE memes SET title=?,slug=?,tags=?,usage=?,"
                            "origin=?,other=?,summary=?,aliases=? WHERE title=?",
                            (
                                final_title,
                                merged["slug"],
                                merged["tags"],
                                merged["usage"],
                                merged["origin"],
                                merged["other"],
                                merged["summary"],
                                merged["aliases"],
                                local_title,
                            ),
                        )
                        self._clear_force(conn, final_title, local_title)
                        updated += 1
                        continue

                if final_title in overrides:
                    skipped_manual += 1
                    continue
                existing = conn.execute(
                    "SELECT * FROM memes WHERE title=?", (final_title,)
                ).fetchone()
                if existing is not None:
                    merged = {
                        key: row.get(key) or existing[key] or ""
                        for key in (
                            "slug",
                            "tags",
                            "usage",
                            "origin",
                            "other",
                            "summary",
                        )
                    }
                    merged["aliases"] = (
                        existing["aliases"] or row.get("aliases") or ""
                    )
                    changed = any(
                        str(existing[key] or "") != str(merged.get(key) or "")
                        for key in merged
                    )
                    if changed:
                        conn.execute(
                            "UPDATE memes SET slug=?,tags=?,usage=?,origin=?,"
                            "other=?,summary=?,aliases=? WHERE title=?",
                            (
                                merged["slug"],
                                merged["tags"],
                                merged["usage"],
                                merged["origin"],
                                merged["other"],
                                merged["summary"],
                                merged["aliases"],
                                final_title,
                            ),
                        )
                        updated += 1
                    self._clear_force(conn, final_title, local_title)
                    continue
                conn.execute(
                    "INSERT INTO memes(title,slug,tags,usage,origin,other,"
                    "summary,aliases) VALUES(?,?,?,?,?,?,?,?)",
                    (
                        final_title,
                        row.get("slug") or "",
                        row.get("tags") or "",
                        row.get("usage") or "",
                        row.get("origin") or "",
                        row.get("other") or "",
                        row.get("summary") or "",
                        row.get("aliases") or "",
                    ),
                )
                self._clear_force(conn, final_title, local_title)
                added += 1

            after = int(
                conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0]
            )
            safe_watermark = (
                mode == "incremental" and scan_complete and failures == 0
            )
            if safe_watermark:
                _meta_set(
                    conn,
                    "built_at",
                    started.strftime("%Y-%m-%d %H:%M:%S"),
                )
            _meta_set(conn, "count", str(after))
            _meta_set(conn, "source", SOURCE)
            _meta_set(
                conn,
                "last_sync_at",
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            conn.close()
            raise
        conn.close()
        return {
            "added": added,
            "updated": updated,
            "after": after,
            "backup": backup,
            "skipped_manual": skipped_manual,
            "warnings": warnings[:20],
        }

    @staticmethod
    def _clear_force(conn: sqlite3.Connection, *titles: str) -> None:
        for title in {str(title) for title in titles if title}:
            conn.execute("DELETE FROM sync_force WHERE title=?", (title,))
