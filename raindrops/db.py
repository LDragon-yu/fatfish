from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Iterable

import aiosqlite

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL DEFAULT 'qq',
    platform_id TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'user',
    status TEXT NOT NULL DEFAULT 'pending',
    bot_name TEXT NOT NULL DEFAULT '',
    persona_role_id INTEGER,
    voice_profile_id INTEGER,
    proactive_enabled INTEGER,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_contact_at REAL,
    UNIQUE(platform, platform_id)
);
CREATE INDEX IF NOT EXISTS idx_users_status ON users(status);

CREATE TABLE IF NOT EXISTS roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    bot_name TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS role_modules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_role_modules_role ON role_modules(role_id, position);

CREATE TABLE IF NOT EXISTS user_plugins (
    user_id INTEGER NOT NULL,
    plugin_id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL,
    PRIMARY KEY(user_id, plugin_id)
);

CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    PRIMARY KEY(user_id, key)
);

CREATE TABLE IF NOT EXISTS user_plugin_settings (
    user_id INTEGER NOT NULL,
    plugin_id TEXT NOT NULL,
    "values" TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL,
    PRIMARY KEY(user_id, plugin_id)
);

CREATE TABLE IF NOT EXISTS token_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_token_usage_user_ts ON token_usage(user_id, ts);

CREATE TABLE IF NOT EXISTS knowledge_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    position INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    ts REAL NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT 'text',
    source_id TEXT,
    meta TEXT NOT NULL DEFAULT '{}',
    UNIQUE(user_id, source_id)
);
CREATE INDEX IF NOT EXISTS idx_messages_user_ts ON messages(user_id, ts);

CREATE TABLE IF NOT EXISTS onebot_seen (
    user_id INTEGER NOT NULL,
    message_id TEXT NOT NULL,
    seen_at REAL NOT NULL,
    PRIMARY KEY(user_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_onebot_seen_seen_at ON onebot_seen(seen_at);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    text,
    content='messages',
    content_rowid='id',
    tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE OF text ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO messages_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    ts REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fact',
    topic TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    importance INTEGER NOT NULL DEFAULT 3,
    source_message_id INTEGER,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_facts_user_active ON facts(user_id, active);

CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
    content,
    content='facts',
    content_rowid='id',
    tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
    INSERT INTO facts_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE OF content ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, content) VALUES ('delete', old.id, old.content);
    INSERT INTO facts_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    type TEXT NOT NULL DEFAULT 'episodic',
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    importance INTEGER NOT NULL DEFAULT 3,
    strength REAL NOT NULL DEFAULT 50,
    confidence REAL NOT NULL DEFAULT 0.8,
    status TEXT NOT NULL DEFAULT 'active',
    source TEXT NOT NULL DEFAULT 'chat',
    source_message_id INTEGER,
    happened_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    decayed_at REAL,
    last_activated_at REAL,
    activation_count INTEGER NOT NULL DEFAULT 0,
    legacy_fact_id INTEGER,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_memories_user_status ON memories(user_id, status);
CREATE INDEX IF NOT EXISTS idx_memories_user_type ON memories(user_id, type);
CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_legacy_fact
    ON memories(user_id, legacy_fact_id) WHERE legacy_fact_id IS NOT NULL;

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    memory_id UNINDEXED,
    title,
    content,
    keywords,
    tokenize='trigram'
);

CREATE TABLE IF NOT EXISTS memory_keywords (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    keyword TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'theme',
    layer INTEGER NOT NULL DEFAULT 3,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(user_id, keyword)
);
CREATE INDEX IF NOT EXISTS idx_memory_keywords_user ON memory_keywords(user_id, keyword);

CREATE TABLE IF NOT EXISTS memory_keyword_links (
    user_id INTEGER NOT NULL DEFAULT 1,
    memory_id INTEGER NOT NULL,
    keyword_id INTEGER NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    PRIMARY KEY(memory_id, keyword_id)
);
CREATE INDEX IF NOT EXISTS idx_memory_keyword_links_user ON memory_keyword_links(user_id);
CREATE INDEX IF NOT EXISTS idx_memory_keyword_links_keyword ON memory_keyword_links(keyword_id);

CREATE TABLE IF NOT EXISTS memory_edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    source_id INTEGER NOT NULL,
    target_id INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'relation',
    weight REAL NOT NULL DEFAULT 0.5,
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE(user_id, source_id, target_id, kind)
);
CREATE INDEX IF NOT EXISTS idx_memory_edges_user_source ON memory_edges(user_id, source_id);
CREATE INDEX IF NOT EXISTS idx_memory_edges_user_target ON memory_edges(user_id, target_id);

CREATE TABLE IF NOT EXISTS memory_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    memory_id INTEGER NOT NULL,
    message_id INTEGER,
    role TEXT NOT NULL DEFAULT '',
    quote TEXT NOT NULL DEFAULT '',
    ts REAL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_evidence_user ON memory_evidence(user_id);
CREATE INDEX IF NOT EXISTS idx_memory_evidence_memory ON memory_evidence(memory_id);

CREATE TABLE IF NOT EXISTS memory_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    memory_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    old_type TEXT NOT NULL DEFAULT '',
    old_title TEXT NOT NULL DEFAULT '',
    old_content TEXT NOT NULL DEFAULT '',
    old_importance INTEGER NOT NULL DEFAULT 3,
    old_confidence REAL NOT NULL DEFAULT 0.8,
    old_status TEXT NOT NULL DEFAULT 'active',
    new_content TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_memory_versions_memory
    ON memory_versions(user_id, memory_id, ts);

CREATE TABLE IF NOT EXISTS memory_layout (
    user_id INTEGER NOT NULL DEFAULT 1,
    node_id TEXT NOT NULL,
    x REAL NOT NULL DEFAULT 0,
    y REAL NOT NULL DEFAULT 0,
    z REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY(user_id, node_id)
);

CREATE TABLE IF NOT EXISTS prompt_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    role_id INTEGER,
    ts REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    base_notes TEXT NOT NULL DEFAULT '',
    proposed_notes TEXT NOT NULL DEFAULT '',
    module_title TEXT NOT NULL DEFAULT '长期关系与相处',
    module_id INTEGER,
    base_content TEXT NOT NULL DEFAULT '',
    proposed_content TEXT NOT NULL DEFAULT '',
    persona_title TEXT NOT NULL DEFAULT '近期人设',
    base_persona TEXT NOT NULL DEFAULT '',
    proposed_persona TEXT NOT NULL DEFAULT '',
    changes TEXT NOT NULL DEFAULT '[]',
    evidence TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0,
    model TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    applied_at REAL
);
CREATE INDEX IF NOT EXISTS idx_prompt_reviews_user_status
    ON prompt_reviews(user_id, status, ts);

