from __future__ import annotations

import asyncio
import logging
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from ....config import Settings
from ...base import Plugin, PluginContext, SettingField
from .sync import API_BASE, MemeWikiSyncer

logger = logging.getLogger(__name__)

_ASK = re.compile(
    r"(?:是)?(?:什么梗|啥梗|什么来头|什么来历|什么出处|什么意思|啥意思|"
    r"怎么用|怎么接|怎么玩|如何用)(?:啊|呀|呢|的|啊这是)?[？?。！!~～]*$"
)
_BARE = re.compile(r"^[一-龥A-Za-z0-9·]{2,10}$")
_SENTENCE = re.compile(
    r"怎么样|怎么|多少|为什么|能不能|是不是|什么|了吗|了没|一下|你说|要不要|有没有"
)
_MEANINGLESS = {
    "这", "那", "它", "他", "她", "这个", "那个", "你", "这句话", "那句话",
    "上面", "刚才", "下文", "前面",
}
_STOP = {
    "在吗", "在不在", "哈哈", "哈哈哈", "笑死", "好的", "好吧", "晚安", "早安",
    "睡觉", "吃饭", "干嘛", "没事", "收到", "谢谢", "好耶", "草", "典", "乐",
}
_CHAT = {
    "我是谁", "错了", "情绪", "接下一句", "你也学一个", "今天看什么", "到底多少了",
    "搜出来了吗", "来点贴吧评价", "都是同龄人", "你同事", "道德这么高",
    "这是谁的手臂", "比我能串", "宝宝你醒了", "中国人能不能飞", "你现在什么人格",
}


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split()).strip()
    return text[:limit] + "…" if len(text) > limit else text


def _clean_text(text: str, wake_words: str = "") -> str:
    value = str(text or "").strip()
    value = re.sub(r"^(@\S+\s*)+", "", value)
    for word in re.split(r"[,，、]", wake_words or ""):
        word = word.strip()
        if word and value.startswith(word):
            value = value[len(word):].strip()
            value = value.strip("，,。.！!？?:： ")
            break
    return value.strip()


def extract_query(text: str, wake_words: str = "") -> str | None:
    """从一句话里提取可能的梗名；不是问梗就返回 None。"""
    value = _clean_text(text, wake_words)
    if not value:
        return None
    match = _ASK.search(value)
    if match:
        head = value[: match.start()].strip(" ，,。.！!？?")
        head = re.sub(r"^[是]+|[是]+$", "", head).strip()
        head = re.sub(r"(这个梗|那个梗|这梗|那梗|这个|那个)$", "", head).strip()
        head = re.sub(r"(到底|究竟)$", "", head).strip()
        if head in _MEANINGLESS:
            return None
        if len(head) <= 2 and head[:1] in "这那它他她":
            return None
        if 1 < len(head) <= 12:
            return head
        return None
    if _BARE.fullmatch(value) and value not in _STOP and value not in _CHAT:
        if _SENTENCE.search(value):
            return None
        return value
    return None


