#!/usr/bin/env python3
"""从原始 QQ 聊天归档重建 Raindrops 的记忆。

归档是 WEFLOW 导出的 HTML：消息在 ``window.WEFLOW_DATA`` 数组里，
正文是 HTML；图片/语音/视频分别引用 zip 内的 images/voices/videos。
脚本分三个阶段，全部可重跑：

1. media：对唯一图片做视觉描述、语音做 ASR、视频做抽帧 + 音轨 ASR，结果写缓存；
2. import：把消息渲染成带时间/角色/媒体占位符的文本，批量写 messages；
3. extract：按活跃日分块调用记忆抽取，重建 memories/关键词/证据链。

默认只写 staging 数据库，不动生产库。确认质量后再用 --swap 方案替换。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import collections
import dataclasses
import hashlib
import html
import json
import logging
import mimetypes
import os
import posixpath
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# conda 环境的 ffmpeg/ffprobe 在 Library/bin；直接运行脚本时也要能找到。
_env_root = Path(sys.executable).resolve().parent
for _sub in ("Library/bin", "Scripts"):
    _dir = str(_env_root / _sub)
    if Path(_dir).is_dir() and _dir not in os.environ.get("PATH", ""):
        os.environ["PATH"] = _dir + os.pathsep + os.environ.get("PATH", "")

from raindrops.asr import SiliconFlowASR  # noqa: E402
from raindrops.config import Settings  # noqa: E402
from raindrops.db import Database  # noqa: E402
from raindrops.llm import build_llm  # noqa: E402
from raindrops.media import (  # noqa: E402
    clean_description,
    describe_image,
    describe_video,
    image_part_for_path,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

LOG = logging.getLogger("rebuild")
WEFLOW_RE = re.compile(
    r"window\.WEFLOW_DATA\s*=\s*(\[.*?\])\s*;?\s*</script>", re.S
)
ATTR_RE = re.compile(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*"([^"]*)"')
IMG_RE = re.compile(r"<img\b[^>]*>", re.I)
AUDIO_RE = re.compile(r"<audio\b[^>]*>", re.I)
VIDEO_RE = re.compile(r"<video\b[^>]*>", re.I)
EMOJI_PROMPT = "这是一个聊天表情包，用不超过12个字说明它表达的情绪或动作。只输出这句话。"


def _attrs(tag: str) -> dict[str, str]:
    return {key.lower(): value for key, value in ATTR_RE.findall(tag)}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:24]


def _norm_zip_name(name: str) -> str:
    return name.replace("\\", "/")


class ArchiveReader:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.zip = zipfile.ZipFile(self.path)
        self.info = next(
            info
            for info in self.zip.infolist()
            if info.filename.lower().endswith((".html", ".htm"))
        )
        self.html_name = _norm_zip_name(self.info.filename)
        self.base = posixpath.dirname(self.html_name)
        text = self.zip.read(self.info).decode("utf-8", errors="replace")
        match = WEFLOW_RE.search(text)
        if not match:
            raise SystemExit("归档里找不到 window.WEFLOW_DATA")
        self.messages = json.loads(match.group(1))
        self.names = {_norm_zip_name(name): name for name in self.zip.namelist()}

    def close(self) -> None:
        self.zip.close()

    def resolve(self, src: str) -> tuple[str, bytes, str] | None:
        src = html.unescape(str(src or "").strip())
        if not src:
            return None
        if src.startswith("data:"):
            header, _, payload = src.partition(",")
            if not payload:
                return None
            mime = header[5:].split(";", 1)[0] or "application/octet-stream"
            suffix = mimetypes.guess_extension(mime) or ".bin"
            key = "data:" + hashlib.sha256(src.encode("utf-8")).hexdigest()[:24]
            try:
                return key, base64.b64decode(payload), suffix
            except (ValueError, base64.binascii.Error):
                return None
        parsed = urllib.parse.urlparse(src)
        if parsed.scheme and parsed.scheme not in {"file", ""}:
            return None
        raw_path = urllib.parse.unquote(parsed.path or src)
        candidate = posixpath.normpath(posixpath.join(self.base, raw_path.lstrip("/")))
        actual = self.names.get(candidate)
        if actual is None:
            # 有些导出用绝对路径，按文件名在归档里找唯一匹配。
            basename = posixpath.basename(candidate)
            matches = [name for name in self.names if posixpath.basename(name) == basename]
            if len(matches) != 1:
                return None
            candidate = matches[0]
            actual = self.names[candidate]
        try:
            data = self.zip.read(actual)
        except (KeyError, OSError):
            return None
        suffix = Path(candidate).suffix or ".bin"
        return "rel:" + candidate, data, suffix


class MediaCache:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = asyncio.Lock()
        self.items: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.items = raw
            except (OSError, ValueError):
                self.items = {}

    def get(self, key: str) -> dict[str, Any] | None:
        item = self.items.get(key)
        if item and item.get("status") == "ok":
            return item
        return None

    async def put(self, key: str, item: dict[str, Any]) -> None:
        async with self.lock:
            self.items[key] = item

    async def save(self) -> None:
        async with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            payload = json.dumps(self.items, ensure_ascii=False, indent=2)
            tmp.write_text(payload, encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)


def media_key(src: str, base: str = "") -> str | None:
    src = html.unescape(str(src or "").strip())
    if not src:
        return None
    if src.startswith("data:"):
        return "data:" + hashlib.sha256(src.encode("utf-8")).hexdigest()[:24]
    parsed = urllib.parse.urlparse(src)
    if parsed.scheme and parsed.scheme not in {"file", ""}:
        return None
    raw_path = urllib.parse.unquote(parsed.path or src)
    candidate = posixpath.normpath(posixpath.join(base, raw_path.lstrip("/")))
    return "rel:" + candidate


def ref_key_and_tag(tag: str, kind: str, base: str = "") -> tuple[str, str] | None:
    attrs = _attrs(tag)
    src = attrs.get("data-full") if kind == "image" and attrs.get("data-full") else attrs.get("src")
    if not src:
        return None
    key = media_key(src, base)
    return (key, kind) if key else None


def collect_refs(messages: list[dict[str, Any]], base: str = "") -> dict[str, dict[str, str]]:
    refs: dict[str, dict[str, str]] = {}
    for item in messages:
        content = str(item.get("b") or "")
        for tag in IMG_RE.findall(content):
            cls = _attrs(tag).get("class", "")
            kind = "emoji" if "emoji" in cls.lower() else "image"
            found = ref_key_and_tag(tag, kind, base)
            if found:
                refs.setdefault(found[0], {"kind": kind, "src": _attrs(tag).get("data-full") or _attrs(tag).get("src", "")})
        for tag in AUDIO_RE.findall(content):
            found = ref_key_and_tag(tag, "voice", base)
            if found:
                refs.setdefault(found[0], {"kind": "voice", "src": _attrs(tag).get("src", "")})
        for tag in VIDEO_RE.findall(content):
            found = ref_key_and_tag(tag, "video", base)
            if found:
                refs.setdefault(found[0], {"kind": "video", "src": _attrs(tag).get("src", "")})
    return refs


async def _retry(factory, label: str, attempts: int = 3):
    last: Exception | None = None
    for index in range(attempts):
        try:
            return await factory()
        except Exception as exc:  # noqa: BLE001
            last = exc
            if index + 1 < attempts:
                await asyncio.sleep(2.0 * (index + 1))
    raise last  # type: ignore[misc]


class MediaProcessor:
    def __init__(
        self,
        archive: ArchiveReader,
        cache: MediaCache,
        settings: Settings,
        *,
        workers: int = 4,
    ):
        self.archive = archive
        self.cache = cache
        self.settings = settings
        self.workers = max(1, int(workers))
        self.vision = build_llm(
            dataclasses.replace(settings, deepseek_model=settings.vision_model)
        )
        self.asr = SiliconFlowASR(settings)
        self.tempdir = Path(tempfile.mkdtemp(prefix="raindrops-archive-"))
        self.done = 0
        self.failed = 0
        self.total = 0

    def close(self) -> None:
        shutil.rmtree(self.tempdir, ignore_errors=True)

    async def _image_text(self, data: bytes, suffix: str, kind: str) -> str:
        path = self.tempdir / f"{_sha(data)}{suffix or '.img'}"
        path.write_bytes(data)
        target = path
        if suffix.lower() in {".gif", ".webp"} or len(data) > 9 * 1024 * 1024:
            converted = self.tempdir / f"{_sha(data)}.jpg"
            proc = await asyncio.to_thread(
                subprocess.run,
                [
                    self.settings.ffmpeg_path,
                    "-y",
                    "-i",
                    str(path),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale='min(1600,iw)':-2",
                    str(converted),
                ],
                capture_output=True,
                timeout=120,
            )
            if proc.returncode == 0 and converted.exists():
                target = converted
        part = image_part_for_path(target)
        if part is None:
            return ""
        prompt = EMOJI_PROMPT if kind == "emoji" else (
            "用一句简短的中文描述这张图片的内容：画面里是谁/什么、在做什么、能看清的细节。"
            "只输出这一句话，不要引号，不要解释。"
        )
        response = await self.vision.chat(
            [{"role": "user", "content": [{"type": "text", "text": prompt}, part]}],
            temperature=0.2,
        )
        return clean_description(response.content)

    async def _voice_text(self, data: bytes, suffix: str) -> str:
        path = self.tempdir / f"{_sha(data)}{suffix or '.wav'}"
        path.write_bytes(data)
        return await self.asr.transcribe(path)

    async def _video_text(self, data: bytes, suffix: str) -> dict[str, str]:
        path = self.tempdir / f"{_sha(data)}{suffix or '.mp4'}"
        path.write_bytes(data)
        duration = None
        try:
            probe = await asyncio.to_thread(
                subprocess.run,
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if probe.returncode == 0:
                duration = float(probe.stdout.strip() or 0) or None
        except (OSError, ValueError, subprocess.SubprocessError):
            duration = None
        audio_path = self.tempdir / f"{_sha(data)}.wav"
        transcript = ""
        proc = await asyncio.to_thread(
            subprocess.run,
            [
                self.settings.ffmpeg_path,
                "-y",
                "-i",
                str(path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                str(audio_path),
            ],
            capture_output=True,
            timeout=180,
        )
        if proc.returncode == 0 and audio_path.exists() and audio_path.stat().st_size > 1000:
            try:
                transcript = await self.asr.transcribe(audio_path)
            except Exception:  # noqa: BLE001 - video audio is best effort
                transcript = ""
        frames: list[Path] = []
        if duration:
            for ratio in (0.1, 0.5, 0.9):
                frame = self.tempdir / f"{_sha(data)}-{int(ratio * 100)}.jpg"
                proc = await asyncio.to_thread(
                    subprocess.run,
                    [
                        self.settings.ffmpeg_path,
                        "-y",
                        "-ss",
                        f"{max(0.0, duration * ratio):.2f}",
                        "-i",
                        str(path),
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale='min(1280,iw)':-2",
                        str(frame),
                    ],
                    capture_output=True,
                    timeout=120,
                )
                if proc.returncode == 0 and frame.exists():
                    frames.append(frame)
        description = ""
        try:
            description = await describe_video(
                self.vision, frames, transcript=transcript, duration=duration
            )
        except Exception:  # noqa: BLE001
            description = ""
        return {"description": description, "transcript": transcript}

    async def _process_one(self, key: str, ref: dict[str, str]) -> None:
        if self.cache.get(key):
            self.done += 1
            return
        resolved = self.archive.resolve(ref.get("src") or key)
        if resolved is None:
            await self.cache.put(
                key, {"kind": ref["kind"], "status": "error", "text": "", "error": "resolve"}
            )
            self.failed += 1
            return
        resolved_key, data, suffix = resolved
        try:
            if ref["kind"] in {"image", "emoji"}:
                text = await _retry(
                    lambda: self._image_text(data, suffix, ref["kind"]),
                    f"image {key[:12]}",
                )
                item = {"kind": ref["kind"], "status": "ok", "text": text}
            elif ref["kind"] == "voice":
                text = await _retry(
                    lambda: self._voice_text(data, suffix),
                    f"voice {key[:12]}",
                )
                item = {"kind": "voice", "status": "ok", "text": text}
            else:
                payload = await _retry(
                    lambda: self._video_text(data, suffix),
                    f"video {key[:12]}",
                )
                item = {"kind": "video", "status": "ok", **payload}
        except Exception as exc:  # noqa: BLE001
            LOG.warning("媒体处理失败 %s：%s", key[:16], exc)
            item = {"kind": ref["kind"], "status": "error", "text": "", "error": str(exc)[:200]}
            self.failed += 1
        await self.cache.put(key, item)
        self.done += 1
        if self.done % 10 == 0:
            await self.cache.save()
        if self.done % 20 == 0:
            print(f"media {self.done}/{self.total} failed={self.failed}", flush=True)

    async def run(self, refs: dict[str, dict[str, str]]) -> None:
        self.total = len(refs)
        sem = asyncio.Semaphore(self.workers)

        async def worker(key: str, ref: dict[str, str]) -> None:
            async with sem:
                await self._process_one(key, ref)

        await asyncio.gather(*(worker(key, ref) for key, ref in refs.items()))
        await self.cache.save()


def _media_text(cache: MediaCache, key: str, kind: str) -> str:
    item = cache.items.get(key) or {}
    if item.get("status") != "ok":
        return ""
    if kind == "video":
        return str(item.get("description") or "")
    return str(item.get("text") or "")


def render_content(content: str, cache: MediaCache, base: str = "") -> str:
    text = str(content or "")

    def image_repl(match: re.Match[str]) -> str:
        tag = match.group(0)
        cls = _attrs(tag).get("class", "")
        kind = "emoji" if "emoji" in cls.lower() else "image"
        found = ref_key_and_tag(tag, kind, base)
        desc = _media_text(cache, found[0], kind) if found else ""
        if kind == "emoji":
            return f"[表情:{desc}]" if desc else "[表情]"
        return f"[图片:{desc}]" if desc else "[图片]"

    def audio_repl(match: re.Match[str]) -> str:
        found = ref_key_and_tag(match.group(0), "voice", base)
        desc = _media_text(cache, found[0], "voice") if found else ""
        return f"[语音:{desc}]" if desc else "[语音]"

    def video_repl(match: re.Match[str]) -> str:
        found = ref_key_and_tag(match.group(0), "video", base)
        item = cache.items.get(found[0], {}) if found else {}
        desc = str(item.get("description") or "")
        transcript = str(item.get("transcript") or "")
        if transcript and transcript not in desc:
            desc = (desc + "；语音：" + transcript).strip("；")
        return f"[视频:{desc}]" if desc else "[视频]"

    text = IMG_RE.sub(image_repl, text)
    text = AUDIO_RE.sub(audio_repl, text)
    text = VIDEO_RE.sub(video_repl, text)
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(div|p|li|tr)>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _archive_days(messages: list[dict[str, Any]], tz, limit_days: int | None):
    days: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_day = ""
    for item in messages:
        ts = item.get("t")
        if not isinstance(ts, (int, float)):
            continue
        day = datetime.fromtimestamp(float(ts), tz).strftime("%Y-%m-%d")
        if current_day and day != current_day:
            days.append(current)
            current = []
            if limit_days and len(days) >= limit_days:
                return days
        current_day = day
        current.append(item)
    if current:
        days.append(current)
    return days[:limit_days] if limit_days else days


def build_rows(
    messages: list[dict[str, Any]],
    cache: MediaCache,
    *,
    tz,
    self_role: str,
    limit_days: int | None = None,
    base: str = "",
) -> tuple[list[tuple[Any, ...]], list[dict[str, Any]]]:
    rows: list[tuple[Any, ...]] = []
    kept: list[dict[str, Any]] = []
    other_role = "assistant" if self_role == "user" else "user"
    for item in messages:
        ts = item.get("t")
        if not isinstance(ts, (int, float)):
            continue
        text = render_content(str(item.get("b") or ""), cache, base)
        if not text:
            continue
        role = self_role if int(item.get("s") or 0) == 1 else other_role
        source_id = f"archive:{int(item.get('i') or len(rows))}"
        meta = {"archive": "高雨潇聊天归档", "archive_id": item.get("i")}
        rows.append(
            (
                1,
                float(ts),
                role,
                text,
                "archive",
                source_id,
                json.dumps(meta, ensure_ascii=False),
            )
        )
        kept.append({"id": source_id, "ts": float(ts), "role": role, "text": text})
    return rows, kept


async def import_rows(db: Database, rows: list[tuple[Any, ...]], *, reset: bool) -> int:
    if reset:
        await db.execute(
            "DELETE FROM messages WHERE user_id=? AND channel='archive'", (1,)
        )
    before = await db.fetchone(
        "SELECT COUNT(*) AS n FROM messages WHERE user_id=? AND channel='archive'", (1,)
    )
    async with db.transaction() as conn:
        await conn.executemany(
            "INSERT OR IGNORE INTO messages"
            "(user_id,ts,role,text,channel,source_id,meta) VALUES(?,?,?,?,?,?,?)",
            rows,
        )
    after = await db.fetchone(
        "SELECT COUNT(*) AS n FROM messages WHERE user_id=? AND channel='archive'", (1,)
    )
    return int(after["n"] if after else 0) - int(before["n"] if before else 0)


async def backup_and_clear_memories(db: Database, user_id: int) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = ROOT / "private" / "backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    path = backup_dir / f"memories-pre-rebuild-{stamp}.json"
    payload: dict[str, list[dict[str, Any]]] = {}
    for table in (
        "memories",
        "memory_keywords",
        "memory_keyword_links",
        "memory_edges",
        "memory_evidence",
        "memory_versions",
    ):
        payload[table] = await db.fetchall(
            f"SELECT * FROM {table} WHERE user_id=?", (int(user_id),)
        )
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    await db.execute(
        "DELETE FROM memories_fts WHERE memory_id IN "
        "(SELECT id FROM memories WHERE user_id=?)",
        (int(user_id),),
    )
    for table in (
        "memory_keyword_links",
        "memory_edges",
        "memory_evidence",
        "memory_versions",
        "memory_keywords",
        "memory_layout",
        "memories",
    ):
        await db.execute(
            f"DELETE FROM {table} WHERE user_id=?", (int(user_id),)
        )
    await db.execute(
        "DELETE FROM state WHERE user_id=? AND key='relationship_notes'",
        (int(user_id),),
    )
    await db.execute(
        "DELETE FROM stats WHERE user_id=? AND key IN "
        "('memory_decay_at','memory_turn_counter')",
        (int(user_id),),
    )
    return path


def chunk_messages(rows: list[dict[str, Any]], tz, max_chars: int = 12000, max_messages: int = 120):
    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    chars = 0
    day = ""
    for row in rows:
        stamp = datetime.fromtimestamp(float(row["ts"]), tz).strftime("%Y-%m-%d")
        text = str(row.get("text") or "")
        if current and (
            stamp != day
            or len(current) >= max_messages
            or chars + len(text) > max_chars
        ):
            chunks.append(current)
            current = []
            chars = 0
        day = stamp
        current.append(row)
        chars += len(text)
    if current:
        chunks.append(current)
    return chunks


async def extract_chunks(
    db: Database,
    settings: Settings,
    user_id: int,
    rows: list[dict[str, Any]],
    *,
    max_items: int = 8,
    resume_file: Path | None = None,
) -> dict[str, Any]:
    from raindrops import memory_graph

    llm = build_llm(settings)
    if settings.mock_llm or not settings.deepseek_api_key:
        raise SystemExit("没有可用的 DeepSeek key，不能做记忆抽取")
    chunks = chunk_messages(rows, settings.tz)
    start = 0
    if resume_file and resume_file.exists():
        try:
            state = json.loads(resume_file.read_text(encoding="utf-8"))
            start = int(state.get("next_chunk") or 0)
        except (OSError, ValueError):
            start = 0
    added_total = 0
    notes = str(await db.get_state(user_id, "relationship_notes", "") or "")
    for index in range(start, len(chunks)):
        chunk = chunks[index]
        before = int(
            (await db.fetchone(
                "SELECT COUNT(*) AS n FROM memories WHERE user_id=?", (user_id,)
            ))["n"]
        )
        added, notes = await memory_graph.extract_from_conversation(
            db,
            settings,
            llm,
            user_id,
            chunk,
            max_items=max_items,
            notes=notes,
            conversation_limit=len(chunk),
            source="archive",
        )
        added_total += added
        if index % 5 == 0 or index + 1 == len(chunks):
            print(
                f"extract {index + 1}/{len(chunks)} added={added_total} memories={before + added}",
                flush=True,
            )
        if resume_file:
            resume_file.write_text(
                json.dumps(
                    {
                        "next_chunk": index + 1,
                        "total_chunks": len(chunks),
                        "added": added_total,
                        "updated_at": time.time(),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
    return {
        "chunks": len(chunks),
        "added": added_total,
        "next_chunk": len(chunks),
    }


async def verify(db: Database, user_id: int) -> dict[str, Any]:
    messages = await db.fetchone(
        "SELECT COUNT(*) AS n FROM messages WHERE user_id=? AND channel='archive'",
        (user_id,),
    )
    memories = await db.fetchall(
        "SELECT type, COUNT(*) AS n FROM memories WHERE user_id=? GROUP BY type",
        (user_id,),
    )
    evidence = await db.fetchone(
        "SELECT COUNT(*) AS n FROM memory_evidence WHERE user_id=?", (user_id,)
    )
    keywords = await db.fetchone(
        "SELECT COUNT(*) AS n FROM memory_keywords WHERE user_id=?", (user_id,)
    )
    edges = await db.fetchone(
        "SELECT COUNT(*) AS n FROM memory_edges WHERE user_id=?", (user_id,)
    )
    return {
        "messages": int(messages["n"] if messages else 0),
        "memories": {str(row["type"]): int(row["n"]) for row in memories},
        "memory_total": sum(int(row["n"]) for row in memories),
        "evidence": int(evidence["n"] if evidence else 0),
        "keywords": int(keywords["n"] if keywords else 0),
        "edges": int(edges["n"] if edges else 0),
    }


def _staging_db(settings: Settings, path: Path, source: Path) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    source_conn = sqlite3.connect(source)
    target_conn = sqlite3.connect(path)
    with target_conn:
        source_conn.backup(target_conn)
    source_conn.close()
    target_conn.close()


async def main_async(args) -> int:
    settings = Settings.load()
    staging = Path(args.db)
    if not staging.exists():
        _staging_db(settings, staging, settings.db_path)
    db = Database(staging)
    await db.connect()
    archive = ArchiveReader(Path(args.archive))
    cache_path = ROOT / "private" / "archive" / "media_cache.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache = MediaCache(cache_path)
    try:
        user_id = int(args.user_id)
        user = await db.fetchone("SELECT * FROM users WHERE id=?", (user_id,))
        if user is None:
            raise SystemExit(f"staging 数据库没有用户 {user_id}")
        messages = archive.messages
        if args.date:
            messages = [
                item
                for item in messages
                if isinstance(item.get("t"), (int, float))
                and datetime.fromtimestamp(float(item["t"]), settings.tz).strftime("%Y-%m-%d")
                == args.date
            ]
        elif args.limit_days:
            messages = [item for day in _archive_days(messages, settings.tz, args.limit_days) for item in day]
        print(
            f"archive messages={len(messages)} unique_media={len(collect_refs(messages, archive.base))}",
            flush=True,
        )
        if args.stage in {"all", "media"}:
            refs = collect_refs(messages, archive.base)
            if args.media_kind:
                refs = {
                    key: ref
                    for key, ref in refs.items()
                    if ref.get("kind") == args.media_kind
                }
            if args.limit_media:
                refs = dict(list(refs.items())[: args.limit_media])
            processor = MediaProcessor(archive, cache, settings, workers=args.workers)
            try:
                await processor.run(refs)
            finally:
                processor.close()
            print(f"media done={processor.done} failed={processor.failed}", flush=True)
        if args.stage in {"all", "import"}:
            rows, _ = build_rows(
                messages,
                cache,
                tz=settings.tz,
                self_role=args.self_role,
                limit_days=args.limit_days,
                base=archive.base,
            )
            added = await import_rows(db, rows, reset=args.reset_messages)
            print(f"messages imported={added} total={await verify(db, user_id)}", flush=True)
        if args.stage in {"all", "extract"}:
            state_path = ROOT / "private" / "archive" / "rebuild_state.json"
            resumed = False
            if state_path.exists() and not args.reset_extract:
                try:
                    resumed = int(json.loads(state_path.read_text(encoding="utf-8")).get("next_chunk") or 0) > 0
                except (OSError, ValueError):
                    resumed = False
            if args.reset_extract and state_path.exists():
                state_path.unlink()
            if args.backup_memories and not resumed:
                backup = await backup_and_clear_memories(db, user_id)
                print(f"memories backed up to {backup}", flush=True)
            elif resumed:
                print(f"resume extraction from {state_path}", flush=True)
            rows = await db.fetchall(
                "SELECT id, role, text, ts FROM messages WHERE user_id=? "
                "AND channel='archive' ORDER BY ts, id",
                (user_id,),
            )
            print(f"extract rows={len(rows)}", flush=True)
            result = await extract_chunks(
                db,
                settings,
                user_id,
                rows,
                max_items=args.max_items,
                resume_file=state_path,
            )
            print(f"extract result={result}", flush=True)
        report = await verify(db, user_id)
        print("report", json.dumps(report, ensure_ascii=False), flush=True)
        (ROOT / "private" / "archive" / "rebuild_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return 0
    finally:
        archive.close()
        await db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="从原始聊天归档重建记忆")
    parser.add_argument("--archive", default=str(ROOT / "高雨潇聊天归档.zip"))
    parser.add_argument("--db", default=str(ROOT / "private" / "archive" / "rebuild.db"))
    parser.add_argument("--user-id", type=int, default=1)
    parser.add_argument("--stage", choices=["all", "media", "import", "extract"], default="all")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit-days", type=int, default=None)
    parser.add_argument("--date", default="", help="只处理某个本地日期，YYYY-MM-DD（测试用）")
    parser.add_argument("--limit-media", type=int, default=None)
    parser.add_argument("--media-kind", choices=["image", "emoji", "voice", "video"], default=None)
    parser.add_argument("--max-items", type=int, default=8)
    parser.add_argument("--self-role", choices=["user", "assistant"], default="user")
    parser.add_argument("--reset-messages", action="store_true")
    parser.add_argument("--reset-extract", action="store_true")
    parser.add_argument("--backup-memories", action="store_true")
    parser.add_argument("--log", default=str(ROOT / "private" / "archive" / "rebuild.log"))
    args = parser.parse_args()
    Path(args.log).parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler(args.log, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
