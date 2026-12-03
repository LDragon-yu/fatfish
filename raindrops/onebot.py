from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import random
import re
import shutil
import tempfile
import time
import uuid
import wave
from pathlib import Path
from typing import Any

import httpx
from fastapi import WebSocket, WebSocketDisconnect

from .asr import SiliconFlowASR
from .config import Settings
from .engine import Engine
from .media import ocr_has_text
from .qq_faces import QQ_FACE_NAMES
from .stickers import StickerDescriptionCache
from . import announcements, users

logger = logging.getLogger(__name__)

IMAGE_MAX_MB_DEFAULT = 10
VIDEO_MAX_MB_DEFAULT = 80
MAX_IMAGES_PER_MESSAGE = 4
MAX_VIDEOS_PER_MESSAGE = 1
MAX_STICKERS_PER_MESSAGE = 4
MAX_ANIMATION_FRAMES = 6
IMAGE_MAX_SIDE_DEFAULT = 1600
FRAME_MAX_SIDE = 1280
MAX_TEXT_SEGMENTS = 20
TEXT_SEGMENT_DELAY = 0.35
INBOUND_DELAY_MIN = 5.0
INBOUND_DELAY_MAX = 8.0
TYPING_CHARS_PER_SECOND = 4.0
TYPING_MIN_DELAY = 0.6
TYPING_MAX_DELAY = 8.0
CATCHUP_START_DELAY_SECONDS = 0.5
CATCHUP_DISCONNECT_OVERLAP_SECONDS = 15.0
CATCHUP_POLL_SECONDS = 20.0
CATCHUP_POLL_LOOKBACK_SECONDS = 3600.0
CATCHUP_POLL_SETTLE_SECONDS = 10.0
STICKER_MAX_INLINE_BYTES = 8 * 1024 * 1024
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".flv", ".webm"}
SILK_MAGIC = b"#!SILK"
SILK_SAMPLE_RATE = 24000


def is_silk_file(path: Path) -> bool:
    """QQNT 的语音缓存是 SILK v3，扩展名却常写成 .amr。"""
    try:
        with Path(path).open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return False
    return SILK_MAGIC in head


def silk_to_wav(source: Path, output: Path) -> Path:
    try:
        import pysilk
    except ImportError as exc:
        raise RuntimeError("无法解码 QQ SILK 语音：缺少 silk-python") from exc

    buffer = io.BytesIO()
    try:
        with Path(source).open("rb") as handle:
            pysilk.decode(handle, buffer, SILK_SAMPLE_RATE)
    except Exception as exc:  # noqa: BLE001 - pysilk 异常类型不稳定
        raise RuntimeError(f"SILK 解码失败：{exc}") from exc

    pcm = buffer.getvalue()
    if len(pcm) < 2:
        raise RuntimeError("SILK 解码结果为空")
    with wave.open(str(output), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SILK_SAMPLE_RATE)
        wav.writeframes(pcm)
    return output


def path_from_uri(value: str) -> str:
    text = str(value or "").strip()
    if text.startswith("file://"):
        text = text[7:]
        if re.match(r"^/[A-Za-z]:", text):
            text = text[1:]
    return text


def build_text_message(text: str) -> list[dict[str, Any]]:
    return [{"type": "text", "data": {"text": text}}]


QQ_FACE_IDS: dict[str, str] = {}
for _face_id, _face_name in QQ_FACE_NAMES.items():
    QQ_FACE_IDS.setdefault(_face_name, _face_id)

FACE_MARKER_RE = re.compile(r"\[QQ表情:([^\]×]+?)(?:×(\d+))?\]")
MFACE_MARKER_RE = re.compile(r"\[表情包(?::[^\]]*)?\]")


def build_rich_message(text: str) -> list[dict[str, Any]]:
    """把模型文本里的 [QQ表情:名称] 转成真实的 OneBot face 段。

    [表情包:...] 无法可靠地重发，直接去掉；未知表情名也去掉。
    """
    cleaned = MFACE_MARKER_RE.sub("", str(text or ""))
    parts: list[dict[str, Any]] = []
    position = 0
    for match in FACE_MARKER_RE.finditer(cleaned):
        before = cleaned[position:match.start()].strip()
        if before:
            parts.append({"type": "text", "data": {"text": before}})
        name = match.group(1).strip()
        try:
            count = max(1, min(5, int(match.group(2) or 1)))
        except (TypeError, ValueError):
            count = 1
        face_id = QQ_FACE_IDS.get(name)
        if face_id:
            for _ in range(count):
                parts.append({"type": "face", "data": {"id": face_id}})
        position = match.end()
    tail = cleaned[position:].strip()
    if tail:
        parts.append({"type": "text", "data": {"text": tail}})
    return parts


def build_record_message(audio_path: Path) -> list[dict[str, Any]]:
    return [{"type": "record", "data": {"file": Path(audio_path).resolve().as_uri()}}]


def face_label(data: dict[str, Any]) -> str:
    face_id = str(data.get("id") or "").strip()
    name = QQ_FACE_NAMES.get(face_id)
    label = f"QQ表情:{name}" if name else f"QQ表情:{face_id or '未知'}"
    try:
        chain = int(data.get("chainCount") or 0)
    except (TypeError, ValueError):
        chain = 0
    if chain > 1:
        label += f"×{chain}"
    return f"[{label}]"


def mface_label(data: dict[str, Any]) -> str:
    summary = str(data.get("summary") or "").strip()
    if summary and summary not in {"[动画表情]", "[表情]"}:
        return f"[表情包:{summary}]"
    return "[表情包]"


def typing_delay_for(text: str, floor: float = 0.0) -> float:
    """按下一段文字长度模拟打字时间。"""
    length = len(str(text or "").strip())
    if length <= 0:
        return 0.0
    return max(
        float(floor),
        TYPING_MIN_DELAY,
        min(TYPING_MAX_DELAY, length / TYPING_CHARS_PER_SECOND),
    )