CREATE TABLE IF NOT EXISTS agent_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    kind TEXT NOT NULL DEFAULT 'research',
    title TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT '',
    context TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    requires_approval INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 3,
    result TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    worker TEXT NOT NULL DEFAULT '',
    seen_at REAL,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_status
    ON agent_tasks(status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_user
    ON agent_tasks(user_id, created_at);

CREATE TABLE IF NOT EXISTS knowledge_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    ts REAL NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    category_id INTEGER,
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    thought TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_knowledge_user_active ON knowledge_notes(user_id, active);

CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_notes_fts USING fts5(
    content,
    content='knowledge_notes',
    content_rowid='id',
    tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS knowledge_notes_ai AFTER INSERT ON knowledge_notes BEGIN
    INSERT INTO knowledge_notes_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS knowledge_notes_ad AFTER DELETE ON knowledge_notes BEGIN
    INSERT INTO knowledge_notes_fts(knowledge_notes_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS knowledge_notes_au AFTER UPDATE OF content ON knowledge_notes BEGIN
    INSERT INTO knowledge_notes_fts(knowledge_notes_fts, rowid, content) VALUES ('delete', old.id, old.content);
    INSERT INTO knowledge_notes_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TABLE IF NOT EXISTS knowledge_library (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    category_id INTEGER,
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    thought TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    source_user_id INTEGER,
    source_note_id INTEGER,
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(title, source_url)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_library_active
    ON knowledge_library(active, category_id);

CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    importance INTEGER NOT NULL DEFAULT 3,
    last_mentioned REAL,
    next_check_at REAL,
    meta TEXT NOT NULL DEFAULT '{}',
    UNIQUE(user_id, name)
);
CREATE INDEX IF NOT EXISTS idx_topics_user_status ON topics(user_id, status);

CREATE TABLE IF NOT EXISTS tags (
    user_id INTEGER NOT NULL DEFAULT 1,
    tag TEXT NOT NULL,
    value TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.5,
    evidence TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'model',
    updated_at REAL NOT NULL,
    PRIMARY KEY(user_id, tag)
);

CREATE TABLE IF NOT EXISTS state (
    user_id INTEGER NOT NULL DEFAULT 1,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY(user_id, key)
);

CREATE TABLE IF NOT EXISTS stats (
    user_id INTEGER NOT NULL DEFAULT 1,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY(user_id, key)
);

CREATE TABLE IF NOT EXISTS character_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}',
    level INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_character_events_user_ts
    ON character_events(user_id, ts);
CREATE INDEX IF NOT EXISTS idx_character_events_user_kind
    ON character_events(user_id, kind, ts);

CREATE TABLE IF NOT EXISTS scheduled_thoughts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    due_at REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    topic TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_thoughts_user_due ON scheduled_thoughts(user_id, status, due_at);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    ts REAL NOT NULL,
    trigger TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL DEFAULT '{}',
    model TEXT NOT NULL DEFAULT '',
    reasoning TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_decisions_user_ts ON decisions(user_id, ts);

CREATE TABLE IF NOT EXISTS voice_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    name TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'siliconflow',
    mode TEXT NOT NULL DEFAULT 'references',
    model TEXT NOT NULL DEFAULT '',
    reference_path TEXT NOT NULL DEFAULT '',
    reference_text TEXT NOT NULL DEFAULT '',
    speed REAL NOT NULL DEFAULT 0.8,
    voice_uri TEXT NOT NULL DEFAULT '',
    voice_name TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_voice_user_active ON voice_profiles(user_id, active, archived);

CREATE TABLE IF NOT EXISTS role_life_profiles (
    role_id INTEGER PRIMARY KEY,
    school_name TEXT NOT NULL DEFAULT '',
    campus TEXT NOT NULL DEFAULT '',
    college TEXT NOT NULL DEFAULT '',
    major_grade TEXT NOT NULL DEFAULT '',
    dorm_name TEXT NOT NULL DEFAULT '',
    lab_name TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    sleep_profile TEXT NOT NULL DEFAULT '{}',
    habits_summary TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS role_life_places (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id INTEGER NOT NULL,
    category TEXT NOT NULL DEFAULT 'canteen',
    name TEXT NOT NULL,
    short_name TEXT NOT NULL DEFAULT '',
    location_hint TEXT NOT NULL DEFAULT '',
    open_hours TEXT NOT NULL DEFAULT '',
    items TEXT NOT NULL DEFAULT '[]',
    tags TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_role_life_places_role
    ON role_life_places(role_id, category, active);

CREATE TABLE IF NOT EXISTS role_life_courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'course',
    name TEXT NOT NULL,
    weekday INTEGER NOT NULL DEFAULT 0,
    start_time TEXT NOT NULL DEFAULT '09:50',
    end_time TEXT NOT NULL DEFAULT '11:25',
    location TEXT NOT NULL DEFAULT '',
    teacher_or_note TEXT NOT NULL DEFAULT '',
    importance INTEGER NOT NULL DEFAULT 3,
    interruptibility TEXT NOT NULL DEFAULT 'low',
    active INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_role_life_courses_role
    ON role_life_courses(role_id, weekday, active);

CREATE TABLE IF NOT EXISTS user_daily_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    day_date TEXT NOT NULL,
    role_id INTEGER,
    wake_time TEXT NOT NULL DEFAULT '08:00',
    planned_bedtime TEXT NOT NULL DEFAULT '23:30',
    actual_sleep_at REAL,
    actual_wake_at REAL,
    sleep_events TEXT NOT NULL DEFAULT '{}',
    day_theme TEXT NOT NULL DEFAULT '',
    generated_by TEXT NOT NULL DEFAULT 'rule',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(user_id, day_date)
);
CREATE INDEX IF NOT EXISTS idx_user_daily_schedules_user_day
    ON user_daily_schedules(user_id, day_date);

CREATE TABLE IF NOT EXISTS user_schedule_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    day_date TEXT NOT NULL,
    start_min INTEGER NOT NULL,
    end_min INTEGER NOT NULL,
    title TEXT NOT NULL,
    activity_type TEXT NOT NULL DEFAULT 'leisure',
    place_name TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'planned',
    source TEXT NOT NULL DEFAULT 'daily_plan',
    interruptibility TEXT NOT NULL DEFAULT 'medium',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_user_schedule_items_user_day
    ON user_schedule_items(user_id, day_date, start_min);

CREATE TABLE IF NOT EXISTS user_life_status (
    user_id INTEGER PRIMARY KEY,
    activity TEXT NOT NULL DEFAULT '',
    activity_type TEXT NOT NULL DEFAULT 'leisure',
    place_name TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    schedule_item_id INTEGER,
    started_at REAL NOT NULL,
    expected_end_at REAL,
    is_override INTEGER NOT NULL DEFAULT 0,
    sleep_state TEXT NOT NULL DEFAULT 'awake',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS user_life_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    day_date TEXT NOT NULL,
    ts REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT 'status_change',
    place_name TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_user_life_logs_user_day_ts
    ON user_life_logs(user_id, day_date, ts);

CREATE TABLE IF NOT EXISTS announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    sender_label TEXT NOT NULL DEFAULT 'Owner',
    rendered_text TEXT NOT NULL,
    target_scope TEXT NOT NULL DEFAULT 'active',
    include_owner INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'webui',
    created_by_user_id INTEGER,
    created_at REAL NOT NULL,
    total_targets INTEGER NOT NULL DEFAULT 0,
    sent_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_announcements_created_at
    ON announcements(created_at DESC);

CREATE TABLE IF NOT EXISTS announcement_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    announcement_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    platform TEXT NOT NULL DEFAULT 'qq',
    platform_id TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT NOT NULL DEFAULT '',
    sent_at REAL,
    UNIQUE(announcement_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_announcement_deliveries_ann
    ON announcement_deliveries(announcement_id, id);
CREATE INDEX IF NOT EXISTS idx_announcement_deliveries_user
    ON announcement_deliveries(user_id);
"""

_CJK = re.compile(r"[0-9A-Za-z一-鿿]+")


def _norm(text: str) -> str:
    return "".join(_CJK.findall(str(text or "").lower()))


def _grams(text: str, n: int) -> set[str]:
    s = _norm(text)
    if not s:
        return set()
    if len(s) < n:
        return {s}
    return {s[i : i + n] for i in range(len(s) - n + 1)}


def _overlap(query: str, text: str) -> float:
    q = _grams(query, 2)
    t = _grams(text, 2)
    return len(q & t) / (len(q) or 1)


def _fts_or_query(query: str, n: int = 3, max_terms: int = 24) -> str | None:
    s = _norm(query)
    if len(s) < n:
        return None
    seen: list[str] = []
    for i in range(len(s) - n + 1):
        gram = s[i : i + n]
        if gram not in seen:
            seen.append(gram)
    if not seen:
        return None
    return " OR ".join(f'"{g}"' for g in seen[:max_terms])


def _bigrams(query: str, max_terms: int = 24) -> list[str]:
    s = _norm(query)
    out: list[str] = []
    for i in range(max(0, len(s) - 1)):
        gram = s[i : i + 2]
        if gram not in out:
            out.append(gram)
    return out[:max_terms]


def _like_or_clause(query: str, column: str) -> tuple[str, list[str]]:
    grams = _bigrams(query)
    if not grams:
        return "", []
    clauses = " OR ".join(f"{column} LIKE ?" for _ in grams)
    return clauses, [f"%{g}%" for g in grams]


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA synchronous=NORMAL")
        await self.conn.execute("PRAGMA foreign_keys=ON")
        await self.conn.executescript(SCHEMA)
        await self._migrate()
        await self.conn.commit()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    async def close(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None

    async def _migrate(self) -> None:
        """文件库升级：角色/音色、用户级配置、知识分类。"""
        conn = self._c()
        cursor = await conn.execute("PRAGMA table_info(users)")
        columns = {str(row[1]) for row in await cursor.fetchall()}
        if "persona_role_id" not in columns:
            await conn.execute(
                "ALTER TABLE users ADD COLUMN persona_role_id INTEGER"
            )
        if "voice_profile_id" not in columns:
            await conn.execute(
                "ALTER TABLE users ADD COLUMN voice_profile_id INTEGER"
            )

        cursor = await conn.execute("PRAGMA table_info(decisions)")
        decision_columns = {str(row[1]) for row in await cursor.fetchall()}
        if "reasoning" not in decision_columns:
            await conn.execute(
                "ALTER TABLE decisions ADD COLUMN reasoning TEXT NOT NULL DEFAULT ''"
            )

        cursor = await conn.execute("PRAGMA user_version")
        row = await cursor.fetchone()
        version = int(row[0] or 0) if row is not None else 0

        if version < 1:
            # 旧版 voice_profiles 按 user_id 隔离；升级为共享音色库，
            # 把每个用户原来的当前音色记录为他们各自的选择。
            users_cursor = await conn.execute("SELECT id FROM users")
            for (user_id,) in await users_cursor.fetchall():
                profile_cursor = await conn.execute(
                    "SELECT id FROM voice_profiles WHERE user_id=? AND archived=0 "
                    "ORDER BY active DESC, id DESC LIMIT 1",
                    (int(user_id),),
                )
                profile = await profile_cursor.fetchone()
                if profile is not None:
                    await conn.execute(
                        "UPDATE users SET voice_profile_id=? WHERE id=?",
                        (int(profile[0]), int(user_id)),
                    )
            await conn.execute("UPDATE voice_profiles SET user_id=0, active=0")
            await conn.execute("PRAGMA user_version=1")

        if version < 2:
            knowledge_columns_cursor = await conn.execute(
                "PRAGMA table_info(knowledge_notes)"
            )
            knowledge_columns = {
                str(row[1])
                for row in await knowledge_columns_cursor.fetchall()
            }
            if "category_id" not in knowledge_columns:
                await conn.execute(
                    "ALTER TABLE knowledge_notes ADD COLUMN category_id INTEGER"
                )
            now = time.time()
            for position, name in enumerate(
                ("历史", "科技", "社会", "影视", "其他")
            ):
                await conn.execute(
                    "INSERT OR IGNORE INTO knowledge_categories"
                    "(name,position,created_at,updated_at) VALUES(?,?,?,?)",
                    (name, position, now, now),
                )
            other_cursor = await conn.execute(
                "SELECT id FROM knowledge_categories WHERE name='其他' LIMIT 1"
            )
            other = await other_cursor.fetchone()
            if other is not None:
                await conn.execute(
                    "UPDATE knowledge_notes SET category_id=? "
                    "WHERE category_id IS NULL",
                    (int(other[0]),),
                )
            await conn.execute("PRAGMA user_version=2")

        if version < 3:
            # 已有的用户自习笔记补一份到全局知识库，供新用户预设知识。
            await conn.execute(
                "INSERT OR IGNORE INTO knowledge_library"
                "(ts,topic,category_id,title,summary,source_url,tags,content,"
                "source_user_id,source_note_id,active) "
                "SELECT ts,topic,category_id,title,summary,source_url,tags,"
                "content,user_id,id,1 FROM knowledge_notes WHERE active=1"
            )
            await conn.execute("PRAGMA user_version=3")

        if version < 4:
            # 知识改为标签体系：用户笔记不再分类；全局库把旧分类并入标签。
            await conn.execute(
                "UPDATE knowledge_notes SET category_id=NULL "
                "WHERE category_id IS NOT NULL"
            )
            category_cursor = await conn.execute(
                "SELECT id, name FROM knowledge_categories"
            )
            category_names = {
                int(row[0]): str(row[1])
                for row in await category_cursor.fetchall()
            }
            library_cursor = await conn.execute(
                "SELECT id, tags, category_id, content FROM knowledge_library "
                "WHERE category_id IS NOT NULL"
            )
            for entry_id, tags, category_id, content in await library_cursor.fetchall():
                name = category_names.get(int(category_id or 0), "")
                parts = [
                    part.strip()
                    for part in str(tags or "").replace("，", ",").split(",")
                    if part.strip()
                ]
                if name and name not in parts:
                    parts.append(name)
                new_tags = ",".join(parts)
                new_content = (
                    f"[分类]{name}\n{content}" if name and name not in str(content or "") else content
                )
                await conn.execute(
                    "UPDATE knowledge_library SET tags=?, category_id=NULL, "
                    "content=? WHERE id=?",
                    (new_tags, new_content, int(entry_id)),
                )
            await conn.execute("DELETE FROM knowledge_categories")
            await conn.execute("PRAGMA user_version=4")

        if version < 5:
            # facts -> memories：旧事实表保留只读，图谱以 memories 为准。
            backup_dir = self.path.parent / "backup"
            backup_dir.mkdir(parents=True, exist_ok=True)
            facts_cursor = await conn.execute("SELECT * FROM facts")
            all_facts = [dict(row) for row in await facts_cursor.fetchall()]
            backup_path = backup_dir / (
                "facts-before-memories-"
                + time.strftime("%Y%m%d-%H%M%S")
                + ".json"
            )
            backup_path.write_text(
                json.dumps(all_facts, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            try:
                os.chmod(backup_path, 0o600)
            except OSError:
                pass
            kind_to_type = {
                "event": "episodic",
                "fact": "semantic",
                "preference": "preference",
                "impression": "relationship",
                "plan": "intention",
                "goal": "intention",
                "skill": "procedural",
                "emotion": "emotion",
            }
            for fact in all_facts:
                fact_id = int(fact["id"])
                user_id = int(fact["user_id"])
                exists_cursor = await conn.execute(
                    "SELECT id FROM memories WHERE user_id=? AND legacy_fact_id=?",
                    (user_id, fact_id),
                )
                if await exists_cursor.fetchone() is not None:
                    continue
                content = str(fact.get("content") or "").strip()
                if not content:
                    continue
                title = re.sub(
                    r"^\d{4}-\d{2}-\d{2}\s*[·:：-]\s*", "", content
                ).strip()
                title = title[:28].rstrip() or content[:28]
                kind = str(fact.get("kind") or "fact")
                memory_type = kind_to_type.get(kind, "semantic")
                ts = float(fact.get("ts") or time.time())
                importance = max(1, min(5, int(fact.get("importance") or 3)))
                status = "active" if int(fact.get("active") or 0) else "archived"
                strength = min(95.0, 45.0 + importance * 8)
                keywords = []
                for raw in str(fact.get("topic") or "").replace("，", ",").split(","):
                    keyword = " ".join(raw.split()).strip().lower()
                    if keyword and keyword not in keywords:
                        keywords.append(keyword[:24])
                if not keywords:
                    try:
                        from .memory_graph import auto_keywords

                        keywords = auto_keywords(content, 4)
                    except Exception:
                        keywords = []
                now = time.time()
                cursor = await conn.execute(
                    "INSERT INTO memories"
                    "(user_id,type,title,content,importance,strength,confidence,"
                    "status,source,source_message_id,happened_at,created_at,updated_at,"
                    "legacy_fact_id,meta) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        user_id,
                        memory_type,
                        title,
                        content,
                        importance,
                        strength,
                        0.9,
                        status,
                        "facts",
                        fact.get("source_message_id"),
                        ts,
                        ts,
                        now,
                        fact_id,
                        "{}",
                    ),
                )
                memory_id = int(cursor.lastrowid or 0)
                if memory_id:
                    keyword_ids: list[int] = []
                    for keyword in keywords:
                        await conn.execute(
                            "INSERT OR IGNORE INTO memory_keywords"
                            "(user_id,keyword,kind,layer,created_at,updated_at) "
                            "VALUES(?,?,?,?,?,?)",
                            (user_id, keyword, "theme", 3, now, now),
                        )
                        keyword_cursor = await conn.execute(
                            "SELECT id FROM memory_keywords WHERE user_id=? AND keyword=?",
                            (user_id, keyword),
                        )
                        keyword_row = await keyword_cursor.fetchone()
                        if keyword_row is not None:
                            keyword_id = int(keyword_row[0])
                            keyword_ids.append(keyword_id)
                            await conn.execute(
                                "INSERT OR IGNORE INTO memory_keyword_links"
                                "(user_id,memory_id,keyword_id,weight) VALUES(?,?,?,?)",
                                (user_id, memory_id, keyword_id, 1.0),
                            )
                    await conn.execute(
                        "INSERT INTO memories_fts(memory_id,title,content,keywords) "
                        "VALUES(?,?,?,?)",
                        (memory_id, title, content, " ".join(keywords)),
                    )
            await conn.execute("PRAGMA user_version=5")

        if version < 6:
            # 强度衰减需要 per-memory 的计时起点；版本表在 SCHEMA 中已创建。
            memory_columns_cursor = await conn.execute(
                "PRAGMA table_info(memories)"
            )
            memory_columns = {
                str(row[1])
                for row in await memory_columns_cursor.fetchall()
            }
            if "decayed_at" not in memory_columns:
                await conn.execute(
                    "ALTER TABLE memories ADD COLUMN decayed_at REAL"
                )
            await conn.execute(
                "UPDATE memories SET decayed_at=COALESCE(updated_at, created_at, ?) "
                "WHERE decayed_at IS NULL",
                (time.time(),),
            )
            await conn.execute("PRAGMA user_version=6")

        if version < 7:
            # 早期 Breeze 导入误把表单里的 SiliconFlow 模型写进了 Breeze 档案。
            await conn.execute(
                "UPDATE voice_profiles SET model='breeze-tts-2', updated_at=? "
                "WHERE provider='breeze' AND (model='' OR model LIKE 'FunAudioLLM/%' "
                "OR model LIKE 'mimo%' OR model LIKE 'CosyVoice%')",
                (time.time(),),
            )
            await conn.execute("PRAGMA user_version=7")

        if version < 8:
            # prompt_reviews 表由 SCHEMA 创建；用户级定期提示词复盘。
            await conn.execute("PRAGMA user_version=8")

        if version < 9:
            # 关系复盘同时维护一个 role 级的「近期人设」补充模块。
            review_columns_cursor = await conn.execute(
                "PRAGMA table_info(prompt_reviews)"
            )
            review_columns = {
                str(row[1])
                for row in await review_columns_cursor.fetchall()
            }
            for name, definition in (
                ("persona_title", "TEXT NOT NULL DEFAULT '近期人设'"),
                ("base_persona", "TEXT NOT NULL DEFAULT ''"),
                ("proposed_persona", "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in review_columns:
                    await conn.execute(
                        f"ALTER TABLE prompt_reviews ADD COLUMN {name} {definition}"
                    )
            await conn.execute("PRAGMA user_version=9")

        if version < 10:
            # agent_tasks 表由 SCHEMA 创建；本地 Claude Code 任务队列。
            await conn.execute("PRAGMA user_version=10")

        if version < 11:
            # 行为账本分级：旧的日常消息降为 0（默认不展示），
            # 思考/学习/具体行动保留；重要事件标为 2。
            cursor = await conn.execute(
                "PRAGMA table_info(character_events)"
            )
            event_columns = {
                str(row[1]) for row in await cursor.fetchall()
            }
            if "level" not in event_columns:
                await conn.execute(
                    "ALTER TABLE character_events "
                    "ADD COLUMN level INTEGER NOT NULL DEFAULT 0"
                )
                await conn.execute(
                    "UPDATE character_events SET level=0 "
                    "WHERE kind IN ('user_message','assistant_message','tool_call')"
                )
                await conn.execute(
                    "UPDATE character_events SET level=1 "
                    "WHERE kind NOT IN "
                    "('user_message','assistant_message','tool_call')"
                )
                await conn.execute(
                    "UPDATE character_events SET level=2 "
                    "WHERE kind IN "
                    "('proactive_sent','主动开口','virtue_change',"
                    "'admin_edit','error','autonomy_request')"
                )
                await conn.execute(
                    "UPDATE character_events SET level=2 "
                    "WHERE kind='tool_call' AND ("
                    "meta LIKE '%\"tool\": \"web_search\"%' OR "
                    "meta LIKE '%\"tool\": \"web_fetch\"%' OR "
                    "meta LIKE '%\"tool\": \"browse_douyin\"%' OR "
                    "meta LIKE '%\"tool\": \"send_sticker\"%' OR "
                    "meta LIKE '%\"tool\": \"ask_claude\"%' OR "
                    "meta LIKE '%\"tool\": \"check_claude_task\"%' OR "
                    "meta LIKE '%\"tool\": \"schedule_think\"%' OR "
                    "meta LIKE '%\"tool\": \"remember\"%' OR "
                    "meta LIKE '%\"tool\": \"update_tag\"%' OR "
                    "meta LIKE '%\"tool\": \"record_autonomy_request\"%'"
                    ")"
                )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_character_events_user_level "
                "ON character_events(user_id, level, ts)"
            )
            await conn.execute("PRAGMA user_version=11")

        if version < 12:
            # 把“重要”收紧到真正的行动/关系事件；普通搜索、抽牌、数值变化
            # 归为“值得记”，避免重要视图被高频记录淹没。
            await conn.execute(
                "UPDATE character_events SET level=1 "
                "WHERE kind='virtue_change'"
            )
            await conn.execute(
                "UPDATE character_events SET level=1 "
                "WHERE kind='tool_call' AND ("
                "meta LIKE '%\"tool\": \"web_search\"%' OR "
                "meta LIKE '%\"tool\": \"web_fetch\"%' OR "
                "meta LIKE '%\"tool\": \"send_sticker\"%' OR "
                "meta LIKE '%\"tool\": \"check_claude_task\"%' OR "
                "meta LIKE '%\"tool\": \"schedule_think\"%' OR "
                "meta LIKE '%\"tool\": \"remember\"%' OR "
                "meta LIKE '%\"tool\": \"update_tag\"%'"
                ")"
            )
            await conn.execute("PRAGMA user_version=12")

        if version < 13:
            # 主动消息现在只记 proactive_sent；旧的「主动开口」保留为
            # 值得记的行为观察，不再占用重要视图（MBTI 仍会统计它）。
            await conn.execute(
                "UPDATE character_events SET level=1 "
                "WHERE kind='主动开口'"
            )
            await conn.execute("PRAGMA user_version=13")

        if version < 14:
            # 笔记新增「看完后的想法」：存她自己的判断，而不是资料原文。
            for table in ("knowledge_notes", "knowledge_library"):
                cursor = await conn.execute(f"PRAGMA table_info({table})")
                columns = {str(row[1]) for row in await cursor.fetchall()}
                if "thought" not in columns:
                    await conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN "
                        "thought TEXT NOT NULL DEFAULT ''"
                    )
            await conn.execute("PRAGMA user_version=14")

        if version < 15:
            # 生活档案、每日日程、实时状态与足迹表（由 SCHEMA 建表，推进版本号）。
            await conn.execute("PRAGMA user_version=15")

    def _c(self) -> aiosqlite.Connection:
        if self.conn is None:
            raise RuntimeError("database is not connected")
        return self.conn

    async def execute(self, sql: str, args: Iterable[Any] = ()) -> aiosqlite.Cursor:
        cur = await self._c().execute(sql, tuple(args))
        await self._c().commit()
        return cur

    @asynccontextmanager
    async def transaction(self):
        conn = self._c()
        await conn.execute("BEGIN")
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise

    async def fetchone(self, sql: str, args: Iterable[Any] = ()) -> dict[str, Any] | None:
        cur = await self._c().execute(sql, tuple(args))
        row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def fetchall(self, sql: str, args: Iterable[Any] = ()) -> list[dict[str, Any]]:
        cur = await self._c().execute(sql, tuple(args))
        rows = await cur.fetchall()
        return [dict(r) for r in rows]

    # ---------------- messages ----------------

    async def message_exists(self, user_id: int, source_id: str) -> bool:
        row = await self.fetchone(
            "SELECT 1 AS x FROM messages WHERE user_id=? AND source_id=?",
            (int(user_id), source_id),
        )
        return row is not None

    async def mark_onebot_seen(
        self,
        user_id: int,
        message_ids: Iterable[str],
        ts: float | None = None,
    ) -> None:
        ids = [str(mid) for mid in message_ids if str(mid)]
        if not ids:
            return
        seen_at = time.time() if ts is None else float(ts)
        c = self._c()
        await c.executemany(
            "INSERT OR IGNORE INTO onebot_seen(user_id,message_id,seen_at) "
            "VALUES(?,?,?)",
            [(int(user_id), mid, seen_at) for mid in ids],
        )
        await c.commit()

    async def onebot_seen(self, user_id: int, message_id: str) -> bool:
        row = await self.fetchone(
            "SELECT 1 AS x FROM onebot_seen WHERE user_id=? AND message_id=?",
            (int(user_id), str(message_id)),
        )
        return row is not None

    async def onebot_batch_ranges(
        self, user_id: int, since: float
    ) -> list[tuple[int, int]]:
        """旧版批量消息只存了 batch-first-last，重建其中间消息的已知范围。"""
        rows = await self.fetchall(
            "SELECT source_id FROM messages WHERE user_id=? AND role='user' "
            "AND source_id LIKE 'batch-%' AND ts>=?",
            (int(user_id), float(since)),
        )
        ranges: list[tuple[int, int]] = []
        for row in rows:
            parts = str(row.get("source_id") or "").split("-")
            if len(parts) < 3:
                continue
            try:
                first, last = int(parts[1]), int(parts[2])
            except (TypeError, ValueError):
                continue
            ranges.append((min(first, last), max(first, last)))
        return ranges

    async def add_message(
        self,
        user_id: int,
        role: str,
        text: str,
        *,
        channel: str = "text",
        source_id: str | None = None,
        ts: float | None = None,
        meta: dict[str, Any] | None = None,
    ) -> int:
        c = self._c()
        ts = time.time() if ts is None else float(ts)
        meta_json = json.dumps(meta or {}, ensure_ascii=False)
        if source_id:
            cur = await c.execute(
                "INSERT OR IGNORE INTO messages(user_id,ts,role,text,channel,source_id,meta) "
                "VALUES(?,?,?,?,?,?,?)",
                (int(user_id), ts, role, text, channel, source_id, meta_json),
            )
            await c.commit()
            if cur.rowcount == 0:
                row = await self.fetchone(
                    "SELECT id FROM messages WHERE user_id=? AND source_id=?",
                    (int(user_id), source_id),
                )
                return int(row["id"]) if row else 0
            return int(cur.lastrowid or 0)

        cur = await c.execute(
            "INSERT INTO messages(user_id,ts,role,text,channel,meta) VALUES(?,?,?,?,?,?)",
            (int(user_id), ts, role, text, channel, meta_json),
        )
        await c.commit()
        return int(cur.lastrowid or 0)

    async def update_message_meta(
        self, message_id: int, meta: dict[str, Any]
    ) -> None:
        await self.execute(
            "UPDATE messages SET meta=? WHERE id=?",
            (json.dumps(meta, ensure_ascii=False), int(message_id)),
        )

    async def recent_messages(
        self, user_id: int, limit: int = 30, before_id: int | None = None
    ) -> list[dict[str, Any]]:
        if before_id is None:
            rows = await self.fetchall(
                "SELECT * FROM messages WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (int(user_id), max(1, limit)),
            )
        else:
            rows = await self.fetchall(
                "SELECT * FROM messages WHERE user_id=? AND id < ? "
                "ORDER BY id DESC LIMIT ?",
                (int(user_id), before_id, max(1, limit)),
            )
        return list(reversed(rows))

    async def messages_since(
        self, user_id: int, since_ts: float, limit: int = 40
    ) -> list[dict[str, Any]]:
        rows = await self.fetchall(
            "SELECT * FROM messages WHERE user_id=? AND ts >= ? "
            "ORDER BY id DESC LIMIT ?",
            (int(user_id), float(since_ts), max(1, limit)),
        )
        return list(reversed(rows))

    async def count_messages(self, user_id: int) -> int:
        row = await self.fetchone(
            "SELECT COUNT(*) AS n FROM messages WHERE user_id=?", (int(user_id),)
        )
        return int(row["n"]) if row else 0

    async def count_all_messages(self) -> int:
        row = await self.fetchone("SELECT COUNT(*) AS n FROM messages")
        return int(row["n"]) if row else 0

    async def search_messages(
        self, user_id: int, query: str, limit: int = 10
    ) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return []
        limit = max(1, limit)
        fts_query = _fts_or_query(q)
        if fts_query is None:
            return await self.fetchall(
                "SELECT * FROM messages WHERE user_id=? AND text LIKE ? "
                "ORDER BY id DESC LIMIT ?",
                (int(user_id), f"%{q}%", limit),
            )
        rows: list[dict[str, Any]] = []
        try:
            rows = await self.fetchall(
                "SELECT m.* FROM messages_fts JOIN messages m ON m.id = messages_fts.rowid "
                "WHERE messages_fts MATCH ? AND m.user_id=? LIMIT ?",
                (fts_query, int(user_id), min(200, limit * 8)),
            )
        except Exception:
            rows = []
        if not rows:
            clause, args = _like_or_clause(q, "text")
            if clause:
                rows = await self.fetchall(
                    f"SELECT * FROM messages WHERE user_id=? AND ({clause}) "
                    "ORDER BY id DESC LIMIT ?",
                    (int(user_id), *args, min(200, limit * 8)),
                )
        rows.sort(
            key=lambda row: (
                _overlap(q, row.get("text") or ""),
                float(row.get("ts") or 0),
            ),
            reverse=True,
        )
        return rows[:limit]

    async def delete_message(self, user_id: int, message_id: int) -> int:
        cursor = await self.execute(
            "DELETE FROM messages WHERE id=? AND user_id=?",
            (int(message_id), int(user_id)),
        )
        return int(cursor.rowcount or 0)

    # ---------------- facts ----------------

    async def add_fact(
        self,
        user_id: int,
        kind: str,
        content: str,
        *,
        topic: str = "",
        importance: int = 3,
        source_message_id: int | None = None,
        ts: float | None = None,
    ) -> int:
        cur = await self.execute(
            "INSERT INTO facts(user_id,ts,kind,topic,content,importance,source_message_id,active) "
            "VALUES(?,?,?,?,?,?,?,1)",
            (
                int(user_id),
                time.time() if ts is None else float(ts),
                kind,
                topic,
                content,
                importance,
                source_message_id,
            ),
        )
        return int(cur.lastrowid or 0)

    async def list_facts(
        self, user_id: int, limit: int = 50, include_inactive: bool = False
    ) -> list[dict[str, Any]]:
        active_clause = "" if include_inactive else "AND active=1 "
        return await self.fetchall(
            f"SELECT * FROM facts WHERE user_id=? {active_clause}"
            "ORDER BY importance DESC, ts DESC LIMIT ?",
            (int(user_id), max(1, limit)),
        )

    async def update_fact(
        self,
        user_id: int,
        fact_id: int,
        *,
        kind: str | None = None,
        topic: str | None = None,
        content: str | None = None,
        importance: int | None = None,
        active: bool | int | None = None,
    ) -> dict[str, Any] | None:
        updates: dict[str, Any] = {}
        if kind is not None:
            updates["kind"] = str(kind)
        if topic is not None:
            updates["topic"] = str(topic)
        if content is not None:
            updates["content"] = str(content)
        if importance is not None:
            updates["importance"] = int(importance)
        if active is not None:
            updates["active"] = 1 if active else 0
        if updates:
            assignments = ",".join(f"{key}=?" for key in updates)
            await self.execute(
                f"UPDATE facts SET {assignments} WHERE id=? AND user_id=?",
                (*updates.values(), int(fact_id), int(user_id)),
            )
        return await self.fetchone(
            "SELECT * FROM facts WHERE id=? AND user_id=?",
            (int(fact_id), int(user_id)),
        )

    async def delete_fact(self, user_id: int, fact_id: int) -> int:
        cursor = await self.execute(
            "DELETE FROM facts WHERE id=? AND user_id=?",
            (int(fact_id), int(user_id)),
        )
        return int(cursor.rowcount or 0)

    async def search_facts(
        self, user_id: int, query: str, limit: int = 10
    ) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return []
        limit = max(1, limit)
        fts_query = _fts_or_query(q)
        if fts_query is None:
            return await self.fetchall(
                "SELECT * FROM facts WHERE user_id=? AND active=1 AND content LIKE ? "
                "ORDER BY importance DESC, ts DESC LIMIT ?",
                (int(user_id), f"%{q}%", limit),
            )
        rows: list[dict[str, Any]] = []
        try:
            rows = await self.fetchall(
                "SELECT f.* FROM facts_fts JOIN facts f ON f.id = facts_fts.rowid "
                "WHERE facts_fts MATCH ? AND f.user_id=? AND f.active=1 LIMIT ?",
                (fts_query, int(user_id), min(200, limit * 8)),
            )
        except Exception:
            rows = []
        if not rows:
            clause, args = _like_or_clause(q, "content")
            if clause:
                rows = await self.fetchall(
                    f"SELECT * FROM facts WHERE user_id=? AND active=1 AND ({clause}) "
                    "ORDER BY importance DESC, ts DESC LIMIT ?",
                    (int(user_id), *args, min(200, limit * 8)),
                )
        rows.sort(
            key=lambda row: (
                _overlap(q, row.get("content") or ""),
                int(row.get("importance") or 0),
                float(row.get("ts") or 0),
            ),
            reverse=True,
        )
        return rows[:limit]

    async def recent_facts(
        self, user_id: int, kind: str = "event", limit: int = 3
    ) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM facts WHERE user_id=? AND active=1 AND kind=? "
            "ORDER BY ts DESC, id DESC LIMIT ?",
            (int(user_id), str(kind), max(1, int(limit))),
        )

    async def deactivate_facts(self, user_id: int, query: str) -> int:
        q = (query or "").strip()
        if not q:
            return 0
        cur = await self.execute(
            "UPDATE facts SET active=0 WHERE user_id=? AND active=1 "
            "AND (content LIKE ? OR topic LIKE ?)",
            (int(user_id), f"%{q}%", f"%{q}%"),
        )
        return int(cur.rowcount or 0)

    # ---------------- memory graph ----------------

    async def ensure_memory_keyword(
        self,
        user_id: int,
        keyword: str,
        *,
        kind: str = "theme",
        layer: int = 3,
    ) -> int:
        user_id = int(user_id)
        keyword = " ".join(str(keyword or "").split()).strip().lower()[:24]
        if not keyword:
            return 0
        now = time.time()
        await self.execute(
            "INSERT OR IGNORE INTO memory_keywords"
            "(user_id,keyword,kind,layer,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (user_id, keyword, str(kind or "theme"), int(layer or 3), now, now),
        )
        row = await self.fetchone(
            "SELECT id FROM memory_keywords WHERE user_id=? AND keyword=?",
            (user_id, keyword),
        )
        return int(row["id"]) if row else 0

    async def link_memory_keyword(
        self, user_id: int, memory_id: int, keyword_id: int, weight: float = 1.0
    ) -> None:
        if not memory_id or not keyword_id:
            return
        await self.execute(
            "INSERT OR IGNORE INTO memory_keyword_links"
            "(user_id,memory_id,keyword_id,weight) VALUES(?,?,?,?)",
            (int(user_id), int(memory_id), int(keyword_id), float(weight)),
        )

    async def _refresh_memory_fts(self, memory_id: int) -> None:
        row = await self.fetchone(
            "SELECT id,title,content FROM memories WHERE id=?", (int(memory_id),)
        )
        if row is None:
            await self.execute(
                "DELETE FROM memories_fts WHERE memory_id=?", (int(memory_id),)
            )
            return
        keyword_rows = await self.fetchall(
            "SELECT k.keyword FROM memory_keyword_links l "
            "JOIN memory_keywords k ON k.id=l.keyword_id WHERE l.memory_id=?",
            (int(memory_id),),
        )
        keywords = " ".join(str(item["keyword"]) for item in keyword_rows)
        await self.execute(
            "DELETE FROM memories_fts WHERE memory_id=?", (int(memory_id),)
        )
        await self.execute(
            "INSERT INTO memories_fts(memory_id,title,content,keywords) VALUES(?,?,?,?)",
            (int(memory_id), row.get("title") or "", row.get("content") or "", keywords),
        )

    async def add_memory(
        self,
        user_id: int,
        memory_type: str,
        title: str,
        content: str,
        *,
        importance: int = 3,
        strength: float | None = None,
        confidence: float = 0.8,
        status: str = "active",
        source: str = "chat",
        source_message_id: int | None = None,
        happened_at: float | None = None,
        keywords: Iterable[Any] | None = None,
        meta: dict[str, Any] | None = None,
        legacy_fact_id: int | None = None,
    ) -> int:
        user_id = int(user_id)
        now = time.time()
        importance = max(1, min(5, int(importance or 3)))
        confidence = max(0.0, min(1.0, float(confidence)))
        if strength is None:
            strength = min(100.0, 46.0 + importance * 8 + confidence * 8)
        cur = await self.execute(
            "INSERT INTO memories"
            "(user_id,type,title,content,importance,strength,confidence,status,"
            "source,source_message_id,happened_at,created_at,updated_at,decayed_at,"
            "meta,legacy_fact_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                user_id,
                str(memory_type or "episodic"),
                str(title or "").strip()[:80],
                str(content or "").strip(),
                importance,
                float(strength),
                confidence,
                str(status or "active"),
                str(source or "chat"),
                source_message_id,
                float(happened_at) if happened_at else now,
                now,
                now,
                now,
                json.dumps(meta or {}, ensure_ascii=False),
                legacy_fact_id,
            ),
        )
        memory_id = int(cur.lastrowid or 0)
        if not memory_id:
            return 0
        for item in keywords or []:
            if isinstance(item, dict):
                keyword = str(item.get("keyword") or item.get("text") or "")
                kind = str(item.get("kind") or "theme")
                layer = int(item.get("layer") or (1 if kind == "domain" else 2 if kind == "entity" else 3))
                weight = float(item.get("weight") or 1.0)
            else:
                keyword = str(item)
                kind, layer, weight = "theme", 3, 1.0
            keyword_id = await self.ensure_memory_keyword(
                user_id, keyword, kind=kind, layer=layer
            )
            if keyword_id:
                await self.link_memory_keyword(user_id, memory_id, keyword_id, weight)
        await self._refresh_memory_fts(memory_id)
        return memory_id

    async def update_memory(
        self,
        user_id: int,
        memory_id: int,
        *,
        memory_type: str | None = None,
        title: str | None = None,
        content: str | None = None,
        importance: int | None = None,
        confidence: float | None = None,
        status: str | None = None,
        keywords: Iterable[Any] | None = None,
        meta: dict[str, Any] | None = None,
        version_reason: str = "",
    ) -> dict[str, Any] | None:
        user_id = int(user_id)
        memory_id = int(memory_id)
        old = await self.fetchone(
            "SELECT * FROM memories WHERE id=? AND user_id=?",
            (memory_id, user_id),
        )
        if old is None:
            return None
        updates: dict[str, Any] = {}
        if memory_type is not None:
            updates["type"] = str(memory_type)
        if title is not None:
            updates["title"] = str(title).strip()[:80]
        if content is not None:
            updates["content"] = str(content).strip()
        if importance is not None:
            updates["importance"] = max(1, min(5, int(importance)))
        if confidence is not None:
            updates["confidence"] = max(0.0, min(1.0, float(confidence)))
        if status is not None:
            updates["status"] = str(status)
        if meta is not None:
            updates["meta"] = json.dumps(meta, ensure_ascii=False)
        if updates:
            updates["updated_at"] = time.time()
            assignments = ",".join(f"{key}=?" for key in updates)
            await self.execute(
                f"UPDATE memories SET {assignments} WHERE id=? AND user_id=?",
                (*updates.values(), memory_id, user_id),
            )
        if keywords is not None:
            await self.execute(
                "DELETE FROM memory_keyword_links WHERE memory_id=? AND user_id=?",
                (memory_id, user_id),
            )
            for item in keywords:
                if isinstance(item, dict):
                    keyword = str(item.get("keyword") or item.get("text") or "")
                    kind = str(item.get("kind") or "theme")
                    layer = int(item.get("layer") or (1 if kind == "domain" else 2 if kind == "entity" else 3))
                    weight = float(item.get("weight") or 1.0)
                else:
                    keyword = str(item)
                    kind, layer, weight = "theme", 3, 1.0
                keyword_id = await self.ensure_memory_keyword(
                    user_id, keyword, kind=kind, layer=layer
                )
                if keyword_id:
                    await self.link_memory_keyword(
                        user_id, memory_id, keyword_id, weight
                    )
        await self._refresh_memory_fts(memory_id)
        version_fields = ("type", "title", "content", "importance", "confidence")
        if any(
            key in updates and updates[key] != old.get(key)
            for key in version_fields
        ):
            await self.add_memory_version(
                user_id,
                memory_id,
                reason=version_reason or "edit",
                old=old,
                new_content=str(updates.get("content", old.get("content") or "")),
            )
        return await self.get_memory(user_id, memory_id)

    async def update_memory_status(
        self, user_id: int, memory_id: int, status: str
    ) -> dict[str, Any] | None:
        return await self.update_memory(
            user_id, memory_id, status=str(status or "active")
        )

    async def add_memory_version(
        self,
        user_id: int,
        memory_id: int,
        *,
        reason: str,
        old: dict[str, Any],
        new_content: str = "",
        meta: dict[str, Any] | None = None,
    ) -> int:
        cur = await self.execute(
            "INSERT INTO memory_versions"
            "(user_id,memory_id,ts,reason,old_type,old_title,old_content,"
            "old_importance,old_confidence,old_status,new_content,meta) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                int(user_id),
                int(memory_id),
                time.time(),
                str(reason or "edit"),
                str(old.get("type") or ""),
                str(old.get("title") or ""),
                str(old.get("content") or ""),
                int(old.get("importance") or 3),
                float(old.get("confidence") or 0.8),
                str(old.get("status") or "active"),
                str(new_content or ""),
                json.dumps(meta or {}, ensure_ascii=False),
            ),
        )
        return int(cur.lastrowid or 0)

    async def list_memory_versions(
        self, user_id: int, memory_id: int, limit: int = 20
    ) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM memory_versions WHERE user_id=? AND memory_id=? "
            "ORDER BY ts DESC, id DESC LIMIT ?",
            (int(user_id), int(memory_id), max(1, int(limit))),
        )

    async def memory_version_counts(self, user_id: int) -> dict[int, int]:
        rows = await self.fetchall(
            "SELECT memory_id, COUNT(*) AS n FROM memory_versions "
            "WHERE user_id=? GROUP BY memory_id",
            (int(user_id),),
        )
        return {int(row["memory_id"]): int(row["n"]) for row in rows}

    async def reinforce_memories(
        self,
        user_id: int,
        memory_ids: Iterable[int],
        *,
        amount: float = 1.5,
        now: float | None = None,
    ) -> int:
        user_id = int(user_id)
        now = time.time() if now is None else float(now)
        reinforced = 0
        for memory_id in dict.fromkeys(int(item) for item in memory_ids if int(item)):
            row = await self.fetchone(
                "SELECT strength,status FROM memories WHERE id=? AND user_id=?",
                (memory_id, user_id),
            )
            if row is None:
                continue
            if str(row.get("status") or "") in {"archived", "superseded"}:
                continue
            strength = min(100.0, float(row.get("strength") or 0) + float(amount))
            status = str(row.get("status") or "active")
            if status == "dormant" and strength >= 30:
                status = "active"
            await self.execute(
                "UPDATE memories SET strength=?, status=?, activation_count=activation_count+1, "
                "last_activated_at=?, decayed_at=? WHERE id=? AND user_id=?",
                (strength, status, now, now, memory_id, user_id),
            )
            reinforced += 1
        return reinforced

    async def supersede_memory(
        self,
        user_id: int,
        old_id: int,
        new_id: int,
        *,
        note: str = "",
    ) -> int:
        user_id = int(user_id)
        old = await self.fetchone(
            "SELECT * FROM memories WHERE id=? AND user_id=?",
            (int(old_id), user_id),
        )
        new = await self.fetchone(
            "SELECT * FROM memories WHERE id=? AND user_id=?",
            (int(new_id), user_id),
        )
        if old is None or new is None or int(old_id) == int(new_id):
            return 0
        await self.add_memory_version(
            user_id,
            int(old_id),
            reason="superseded",
            old=old,
            new_content=str(new.get("content") or ""),
            meta={"superseded_by": int(new_id), "note": note},
        )
        await self.execute(
            "UPDATE memories SET status='superseded', strength=MIN(strength, 15), "
            "updated_at=? WHERE id=? AND user_id=?",
            (time.time(), int(old_id), user_id),
        )
        await self.add_memory_edge(
            user_id,
            int(new_id),
            int(old_id),
            kind="contradiction",
            weight=0.9,
            note=note or "新记忆取代旧记忆",
        )
        return 1

    async def merge_memories(
        self, user_id: int, target_id: int, source_id: int
    ) -> dict[str, Any] | None:
        user_id = int(user_id)
        target_id = int(target_id)
        source_id = int(source_id)
        if target_id == source_id:
            return None
        target = await self.get_memory(user_id, target_id)
        source = await self.get_memory(user_id, source_id)
        if target is None or source is None:
            return None
        target_content = str(target.get("content") or "").strip()
        source_content = str(source.get("content") or "").strip()
        combined = target_content
        if source_content and source_content not in target_content:
            combined = (
                target_content.rstrip("。；; ")
                + "；"
                + source_content
            )[:1200]
        keywords: list[str] = []
        for item in list(target.get("keywords", [])) + list(source.get("keywords", [])):
            keyword = str(item.get("keyword") if isinstance(item, dict) else item)
            if keyword and keyword not in keywords:
                keywords.append(keyword)
        now = time.time()
        await self.add_memory_version(
            user_id, target_id, reason="merge", old=target,
            new_content=combined, meta={"merged_from": source_id},
        )
        await self.add_memory_version(
            user_id, source_id, reason="merged_into", old=source,
            new_content=f"合并到 #{target_id}", meta={"merged_into": target_id},
        )
        await self.execute(
            "UPDATE memories SET content=?, importance=MAX(importance, ?), "
            "confidence=MAX(confidence, ?), strength=MAX(strength, ?), "
            "status=CASE WHEN status IN ('archived','dormant') THEN 'active' "
            "ELSE status END, updated_at=?, decayed_at=? WHERE id=? AND user_id=?",
            (
                combined,
                int(source.get("importance") or 3),
                float(source.get("confidence") or 0.8),
                float(source.get("strength") or 0),
                now,
                now,
                target_id,
                user_id,
            ),
        )
        await self.execute(
            "INSERT OR IGNORE INTO memory_keyword_links"
            "(user_id,memory_id,keyword_id,weight) "
            "SELECT user_id, ?, keyword_id, weight FROM memory_keyword_links "
            "WHERE user_id=? AND memory_id=?",
            (target_id, user_id, source_id),
        )
        await self.execute(
            "DELETE FROM memory_keyword_links WHERE user_id=? AND memory_id=?",
            (user_id, source_id),
        )
        for keyword in keywords:
            keyword_id = await self.ensure_memory_keyword(user_id, keyword)
            if keyword_id:
                await self.link_memory_keyword(user_id, target_id, keyword_id)
        await self.execute(
            "UPDATE memory_evidence SET memory_id=? WHERE user_id=? AND memory_id=?",
            (target_id, user_id, source_id),
        )
        await self.execute(
            "UPDATE memories SET status='superseded', strength=0, updated_at=?, meta=? "
            "WHERE id=? AND user_id=?",
            (
                now,
                json.dumps({"merged_into": target_id}, ensure_ascii=False),
                source_id,
                user_id,
            ),
        )
        await self.add_memory_edge(
            user_id, target_id, source_id, kind="relation", weight=1.0, note="合并"
        )
        await self._refresh_memory_fts(target_id)
        await self._refresh_memory_fts(source_id)
        return await self.get_memory(user_id, target_id)

    async def delete_memory(self, user_id: int, memory_id: int) -> int:
        user_id = int(user_id)
        memory_id = int(memory_id)
        await self.execute(
            "DELETE FROM memory_keyword_links WHERE memory_id=? AND user_id=?",
            (memory_id, user_id),
        )
        await self.execute(
            "DELETE FROM memory_edges WHERE user_id=? AND (source_id=? OR target_id=?)",
            (user_id, memory_id, memory_id),
        )
        await self.execute(
            "DELETE FROM memory_evidence WHERE memory_id=? AND user_id=?",
            (memory_id, user_id),
        )
        await self.execute(
            "DELETE FROM memories_fts WHERE memory_id=?", (memory_id,)
        )
        cur = await self.execute(
            "DELETE FROM memories WHERE id=? AND user_id=?", (memory_id, user_id)
        )
        return int(cur.rowcount or 0)

    async def get_memory(
        self, user_id: int, memory_id: int
    ) -> dict[str, Any] | None:
        row = await self.fetchone(
            "SELECT * FROM memories WHERE id=? AND user_id=?",
            (int(memory_id), int(user_id)),
        )
        if row is None:
            return None
        keyword_map = await self.memory_keywords_for(user_id, [int(memory_id)])
        row["keywords"] = keyword_map.get(int(memory_id), [])
        return row

    async def list_memories(
        self,
        user_id: int,
        limit: int = 80,
        *,
        include_archived: bool = False,
        types: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id=?"]
        args: list[Any] = [int(user_id)]
        if not include_archived:
            clauses.append("status NOT IN ('archived','superseded')")
        type_list = [str(item) for item in (types or []) if str(item)]
        if type_list:
            clauses.append(
                "type IN (" + ",".join("?" for _ in type_list) + ")"
            )
            args.extend(type_list)
        rows = await self.fetchall(
            f"SELECT * FROM memories WHERE {' AND '.join(clauses)} "
            "ORDER BY importance DESC, strength DESC, updated_at DESC LIMIT ?",
            (*args, max(1, int(limit))),
        )
        keyword_map = await self.memory_keywords_for(
            user_id, [int(row["id"]) for row in rows]
        )
        for row in rows:
            row["keywords"] = keyword_map.get(int(row["id"]), [])
        return rows

    async def memory_keywords_for(
        self, user_id: int, memory_ids: Iterable[int] | None = None
    ) -> dict[int, list[dict[str, Any]]]:
        clauses = ["l.user_id=?"]
        args: list[Any] = [int(user_id)]
        ids = [int(item) for item in (memory_ids or []) if int(item)]
        if ids:
            clauses.append("l.memory_id IN (" + ",".join("?" for _ in ids) + ")")
            args.extend(ids)
        rows = await self.fetchall(
            "SELECT l.memory_id, l.weight, k.id AS keyword_id, k.keyword, k.kind, k.layer "
            "FROM memory_keyword_links l JOIN memory_keywords k ON k.id=l.keyword_id "
            f"WHERE {' AND '.join(clauses)} ORDER BY k.layer, k.keyword",
            args,
        )
        result: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            result.setdefault(int(row["memory_id"]), []).append(
                {
                    "id": int(row["keyword_id"]),
                    "keyword": str(row["keyword"]),
                    "kind": str(row["kind"]),
                    "layer": int(row["layer"]),
                    "weight": float(row["weight"]),
                }
            )
        return result

    async def list_memory_edges(
        self, user_id: int, memory_ids: Iterable[int] | None = None
    ) -> list[dict[str, Any]]:
        clauses = ["user_id=?"]
        args: list[Any] = [int(user_id)]
        ids = [int(item) for item in (memory_ids or []) if int(item)]
        if ids:
            clauses.append(
                "(source_id IN (" + ",".join("?" for _ in ids) + ") OR "
                "target_id IN (" + ",".join("?" for _ in ids) + "))"
            )
            args.extend(ids * 2)
        return await self.fetchall(
            f"SELECT * FROM memory_edges WHERE {' AND '.join(clauses)}", args
        )

    async def add_memory_edge(
        self,
        user_id: int,
        source_id: int,
        target_id: int,
        *,
        kind: str = "relation",
        weight: float = 0.5,
        note: str = "",
    ) -> int:
        user_id = int(user_id)
        source_id = int(source_id)
        target_id = int(target_id)
        if source_id == target_id or not source_id or not target_id:
            return 0
        await self.execute(
            "INSERT OR IGNORE INTO memory_edges"
            "(user_id,source_id,target_id,kind,weight,note,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (user_id, source_id, target_id, str(kind), float(weight), note, time.time()),
        )
        row = await self.fetchone(
            "SELECT id FROM memory_edges WHERE user_id=? AND source_id=? "
            "AND target_id=? AND kind=?",
            (user_id, source_id, target_id, str(kind)),
        )
        return int(row["id"]) if row else 0

    async def add_memory_evidence(
        self,
        user_id: int,
        memory_id: int,
        *,
        message_id: int | None = None,
        role: str = "",
        quote: str = "",
        ts: float | None = None,
    ) -> int:
        cur = await self.execute(
            "INSERT INTO memory_evidence"
            "(user_id,memory_id,message_id,role,quote,ts,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                int(user_id),
                int(memory_id),
                message_id,
                str(role),
                str(quote or "")[:500],
                ts,
                time.time(),
            ),
        )
        return int(cur.lastrowid or 0)

    async def list_memory_evidence(
        self, user_id: int, memory_id: int, limit: int = 8
    ) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM memory_evidence WHERE user_id=? AND memory_id=? "
            "ORDER BY id DESC LIMIT ?",
            (int(user_id), int(memory_id), max(1, int(limit))),
        )

    async def memory_evidence_counts(self, user_id: int) -> dict[int, int]:
        rows = await self.fetchall(
            "SELECT memory_id, COUNT(*) AS n FROM memory_evidence "
            "WHERE user_id=? GROUP BY memory_id",
            (int(user_id),),
        )
        return {int(row["memory_id"]): int(row["n"]) for row in rows}

    async def memory_first_evidence(self, user_id: int) -> dict[int, str]:
        rows = await self.fetchall(
            "SELECT memory_id, quote FROM memory_evidence WHERE user_id=? AND id IN "
            "(SELECT MAX(id) FROM memory_evidence WHERE user_id=? GROUP BY memory_id)",
            (int(user_id), int(user_id)),
        )
        return {
            int(row["memory_id"]): str(row["quote"] or "") for row in rows
        }

    async def memory_degrees(self, user_id: int) -> dict[int, int]:
        rows = await self.fetchall(
            "SELECT source_id AS id, COUNT(*) AS n FROM memory_edges WHERE user_id=? "
            "GROUP BY source_id UNION ALL "
            "SELECT target_id AS id, COUNT(*) AS n FROM memory_edges WHERE user_id=? "
            "GROUP BY target_id",
            (int(user_id), int(user_id)),
        )
        degrees: dict[int, int] = {}
        for row in rows:
            degrees[int(row["id"])] = degrees.get(int(row["id"]), 0) + int(row["n"])
        return degrees

    async def count_memories(self, user_id: int, include_archived: bool = True) -> int:
        clause = "" if include_archived else " AND status NOT IN ('archived','superseded')"
        row = await self.fetchone(
            f"SELECT COUNT(*) AS n FROM memories WHERE user_id=?{clause}",
            (int(user_id),),
        )
        return int(row["n"]) if row else 0

    async def touch_memories(
        self, user_id: int, memory_ids: Iterable[int], ts: float | None = None
    ) -> None:
        ids = [int(item) for item in memory_ids if int(item)]
        if not ids:
            return
        now = time.time() if ts is None else float(ts)
        placeholders = ",".join("?" for _ in ids)
        await self.execute(
            f"UPDATE memories SET activation_count=activation_count+1, "
            f"last_activated_at=? WHERE user_id=? AND id IN ({placeholders})",
            (now, int(user_id), *ids),
        )

    async def archive_memories_matching(self, user_id: int, query: str) -> int:
        q = " ".join(str(query or "").split()).strip()
        if not q:
            return 0
        cur = await self.execute(
            "UPDATE memories SET status='archived', updated_at=? "
            "WHERE user_id=? AND status NOT IN ('archived','superseded') "
            "AND (title LIKE ? OR content LIKE ?)",
            (time.time(), int(user_id), f"%{q}%", f"%{q}%"),
        )
        return int(cur.rowcount or 0)

    async def search_memories_like(
        self, user_id: int, query: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        q = " ".join(str(query or "").split()).strip()
        if not q:
            return []
        rows = await self.fetchall(
            "SELECT * FROM memories WHERE user_id=? "
            "AND status NOT IN ('archived','superseded') "
            "AND (title LIKE ? OR content LIKE ?) "
            "ORDER BY importance DESC, strength DESC, updated_at DESC LIMIT ?",
            (int(user_id), f"%{q}%", f"%{q}%", max(1, int(limit))),
        )
        return rows

    async def get_memory_layout(self, user_id: int) -> dict[str, list[float]]:
        rows = await self.fetchall(
            "SELECT node_id, x, y, z FROM memory_layout WHERE user_id=?",
            (int(user_id),),
        )
        return {
            str(row["node_id"]): [float(row["x"]), float(row["y"]), float(row["z"])]
            for row in rows
        }

    async def save_memory_layout(
        self, user_id: int, node_id: str, x: float, y: float, z: float
    ) -> None:
        now = time.time()
        await self.execute(
            "INSERT INTO memory_layout(user_id,node_id,x,y,z,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,node_id) DO UPDATE SET "
            "x=excluded.x,y=excluded.y,z=excluded.z,updated_at=excluded.updated_at",
            (int(user_id), str(node_id), float(x), float(y), float(z), now),
        )

    # ---------------- prompt reviews ----------------

    async def add_prompt_review(
        self,
        user_id: int,
        *,
        role_id: int | None = None,
        status: str = "pending",
        base_notes: str = "",
        proposed_notes: str = "",
        module_title: str = "长期关系与相处",
        module_id: int | None = None,
        base_content: str = "",
        proposed_content: str = "",
        persona_title: str = "近期人设",
        base_persona: str = "",
        proposed_persona: str = "",
        changes: Iterable[Any] | None = None,
        evidence: Iterable[Any] | None = None,
        confidence: float = 0.0,
        model: str = "",
        error: str = "",
    ) -> int:
        cur = await self.execute(
            "INSERT INTO prompt_reviews"
            "(user_id,role_id,ts,status,base_notes,proposed_notes,module_title,"
            "module_id,base_content,proposed_content,persona_title,base_persona,"
            "proposed_persona,changes,evidence,confidence,model,error) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                int(user_id),
                int(role_id) if role_id else None,
                time.time(),
                str(status or "pending"),
                str(base_notes or ""),
                str(proposed_notes or ""),
                str(module_title or "长期关系与相处"),
                int(module_id) if module_id else None,
                str(base_content or ""),
                str(proposed_content or ""),
                str(persona_title or "近期人设"),
                str(base_persona or ""),
                str(proposed_persona or ""),
                json.dumps(list(changes or []), ensure_ascii=False),
                json.dumps(list(evidence or []), ensure_ascii=False),
                max(0.0, min(1.0, float(confidence))),
                str(model or ""),
                str(error or ""),
            ),
        )
        return int(cur.lastrowid or 0)

    async def list_prompt_reviews(
        self,
        user_id: int | None = None,
        *,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if user_id is not None:
            clauses.append("r.user_id=?")
            args.append(int(user_id))
        if status:
            clauses.append("r.status=?")
            args.append(str(status))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = await self.fetchall(
            "SELECT r.*, u.display_name, u.platform_id, u.persona_role_id "
            "FROM prompt_reviews r LEFT JOIN users u ON u.id=r.user_id"
            f"{where} ORDER BY r.ts DESC, r.id DESC LIMIT ?",
            (*args, max(1, int(limit))),
        )
        for row in rows:
            for key in ("changes", "evidence"):
                try:
                    row[key] = json.loads(str(row.get(key) or "[]"))
                except (TypeError, ValueError):
                    row[key] = []
        return rows

    async def get_prompt_review(self, review_id: int) -> dict[str, Any] | None:
        row = await self.fetchone(
            "SELECT * FROM prompt_reviews WHERE id=?", (int(review_id),)
        )
        if row is None:
            return None
        for key in ("changes", "evidence"):
            try:
                row[key] = json.loads(str(row.get(key) or "[]"))
            except (TypeError, ValueError):
                row[key] = []
        return row

    async def update_prompt_review_status(
        self, review_id: int, status: str, *, applied_at: float | None = None
    ) -> None:
        await self.execute(
            "UPDATE prompt_reviews SET status=?, applied_at=? WHERE id=?",
            (
                str(status),
                float(applied_at) if applied_at is not None else None,
                int(review_id),
            ),
        )

    # ---------------- local Claude bridge tasks ----------------

    async def add_agent_task(
        self,
        user_id: int,
        kind: str,
        title: str,
        goal: str,
        *,
        context: str = "",
        requires_approval: bool = False,
        priority: int = 3,
        meta: dict[str, Any] | None = None,
    ) -> int:
        now = time.time()
        status = "waiting_approval" if requires_approval else "pending"
        cur = await self.execute(
            "INSERT INTO agent_tasks"
            "(user_id,kind,title,goal,context,status,requires_approval,priority,"
            "created_at,meta) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                int(user_id),
                str(kind or "research"),
                str(title or "").strip()[:120],
                str(goal or "").strip()[:2000],
                str(context or "").strip()[:8000],
                status,
                1 if requires_approval else 0,
                max(1, min(5, int(priority))),
                now,
                json.dumps(meta or {}, ensure_ascii=False),
            ),
        )
        return int(cur.lastrowid or 0)

    async def list_agent_tasks(
        self,
        user_id: int | None = None,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if user_id is not None:
            clauses.append("t.user_id=?")
            args.append(int(user_id))
        if status:
            clauses.append("t.status=?")
            args.append(str(status))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = await self.fetchall(
            "SELECT t.*, u.display_name, u.platform_id "
            "FROM agent_tasks t LEFT JOIN users u ON u.id=t.user_id"
            f"{where} ORDER BY t.created_at DESC, t.id DESC LIMIT ?",
            (*args, max(1, int(limit))),
        )
        return rows

    async def get_agent_task(self, task_id: int) -> dict[str, Any] | None:
        return await self.fetchone(
            "SELECT * FROM agent_tasks WHERE id=?", (int(task_id),)
        )

    async def claim_agent_task(
        self, worker: str, kinds: Iterable[str] | None = None
    ) -> dict[str, Any] | None:
        """Atomically claim one pending, non-approval task."""
        kinds = [str(item) for item in (kinds or ("research", "learn")) if str(item)]
        conn = self._c()
        await conn.execute("BEGIN IMMEDIATE")
        try:
            clause = " AND kind IN (" + ",".join("?" for _ in kinds) + ")" if kinds else ""
            cur = await conn.execute(
                "SELECT * FROM agent_tasks WHERE status='pending' "
                "AND requires_approval=0" + clause +
                " ORDER BY priority DESC, created_at ASC LIMIT 1",
                tuple(kinds),
            )
            row = await cur.fetchone()
            if row is None:
                await conn.commit()
                return None
            task = dict(row)
            await conn.execute(
                "UPDATE agent_tasks SET status='running', worker=?, started_at=? "
                "WHERE id=? AND status='pending'",
                (str(worker), time.time(), int(task["id"])),
            )
            await conn.commit()
            return task
        except Exception:
            await conn.rollback()
            raise

    async def complete_agent_task(
        self,
        task_id: int,
        *,
        result: str = "",
        error: str = "",
        status: str = "done",
        meta: dict[str, Any] | None = None,
    ) -> None:
        existing = await self.get_agent_task(task_id)
        merged_meta = {}
        if existing:
            try:
                merged_meta = json.loads(str(existing.get("meta") or "{}"))
            except (TypeError, ValueError):
                merged_meta = {}
        if meta:
            merged_meta.update(meta)
        await self.execute(
            "UPDATE agent_tasks SET status=?, result=?, error=?, finished_at=?, meta=? "
            "WHERE id=?",
            (
                str(status),
                str(result or "")[:30000],
                str(error or "")[:2000],
                time.time(),
                json.dumps(merged_meta, ensure_ascii=False),
                int(task_id),
            ),
        )

    async def approve_agent_task(self, task_id: int) -> None:
        await self.execute(
            "UPDATE agent_tasks SET status='pending', requires_approval=0 "
            "WHERE id=? AND status='waiting_approval'",
            (int(task_id),),
        )

    async def cancel_agent_task(self, task_id: int) -> None:
        await self.execute(
            "UPDATE agent_tasks SET status='cancelled', finished_at=? "
            "WHERE id=? AND status IN ('pending','waiting_approval','running')",
            (time.time(), int(task_id)),
        )

    async def unseen_agent_results(
        self, user_id: int, limit: int = 3
    ) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM agent_tasks WHERE user_id=? AND status='done' "
            "AND seen_at IS NULL ORDER BY finished_at DESC, id DESC LIMIT ?",
            (int(user_id), max(1, int(limit))),
        )

    async def mark_agent_results_seen(
        self, user_id: int, task_ids: Iterable[int]
    ) -> None:
        ids = [int(item) for item in task_ids if int(item)]
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        await self.execute(
            f"UPDATE agent_tasks SET seen_at=? WHERE user_id=? AND id IN ({placeholders})",
            (time.time(), int(user_id), *ids),
        )

    async def count_agent_tasks_since(self, user_id: int, since: float) -> int:
        row = await self.fetchone(
            "SELECT COUNT(*) AS n FROM agent_tasks WHERE user_id=? AND created_at>=?",
            (int(user_id), float(since)),
        )
        return int(row["n"]) if row else 0

    # ---------------- knowledge notes ----------------

    @staticmethod
    def _knowledge_content(
        topic: str,
        title: str,
        summary: str,
        tags: str,
        category_name: str = "",
        thought: str = "",
    ) -> str:
        return " ".join(
            part
            for part in (category_name, topic, title, summary, thought, tags)
            if str(part).strip()
        )

    async def add_knowledge_note(
        self,
        user_id: int,
        *,
        topic: str,
        title: str,
        summary: str,
        source_url: str,
        tags: str = "",
        category_id: int | None = None,
        ts: float | None = None,
        share_global: bool = False,
        thought: str = "",
    ) -> int:
        # 用户笔记不分类；分类信息只以标签形式存在于全局知识库。
        content = self._knowledge_content(topic, title, summary, tags, thought=thought)
        note_ts = time.time() if ts is None else float(ts)
        cur = await self.execute(
            "INSERT INTO knowledge_notes(user_id,ts,topic,category_id,title,summary,"
            "thought,source_url,tags,content,active) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,1)",
            (
                int(user_id),
                note_ts,
                topic,
                None,
                title,
                summary,
                thought,
                source_url,
                tags,
                content,
            ),
        )
        note_id = int(cur.lastrowid or 0)
        if share_global:
            await self.execute(
                "INSERT OR IGNORE INTO knowledge_library"
                "(ts,topic,category_id,title,summary,thought,source_url,tags,content,"
                "source_user_id,source_note_id,active) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,1)",
                (
                    note_ts,
                    topic,
                    None,
                    title,
                    summary,
                    thought,
                    source_url,
                    tags,
                    content,
                    int(user_id),
                    note_id,
                ),
            )
        return note_id

    async def list_knowledge_categories(self) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM knowledge_categories ORDER BY position, id"
        )

    async def get_knowledge_category(
        self, category_id: int
    ) -> dict[str, Any] | None:
        return await self.fetchone(
            "SELECT * FROM knowledge_categories WHERE id=?",
            (int(category_id),),
        )

    async def create_knowledge_category(
        self, name: str, position: int | None = None
    ) -> dict[str, Any]:
        clean = " ".join(str(name or "").split()).strip()
        if not clean:
            raise ValueError("分类名不能为空")
        if len(clean) > 20:
            raise ValueError("分类名最多 20 字")
        if position is None:
            row = await self.fetchone(
                "SELECT COALESCE(MAX(position), -1) + 1 AS n FROM knowledge_categories"
            )
            position = int(row["n"] if row else 0)
        now = time.time()
        try:
            cur = await self.execute(
                "INSERT INTO knowledge_categories(name,position,created_at,updated_at) "
                "VALUES(?,?,?,?)",
                (clean, int(position), now, now),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("分类已存在") from exc
        created = await self.get_knowledge_category(int(cur.lastrowid or 0))
        assert created is not None
        return created

    async def update_knowledge_category(
        self, category_id: int, name: str
    ) -> dict[str, Any]:
        category = await self.get_knowledge_category(category_id)
        if category is None:
            raise KeyError("分类不存在")
        clean = " ".join(str(name or "").split()).strip()
        if not clean:
            raise ValueError("分类名不能为空")
        if len(clean) > 20:
            raise ValueError("分类名最多 20 字")
        try:
            await self.execute(
                "UPDATE knowledge_categories SET name=?, updated_at=? WHERE id=?",
                (clean, time.time(), int(category_id)),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("分类已存在") from exc
        updated = await self.get_knowledge_category(category_id)
        assert updated is not None
        return updated

    async def delete_knowledge_category(self, category_id: int) -> None:
        category = await self.get_knowledge_category(category_id)
        if category is None:
            raise KeyError("分类不存在")
        if category["name"] == "其他":
            raise ValueError("「其他」分类不能删除")
        other = await self.fetchone(
            "SELECT id FROM knowledge_categories WHERE name='其他' LIMIT 1"
        )
        if other is not None:
            await self.execute(
                "UPDATE knowledge_notes SET category_id=? WHERE category_id=?",
                (int(other["id"]), int(category_id)),
            )
            await self.execute(
                "UPDATE knowledge_library SET category_id=? WHERE category_id=?",
                (int(other["id"]), int(category_id)),
            )
        await self.execute(
            "DELETE FROM knowledge_categories WHERE id=?", (int(category_id),)
        )

    async def knowledge_note_exists(
        self, user_id: int, title: str, source_url: str
    ) -> bool:
        row = await self.fetchone(
            "SELECT id FROM knowledge_notes WHERE user_id=? AND active=1 "
            "AND title=? AND source_url=? LIMIT 1",
            (int(user_id), title, source_url),
        )
        return row is not None

    async def list_knowledge_notes(
        self,
        user_id: int,
        limit: int = 50,
        include_inactive: bool = False,
        category_id: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["" if include_inactive else "AND n.active=1 "]
        args: list[Any] = [int(user_id)]
        if category_id is not None:
            if int(category_id) < 0:
                clauses.append("AND n.category_id IS NULL ")
            else:
                clauses.append("AND n.category_id=? ")
                args.append(int(category_id))
        args.append(max(1, int(limit)))
        return await self.fetchall(
            "SELECT n.*, c.name AS category_name "
            "FROM knowledge_notes n "
            "LEFT JOIN knowledge_categories c ON c.id=n.category_id "
            f"WHERE n.user_id=? {''.join(clauses)}"
            "ORDER BY n.ts DESC, n.id DESC LIMIT ?",
            args,
        )

    async def recent_knowledge_notes(
        self, user_id: int, limit: int = 3
    ) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT n.*, c.name AS category_name "
            "FROM knowledge_notes n "
            "LEFT JOIN knowledge_categories c ON c.id=n.category_id "
            "WHERE n.user_id=? AND n.active=1 "
            "ORDER BY n.ts DESC, n.id DESC LIMIT ?",
            (int(user_id), max(1, int(limit))),
        )

    async def search_knowledge_notes(
        self, user_id: int, query: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return await self.recent_knowledge_notes(user_id, limit)
        limit = max(1, int(limit))
        fts_query = _fts_or_query(q)
        rows: list[dict[str, Any]] = []
        if fts_query is not None:
            try:
                rows = await self.fetchall(
                    "SELECT n.*, c.name AS category_name "
                    "FROM knowledge_notes_fts "
                    "JOIN knowledge_notes n ON n.id = knowledge_notes_fts.rowid "
                    "LEFT JOIN knowledge_categories c ON c.id=n.category_id "
                    "WHERE knowledge_notes_fts MATCH ? AND n.user_id=? AND n.active=1 "
                    "LIMIT ?",
                    (fts_query, int(user_id), min(200, limit * 8)),
                )
            except Exception:
                rows = []
        if not rows:
            clause, args = _like_or_clause(q, "content")
            if clause:
                rows = await self.fetchall(
                    f"SELECT * FROM knowledge_notes WHERE user_id=? AND active=1 "
                    f"AND ({clause}) ORDER BY ts DESC LIMIT ?",
                    (int(user_id), *args, min(200, limit * 8)),
                )
        rows.sort(
            key=lambda row: (
                _overlap(q, row.get("content") or ""),
                float(row.get("ts") or 0),
            ),
            reverse=True,
        )
        return rows[:limit]

    async def delete_knowledge_note(self, user_id: int, note_id: int) -> int:
        cur = await self.execute(
            "DELETE FROM knowledge_notes WHERE id=? AND user_id=?",
            (int(note_id), int(user_id)),
        )
        return int(cur.rowcount or 0)

    # ---------------- global knowledge library ----------------

    async def list_knowledge_library(
        self,
        query: str = "",
        category_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
        tag: str = "",
    ) -> dict[str, Any]:
        clauses = ["k.active=1"]
        args: list[Any] = []
        q = " ".join(str(query or "").split()).strip()
        if q:
            clauses.append(
                "(instr(lower(k.title), lower(?)) > 0 "
                "OR instr(lower(k.summary), lower(?)) > 0 "
                "OR instr(lower(k.tags), lower(?)) > 0)"
            )
            args.extend([q, q, q])
        if category_id is not None:
            clauses.append("k.category_id=?")
            args.append(int(category_id))
        clean_tag = " ".join(str(tag or "").split()).strip()
        if clean_tag:
            clauses.append(
                "instr(',' || lower(replace(replace(k.tags, '，', ','), '、', ',')) "
                "|| ',', ',' || lower(?) || ',') > 0"
            )
            args.append(clean_tag)
        where = " AND ".join(clauses)
        row = await self.fetchone(
            f"SELECT COUNT(*) AS n FROM knowledge_library k WHERE {where}",
            args,
        )
        total = int(row["n"]) if row else 0
        items = await self.fetchall(
            "SELECT k.*, c.name AS category_name "
            "FROM knowledge_library k "
            "LEFT JOIN knowledge_categories c ON c.id=k.category_id "
            f"WHERE {where} ORDER BY k.ts DESC, k.id DESC LIMIT ? OFFSET ?",
            (*args, max(1, int(limit)), max(0, int(offset))),
        )
        return {"items": items, "total": total}

    async def knowledge_library_tags(self) -> list[dict[str, Any]]:
        rows = await self.fetchall(
            "SELECT tags FROM knowledge_library WHERE active=1 AND tags<>''"
        )
        counts: dict[str, int] = {}
        for row in rows:
            seen: set[str] = set()
            for part in str(row.get("tags") or "").replace("，", ",").replace("、", ",").split(","):
                tag = " ".join(part.split()).strip()
                if not tag or tag in seen:
                    continue
                seen.add(tag)
                counts[tag] = counts.get(tag, 0) + 1
        return [
            {"name": name, "count": count}
            for name, count in sorted(
                counts.items(), key=lambda item: (-item[1], item[0])
            )
        ]

    async def get_knowledge_library_entry(
        self, entry_id: int
    ) -> dict[str, Any] | None:
        return await self.fetchone(
            "SELECT k.*, c.name AS category_name "
            "FROM knowledge_library k "
            "LEFT JOIN knowledge_categories c ON c.id=k.category_id "
            "WHERE k.id=?",
            (int(entry_id),),
        )

    async def delete_knowledge_library_entry(self, entry_id: int) -> int:
        cur = await self.execute(
            "DELETE FROM knowledge_library WHERE id=?", (int(entry_id),)
        )
        return int(cur.rowcount or 0)

    async def copy_library_to_user(
        self, user_id: int, entry_ids: list[int]
    ) -> int:
        added = 0
        for entry_id in entry_ids:
            entry = await self.get_knowledge_library_entry(int(entry_id))
            if entry is None:
                continue
            if await self.knowledge_note_exists(
                int(user_id),
                str(entry.get("title") or ""),
                str(entry.get("source_url") or ""),
            ):
                continue
            await self.execute(
                "INSERT INTO knowledge_notes(user_id,ts,topic,category_id,title,"
                "summary,thought,source_url,tags,content,active) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,1)",
                (
                    int(user_id),
                    float(entry.get("ts") or time.time()),
                    str(entry.get("topic") or ""),
                    None,
                    str(entry.get("title") or ""),
                    str(entry.get("summary") or ""),
                    str(entry.get("thought") or ""),
                    str(entry.get("source_url") or ""),
                    str(entry.get("tags") or ""),
                    str(entry.get("content") or ""),
                ),
            )
            added += 1
        return added

    # ---------------- token usage ----------------

    async def record_token_usage(
        self,
        user_id: int,
        *,
        source: str = "",
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        ts: float | None = None,
    ) -> None:
        await self.execute(
            "INSERT INTO token_usage(user_id,ts,source,model,prompt_tokens,"
            "completion_tokens,total_tokens) VALUES(?,?,?,?,?,?,?)",
            (
                int(user_id),
                time.time() if ts is None else float(ts),
                str(source or ""),
                str(model or ""),
                int(prompt_tokens),
                int(completion_tokens),
                int(total_tokens),
            ),
        )

    async def token_usage_summary(
        self, user_id: int | None = None, since_ts: float = 0
    ) -> dict[str, int]:
        where = ["ts >= ?"]
        args: list[Any] = [float(since_ts)]
        if user_id is not None:
            where.append("user_id=?")
            args.append(int(user_id))
        row = await self.fetchone(
            "SELECT COALESCE(SUM(prompt_tokens),0) AS prompt, "
            "COALESCE(SUM(completion_tokens),0) AS completion, "
            "COALESCE(SUM(total_tokens),0) AS total, COUNT(*) AS calls "
            "FROM token_usage WHERE " + " AND ".join(where),
            args,
        )
        return {
            "prompt_tokens": int(row["prompt"]) if row else 0,
            "completion_tokens": int(row["completion"]) if row else 0,
            "total_tokens": int(row["total"]) if row else 0,
            "calls": int(row["calls"]) if row else 0,
        }

    async def token_usage_daily(
        self, user_id: int | None = None, since_ts: float = 0
    ) -> list[dict[str, Any]]:
        where = ["ts >= ?"]
        args: list[Any] = [float(since_ts)]
        if user_id is not None:
            where.append("user_id=?")
            args.append(int(user_id))
        return await self.fetchall(
            "SELECT date(ts,'unixepoch','localtime') AS day, "
            "COALESCE(SUM(prompt_tokens),0) AS prompt_tokens, "
            "COALESCE(SUM(completion_tokens),0) AS completion_tokens, "
            "COALESCE(SUM(total_tokens),0) AS total_tokens, COUNT(*) AS calls "
            "FROM token_usage WHERE " + " AND ".join(where) +
            " GROUP BY day ORDER BY day DESC",
            args,
        )

    async def token_usage_by_user(self, since_ts: float = 0) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT user_id, COALESCE(SUM(prompt_tokens),0) AS prompt_tokens, "
            "COALESCE(SUM(completion_tokens),0) AS completion_tokens, "
            "COALESCE(SUM(total_tokens),0) AS total_tokens, COUNT(*) AS calls "
            "FROM token_usage WHERE ts >= ? GROUP BY user_id",
            (float(since_ts),),
        )

    # ---------------- topics ----------------

    async def upsert_topic(
        self,
        user_id: int,
        name: str,
        *,
        status: str = "open",
        importance: int = 3,
        last_mentioned: float | None = None,
        next_check_at: float | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        await self.execute(
            "INSERT INTO topics(user_id,name,status,importance,last_mentioned,next_check_at,meta) "
            "VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id,name) DO UPDATE SET "
            "status=excluded.status, importance=excluded.importance, "
            "last_mentioned=COALESCE(excluded.last_mentioned, topics.last_mentioned), "
            "next_check_at=excluded.next_check_at, meta=excluded.meta",
            (
                int(user_id),
                name,
                status,
                importance,
                time.time() if last_mentioned is None else float(last_mentioned),
                next_check_at,
                json.dumps(meta or {}, ensure_ascii=False),
            ),
        )

    async def get_topic(self, user_id: int, name: str) -> dict[str, Any] | None:
        return await self.fetchone(
            "SELECT * FROM topics WHERE user_id=? AND name=?", (int(user_id), name)
        )

    async def list_topics(
        self, user_id: int, statuses: Iterable[str] | None = None
    ) -> list[dict[str, Any]]:
        if statuses is None:
            return await self.fetchall(
                "SELECT * FROM topics WHERE user_id=? "
                "ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'waiting' THEN 1 ELSE 2 END, "
                "importance DESC, last_mentioned DESC",
                (int(user_id),),
            )
        values = tuple(statuses)
        if not values:
            return []
        placeholders = ",".join("?" for _ in values)
        return await self.fetchall(
            f"SELECT * FROM topics WHERE user_id=? AND status IN ({placeholders}) "
            "ORDER BY importance DESC, last_mentioned DESC",
            (int(user_id), *values),
        )

    async def close_topics_matching(self, user_id: int, query: str) -> int:
        q = (query or "").strip()
        if not q:
            return 0
        cur = await self.execute(
            "UPDATE topics SET status='closed', next_check_at=NULL "
            "WHERE user_id=? AND name LIKE ?",
            (int(user_id), f"%{q}%"),
        )
        return int(cur.rowcount or 0)

    async def delete_topic(self, user_id: int, name: str) -> int:
        cursor = await self.execute(
            "DELETE FROM topics WHERE user_id=? AND name=?",
            (int(user_id), name),
        )
        return int(cursor.rowcount or 0)

    # ---------------- tags ----------------

    async def upsert_tag(
        self,
        user_id: int,
        tag: str,
        value: str,
        *,
        confidence: float = 0.5,
        evidence: str = "",
        source: str = "model",
    ) -> None:
        await self.execute(
            "INSERT INTO tags(user_id,tag,value,confidence,evidence,source,updated_at) "
            "VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id,tag) DO UPDATE SET value=excluded.value, "
            "confidence=excluded.confidence, evidence=excluded.evidence, "
            "source=excluded.source, updated_at=excluded.updated_at",
            (
                int(user_id),
                tag,
                value,
                confidence,
                evidence,
                source,
                time.time(),
            ),
        )

    async def list_tags(self, user_id: int) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM tags WHERE user_id=? ORDER BY confidence DESC, updated_at DESC",
            (int(user_id),),
        )

    async def delete_tag(self, user_id: int, tag: str) -> int:
        cursor = await self.execute(
            "DELETE FROM tags WHERE user_id=? AND tag=?",
            (int(user_id), tag),
        )
        return int(cursor.rowcount or 0)

    # ---------------- state / stats ----------------

    async def set_state(self, user_id: int, key: str, value: Any) -> None:
        await self.execute(
            "INSERT INTO state(user_id,key,value,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (int(user_id), key, json.dumps(value, ensure_ascii=False), time.time()),
        )

    async def get_state(
        self, user_id: int, key: str, default: Any = None
    ) -> Any:
        row = await self.fetchone(
            "SELECT value FROM state WHERE user_id=? AND key=?", (int(user_id), key)
        )
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return default

    async def set_stat(self, user_id: int, key: str, value: Any) -> None:
        await self.execute(
            "INSERT INTO stats(user_id,key,value,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (int(user_id), key, json.dumps(value, ensure_ascii=False), time.time()),
        )

    async def get_stat(
        self, user_id: int, key: str, default: Any = None
    ) -> Any:
        row = await self.fetchone(
            "SELECT value FROM stats WHERE user_id=? AND key=?", (int(user_id), key)
        )
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return default

    # ---------------- character / behavior ledger ----------------

    async def add_character_event(
        self,
        user_id: int,
        kind: str,
        *,
        source: str = "",
        summary: str = "",
        meta: dict[str, Any] | None = None,
        ts: float | None = None,
        level: int = 1,
    ) -> int:
        try:
            level_value = max(0, min(2, int(level)))
        except (TypeError, ValueError):
            level_value = 1
        cur = await self.execute(
            "INSERT INTO character_events"
            "(user_id,ts,kind,source,summary,meta,level) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                int(user_id),
                time.time() if ts is None else float(ts),
                str(kind or "")[:40],
                str(source or "")[:40],
                str(summary or "")[:500],
                json.dumps(meta or {}, ensure_ascii=False),
                level_value,
            ),
        )
        return int(cur.lastrowid or 0)

    async def list_character_events(
        self,
        user_id: int,
        *,
        limit: int = 100,
        kind: str = "",
        since: float | None = None,
        min_level: int = 0,
        before_ts: float | None = None,
        before_id: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id=?"]
        args: list[Any] = [int(user_id)]
        if kind:
            clauses.append("kind=?")
            args.append(str(kind))
        if since is not None:
            clauses.append("ts>=?")
            args.append(float(since))
        if before_ts is not None:
            if before_id is not None:
                clauses.append("(ts<? OR (ts=? AND id<?))")
                args.extend([float(before_ts), float(before_ts), int(before_id)])
            else:
                clauses.append("ts<?")
                args.append(float(before_ts))
        try:
            level_floor = max(0, min(2, int(min_level)))
        except (TypeError, ValueError):
            level_floor = 0
        if level_floor:
            clauses.append("level>=?")
            args.append(level_floor)
        args.append(max(1, min(500, int(limit))))
        rows = await self.fetchall(
            "SELECT * FROM character_events WHERE "
            + " AND ".join(clauses)
            + " ORDER BY ts DESC, id DESC LIMIT ?",
            args,
        )
        for row in rows:
            try:
                row["meta"] = json.loads(str(row.get("meta") or "{}"))
            except (TypeError, ValueError):
                row["meta"] = {}
        return rows

    async def character_event_counts(
        self, user_id: int, *, since: float = 0
    ) -> dict[str, int]:
        rows = await self.fetchall(
            "SELECT kind, COUNT(*) AS n FROM character_events "
            "WHERE user_id=? AND ts>=? GROUP BY kind",
            (int(user_id), float(since)),
        )
        counts = {str(row["kind"]): int(row["n"]) for row in rows}
        # 现在只记录 proactive_sent；为保留 MBTI 的「主动开口」维度，
        # 统计时把它等价映射过去。旧数据可能两种都有，取较大值避免重复计数。
        active = counts.get("主动开口", 0)
        proactive = counts.get("proactive_sent", 0)
        if active or proactive:
            counts["主动开口"] = max(active, proactive)
        return counts

    async def prune_character_events(
        self, *, before: float, user_id: int | None = None
    ) -> int:
        if user_id is None:
            cur = await self.execute(
                "DELETE FROM character_events WHERE ts<?", (float(before),)
            )
        else:
            cur = await self.execute(
                "DELETE FROM character_events WHERE user_id=? AND ts<?",
                (int(user_id), float(before)),
            )
        return int(cur.rowcount or 0)

    # ---------------- scheduled thoughts ----------------

    async def schedule_thought(
        self,
        user_id: int,
        due_at: float,
        reason: str,
        *,
        topic: str = "",
    ) -> int:
        now = time.time()
        cur = await self.execute(
            "INSERT INTO scheduled_thoughts(user_id,due_at,reason,topic,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (int(user_id), float(due_at), reason.strip() or "主动想想", topic, "pending", now, now),
        )
        return int(cur.lastrowid or 0)

    async def upsert_thought_for_topic(
        self,
        user_id: int,
        due_at: float,
        reason: str,
        topic: str,
    ) -> int:
        """Avoid duplicate pending checks for the same topic."""
        if topic:
            row = await self.fetchone(
                "SELECT id FROM scheduled_thoughts WHERE user_id=? AND status='pending' "
                "AND topic=? ORDER BY id DESC LIMIT 1",
                (int(user_id), topic),
            )
            if row is not None:
                await self.execute(
                    "UPDATE scheduled_thoughts SET due_at=?, reason=?, updated_at=? WHERE id=?",
                    (float(due_at), reason.strip() or "主动想想", time.time(), int(row["id"])),
                )
                return int(row["id"])
        return await self.schedule_thought(
            user_id, due_at, reason, topic=topic
        )

    async def due_thoughts(
        self, user_id: int, now: float, limit: int = 5
    ) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM scheduled_thoughts WHERE user_id=? AND status='pending' "
            "AND due_at <= ? ORDER BY due_at ASC LIMIT ?",
            (int(user_id), float(now), max(1, limit)),
        )

    async def list_pending_thoughts(
        self, user_id: int, limit: int = 20
    ) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM scheduled_thoughts WHERE user_id=? AND status='pending' "
            "ORDER BY due_at ASC LIMIT ?",
            (int(user_id), max(1, limit)),
        )

    async def mark_thought(self, thought_id: int, status: str) -> None:
        await self.execute(
            "UPDATE scheduled_thoughts SET status=?, updated_at=? WHERE id=?",
            (status, time.time(), int(thought_id)),
        )

    async def list_thoughts(
        self, user_id: int, limit: int = 50
    ) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM scheduled_thoughts WHERE user_id=? "
            "ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'processing' THEN 1 ELSE 2 END, "
            "due_at ASC LIMIT ?",
            (int(user_id), max(1, limit)),
        )

    async def update_thought(
        self,
        user_id: int,
        thought_id: int,
        *,
        due_at: float | None = None,
        reason: str | None = None,
        topic: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any] | None:
        updates: dict[str, Any] = {}
        if due_at is not None:
            updates["due_at"] = float(due_at)
        if reason is not None:
            updates["reason"] = str(reason)
        if topic is not None:
            updates["topic"] = str(topic)
        if status is not None:
            updates["status"] = str(status)
        if updates:
            updates["updated_at"] = time.time()
            assignments = ",".join(f"{key}=?" for key in updates)
            await self.execute(
                f"UPDATE scheduled_thoughts SET {assignments} WHERE id=? AND user_id=?",
                (*updates.values(), int(thought_id), int(user_id)),
            )
        return await self.fetchone(
            "SELECT * FROM scheduled_thoughts WHERE id=? AND user_id=?",
            (int(thought_id), int(user_id)),
        )

    async def delete_thought(self, user_id: int, thought_id: int) -> int:
        cursor = await self.execute(
            "DELETE FROM scheduled_thoughts WHERE id=? AND user_id=?",
            (int(thought_id), int(user_id)),
        )
        return int(cursor.rowcount or 0)

    async def count_pending_thoughts(self, user_id: int) -> int:
        row = await self.fetchone(
            "SELECT COUNT(*) AS n FROM scheduled_thoughts WHERE user_id=? AND status='pending'",
            (int(user_id),),
        )
        return int(row["n"]) if row else 0

    async def count_all_pending_thoughts(self) -> int:
        row = await self.fetchone(
            "SELECT COUNT(*) AS n FROM scheduled_thoughts WHERE status='pending'"
        )
        return int(row["n"]) if row else 0

    async def cancel_thoughts_for_topic(self, user_id: int, topic: str) -> int:
        cur = await self.execute(
            "UPDATE scheduled_thoughts SET status='cancelled', updated_at=? "
            "WHERE user_id=? AND status='pending' AND topic=?",
            (time.time(), int(user_id), topic),
        )
        return int(cur.rowcount or 0)

    async def cancel_thoughts_matching(self, user_id: int, query: str) -> int:
        q = (query or "").strip()
        if not q:
            return 0
        cur = await self.execute(
            "UPDATE scheduled_thoughts SET status='cancelled', updated_at=? "
            "WHERE user_id=? AND status='pending' AND (topic LIKE ? OR reason LIKE ?)",
            (time.time(), int(user_id), f"%{q}%", f"%{q}%"),
        )
        return int(cur.rowcount or 0)

    async def reset_processing_thoughts(self) -> None:
        await self.execute(
            "UPDATE scheduled_thoughts SET status='pending', updated_at=? WHERE status='processing'",
            (time.time(),),
        )

    # ---------------- decisions ----------------

    async def log_decision(
        self,
        user_id: int,
        trigger: str,
        summary: str,
        decision: dict[str, Any] | list[Any] | str,
        *,
        model: str = "",
        reasoning: str = "",
    ) -> None:
        payload = decision if isinstance(decision, str) else json.dumps(decision, ensure_ascii=False)
        await self.execute(
            "INSERT INTO decisions(user_id,ts,trigger,summary,decision,model,reasoning) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                int(user_id),
                time.time(),
                trigger,
                summary[:500],
                payload[:8000],
                model,
                str(reasoning or "")[:6000],
            ),
        )

    async def recent_decisions(self, user_id: int, limit: int = 20) -> list[dict[str, Any]]:
        return await self.fetchall(
            "SELECT * FROM decisions WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (int(user_id), max(1, limit)),
        )
