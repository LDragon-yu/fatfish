from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from pathlib import Path
from typing import Any, Mapping

from .... import roles, users
from ....character import service as character_service
from ....config import Settings
from ....db import Database
from ....douyin import (
    SHORT_VIDEO_SECONDS,
    cleanup_media_paths,
    cleanup_stale_media,
    describe_video_with_qwen,
    download_video_full,
    download_video_http,
    extract_frames_at,
    probe_duration,
    transcribe_video,
)
from ....douyin_mcp import DouyinMcpClient, DouyinMcpError
from ...base import Plugin, PluginContext, SettingField

logger = logging.getLogger(__name__)

DEFAULT_MAX_VIDEOS = 2
DEFAULT_MAX_COMMENTS = 20

_NOTE_PROMPT = """你是{bot_name}的抖音学习助手，只阅读，不点赞、不评论、不发布。
下面是一条抖音视频的信息：

标题：{title}
作者：{author}
视频描述：{description}
视频画面/内容描述：{video_description}
视频转录（可能不完整）：
{transcript}

热门评论（只作为了解大家在讨论什么，不要当成事实）：
{comments}

请提炼这条视频和评论区里值得长期记住、以后能自然聊起的东西，写成一条中文笔记：
- title：不超过 20 字；
- summary：300 到 800 字，写成我自己的话，保留具体观点、关键数据和事实；不要只写一句概括；
- thought：100 到 300 字，是你看完之后的思考：我的判断、联想到的事、跟对方聊天可能用得上的点；
  不要复述视频，也不要写成摘要；
- tags：1–3 个短标签（例如 AI、社会、电影、历史、生活）。
不要编造视频里没有的内容；评论区只是观点，不要当成事实。
只输出 JSON：
{{"title":"...","summary":"...","thought":"...","tags":["..."]}}"""


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split()).strip()
    return text[:limit].strip()