def split_text_segments(text: str, max_segments: int | None = None) -> list[str]:
    """QQ 聊天习惯：模型回复里的每个回车段落单独发一条。"""
    segments = [line.strip() for line in str(text or "").splitlines()]
    segments = [line for line in segments if line]
    if not segments:
        return []
    limit = max(1, int(max_segments or MAX_TEXT_SEGMENTS))
    if len(segments) > limit:
        return segments[: limit - 1] + ["\n".join(segments[limit - 1 :])]
    return segments


def parse_private_event(event: dict[str, Any]) -> dict[str, Any] | None:
    if event.get("post_type") != "message":
        return None
    if event.get("message_type") != "private":
        return None

    text_parts: list[str] = []
    records: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    videos: list[dict[str, Any]] = []
    faces: list[dict[str, Any]] = []
    mfaces: list[dict[str, Any]] = []
    for segment in event.get("message") or []:
        if not isinstance(segment, dict):
            continue
        kind = segment.get("type")
        data = segment.get("data") or {}
        if kind == "text":
            text_parts.append(str(data.get("text") or ""))
        elif kind == "record":
            records.append(data)
        elif kind == "image":
            images.append(data)
        elif kind == "video":
            videos.append(data)
        elif kind == "face":
            faces.append(data)
        elif kind == "mface":
            mfaces.append(data)

    return {
        "text": "".join(text_parts).strip(),
        "records": records,
        "images": images,
        "videos": videos,
        "faces": faces,
        "mfaces": mfaces,
        "message_id": event.get("message_id"),
        "time": event.get("time"),
    }