class MemeWikiPlugin(Plugin):
    id = "memewiki"
    name = "梗百科"
    version = "1.0.0"
    description = "本地网络梗/黑话词库：问梗时预查注入，也可用 search_meme_wiki 工具主动查。"
    data_page = "knowledge"
    default_enabled = True
    sync_api_base = API_BASE
    sync_list_delay = 0.12
    sync_detail_delay = 0.25
    sync_detail_concurrency = 4
    settings_schema = (
        SettingField(
            "auto_lookup",
            "自动查梗",
            "bool",
            True,
            help="消息像在问梗时，先查本地词库并把命中词条注入上下文。",
        ),
        SettingField(
            "tone_enabled",
            "手动接管玩梗尺度",
            "bool",
            False,
            help="关闭时交给角色自己判断；开启后注入保守的尺度边界。",
        ),
        SettingField(
            "tone",
            "玩梗尺度",
            "int",
            30,
            min=0,
            max=100,
            help="0=最克制，100=更放开；无论哪档都不使用侮辱性黑称、不攻击外貌/家人。",
        ),
        SettingField(
            "wake_words",
            "唤醒词（可选）",
            "text",
            "",
            help="逗号分隔；消息开头的这些词会被忽略后再查梗。",
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self._core: Settings | None = None
        self._values: dict[str, Any] = {}
        self._conn: sqlite3.Connection | None = None
        self._wconn: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._backup_done = False
        self._running = False
        self._db_path: Path | None = None
        self._overrides_ready = False
        self._sync_task: asyncio.Task[None] | None = None
        self._sync_state: dict[str, Any] = self._idle_sync_state()

    def default_settings(self, core: Settings) -> dict[str, Any]:
        return {
            "auto_lookup": True,
            "tone_enabled": False,
            "tone": 30,
            "wake_words": "",
        }

    @property
    def available(self) -> bool:
        return self._running and self._conn is not None

    @property
    def auto_lookup(self) -> bool:
        return bool(self._values.get("auto_lookup", True))

    @property
    def tone_enabled(self) -> bool:
        return bool(self._values.get("tone_enabled", False))

    @property
    def tone(self) -> int:
        try:
            return max(0, min(100, int(self._values.get("tone", 30))))
        except (TypeError, ValueError):
            return 30

    @property
    def wake_words(self) -> str:
        return str(self._values.get("wake_words") or "")

    async def start(self, ctx: PluginContext) -> None:
        await self.stop()
        self._core = ctx.settings
        self._values = dict(ctx.values)
        self._db_path = (
            ctx.settings.data_dir / "plugins" / "memewiki" / "memes.db"
        )
        self._conn = None
        self._overrides_ready = False
        self._sync_state = self._idle_sync_state()
        if self._db_path.is_file():
            self._overrides_ready = self._ensure_schema()
            try:
                uri = self._db_path.as_posix()
                self._conn = sqlite3.connect(
                    f"file:{uri}?mode=ro",
                    uri=True,
                    check_same_thread=False,
                )
                self._conn.row_factory = sqlite3.Row
            except sqlite3.Error as exc:
                logger.warning("梗库打开失败：%s", exc)
                self._conn = None
        else:
            logger.warning("梗库不存在：%s", self._db_path)
        self._running = True

    async def stop(self) -> None:
        self._running = False
        task = self._sync_task
        self._sync_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        conn, self._conn = self._conn, None
        wconn, self._wconn = self._wconn, None
        for connection in (conn, wconn):
            if connection is not None:
                try:
                    connection.close()
                except sqlite3.Error:
                    pass
        self._backup_done = False
        self._overrides_ready = False

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)

    async def _lookup(self, query: str) -> dict[str, Any] | None:
        if not self.available:
            return None
        return await asyncio.to_thread(self._lookup_sync, query)

    def _lookup_sync(self, query: str) -> dict[str, Any] | None:
        q = _clean_text(query)
        if not q:
            return None
        q = q[:64]
        conn = self._conn
        if conn is None:
            return None
        with self._lock:
            try:
                row = conn.execute(
                    "SELECT * FROM memes WHERE title = ? LIMIT 1", (q,)
                ).fetchone()
                if row is not None:
                    return dict(row)
                row = conn.execute(
                    "SELECT * FROM memes WHERE aliases IS NOT NULL AND "
                    "instr(',' || lower(aliases) || ',', ',' || lower(?) || ',') > 0 "
                    "LIMIT 1",
                    (q,),
                ).fetchone()
                if row is not None:
                    return dict(row)
                row = conn.execute(
                    "SELECT * FROM memes WHERE instr(lower(title), lower(?)) = 1 "
                    "ORDER BY length(title) ASC LIMIT 1",
                    (q,),
                ).fetchone()
                if row is not None:
                    return dict(row)
                row = conn.execute(
                    "SELECT * FROM memes WHERE length(title) >= 2 AND "
                    "instr(lower(?), lower(title)) > 0 "
                    "ORDER BY length(title) DESC LIMIT 1",
                    (q,),
                ).fetchone()
                if row is not None:
                    return dict(row)
                short = q.isascii() and q.isalnum() and len(q) >= 2
                if len(q) >= 3 or short:
                    row = conn.execute(
                        "SELECT * FROM memes WHERE instr(lower(title), lower(?)) > 0 "
                        "ORDER BY length(title) ASC LIMIT 1",
                        (q,),
                    ).fetchone()
                    if row is not None:
                        return dict(row)
            except sqlite3.Error as exc:
                logger.warning("梗库查询失败：%s", exc)
        return None

    def _ensure_schema(self) -> bool:
        if self._db_path is None or not self._db_path.is_file():
            return False
        try:
            conn = sqlite3.connect(str(self._db_path), timeout=10)
        except sqlite3.Error as exc:
            logger.warning("梗库结构检查失败：%s", exc)
            return False
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            if not self._table_exists(conn, "memes"):
                return False
            conn.execute(
                "CREATE TABLE IF NOT EXISTS meta("
                "key TEXT PRIMARY KEY, value TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS local_overrides("
                "title TEXT PRIMARY KEY, updated_at TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS sync_force(title TEXT PRIMARY KEY)"
            )
            conn.commit()
            return self._table_exists(conn, "local_overrides")
        except sqlite3.Error as exc:
            logger.warning("梗库结构初始化失败：%s", exc)
            return False
        finally:
            conn.close()

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (name,),
        ).fetchone()
        return row is not None

    def _open_write(self) -> sqlite3.Connection | None:
        if self._db_path is None or not self._db_path.is_file():
            return None
        if self._wconn is None:
            self._backup_once()
            try:
                conn = sqlite3.connect(
                    str(self._db_path),
                    check_same_thread=False,
                    timeout=10,
                )
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA busy_timeout=5000")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS meta("
                    "key TEXT PRIMARY KEY, value TEXT)"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS local_overrides("
                    "title TEXT PRIMARY KEY, updated_at TEXT NOT NULL)"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS sync_force("
                    "title TEXT PRIMARY KEY)"
                )
                conn.commit()
                self._overrides_ready = True
                self._wconn = conn
            except sqlite3.Error as exc:
                logger.warning("梗库写入连接失败：%s", exc)
                self._wconn = None
        return self._wconn

    def _backup_once(self) -> None:
        if self._backup_done or self._db_path is None:
            return
        self._backup_done = True
        stamp = time.strftime("%Y%m%d")
        target = self._db_path.with_name(
            f"memes.db.bak-{stamp}"
        )
        if target.exists():
            return
        try:
            shutil.copy2(self._db_path, target)
        except OSError as exc:
            logger.warning("梗库备份失败：%s", exc)

    @staticmethod
    def _field(value: Any, limit: int, label: str, *, single_line: bool = False) -> str:
        text = str(value or "").strip()
        if single_line:
            text = " ".join(text.split())
        if len(text) > limit:
            raise ValueError(f"{label}最多 {limit} 字")
        return text

    async def list_entries(
        self, query: str = "", limit: int = 30, offset: int = 0
    ) -> dict[str, Any]:
        if not self.available:
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
        limit = max(1, min(100, int(limit)))
        offset = max(0, int(offset))
        return await asyncio.to_thread(self._list_sync, query, limit, offset)

    def _list_sync(
        self, query: str, limit: int, offset: int
    ) -> dict[str, Any]:
        conn = self._conn
        if conn is None:
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
        q = str(query or "").strip()
        where = ""
        args: list[Any] = []
        if q:
            where = (
                "WHERE instr(lower(m.title), lower(?)) > 0 "
                "OR instr(lower(m.aliases), lower(?)) > 0 "
                "OR instr(lower(m.tags), lower(?)) > 0"
            )
            args = [q, q, q]
        join = ""
        locked = "0 AS locked"
        if self._overrides_ready:
            join = "LEFT JOIN local_overrides o ON o.title = m.title"
            locked = "CASE WHEN o.title IS NULL THEN 0 ELSE 1 END AS locked"
        with self._lock:
            try:
                total = int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM memes m {join} {where}", args
                    ).fetchone()[0]
                )
                rows = conn.execute(
                    f"SELECT m.*, {locked} FROM memes m {join} {where} "
                    "ORDER BY m.title LIMIT ? OFFSET ?",
                    (*args, limit, offset),
                ).fetchall()
            except sqlite3.Error as exc:
                logger.warning("梗库列表失败：%s", exc)
                return {"items": [], "total": 0, "limit": limit, "offset": offset}
        items = []
        for row in rows:
            item = dict(row)
            item["locked"] = bool(item.get("locked"))
            items.append(item)
        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    async def save_entry(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not self.available:
            raise RuntimeError("梗百科插件未启用")
        return await asyncio.to_thread(self._save_sync, payload)

    def _save_sync(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        title = self._field(payload.get("title"), 80, "标题", single_line=True)
        if not title:
            raise ValueError("标题不能为空")
        old_title = self._field(
            payload.get("old_title"), 80, "原标题", single_line=True
        )
        values = {
            "title": title,
            "slug": self._field(payload.get("slug"), 100, "slug", single_line=True),
            "tags": self._field(payload.get("tags"), 300, "标签", single_line=True),
            "usage": self._field(payload.get("usage"), 8000, "用法"),
            "origin": self._field(payload.get("origin"), 4000, "出处"),
            "other": self._field(payload.get("other"), 8000, "其他"),
            "summary": self._field(payload.get("summary"), 4000, "释义"),
            "aliases": self._field(payload.get("aliases"), 500, "别名", single_line=True),
        }
        with self._write_lock:
            conn = self._open_write()
            if conn is None:
                raise RuntimeError("梗库不可写")
            try:
                with conn:
                    if old_title:
                        row = conn.execute(
                            "SELECT title FROM memes WHERE title=?", (old_title,)
                        ).fetchone()
                        if row is None:
                            raise ValueError("原词条不存在")
                        if title != old_title and conn.execute(
                            "SELECT title FROM memes WHERE title=?", (title,)
                        ).fetchone():
                            raise ValueError("新标题已存在")
                        conn.execute(
                            "UPDATE memes SET title=?,slug=?,tags=?,usage=?,"
                            "origin=?,other=?,summary=?,aliases=? WHERE title=?",
                            (
                                title,
                                values["slug"],
                                values["tags"],
                                values["usage"],
                                values["origin"],
                                values["other"],
                                values["summary"],
                                values["aliases"],
                                old_title,
                            ),
                        )
                    else:
                        if conn.execute(
                            "SELECT title FROM memes WHERE title=?", (title,)
                        ).fetchone():
                            raise ValueError("标题已存在")
                        conn.execute(
                            "INSERT INTO memes(title,slug,tags,usage,origin,other,summary,aliases) "
                            "VALUES(?,?,?,?,?,?,?,?)",
                            (
                                title,
                                values["slug"],
                                values["tags"],
                                values["usage"],
                                values["origin"],
                                values["other"],
                                values["summary"],
                                values["aliases"],
                            ),
                        )
                    self._mark_overrides(conn, old_title, title)
                row = conn.execute(
                    "SELECT * FROM memes WHERE title=?", (title,)
                ).fetchone()
                return dict(row) if row is not None else values
            except sqlite3.IntegrityError as exc:
                raise ValueError("标题已存在") from exc

    @staticmethod
    def _mark_overrides(
        conn: sqlite3.Connection, *titles: str
    ) -> None:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for title in titles:
            name = str(title or "").strip()
            if not name:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO local_overrides(title, updated_at) "
                "VALUES(?, ?)",
                (name, stamp),
            )

    async def delete_entry(self, title: str) -> bool:
        if not self.available:
            raise RuntimeError("梗百科插件未启用")
        return await asyncio.to_thread(self._delete_sync, title)

    def _delete_sync(self, title: str) -> bool:
        name = str(title or "").strip()
        if not name:
            return False
        with self._write_lock:
            conn = self._open_write()
            if conn is None:
                raise RuntimeError("梗库不可写")
            with conn:
                cursor = conn.execute("DELETE FROM memes WHERE title=?", (name,))
                if cursor.rowcount:
                    self._mark_overrides(conn, name)
            return bool(cursor.rowcount)

    async def stats(self) -> dict[str, Any]:
        if not self.available or self._db_path is None:
            return {
                "count": 0,
                "path": str(self._db_path or ""),
                "bytes": 0,
                "built_at": "",
                "synced_at": "",
                "source": "",
                "overrides": 0,
            }
        return await asyncio.to_thread(self._stats_sync)

    def _stats_sync(self) -> dict[str, Any]:
        conn = self._conn
        count = 0
        built_at = ""
        synced_at = ""
        source = ""
        overrides = 0
        if conn is not None:
            with self._lock:
                try:
                    count = int(
                        conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0]
                    )
                    if self._table_exists(conn, "meta"):
                        for row in conn.execute(
                            "SELECT key, value FROM meta"
                        ).fetchall():
                            if row["key"] == "built_at":
                                built_at = str(row["value"] or "")
                            elif row["key"] == "last_sync_at":
                                synced_at = str(row["value"] or "")
                            elif row["key"] == "source":
                                source = str(row["value"] or "")
                    if self._table_exists(conn, "local_overrides"):
                        overrides = int(
                            conn.execute(
                                "SELECT COUNT(*) FROM local_overrides o "
                                "JOIN memes m ON m.title = o.title"
                            ).fetchone()[0]
                        )
                except sqlite3.Error:
                    count = 0
        size = 0
        if self._db_path is not None:
            try:
                size = self._db_path.stat().st_size
            except OSError:
                pass
        return {
            "count": count,
            "path": str(self._db_path or ""),
            "bytes": size,
            "built_at": built_at,
            "synced_at": synced_at,
            "source": source,
            "overrides": overrides,
        }

    @staticmethod
    def _idle_sync_state() -> dict[str, Any]:
        return {
            "status": "idle",
            "mode": "",
            "dry_run": False,
            "phase": "idle",
            "message": "",
            "started_at": "",
            "finished_at": "",
            "pages": 0,
            "scanned": 0,
            "new_count": 0,
            "update_count": 0,
            "details_done": 0,
            "details_total": 0,
            "added": 0,
            "updated": 0,
            "skipped_manual": 0,
            "failed": 0,
            "before": 0,
            "after": 0,
            "removed": 0,
            "backup": "",
            "errors": [],
            "warnings": [],
        }

    def sync_status(self) -> dict[str, Any]:
        state = dict(self._sync_state)
        state["errors"] = list(state.get("errors") or [])
        state["warnings"] = list(state.get("warnings") or [])
        return state

    async def start_sync(
        self,
        *,
        mode: str = "incremental",
        dry_run: bool = False,
        api_base: str | None = None,
        transport: Any = None,
    ) -> dict[str, Any]:
        if not self.available:
            raise RuntimeError("梗百科插件未启用或词库缺失")
        if mode not in {"incremental", "new"}:
            raise ValueError("未知同步模式")
        task = self._sync_task
        if task is not None and not task.done():
            raise RuntimeError("同步正在进行")
        self._sync_task = None
        state = self._idle_sync_state()
        state.update(
            status="running",
            mode=mode,
            dry_run=bool(dry_run),
            phase="starting",
            message="准备同步…",
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        self._sync_state = state
        self._sync_task = asyncio.create_task(
            self._run_sync(
                mode=mode,
                dry_run=bool(dry_run),
                api_base=api_base,
                transport=transport,
                state=state,
            ),
            name="raindrops-memewiki-sync",
        )
        await asyncio.sleep(0)
        return self.sync_status()

    async def _run_sync(
        self,
        *,
        mode: str,
        dry_run: bool,
        api_base: str | None,
        transport: Any,
        state: dict[str, Any],
    ) -> None:
        if self._db_path is None:
            state.update(status="error", phase="error", message="词库路径不存在")
            return
        syncer = MemeWikiSyncer(
            self._db_path,
            api_base=api_base or self.sync_api_base,
            transport=transport,
            list_delay=self.sync_list_delay,
            detail_delay=self.sync_detail_delay,
            detail_concurrency=self.sync_detail_concurrency,
        )
        try:
            logger.info("梗库同步开始：mode=%s dry_run=%s", mode, dry_run)
            await syncer.run(mode=mode, dry_run=dry_run, state=state)
            logger.info("梗库同步结束：%s", state.get("message") or "")
        except asyncio.CancelledError:
            logger.info("梗库同步已取消")
            state.update(
                status="cancelled",
                phase="cancelled",
                message="同步已取消",
                finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
        except Exception as exc:  # noqa: BLE001 - surfaced in admin status
            logger.exception("梗库同步失败")
            state.update(
                status="error",
                phase="error",
                message=f"同步失败：{exc}",
                finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
        finally:
            if self._sync_task is asyncio.current_task():
                self._sync_task = None

    async def cancel_sync(self) -> dict[str, Any]:
        task = self._sync_task
        if task is not None and not task.done():
            self._sync_state["message"] = "正在停止…"
            task.cancel()
        return self.sync_status()

    async def release_override(self, title: str) -> bool:
        if not self.available:
            raise RuntimeError("梗百科插件未启用")
        return await asyncio.to_thread(self._release_sync, title)

    def _release_sync(self, title: str) -> bool:
        name = str(title or "").strip()
        if not name:
            return False
        with self._write_lock:
            conn = self._open_write()
            if conn is None:
                raise RuntimeError("梗库不可写")
            with conn:
                cursor = conn.execute(
                    "DELETE FROM local_overrides WHERE title=?", (name,)
                )
                if cursor.rowcount:
                    conn.execute(
                        "INSERT OR REPLACE INTO sync_force(title) VALUES(?)",
                        (name,),
                    )
            return bool(cursor.rowcount)

    @staticmethod
    def _entry_text(row: dict[str, Any]) -> str:
        title = str(row.get("title") or "")
        tags = _clip(row.get("tags"), 120)
        usage = _clip(row.get("usage"), 700)
        meaning = _clip(row.get("summary") or row.get("origin"), 500)
        lines = [f"[梗百科]「{title}」"]
        if tags:
            lines.append(f"标签：{tags}")
        if usage:
            lines.append(f"怎么用 / 怎么接：\n{usage}")
        if meaning:
            lines.append(f"出处与含义：\n{meaning}")
        return "\n".join(lines)

    @staticmethod
    def _rule_text() -> str:
        return (
            "[梗百科·内置用法]\n"
            "1. 查到词条就先接梗、别科普：照「怎么用/怎么接」回一句，像本来就会；\n"
            "2. 只有对方明确问「这是什么梗」才解释出处，一两句就够，不要念词条；\n"
            "3. 查不到就说不知道，别硬编，也别把两个不相干的梗拼一起；\n"
            "4. 说话用短句，别用客服腔；\n"
            "5. 不使用侮辱性黑称，不拿对方的外貌、家人、疾病开玩笑；"
            "对方先用冒犯性称呼时不跟着复读；\n"
            "6. 不传播色情、未成年人或现实伤害相关内容。"
        )

    def _tone_text(self, values: Mapping[str, Any] | None = None) -> str:
        values = self._values if values is None else values
        if not bool(values.get("tone_enabled", False)):
            return ""
        try:
            value = max(0, min(100, int(values.get("tone", 30))))
        except (TypeError, ValueError):
            value = 30
        if value <= 20:
            level = "克制"
            text = "只接无攻击性的梗和自嘲；不接黑称，不损人。"
        elif value <= 45:
            level = "偏低"
            text = "可以损操作、损发挥，不损长相、家人和疾病；不带头用黑称。"
        elif value <= 70:
            level = "中等"
            text = "跟着社区语境玩无恶意的梗；不带头使用侮辱性称呼，不攻击外貌和家人。"
        else:
            level = "放开"
            text = (
                "可以接对方先开的轻量玩笑，但不使用侮辱性黑称、不攻击外貌/家人、"
                "不升级成人身攻击。"
            )
        return f"[玩梗尺度·{value}/100（{level}）]\n{text}"

    def _block(
        self, row: dict[str, Any], values: Mapping[str, Any] | None = None
    ) -> str:
        parts = [self._rule_text()]
        tone = self._tone_text(values)
        if tone:
            parts.append(tone)
        parts.append(self._entry_text(row))
        return "\n\n".join(parts)

    async def context_blocks(self, ctx: PluginContext) -> list[str]:
        values = dict(ctx.values or self._values)
        if (
            not self.available
            or not bool(values.get("auto_lookup", True))
            or not ctx.user_text
        ):
            return []
        wake_words = str(values.get("wake_words") or "")
        query = extract_query(ctx.user_text, wake_words)
        if not query:
            return []
        row = await self._lookup(query)
        if row is None:
            return []
        return [self._block(row, values)]

    def tools(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "search_meme_wiki",
                    "description": (
                        "查网络梗、缩写、黑话的意思。本地梗库毫秒级返回，不联网。"
                        "看到没有十足把握的新词/梗/缩写，先查它，别硬猜、别编。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "要查的词（梗名、缩写、黑话）",
                            }
                        },
                        "required": ["query"],
                    },
                },
            }
        ]

    async def handle_tool(
        self, name: str, args: dict[str, Any], ctx: PluginContext
    ) -> dict[str, Any] | None:
        if name != "search_meme_wiki":
            return None
        query = str(args.get("query") or "").strip()
        if not query:
            return {"ok": False, "error": "要查什么？给我一个词。"}
        row = await self._lookup(query)
        if row is None:
            return {
                "ok": True,
                "found": False,
                "message": (
                    f"词库里没收录「{query}」。别硬解释——说不知道，"
                    "或者反问一句「这什么梗」。"
                ),
            }
        return {
            "ok": True,
            "found": True,
            "entry": self._block(
                row, getattr(ctx, "values", None) if ctx is not None else None
            ),
        }