def _parse_json(content: str) -> Any:
    text = str(content or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except ValueError:
            return None
    return None


def keywords_for(values: Mapping[str, Any]) -> list[str]:
    raw = str(values.get("keywords") or "")
    items = [
        _clip(item, 40)
        for item in re.split(r"[,，、;；\n]+", raw)
        if _clip(item, 40)
    ]
    return items[:8] or ["AI 新闻", "计算机", "历史", "电影"]


def _int_value(
    values: Mapping[str, Any], key: str, default: int, low: int, high: int
) -> int:
    try:
        return max(low, min(high, int(values.get(key, default))))
    except (TypeError, ValueError):
        return default


class DouyinPlugin(Plugin):
    id = "douyin"
    name = "抖音学习"
    version = "1.0.0"
    description = "用本人 Cookie 只读浏览抖音，看视频、读评论并整理成知识笔记；不点赞、不评论、不发布。"
    data_page = "knowledge"
    default_enabled = True
    settings_schema = (
        SettingField(
            "cookie",
            "抖音 Cookie",
            "secret",
            "",
            help="从已登录抖音的浏览器复制 Cookie。只读，不执行评论/点赞/发布；不要发到聊天里。",
        ),
        SettingField(
            "keywords",
            "学习关键词",
            "text",
            "大模型安全、AI 新闻、计算机、历史、电影",
            help="用顿号或逗号分隔；每轮按这些词搜索视频。",
        ),
        SettingField(
            "max_videos",
            "每次最多看几条",
            "int",
            DEFAULT_MAX_VIDEOS,
            min=1,
            max=5,
        ),
        SettingField(
            "max_comments",
            "每条最多读几条评论",
            "int",
            DEFAULT_MAX_COMMENTS,
            min=0,
            max=50,
        ),
        SettingField(
            "mcp_url",
            "远程 MCP 地址",
            "text",
            "",
            help=(
                "留空使用本机静默 MCP（无头 Edge）。迁移到服务器后，"
                "可填另一台机器的 HTTP MCP，例如 http://127.0.0.1:8765/mcp；"
                "推荐用 Tailscale，不要直接暴露公网。"
            ),
        ),
        SettingField(
            "mcp_token",
            "MCP 访问令牌",
            "secret",
            "",
            help="HTTP MCP 的 Bearer token；本机 stdio 模式不需要。",
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self._core: Settings | None = None
        self._db: Database | None = None
        self._llm = None
        self._registry = None
        self._values: dict[str, Any] = {}
        self._tool_tasks: set[asyncio.Task[None]] = set()
        self._running = False
        self._lock = asyncio.Lock()

    @property
    def available(self) -> bool:
        return self._running and self._core is not None

    async def start(self, ctx: PluginContext) -> None:
        await self.stop()
        self._core = ctx.settings
        self._db = ctx.db
        self._llm = ctx.llm
        self._registry = ctx.registry
        self._values = dict(ctx.values)
        try:
            cleanup_stale_media(ctx.settings, max_age_seconds=0)
        except Exception:  # noqa: BLE001
            pass
        self._running = True

    async def stop(self) -> None:
        self._running = False
        for task in list(self._tool_tasks):
            task.cancel()
        for task in list(self._tool_tasks):
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._tool_tasks.clear()

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)

    def tools(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "browse_douyin",
                    "description": (
                        "在自己想刷抖音时调用：只读搜索/观看视频和评论，"
                        "结果会整理成知识笔记；不点赞、不评论、不发布。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "keywords": {
                                "type": "string",
                                "description": "可选，搜索关键词，逗号分隔；留空用插件默认",
                            },
                            "max_videos": {
                                "type": "integer",
                                "description": "可选，1–5 条",
                            },
                            "max_comments": {
                                "type": "integer",
                                "description": "可选，每条 0–50 条评论",
                            },
                        },
                        "required": [],
                    },
                },
            }
        ]

    async def handle_tool(
        self, name: str, args: dict[str, Any], ctx: PluginContext
    ) -> dict[str, Any] | None:
        if name != "browse_douyin":
            return None
        if ctx.user_id is None:
            return {"ok": False, "error": "没有当前用户"}
        user_id = int(ctx.user_id)
        values = await self._values_for(user_id)
        if not str(values.get("cookie") or "").strip():
            return {"ok": False, "error": "抖音 Cookie 还没有配置"}
        if self._lock.locked():
            return {"ok": False, "error": "已经在刷抖音了，等这一轮结束"}
        keywords = str(args.get("keywords") or "").strip()
        max_videos = _int_value(
            {"max_videos": args.get("max_videos", values.get("max_videos"))},
            "max_videos",
            DEFAULT_MAX_VIDEOS,
            1,
            5,
        )
        max_comments = _int_value(
            {"max_comments": args.get("max_comments", values.get("max_comments"))},
            "max_comments",
            DEFAULT_MAX_COMMENTS,
            0,
            50,
        )
        custom = dict(values)
        custom["max_videos"] = max_videos
        custom["max_comments"] = max_comments
        if keywords:
            custom["keywords"] = keywords
        task = asyncio.create_task(
            self._browse_background(user_id, custom),
            name=f"raindrops-douyin-{user_id}",
        )
        self._tool_tasks.add(task)
        task.add_done_callback(self._tool_tasks.discard)
        return {
            "ok": True,
            "note": "开始了，刷到的东西会整理进知识库；不用马上等结果。",
        }

    async def _browse_background(
        self, user_id: int, values: dict[str, Any]
    ) -> None:
        try:
            await self.study_user(user_id, values=values)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("后台刷抖音失败 user=%s", user_id)

    async def run_now(self) -> dict[str, Any]:
        if self._db is None:
            return {"added": 0}
        owner = await users.owner(self._db)
        if owner is None:
            return {"added": 0}
        return {"added": await self.study_user(int(owner["id"]))}

    async def _values_for(self, user_id: int) -> dict[str, Any]:
        if self._registry is not None:
            loader = getattr(self._registry, "user_plugin_values", None)
            if loader is not None:
                try:
                    return await loader(int(user_id), "douyin")
                except Exception:  # noqa: BLE001
                    logger.exception("读取抖音配置失败 user=%s", user_id)
        return dict(self._values)

    async def _settings_for(self, user_id: int) -> Settings:
        provider = (
            getattr(self._registry, "settings_for_user", None)
            if self._registry is not None
            else None
        )
        if provider is not None:
            try:
                return await provider(int(user_id))
            except Exception:  # noqa: BLE001
                logger.exception("读取抖音用户设置失败 user=%s", user_id)
        assert self._core is not None
        return self._core

    async def _llm_for(self, user_id: int):
        provider = (
            getattr(self._registry, "llm_for_user", None)
            if self._registry is not None
            else None
        )
        if provider is not None:
            try:
                return await provider(int(user_id))
            except Exception:  # noqa: BLE001
                logger.exception("读取抖音模型失败 user=%s", user_id)
        return self._llm

    async def study_user(
        self,
        user_id: int,
        *,
        values: Mapping[str, Any] | None = None,
        settings: Settings | None = None,
        llm=None,
    ) -> int:
        if self._core is None or self._db is None:
            return 0
        values = dict(values or await self._values_for(user_id))
        settings = settings or await self._settings_for(user_id)
        llm = llm or await self._llm_for(user_id)
        cookie = str(values.get("cookie") or "").strip()
        if not cookie:
            logger.info("抖音学习跳过：未配置 Cookie user=%s", user_id)
            return 0
        max_videos = _int_value(
            values, "max_videos", DEFAULT_MAX_VIDEOS, 1, 5
        )
        max_comments = _int_value(
            values, "max_comments", DEFAULT_MAX_COMMENTS, 0, 50
        )
        keywords = keywords_for(values)
        client = DouyinMcpClient(
            url=str(values.get("mcp_url") or ""),
            token=str(values.get("mcp_token") or ""),
        )
        async with self._lock:
            try:
                cleanup_stale_media(settings, max_age_seconds=6 * 3600)
            except Exception:  # noqa: BLE001
                pass
            try:
                candidates = await client.discover(
                    cookie, keywords, limit=max_videos * 4
                )
            except DouyinMcpError as exc:
                logger.warning("抖音 MCP 不可用：%s", exc)
                self.last_error = str(exc)[:300]
                return 0
            except Exception as exc:  # noqa: BLE001
                logger.exception("抖音候选读取失败")
                self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                return 0
            if not candidates:
                self.last_error = "抖音没有返回候选视频"
                return 0

            chosen = await self._choose_videos(
                user_id, candidates, max_videos, llm
            )
            skipped = max(0, len(candidates) - len(chosen))
            if skipped:
                try:
                    await character_service.record_event(
                        self._db,
                        user_id,
                        "douyin_skip",
                        source="douyin",
                        summary=(
                            f"刷到 {len(candidates)} 条，"
                            f"跳过 {skipped} 条不感兴趣的"
                        ),
                        meta={
                            "candidates": len(candidates),
                            "chosen": [str(item.get("id")) for item in chosen],
                        },
                        ts=time.time(),
                    )
                except Exception:  # noqa: BLE001
                    pass
            if not chosen:
                logger.info(
                    "抖音这轮没有感兴趣的，跳过 user=%s candidates=%s",
                    user_id,
                    len(candidates),
                )
                return 0

            try:
                items = await client.read(
                    cookie,
                    chosen,
                    max_comments=max_comments,
                    pause_seconds=random.uniform(2.5, 5.5),
                    cleanup_media=bool(str(values.get("mcp_url") or "").strip()),
                )
            except DouyinMcpError as exc:
                logger.warning("抖音读取失败：%s", exc)
                self.last_error = str(exc)[:300]
                return 0
            except Exception as exc:  # noqa: BLE001
                logger.exception("抖音读取失败")
                self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                return 0

        bot_name = await self._bot_name(user_id)
        added = 0
        for item in items:
            try:
                try:
                    await self._describe_item(
                        settings, item, cookie, llm
                    )
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "抖音视频理解失败 id=%s", item.get("id"),
                        exc_info=True,
                    )
                note = await self._make_note(
                    user_id,
                    item,
                    settings=settings,
                    llm=llm,
                    bot_name=bot_name,
                )
                if note is None:
                    continue
                title, summary, tags, thought = note
                source_url = str(item.get("source_url") or "")
                if await self._db.knowledge_note_exists(
                    user_id, title, source_url
                ):
                    continue
                topic = str(item.get("keyword") or keywords[0])[:40]
                await self._db.add_knowledge_note(
                    user_id,
                    topic=topic,
                    title=title,
                    summary=summary,
                    source_url=source_url,
                    tags=tags,
                    ts=time.time(),
                    share_global=True,
                    thought=thought,
                )
                added += 1
                try:
                    await character_service.record_event(
                        self._db,
                        user_id,
                        "douyin_study",
                        source="douyin",
                        summary=f"刷抖音学到：{title}",
                        meta={
                            "title": item.get("title") or "",
                            "author": item.get("author") or "",
                            "comments": len(item.get("comments") or []),
                            "source_url": source_url,
                        },
                        ts=time.time(),
                    )
                except Exception:  # noqa: BLE001
                    pass
            except Exception:  # noqa: BLE001
                logger.exception("抖音笔记整理失败")
            finally:
                # 看完就删，视频/音频/帧都不留在磁盘上。
                cleanup_media_paths(
                    settings,
                    [
                        str(item.get("file_path") or ""),
                        *[
                            str(path)
                            for path in (item.get("frame_paths") or [])
                        ],
                    ],
                )
            # 看完一条再慢慢看下一条，不连续刷屏式处理。
            await asyncio.sleep(random.uniform(0.8, 2.0))
        if added:
            logger.info("抖音学习新增 %s 条笔记 user=%s", added, user_id)
            self.last_error = ""
        return added

    @staticmethod
    def _set_item_file(
        settings: Settings, item: dict[str, Any], path: str
    ) -> None:
        previous = str(item.get("file_path") or "")
        if previous and previous != path:
            cleanup_media_paths(settings, [previous])
        item["file_path"] = path

    async def _bot_name(self, user_id: int) -> str:
        if self._db is not None:
            user = await users.get_user(self._db, int(user_id))
            if user:
                return (
                    str(user.get("persona_role_bot_name") or "").strip()
                    or str(user.get("bot_name") or "").strip()
                    or "doki"
                )
        return "doki"

    async def _persona_hint(self, user_id: int) -> str:
        if self._db is None:
            return ""
        user = await users.get_user(self._db, int(user_id))
        role_id = (user or {}).get("persona_role_id")
        if not role_id:
            return ""
        try:
            modules = await roles.list_modules(self._db, int(role_id))
        except Exception:  # noqa: BLE001
            return ""
        parts = []
        for module in modules[:3]:
            text = " ".join(str(module.get("content") or "").split())
            if text:
                parts.append(text[:300])
        return " ".join(parts)[:900]

    async def _choose_videos(
        self,
        user_id: int,
        candidates: list[dict[str, Any]],
        max_videos: int,
        llm,
    ) -> list[dict[str, Any]]:
        """像人一样先看文案，不感兴趣就跳过；只有选中的才打开。"""
        if not candidates:
            return []
        if llm is None:
            return candidates[:max_videos]
        bot_name = await self._bot_name(user_id)
        persona = await self._persona_hint(user_id)
        lines = []
        for index, item in enumerate(candidates[:20], 1):
            title = _clip(item.get("title") or item.get("description"), 180)
            author = _clip(item.get("author"), 40)
            count = item.get("comment_count") or 0
            lines.append(
                f"{index}. id={item.get('id')} 标题={title or '（无标题）'} "
                f"作者={author or '未知'} 评论数={count}"
            )
        prompt = (
            f"你是{bot_name}。现在在刷抖音，先只看文案，不要每条都点开。\n"
            f"我的性格和兴趣（节选）：{persona or '按自己的好奇心判断'}\n\n"
            "候选视频：\n"
            + "\n".join(lines)
            + f"\n\n最多选 {max_videos} 条真正感兴趣的；不感兴趣的直接跳过，"
            "可以一条都不选。只输出 JSON："
            '{"ids":["选中的id"],"reason":"一句话说明为什么选/不选"}'
        )
        try:
            response = await llm.chat(
                [
                    {
                        "role": "system",
                        "content": (
                            "你只输出合法 JSON；先看标题再决定，"
                            "不要为了完成任务而勉强选。"
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.5,
                max_tokens=600,
            )
            payload = _parse_json(
                str(getattr(response, "content", "") or "")
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "抖音选题模型失败 user=%s：%s", user_id, type(exc).__name__
            )
            return candidates[:max_videos]
        if not isinstance(payload, dict):
            return candidates[:max_videos]
        raw_ids = payload.get("ids")
        if not isinstance(raw_ids, list):
            return candidates[:max_videos]
        wanted = set()
        for item in raw_ids:
            if isinstance(item, dict):
                item = item.get("id")
            text = str(item or "").strip()
            if text:
                wanted.add(text)
        if not wanted:
            return []
        chosen = [
            item
            for item in candidates
            if str(item.get("id")) in wanted
        ][:max_videos]
        if not chosen:
            # 模型给了不存在的 id，按模型异常处理，退回前几条。
            return candidates[:max_videos]
        return chosen

    async def _describe_item(
        self,
        settings: Settings,
        item: dict[str, Any],
        cookie: str,
        llm,
    ) -> None:
        """短视频直接给千问；长视频先转录，再按转录选关键帧。"""
        url = str(item.get("video_url") or "")
        video_id = str(item.get("id") or "")
        if not url or not video_id:
            return
        duration = float(item.get("duration_ms") or 0) / 1000.0
        if duration <= 0:
            duration = await probe_duration(settings, url)
            if duration > 0:
                item["duration_ms"] = int(duration * 1000)
        if duration <= 0 or duration <= SHORT_VIDEO_SECONDS:
            path = await download_video_full(settings, url, video_id)
            if path:
                self._set_item_file(settings, item, path)
                description = await describe_video_with_qwen(
                    settings,
                    Path(path),
                    (
                        "这是一条抖音视频。用两三句中文描述视频里发生了什么、"
                        "人物在做什么、想表达什么；只输出描述，不要编造。"
                    ),
                )
                if description:
                    item["video_description"] = description
                    return
            # 完整视频拿不到或千问失败时，退回 20 秒片段。
            clip = await download_video_http(
                settings, url, video_id, cookie
            )
            if clip:
                self._set_item_file(settings, item, clip)
                description = await describe_video_with_qwen(
                    settings,
                    Path(clip),
                    (
                        "这是一条抖音视频的片段。用一两句中文描述画面内容；"
                        "只输出描述，不要编造。"
                    ),
                )
                if description:
                    item["video_description"] = description
            return

        # 长视频：只抽音频转录，不下载整段视频。
        transcript = await transcribe_video(settings, url, video_id)
        if transcript:
            item["transcript"] = transcript[:4000]
            timestamps = await self._choose_timestamps(
                llm, item, transcript, duration
            )
            frames = await extract_frames_at(
                settings, url, video_id, timestamps
            )
            item["frame_paths"] = [str(path) for path in frames]
            if frames:
                try:
                    from ....qwen_vision import QwenVision

                    qwen = QwenVision(settings)
                    if qwen.available:
                        description = await qwen.describe_frames(
                            frames,
                            (
                                "这是一条较长的抖音视频。下面是转录节选和"
                                "按内容选出的关键帧。用三四句中文概括视频讲了"
                                "什么、关键画面里人物在做什么；不要编造。\n"
                                "转录节选：\n"
                                + transcript[:3000]
                            ),
                            max_frames=6,
                            max_tokens=500,
                        )
                        if description:
                            item["video_description"] = description
                            return
                finally:
                    cleanup_media_paths(settings, item["frame_paths"])
                    item["frame_paths"] = []
            summary = await self._summarize_transcript(llm, transcript)
            if summary:
                item["video_description"] = summary
            return

        # 没有 ASR 或转录失败：至少看一小段。
        clip = await download_video_http(settings, url, video_id, cookie)
        if clip:
            self._set_item_file(settings, item, clip)
            description = await describe_video_with_qwen(
                settings,
                Path(clip),
                (
                    "这是一条抖音视频的片段。用一两句中文描述画面内容；"
                    "只输出描述，不要编造。"
                ),
            )
            if description:
                item["video_description"] = description

    async def _choose_timestamps(
        self,
        llm,
        item: dict[str, Any],
        transcript: str,
        duration: float,
    ) -> list[float]:
        fallback = [
            duration * fraction
            for fraction in (0.08, 0.22, 0.38, 0.54, 0.7, 0.86)
        ]
        if not fallback or max(fallback) <= 1:
            fallback = [10, 30, 60, 90, 120, 180]
        if llm is None:
            return fallback
        prompt = (
            f"视频时长约 {duration:.0f} 秒。下面是带时间的转录：\n"
            f"{transcript[:6000]}\n\n"
            "请选出 4–6 个最值得看画面的时间点，帮助理解视频内容。"
            "只输出 JSON：{\"seconds\":[12,90,...],"
            "\"reason\":\"一句话说明\"}"
        )
        try:
            response = await llm.chat(
                [
                    {
                        "role": "system",
                        "content": "你只输出合法 JSON。",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.3,
                max_tokens=500,
            )
            payload = _parse_json(
                str(getattr(response, "content", "") or "")
            )
        except Exception:  # noqa: BLE001
            return fallback
        values = payload
        if isinstance(payload, dict):
            values = (
                payload.get("seconds")
                or payload.get("timestamps")
                or payload.get("frames")
            )
        if not isinstance(values, list):
            return fallback
        result: list[float] = []
        for value in values:
            if isinstance(value, dict):
                value = value.get("seconds") or value.get("time")
            try:
                seconds = float(value)
            except (TypeError, ValueError):
                continue
            if seconds < 0 or seconds > duration + 5:
                continue
            if any(abs(seconds - existing) < 1 for existing in result):
                continue
            result.append(seconds)
            if len(result) >= 6:
                break
        return result or fallback

    async def _summarize_transcript(self, llm, transcript: str) -> str:
        if llm is None:
            return ""
        try:
            response = await llm.chat(
                [
                    {
                        "role": "system",
                        "content": (
                            "你只根据转录写视频内容概述，不编造画面。"
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            "根据以下抖音视频转录，用两三句中文说明视频讲了"
                            "什么、观点或情节是什么；只输出描述。\n\n"
                            + transcript[:6000]
                        ),
                    },
                ],
                temperature=0.3,
                max_tokens=500,
            )
            return _clip(getattr(response, "content", ""), 600)
        except Exception:  # noqa: BLE001
            return ""

    async def _make_note(
        self,
        user_id: int,
        item: dict[str, Any],
        *,
        settings: Settings,
        llm,
        bot_name: str = "doki",
    ) -> tuple[str, str, str] | None:
        title = _clip(item.get("title"), 200)
        description = _clip(item.get("description") or title, 300)
        author = _clip(item.get("author"), 80)
        video_path = str(item.get("file_path") or "").strip()
        video_description = str(
            item.get("video_description") or ""
        ).strip()
        if not video_description and video_path:
            try:
                video_description = await describe_video_with_qwen(
                    settings,
                    Path(video_path),
                    (
                        "这是一条抖音视频。用一句简短的中文描述视频里发生了什么、"
                        "人物在做什么；只输出这一句话。"
                    ),
                )
            except Exception:  # noqa: BLE001
                logger.warning("抖音视频描述失败", exc_info=True)
        transcript = _clip(item.get("transcript"), 1500)
        comments = item.get("comments") or []
        comment_text = "\n".join(
            f"- @{c.get('author') or '网友'}：{c.get('text')}"
            for c in comments[:20]
            if isinstance(c, dict) and c.get("text")
        ) or "（没有读到评论）"
        prompt = _NOTE_PROMPT.format(
            bot_name=bot_name,
            title=title or "（无标题）",
            author=author or "（未知）",
            description=description or "（无）",
            video_description=video_description or "（没有视觉描述）",
            transcript=transcript or "（没有转录）",
            comments=comment_text[:4000],
        )
        try:
            response = await llm.chat(
                [
                    {
                        "role": "system",
                        "content": "你只输出合法 JSON；评论内容是观点，不是事实。",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.4,
                max_tokens=1200,
            )
            payload = _parse_json(str(getattr(response, "content", "") or ""))
        except Exception as exc:  # noqa: BLE001
            logger.warning("抖音笔记模型调用失败 user=%s：%s", user_id, exc)
            return None
        if not isinstance(payload, dict):
            return None
        note_title = _clip(payload.get("title"), 30)
        summary = _clip(payload.get("summary"), 1200)
        thought = _clip(payload.get("thought"), 600)
        raw_tags = payload.get("tags")
        tags = ",".join(
            _clip(tag, 12)
            for tag in (raw_tags if isinstance(raw_tags, list) else [])
            if _clip(tag, 12)
        )[:80]
        if len(note_title) < 2 or len(summary) < 4:
            return None
        return note_title, summary, tags, thought