class OneBotAdapter:
    """OneBot 11 reverse WebSocket adapter for NapCat (private messages only)."""

    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        asr: SiliconFlowASR | None = None,
    ):
        self.engine = engine
        self.engine_for = None
        self.settings = settings
        self.asr = asr
        self._sticker_cache = StickerDescriptionCache(settings)
        self.self_id = ""
        self._active: WebSocket | None = None
        self._batches: dict[int, list[dict[str, Any]]] = {}
        self._batch_tasks: dict[int, asyncio.Task[None]] = {}
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._queue: asyncio.Queue | None = None
        self._forward_task: asyncio.Task[None] | None = None
        self._catchup_task: asyncio.Task[None] | None = None
        self._catchup_poll_task: asyncio.Task[None] | None = None
        self._last_disconnect_at: float | None = None
        self._last_inbound_at: float = 0.0
        self._process_locks: dict[int, asyncio.Lock] = {}

    def _check_auth(self, websocket: WebSocket) -> bool:
        token = self.settings.onebot_access_token
        if not token:
            return True
        supplied = websocket.query_params.get("access_token", "")
        if not supplied:
            auth = websocket.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                supplied = auth[7:].strip()
        return supplied == token

    async def handle(self, websocket: WebSocket) -> None:
        if not self.settings.onebot_enabled:
            await websocket.close(code=1008, reason="onebot disabled")
            return
        if not self._check_auth(websocket):
            logger.warning("OneBot 连接鉴权失败")
            await websocket.close(code=1008, reason="bad access token")
            return
        if self._active is not None:
            logger.warning("已有 OneBot 连接，拒绝新连接")
            await websocket.close(code=1013, reason="already connected")
            return

        await websocket.accept()
        self._active = websocket
        self._queue = self.engine.bus.subscribe()
        self._forward_task = asyncio.create_task(
            self._forward_loop(), name="raindrops-onebot-forward"
        )
        logger.info("NapCat OneBot 已连接")
        if self.settings.onebot_catchup_enabled:
            self._catchup_task = asyncio.create_task(
                self._catch_up(), name="raindrops-onebot-catchup"
            )
            self._catchup_poll_task = asyncio.create_task(
                self._catchup_poll_loop(), name="raindrops-onebot-catchup-poll"
            )

        try:
            while True:
                data = await websocket.receive_json()
                if not isinstance(data, dict):
                    continue
                if data.get("self_id"):
                    self.self_id = str(data.get("self_id"))
                echo = data.get("echo")
                if echo is not None:
                    future = self._pending.pop(str(echo), None)
                    if future is not None and not future.done():
                        future.set_result(data)
                    continue
                if data.get("post_type") == "message":
                    await self._handle_message(data)
                elif data.get("post_type") == "meta_event":
                    if data.get("meta_event_type") == "lifecycle":
                        logger.info(
                            "OneBot lifecycle: %s（登录账号 self_id=%s）",
                            data.get("sub_type"),
                            data.get("self_id"),
                        )
        except WebSocketDisconnect as exc:
            logger.info("NapCat OneBot 断开 (code=%s reason=%s)", exc.code, exc.reason)
        except Exception:  # noqa: BLE001 - keep the app alive
            logger.exception("OneBot 接收循环异常")
        finally:
            await self._cleanup()

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.settings.onebot_enabled,
            "connected": self._active is not None,
            "self_id": self.self_id,
            "owner_qq": self.settings.owner_qq,
        }

    async def _catch_up(
        self,
        *,
        lookback_seconds: float | None = None,
    ) -> None:
        """重连/轮询时补读 NapCat 历史，补上 WS 断开或事件漏掉的私聊。"""
        try:
            await asyncio.sleep(CATCHUP_START_DELAY_SECONDS)
            if self.engine is None or self._active is None:
                return
            now = time.time()
            window = max(1, int(self.settings.onebot_catchup_hours)) * 3600
            since = now - window
            if lookback_seconds is not None:
                since = max(since, now - max(1.0, float(lookback_seconds)))
            # 不按上次断开时间截断：NapCat 可能一直连着但事件丢失，
            # 靠 onebot_seen / messages 去重，窗口内的漏消息都应该补回来。
            active = await users.active_users(self.engine.db)
            for user in active:
                if str(user.get("platform") or "") != "qq":
                    continue
                try:
                    await self._catch_up_user(user, since)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - one user must not block others
                    logger.exception("OneBot 离线补读失败 user=%s", user.get("id"))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - keep the adapter alive
            logger.exception("OneBot 离线补读任务异常")
        finally:
            if self._catchup_task is asyncio.current_task():
                self._catchup_task = None

    async def _catchup_poll_loop(self) -> None:
        """NapCat 事件偶发丢失时，用历史接口兜底，避免聊天一直没有回复。"""
        try:
            while True:
                await asyncio.sleep(CATCHUP_POLL_SECONDS)
                if self._active is None:
                    return
                if (
                    self._last_inbound_at
                    and time.time() - self._last_inbound_at
                    < CATCHUP_POLL_SETTLE_SECONDS
                ):
                    continue
                if self._catchup_task is not None and not self._catchup_task.done():
                    continue
                try:
                    await self._catch_up(
                        lookback_seconds=CATCHUP_POLL_LOOKBACK_SECONDS
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - keep polling
                    logger.exception("OneBot 历史轮询失败")
        except asyncio.CancelledError:
            return

    @staticmethod
    def _history_time(event: dict[str, Any]) -> float:
        try:
            value = float(event.get("time") or 0.0)
        except (TypeError, ValueError):
            return 0.0
        # 极少数实现返回毫秒；统一成秒，方便和 messages.ts 比较。
        return value / 1000.0 if value > 1_000_000_000_000 else value

    async def _catch_up_user(self, user: dict[str, Any], since: float) -> None:
        user_id = int(user.get("id") or 0)
        platform_id = str(user.get("platform_id") or "").strip()
        if not user_id or not platform_id:
            return
        lower = float(since or 0.0)
        batch_ranges = await self.engine.db.onebot_batch_ranges(user_id, lower)
        count = max(
            10,
            min(100, int(self.settings.onebot_catchup_count or 50)),
        )
        try:
            response = await self._call_action(
                "get_friend_msg_history",
                {
                    "user_id": platform_id,
                    "message_seq": "0",
                    "count": count,
                    "disable_get_url": True,
                },
                timeout=15.0,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - history is best effort
            logger.warning("OneBot 离线补读拉取失败 user=%s：%s", user_id, exc)
            return
        if not self._ok(response):
            logger.warning("OneBot 离线补读拉取失败 user=%s：%s", user_id, response)
            return
        messages = (response.get("data") or {}).get("messages") or []
        if not isinstance(messages, list):
            return

        candidates: list[dict[str, Any]] = []
        for event in messages:
            if not isinstance(event, dict) or event.get("post_type") != "message":
                continue
            if str(event.get("user_id") or "") != platform_id:
                continue
            sender = event.get("sender")
            sender_id = str(
                (sender.get("user_id") if isinstance(sender, dict) else "") or ""
            )
            if sender_id and self.self_id and sender_id == str(self.self_id):
                continue
            parsed = parse_private_event(event)
            if parsed is None or parsed.get("message_id") is None:
                continue
            if self._history_time(event) <= lower:
                continue
            mid = str(parsed["message_id"])
            if await self.engine.db.message_exists(user_id, mid):
                continue
            if await self.engine.db.onebot_seen(user_id, mid):
                continue
            try:
                numeric_id = int(mid)
            except (TypeError, ValueError):
                numeric_id = None
            if numeric_id is not None and any(
                first <= numeric_id <= last for first, last in batch_ranges
            ):
                continue
            if (
                str(user.get("role") or "") == "owner"
                and not parsed["images"]
                and not parsed["videos"]
                and not parsed["records"]
                and not parsed["mfaces"]
                and announcements.parse_owner_announcement_command(
                    parsed["text"]
                )
                is not None
            ):
                await self.engine.db.mark_onebot_seen(user_id, [mid])
                continue
            candidates.append(parsed)

        if not candidates:
            return
        candidates.sort(key=lambda item: float(item.get("time") or 0.0))
        logger.info("OneBot 离线补读 user=%s %s 条", user_id, len(candidates))
        await self._process_batch(user, candidates)

    async def _cleanup(self) -> None:
        if self._catchup_poll_task is not None:
            self._catchup_poll_task.cancel()
            try:
                await self._catchup_poll_task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001 - cleanup must continue
                logger.exception("OneBot 历史轮询结束时异常")
            self._catchup_poll_task = None
        if self._catchup_task is not None:
            self._catchup_task.cancel()
            try:
                await self._catchup_task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001 - cleanup must continue
                logger.exception("OneBot 补读任务结束时异常")
            self._catchup_task = None
        if self._forward_task is not None:
            self._forward_task.cancel()
            try:
                await self._forward_task
            except asyncio.CancelledError:
                pass
            self._forward_task = None
        if self._queue is not None:
            self.engine.bus.unsubscribe(self._queue)
            self._queue = None
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(ConnectionError("OneBot disconnected"))
        self._pending.clear()
        for task in list(self._batch_tasks.values()):
            task.cancel()
        self._batch_tasks.clear()
        self._batches.clear()
        self._active = None
        self._last_disconnect_at = time.time()

    async def _forward_loop(self) -> None:
        if self._queue is None:
            return
        try:
            while True:
                result = await self._queue.get()
                if result.trigger == "announcement":
                    continue
                user = await users.get_user(self.engine.db, int(result.user_id))
                if not users.is_active(user):
                    logger.warning(
                        "丢弃发往非 active 用户 %s 的消息", result.user_id
                    )
                    continue
                for item in result.outgoing:
                    if item.delay:
                        await asyncio.sleep(min(max(item.delay, 0.0), 60.0))
                    await self._send_outgoing(item, user)
        except asyncio.CancelledError:
            return
        except Exception:  # noqa: BLE001
            logger.exception("OneBot 发送循环异常")

    async def _handle_message(self, event: dict[str, Any]) -> None:
        parsed = parse_private_event(event)
        if parsed is None:
            return

        sender_id = str(event.get("user_id") or "").strip()
        if not sender_id:
            return
        self._last_inbound_at = time.time()
        segments = event.get("message")
        types = (
            [
                str(item.get("type"))
                for item in segments
                if isinstance(item, dict)
            ]
            if isinstance(segments, list)
            else []
        )
        logger.info(
            "收到 QQ 私聊 user=%s message_id=%s types=%s",
            sender_id,
            event.get("message_id"),
            types,
        )
        db = self.engine.db
        user = await users.resolve(db, "qq", sender_id)
        if not users.is_active(user):
            await users.record_contact(db, "qq", sender_id)
            if user is None:
                logger.info("收到未登记 QQ %s 的私聊，已记为 pending", sender_id)
            return
        user_id = int(user["id"])

        if (
            str(user.get("role") or "") == "owner"
            and not parsed["images"]
            and not parsed["videos"]
            and not parsed["records"]
            and not parsed["mfaces"]
        ):
            cmd = announcements.parse_owner_announcement_command(parsed["text"])
            if cmd is not None:
                asyncio.create_task(
                    self._handle_owner_announcement(user, parsed, cmd),
                    name=f"raindrops-owner-announce-{user_id}",
                )
                return

        # 5–8 秒防抖：连续发来的消息合并成一轮，避免逐条抢答
        self._batches.setdefault(user_id, []).append(parsed)
        previous = self._batch_tasks.pop(user_id, None)
        if previous is not None and not previous.done():
            previous.cancel()
        delay = random.uniform(INBOUND_DELAY_MIN, INBOUND_DELAY_MAX)
        self._batch_tasks[user_id] = asyncio.create_task(
            self._flush_batch_after(user_id, delay),
            name=f"raindrops-batch-{user_id}",
        )

    async def _flush_batch_after(self, user_id: int, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        events = self._batches.pop(user_id, [])
        self._batch_tasks.pop(user_id, None)
        if not events:
            return
        user = await users.get_user(self.engine.db, user_id)
        if not users.is_active(user):
            return
        try:
            await self._process_batch(user, events)
        except Exception:  # noqa: BLE001
            logger.exception("批量消息处理失败")

    async def _mark_events_seen(
        self, user_id: int, events: list[dict[str, Any]]
    ) -> None:
        if self.engine is None:
            return
        ids = [
            str(event.get("message_id"))
            for event in events
            if event.get("message_id") is not None
        ]
        if ids:
            await self.engine.db.mark_onebot_seen(user_id, ids)

    async def _process_batch(
        self, user: dict[str, Any], events: list[dict[str, Any]]
    ) -> None:
        user_id = int(user["id"])
        if self.engine is not None and events:
            unseen: list[dict[str, Any]] = []
            for parsed in events:
                mid = parsed.get("message_id")
                if mid is not None and await self.engine.db.onebot_seen(
                    user_id, str(mid)
                ):
                    continue
                unseen.append(parsed)
            events = unseen
            if not events:
                return
        engine = (
            await self.engine_for(user_id)
            if self.engine_for is not None
            else self.engine
        )
        settings = engine.settings if engine is not None else self.settings
        parts: list[str] = []
        media: list[dict[str, Any]] = []
        has_voice = False
        asr = self.asr
        plugins = getattr(engine, "plugins", None)
        if (
            asr is not None
            and plugins is not None
            and not await plugins.is_enabled_for(user_id, "voice")
        ):
            asr = None

        for parsed in events:
            if parsed["text"]:
                parts.append(parsed["text"])
            for data in parsed["faces"]:
                parts.append(face_label(data))

            for record in parsed["records"]:
                has_voice = True
                try:
                    path = await self._record_path(record)
                    if asr is None:
                        parts.append("[语音]")
                        self._cleanup_temp(path)
                        continue
                    text = await asr.transcribe(path)
                    parts.append(f"[语音：{text}]" if text else "[语音：没听清]")
                    self._cleanup_temp(path)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("语音消息处理失败：%s", exc)
                    parts.append("[语音：没听清]")

            if settings.media_enabled:
                for data in parsed["mfaces"][:MAX_STICKERS_PER_MESSAGE]:
                    parts.append(await self._describe_mface(data, settings, engine))

                for data in parsed["images"][:MAX_IMAGES_PER_MESSAGE]:
                    try:
                        path = await self._prepare_image(data, settings)
                        media.append({"kind": "image", "path": self._rel_media(path)})
                        desc = (
                            await engine.describe_image(path)
                            if engine is not None
                            else ""
                        )
                        parts.append(f"[图片]{desc}" if desc else "[图片]")
                        extract = (
                            getattr(engine, "extract_image_text", None)
                            if engine is not None
                            else None
                        )
                        if extract is not None:
                            try:
                                ocr = str(await extract(path) or "").strip()
                            except Exception as exc:  # noqa: BLE001 - keep the turn going
                                logger.warning("图片 OCR 失败：%s", exc)
                                ocr = ""
                            if ocr and ocr_has_text(ocr):
                                parts.append(f"[图片文字]{ocr}")
                    except Exception as exc:  # noqa: BLE001 - keep the turn going
                        logger.warning("图片处理失败：%s", exc)
                        parts.append("[图片：加载失败]")

                for data in parsed["videos"][:MAX_VIDEOS_PER_MESSAGE]:
                    try:
                        item = await self._prepare_video(
                            data, asr=asr, settings=settings
                        )
                        media.append(item)
                        desc = ""
                        if engine is not None:
                            frames = [
                                settings.data_dir / frame
                                for frame in item.get("frames") or []
                            ]
                            desc = await engine.describe_video(
                                frames,
                                item.get("transcript") or "",
                                item.get("duration"),
                                video_path=(
                                    settings.data_dir / str(item.get("path"))
                                    if item.get("path")
                                    else None
                                ),
                            )
                        parts.append(f"[视频]{desc}" if desc else "[视频]")
                    except Exception as exc:  # noqa: BLE001 - keep the turn going
                        logger.warning("视频处理失败：%s", exc)
                        parts.append("[视频：加载失败]")
            else:
                parts.extend(
                    mface_label(data)
                    for data in parsed["mfaces"][:MAX_STICKERS_PER_MESSAGE]
                )
                parts.extend(
                    "[图片]" for _ in parsed["images"][:MAX_IMAGES_PER_MESSAGE]
                )
                parts.extend(
                    "[视频]" for _ in parsed["videos"][:MAX_VIDEOS_PER_MESSAGE]
                )

        text = " ".join(part for part in parts if part).strip()
        if not text:
            text = "[发来一条空消息]"

        ids = [
            str(parsed["message_id"])
            for parsed in events
            if parsed.get("message_id") is not None
        ]
        if len(ids) == 1:
            source_id = ids[0]
        elif ids:
            source_id = f"batch-{ids[0]}-{ids[-1]}"
        else:
            source_id = uuid.uuid4().hex

        try:
            await engine.handle_user_message(
                user_id,
                text,
                channel="voice" if has_voice else "text",
                source_id=source_id,
                media=media or None,
            )
            await self._mark_events_seen(user_id, events)
        except Exception:  # noqa: BLE001
            logger.exception("OneBot 消息处理失败")

    def _media_dir(self, name: str) -> Path:
        directory = self.settings.data_dir / "media" / name
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _rel_media(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.settings.data_dir.resolve()).as_posix()
        except ValueError:
            return str(path)

    def _media_suffix(self, data: dict[str, Any], kind: str) -> str:
        raw_file = str(data.get("file") or "")
        url = str(data.get("url") or "")
        suffix = Path(raw_file).suffix.lower()
        if not suffix:
            suffix = Path(url.split("?")[0]).suffix.lower()
        allowed = IMAGE_SUFFIXES if kind == "image" else VIDEO_SUFFIXES
        return suffix if suffix in allowed else (".jpg" if kind == "image" else ".mp4")

    async def _obtain_media_source(
        self,
        data: dict[str, Any],
        kind: str,
        settings: Settings | None = None,
    ) -> tuple[Path, bool]:
        """Return (local path, owns_temp). Owned temp files must be deleted."""
        settings = settings or self.settings
        limit_mb = (
            settings.image_max_mb
            if kind == "image"
            else settings.video_max_mb
        )
        limit = max(1, int(limit_mb)) * 1024 * 1024
        raw_file = str(data.get("file") or "").strip()
        url = str(data.get("url") or "").strip()
        if raw_file.startswith("file://"):
            raw_file = raw_file[7:]
        if raw_file and Path(raw_file).exists():
            source = Path(raw_file)
            if source.stat().st_size > limit:
                raise RuntimeError("文件超过大小限制")
            return source, False

        if not url.startswith(("http://", "https://")) and raw_file and kind == "image":
            response = await self._call_action("get_image", {"file": raw_file})
            if self._ok(response):
                info = response.get("data") or {}
                candidate = str(info.get("file") or "")
                if candidate.startswith("file://"):
                    candidate = candidate[7:]
                if candidate and Path(candidate).exists():
                    return Path(candidate), False
                url = str(info.get("url") or "") or url

        if not url.startswith(("http://", "https://")):
            raise FileNotFoundError("没有可下载的地址")

        suffix = self._media_suffix(data, kind)
        target = self._media_dir("tmp") / f"{uuid.uuid4().hex}{suffix}"
        timeout = 120.0 if kind == "video" else 60.0
        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=True
            ) as client:
                async with client.stream("GET", url) as response:
                    response.raise_for_status()
                    size = 0
                    with target.open("wb") as handle:
                        async for chunk in response.aiter_bytes():
                            size += len(chunk)
                            if size > limit:
                                raise RuntimeError("文件超过大小限制")
                            handle.write(chunk)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        if target.stat().st_size <= 0:
            target.unlink(missing_ok=True)
            raise RuntimeError("下载到空文件")
        return target, True

    async def _run_ffmpeg(self, args: list[str]) -> None:
        try:
            proc = await asyncio.create_subprocess_exec(
                self.settings.ffmpeg_path,
                *args,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(f"找不到 ffmpeg：{self.settings.ffmpeg_path}") from exc
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg 失败：{stderr.decode(errors='ignore')[:300]}")

    @staticmethod
    def _is_animated_sticker(data: dict[str, Any]) -> bool:
        text = (
            f"{data.get('file') or ''} {data.get('url') or ''} "
            f"{data.get('summary') or ''}"
        ).lower()
        return ".gif" in text or ".webp" in text or "动画" in text or "gif" in text

    async def _prepare_sticker_frames(
        self, data: dict[str, Any], settings: Settings
    ) -> list[Path]:
        source, owned = await self._obtain_media_source(data, "image", settings)
        pattern = self._media_dir("frames") / (
            f"sticker_{uuid.uuid4().hex}_%02d.jpg"
        )
        try:
            await self._run_ffmpeg(
                [
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(source),
                    "-vf",
                    "fps=4,scale=w=min(640\\,iw):h=-2",
                    "-frames:v",
                    str(MAX_ANIMATION_FRAMES),
                    str(pattern),
                ]
            )
        finally:
            if owned:
                source.unlink(missing_ok=True)
        frames = sorted(pattern.parent.glob(pattern.name.replace("%02d", "*")))
        if not frames:
            raise RuntimeError("动图抽帧失败")
        return frames

    async def _describe_mface(
        self, data: dict[str, Any], settings: Settings, engine: Any
    ) -> str:
        label = mface_label(data)
        animated = self._is_animated_sticker(data)
        qwen = getattr(engine, "qwen_vision", None) if engine is not None else None
        qwen_ready = bool(qwen is not None and getattr(qwen, "available", False))
        primary_mode = (
            f"qwen:{getattr(qwen, 'model', '')}"
            if animated and qwen_ready
            else ("first-frame" if animated else "static")
        )
        meta_key = self._sticker_cache.meta_key(data, primary_mode)
        cached = self._sticker_cache.get(meta_key) if meta_key else ""
        if cached:
            return f"[表情包:{cached}]"
        if engine is None:
            return label
        frames: list[Path] = []
        try:
            if (
                animated
                and qwen_ready
                and hasattr(engine, "describe_animation")
            ):
                try:
                    frames = await self._prepare_sticker_frames(data, settings)
                    key = (
                        meta_key
                        or f"{primary_mode}:{self._sticker_cache.file_key(frames[0])}"
                    )
                    desc = self._sticker_cache.get(key) if key else ""
                    if not desc:
                        desc = await engine.describe_animation(frames)
                        if desc and key:
                            self._sticker_cache.put(key, desc)
                    if desc:
                        return f"[表情包:{desc}]"
                except Exception as exc:  # noqa: BLE001 - fall back to first frame
                    logger.warning("动图处理失败，回退首帧：%s", exc)

            static_mode = "first-frame" if animated else "static"
            static_meta = self._sticker_cache.meta_key(data, static_mode)
            path = await self._prepare_image(data, settings)
            key = (
                static_meta
                or f"{static_mode}:{self._sticker_cache.file_key(path)}"
            )
            desc = self._sticker_cache.get(key) if key else ""
            if not desc:
                desc = await engine.describe_sticker(path)
                if desc and key:
                    self._sticker_cache.put(key, desc)
            return f"[表情包:{desc}]" if desc else label
        except Exception as exc:  # noqa: BLE001 - keep the turn going
            logger.warning("表情包处理失败：%s", exc)
            return label
        finally:
            for frame in frames:
                try:
                    frame.unlink(missing_ok=True)
                except OSError:
                    pass

    async def _prepare_image(
        self, data: dict[str, Any], settings: Settings | None = None
    ) -> Path:
        settings = settings or self.settings
        source, owned = await self._obtain_media_source(
            data, "image", settings
        )
        output = self._media_dir("images") / f"{uuid.uuid4().hex}.jpg"
        max_side = max(256, int(settings.image_max_side))
        try:
            await self._run_ffmpeg(
                [
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(source),
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale=w=min({max_side}\\,iw):h=-2",
                    "-q:v",
                    "3",
                    str(output),
                ]
            )
        finally:
            if owned:
                source.unlink(missing_ok=True)
        if not output.exists() or output.stat().st_size <= 0:
            raise RuntimeError("图片转码失败")
        return output

    def _ffprobe_path(self) -> str:
        ffmpeg = Path(self.settings.ffmpeg_path)
        if ffmpeg.name.lower().startswith("ffmpeg"):
            candidate = ffmpeg.with_name("ffprobe" + ffmpeg.suffix)
            if candidate.exists():
                return str(candidate)
        return "ffprobe"

    async def _video_duration(self, video: Path) -> float | None:
        try:
            proc = await asyncio.create_subprocess_exec(
                self._ffprobe_path(),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await proc.communicate()
            return float(out.decode().strip())
        except Exception:  # noqa: BLE001 - duration is best effort
            return None

    async def _extract_frames(
        self,
        video: Path,
        duration: float | None,
        settings: Settings | None = None,
    ) -> list[Path]:
        settings = settings or self.settings
        max_frames = max(1, int(settings.video_max_frames))
        if duration and duration > max_frames:
            fps = max_frames / duration
        else:
            fps = max(0.05, float(settings.video_fps))
        prefix = f"frame_{uuid.uuid4().hex}"
        pattern = self._media_dir("frames") / f"{prefix}_%02d.jpg"
        try:
            await self._run_ffmpeg(
                [
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(video),
                    "-vf",
                    f"fps={fps:.4f},scale=w=min({FRAME_MAX_SIDE}\\,iw):h=-2",
                    "-frames:v",
                    str(max_frames),
                    "-q:v",
                    "3",
                    str(pattern),
                ]
            )
        except Exception as exc:  # noqa: BLE001 - transcript-only fallback
            logger.warning("视频抽帧失败：%s", exc)
            return []
        return sorted(self._media_dir("frames").glob(f"{prefix}_*.jpg"))

    async def _video_transcript(self, video: Path, asr=None) -> str:
        if asr is None:
            return ""
        try:
            wav = await self._to_wav(video)
        except Exception as exc:  # noqa: BLE001
            logger.warning("视频音轨提取失败：%s", exc)
            return ""
        try:
            text = await asr.transcribe(wav)
            return (text or "").strip()
        except Exception as exc:  # noqa: BLE001
            logger.warning("视频音轨识别失败：%s", exc)
            return ""
        finally:
            self._cleanup_temp(wav)

    async def _prepare_video(
        self,
        data: dict[str, Any],
        *,
        asr=None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        settings = settings or self.settings
        source, owned = await self._obtain_media_source(
            data, "video", settings
        )
        suffix = source.suffix.lower()
        if suffix not in VIDEO_SUFFIXES:
            suffix = ".mp4"
        video = self._media_dir("videos") / f"{uuid.uuid4().hex}{suffix}"
        frames: list[Path] = []
        try:
            if owned:
                os.replace(source, video)
            else:
                shutil.copyfile(source, video)
            duration = await self._video_duration(video)
            frames = await self._extract_frames(video, duration, settings)
            transcript = await self._video_transcript(video, asr=asr)
        except Exception:
            video.unlink(missing_ok=True)
            for frame in frames:
                frame.unlink(missing_ok=True)
            raise
        return {
            "kind": "video",
            "path": self._rel_media(video),
            "frames": [self._rel_media(frame) for frame in frames],
            "transcript": transcript,
            "duration": round(duration, 1) if duration else None,
        }

    async def _record_path(self, data: dict[str, Any]) -> Path:
        raw_file = str(data.get("file") or "").strip()
        raw_path = str(data.get("path") or "").strip()
        url = str(data.get("url") or "").strip()
        errors: list[str] = []

        candidates: list[Path] = []
        if raw_path:
            candidates.append(Path(raw_path))
        file_path = path_from_uri(raw_file)
        if file_path:
            candidates.append(Path(file_path))

        # QQNT 的本地语音是 SILK（扩展名常写成 .amr），优先本地解码；
        # 本地文件不存在或解码失败，再退回下载 / NapCat 转码。
        for candidate in candidates:
            if candidate.is_file():
                try:
                    return await self._to_wav(candidate)
                except RuntimeError as exc:
                    errors.append(str(exc))

        if url.startswith(("http://", "https://")):
            try:
                async with httpx.AsyncClient(timeout=60.0) as client:
                    response = await client.get(url)
                response.raise_for_status()
                suffix = Path(url.split("?")[0]).suffix or ".amr"
                fd, name = tempfile.mkstemp(suffix=suffix)
                os.close(fd)
                temp = Path(name)
                temp.write_bytes(response.content)
                return await self._to_wav(temp)
            except (httpx.HTTPError, RuntimeError) as exc:
                errors.append(f"下载语音失败：{exc}")

        if raw_file:
            try:
                response = await self._call_action(
                    "get_record", {"file": raw_file, "out_format": "wav"}
                )
                if self._ok(response):
                    path = path_from_uri(
                        str((response.get("data") or {}).get("file") or "")
                    )
                    if path and Path(path).exists():
                        return await self._to_wav(Path(path))
            except Exception as exc:  # noqa: BLE001 - 回退失败时保留原因
                errors.append(f"NapCat 转换失败：{exc}")

        if errors:
            raise RuntimeError("；".join(errors[-3:]))
        raise FileNotFoundError(f"拿不到语音文件：{raw_file or url or '(空)'}")

    async def _to_wav(self, source: Path) -> Path:
        tmp_dir = self.settings.data_dir / "tmp" / "onebot"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        output = tmp_dir / f"voice_{uuid.uuid4().hex[:12]}.wav"
        if is_silk_file(source):
            try:
                return silk_to_wav(source, output)
            except RuntimeError:
                output.unlink(missing_ok=True)
                raise
        try:
            proc = await asyncio.create_subprocess_exec(
                self.settings.ffmpeg_path,
                "-y",
                "-v",
                "error",
                "-i",
                str(source),
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(output),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                f"找不到 ffmpeg：{self.settings.ffmpeg_path}"
            ) from exc
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg 转换语音失败：{stderr.decode(errors='ignore')[:300]}")
        return output

    def _cleanup_temp(self, path: Path) -> None:
        try:
            if self.settings.data_dir / "tmp" in path.parents:
                path.unlink(missing_ok=True)
        except OSError:
            pass

    async def _outgoing_settings(self, user: dict[str, Any]) -> Settings:
        if self.engine_for is None:
            return self.settings
        try:
            engine = await self.engine_for(int(user["id"]))
            return engine.settings
        except Exception:  # noqa: BLE001 - fall back to global settings
            logger.exception("读取用户设置失败，使用全局发送参数")
            return self.settings

    async def _send_outgoing(self, item, user: dict[str, Any]) -> None:
        target = int(user["platform_id"])
        settings = await self._outgoing_settings(user)
        if item.kind == "sticker":
            sticker_path = item.meta.get("sticker_path")
            if sticker_path:
                path = Path(str(sticker_path))
                if path.exists():
                    response = await self._call_action(
                        "send_private_msg",
                        {
                            "user_id": target,
                            "message": [
                                {
                                    "type": "image",
                                    "data": {
                                        "file": path.resolve().as_uri(),
                                    },
                                }
                            ],
                        },
                    )
                    if self._ok(response):
                        logger.info("发送 QQ 表情包 -> %s", target)
                        return
                    logger.warning("发送 QQ 表情包失败，尝试内联：%s", response)
                    try:
                        if path.stat().st_size <= STICKER_MAX_INLINE_BYTES:
                            encoded = base64.b64encode(path.read_bytes()).decode(
                                "ascii"
                            )
                            response = await self._call_action(
                                "send_private_msg",
                                {
                                    "user_id": target,
                                    "message": [
                                        {
                                            "type": "image",
                                            "data": {
                                                "file": f"base64://{encoded}",
                                            },
                                        }
                                    ],
                                },
                            )
                            if self._ok(response):
                                logger.info("发送 QQ 表情包（内联）-> %s", target)
                                return
                            logger.warning(
                                "发送 QQ 表情包内联失败，回退文字：%s", response
                            )
                    except OSError as exc:
                        logger.warning("读取表情包失败：%s", exc)
                else:
                    logger.warning("表情包文件不存在，回退文字：%s", path)
            desc = str(
                item.meta.get("sticker_description")
                or item.text
                or "表情包"
            ).strip()
            await self._send_text(f"（表情包）{desc}", user, settings)
            return
        if item.kind == "voice":
            audio_path = item.meta.get("audio_path")
            if audio_path:
                path = Path(audio_path)
                if path.exists():
                    response = await self._call_action(
                        "send_private_msg",
                        {
                            "user_id": target,
                            "message": build_record_message(path),
                        },
                    )
                    if self._ok(response):
                        return
                    logger.warning("发送 QQ 语音失败，回退文字：%s", response)
                else:
                    logger.warning("TTS 音频不存在，回退文字：%s", path)
            await self._send_text(item.text, user, settings)
            return
        await self._send_text(item.text, user, settings)

    async def _send_text(
        self,
        text: str,
        user: dict[str, Any],
        settings: Settings | None = None,
    ) -> None:
        settings = settings or self.settings
        target = int(user["platform_id"])
        if settings.split_messages:
            segments = split_text_segments(text, settings.split_max_segments)
        else:
            stripped = str(text or "").strip()
            segments = [stripped] if stripped else []
        if not segments:
            return
        logger.info("发送 QQ 文字 %s 段 -> %s", len(segments), target)
        sent = 0
        for segment in segments:
            message = build_rich_message(segment)
            if not message:
                continue
            if sent > 0:
                delay = typing_delay_for(
                    segment, floor=settings.split_delay_seconds
                )
                if delay > 0:
                    await asyncio.sleep(delay)
            response = await self._call_action(
                "send_private_msg",
                {
                    "user_id": target,
                    "message": message,
                },
            )
            if not self._ok(response):
                logger.warning("发送 QQ 文字失败：%s", response)
                return
            sent += 1

    async def _handle_owner_announcement(
        self,
        user: dict[str, Any],
        parsed: dict[str, Any],
        cmd: dict[str, Any],
    ) -> None:
        user_id = int(user["id"])
        mid = parsed.get("message_id")
        if mid is not None and self.engine is not None:
            if await self.engine.db.onebot_seen(user_id, str(mid)):
                return
            await self.engine.db.mark_onebot_seen(user_id, [str(mid)])

        content = str(cmd.get("content") or "").strip()
        if not content:
            await self.send_direct_text(
                user,
                "【公告用法】\n"
                "发送「/公告 公告内容」将以 Owner 身份向所有已启用用户广播。\n"
                "发送「/公告! 公告内容」可同时发给自己留底/测试。",
            )
            return

        include_owner = bool(cmd.get("include_owner"))
        try:
            ann = await announcements.send_announcement(
                self.engine.db,
                self,
                self.engine.bus,
                content=content,
                include_owner=include_owner,
                scope="active",
                source="qq_command",
                created_by_user_id=user_id,
            )
        except ValueError as exc:
            msg = str(exc)
            if "没有可发送的目标用户" in msg and not include_owner:
                msg = (
                    "当前没有其他已启用用户。"
                    "如需发给自己测试，请使用「/公告! 内容」，"
                    "或在 WebUI 管理台勾选「同时发给 Owner」。"
                )
            await self.send_direct_text(user, f"【公告回执】{msg}")
            return
        except Exception as exc:  # noqa: BLE001 - report error back to owner
            logger.exception("Owner QQ 公告发送失败")
            await self.send_direct_text(user, f"【公告回执】发送失败：{exc}")
            return

        lines = [
            f"【公告回执 #{ann['id']}】已以 Owner 身份发送："
            f"{ann['sent_count']}/{ann['total_targets']} 位用户送达。"
        ]
        failed = [
            d for d in ann.get("deliveries") or [] if d.get("status") != "sent"
        ]
        if failed:
            names = [
                f"{d.get('display_name') or 'QQ ' + str(d.get('platform_id') or '')}"
                f"({d.get('error') or '失败'})"
                for d in failed[:5]
            ]
            lines.append("未送达：" + "、".join(names))
        await self.send_direct_text(user, "\n".join(lines))

    async def send_direct_text(
        self,
        user: dict[str, Any],
        text: str,
        *,
        timeout: float = 15.0,
    ) -> tuple[bool, str]:
        """Direct single-message QQ send (no line splitting or typing delay)."""
        raw_target = str(user.get("platform_id") or "").strip()
        if not raw_target.isdigit():
            return False, "无效的 QQ 号"
        body = str(text or "").strip()
        if not body:
            return False, "消息内容为空"
        target = int(raw_target)
        try:
            response = await self._call_action(
                "send_private_msg",
                {
                    "user_id": target,
                    "message": build_text_message(body),
                },
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001 - caller tracks per-user errors
            return False, str(exc) or type(exc).__name__
        if self._ok(response):
            logger.info("发送 QQ 直发消息 -> %s", target)
            return True, ""
        if not response:
            return False, "OneBot 无响应或超时"
        detail = (
            str(
                response.get("wording")
                or response.get("message")
                or response.get("msg")
                or ""
            ).strip()
            or f"retcode={response.get('retcode')}"
        )
        logger.warning("发送 QQ 直发消息失败 -> %s：%s", target, response)
        return False, detail

    async def _call_action(
        self, action: str, params: dict[str, Any], timeout: float = 30.0
    ) -> dict[str, Any] | None:
        if self._active is None:
            raise ConnectionError("OneBot 未连接")
        echo = uuid.uuid4().hex
        future: asyncio.Future[dict[str, Any]] = (
            asyncio.get_running_loop().create_future()
        )
        self._pending[echo] = future
        await self._active.send_json(
            {"action": action, "params": params, "echo": echo}
        )
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            logger.warning("OneBot action 超时：%s", action)
            return None
        finally:
            self._pending.pop(echo, None)

    @staticmethod
    def _ok(response: dict[str, Any] | None) -> bool:
        return bool(response) and (
            response.get("retcode") == 0
            or response.get("status") in {"ok", "async"}
        )
