from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import prompts, state, users
from .character import service as character_service
from .config import Settings
from .context import ContextBuilder
from .db import Database
from .llm import LLMClient, split_thinking_tags
from .media import describe_emoji as describe_emoji_file
from .media import describe_image as describe_image_file
from .media import describe_video as describe_video_files
from .media import extract_image_text as extract_image_text_file
from .models import TurnResult
from .tools import (
    TOOL_PLUGIN,
    TOOLS,
    ToolExecutor,
    detect_thinking_leak,
    fallback_strip_thinking_leak,
    is_stage_direction,
    sanitize_outgoing_text,
)
from .tts import TTSService

logger = logging.getLogger(__name__)


class EventBus:
    """Fan-out outgoing turns to connected WebChat clients."""

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue[TurnResult]] = set()

    def subscribe(self) -> asyncio.Queue[TurnResult]:
        queue: asyncio.Queue[TurnResult] = asyncio.Queue()
        self._queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[TurnResult]) -> None:
        self._queues.discard(queue)

    def publish(self, result: TurnResult) -> None:
        for queue in list(self._queues):
            queue.put_nowait(result)


class Engine:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        llm: LLMClient,
        context: ContextBuilder,
        tts: TTSService | None = None,
    ):
        self.db = db
        self.settings = settings
        self.llm = llm
        self.vision_llm = llm
        self.qwen_vision = None
        self.context = context
        self.tts = tts
        self.tts_for: (
            Callable[[int], Awaitable[TTSService | None]] | None
        ) = None
        self.web = None
        self.plugins = None
        self.voice = None
        self.role = None
        self.proactive = None
        self.bus = EventBus()
        self.lock = asyncio.Lock()
        self.last_error: str | None = None

    @property
    def is_busy(self) -> bool:
        return self.lock.locked()

    async def handle_user_message(
        self,
        user_id: int,
        text: str,
        *,
        channel: str = "text",
        source_id: str | None = None,
        media: list[dict[str, Any]] | None = None,
    ) -> TurnResult:
        text = (text or "").strip()
        if not text:
            return TurnResult(trigger="user", user_id=int(user_id))
        if source_id and await self.db.message_exists(user_id, source_id):
            return TurnResult(trigger="user", duplicate=True, user_id=int(user_id))

        async with self.lock:
            now = time.time()
            if source_id and await self.db.message_exists(user_id, source_id):
                return TurnResult(trigger="user", duplicate=True, user_id=int(user_id))
            await state.tick(self.db, user_id, now, self.settings.tz)
            behavior = await state.get_behavior(self.db, user_id)
            last_owner_at = float(behavior.get("last_user_ts") or 0)
            meta = {"media": media} if media else None
            await self.db.add_message(
                user_id,
                "user",
                text,
                channel=channel,
                source_id=source_id,
                ts=now,
                meta=meta,
            )
            await state.record_user_message(self.db, user_id, now, self.settings.tz)
            try:
                await character_service.on_user_message(
                    self.db,
                    user_id,
                    text,
                    now=now,
                    last_owner_at=last_owner_at,
                )
            except Exception:  # noqa: BLE001 - character state is best effort
                logger.exception("人格/心情回合处理失败 user=%s", user_id)
            messages = await self.context.build(
                user_id, "user", user_text=text, media=media
            )
            result = await self._run_turn(
                user_id,
                "user",
                messages,
                now=now,
                summary=text[:200],
                user_text=text,
            )
            if self.plugins is not None:
                try:
                    await self.plugins.on_turn(user_id, now)
                except Exception:  # noqa: BLE001 - plugins are best effort
                    logger.exception("插件回合钩子失败 user=%s", user_id)
            return result

    async def handle_proactive(
        self, user_id: int, thought: dict[str, Any] | None = None
    ) -> TurnResult:
        async with self.lock:
            now = time.time()
            await state.tick(self.db, user_id, now, self.settings.tz)
            messages = await self.context.build(user_id, "proactive", thought=thought)
            summary = ""
            if thought:
                summary = str(thought.get("topic") or thought.get("reason") or "主动思考")
            result = await self._run_turn(
                user_id,
                "proactive",
                messages,
                now=now,
                summary=summary[:200],
                thought=thought,
            )
            return result

    async def describe_image(self, path: Path) -> str:
        """One-sentence description appended after the [图片] placeholder."""
        if not self.settings.media_describe:
            return ""
        try:
            return await describe_image_file(self.vision_llm, path)
        except Exception as exc:  # noqa: BLE001 - description is best effort
            logger.warning("图片描述生成失败：%s", exc)
            return ""

    async def extract_image_text(self, path: Path) -> str:
        """OCR for incoming images; a one-line description loses screenshot text."""
        if not self.settings.media_describe:
            return ""
        if self.qwen_vision is not None and getattr(
            self.qwen_vision, "available", False
        ):
            try:
                return await self.qwen_vision.extract_text(path)
            except Exception as exc:  # noqa: BLE001 - OCR is best effort
                logger.warning("图片 OCR 失败：%s", exc)
                return ""
        try:
            return await extract_image_text_file(self.vision_llm, path)
        except Exception as exc:  # noqa: BLE001 - OCR is best effort
            logger.warning("图片 OCR 失败：%s", exc)
            return ""

    async def describe_sticker(self, path: Path) -> str:
        """Short description for an incoming image sticker."""
        if not self.settings.media_describe:
            return ""
        try:
            return await describe_emoji_file(self.vision_llm, path)
        except Exception as exc:  # noqa: BLE001 - description is best effort
            logger.warning("表情包描述生成失败：%s", exc)
            return ""

    async def describe_video(
        self,
        frames: list[Path],
        transcript: str = "",
        duration: float | None = None,
        video_path: Path | None = None,
    ) -> str:
        """One-sentence description appended after the [视频] placeholder."""
        if not self.settings.media_describe:
            return ""
        if self.qwen_vision is not None and getattr(
            self.qwen_vision, "available", False
        ):
            extra = ""
            if duration:
                extra += f"，约 {int(float(duration))} 秒"
            if transcript:
                extra += f"，音轨转写：{transcript[:600]}"
            prompt = (
                f"这是对方发来的一段视频{extra}。"
                "用一句简短的中文描述视频里发生了什么、人物在做什么。"
                "只输出这一句话，不要引号，不要解释。"
            )
            if video_path is not None:
                try:
                    desc = await self.qwen_vision.describe_video_file(
                        video_path, prompt
                    )
                    if desc:
                        return desc
                except Exception as exc:  # noqa: BLE001 - fall back to frames
                    logger.warning("千问原生视频描述失败，回退关键帧：%s", exc)
            if frames:
                try:
                    desc = await self.qwen_vision.describe_frames(
                        frames, prompt
                    )
                    if desc:
                        return desc
                except Exception as exc:  # noqa: BLE001 - fall back to DeepSeek
                    logger.warning("千问视频帧描述失败，回退 DeepSeek：%s", exc)
        try:
            return await describe_video_files(
                self.vision_llm, frames, transcript, duration
            )
        except Exception as exc:  # noqa: BLE001 - description is best effort
            logger.warning("视频描述生成失败：%s", exc)
            return ""

    async def describe_animation(self, frames: list[Path]) -> str:
        """Description for an animated sticker (GIF/WebP)."""
        if not self.settings.media_describe or not frames:
            return ""
        if (
            self.qwen_vision is not None
            and getattr(self.qwen_vision, "available", False)
        ):
            prompt = (
                "这是同一个动态表情包的连续几帧。"
                "用一句不超过 20 字的中文描述它在做什么、表达什么情绪。"
                "只输出这一句话，不要引号，不要解释。"
            )
            try:
                desc = await self.qwen_vision.describe_frames(
                    frames, prompt, max_frames=6, max_tokens=120
                )
                if desc:
                    return desc
            except Exception as exc:  # noqa: BLE001 - fallback to first frame
                logger.warning("千问动图描述失败，回退首帧：%s", exc)
        try:
            return await describe_emoji_file(self.vision_llm, frames[0])
        except Exception as exc:  # noqa: BLE001 - description is best effort
            logger.warning("动图首帧描述失败：%s", exc)
            return ""

    async def precheck_thought(
        self, user_id: int, thought: dict[str, Any]
    ) -> dict[str, Any]:
        """在真正触发待办前，检查话题是否已经被最近的聊天覆盖。

        返回 action: fire / cancel / revise。
        预检失败时默认 fire，避免误吞主动消息。
        """
        created = float(thought.get("created_at") or 0)
        messages = await self.db.messages_since(user_id, created, 40)
        lines: list[str] = []
        for row in messages:
            text = str(row.get("text") or "").strip()
            if not text:
                continue
            who = "你" if row.get("role") == "assistant" else "对方"
            lines.append(f"{who}：{text[:180]}")
        if not lines:
            return {"action": "fire", "reason": "安排之后没有新聊天"}
        if len(lines) > 30:
            lines = lines[-30:]

        scheduled = (
            datetime.fromtimestamp(created, self.settings.tz).strftime("%m-%d %H:%M")
            if created
            else "未知"
        )
        reason = str(thought.get("reason") or "").strip() or "主动想想"
        topic = str(thought.get("topic") or "").strip()
        prompt = f"""你是主动消息预检器。下面是原本安排在 {scheduled} 的主动消息，以及从安排之后到现在的聊天记录。
判断这条待办现在是否还值得发。

规则：
- 如果聊天已经覆盖了待办的核心内容（例如已经聊过组会、已经知道对方吃了），不要再提；能保留的只有仍然自然、未被覆盖的部分。
- 如果现在明显不合适（对方在忙、已经道晚安、话题已经结束），可以取消。
- 不确定就保留原样。

只输出 JSON，不要解释：
{{"action":"fire|cancel|revise","reason":"一句话原因","new_reason":"改写后的待办原因（revise 时必填）","new_topic":"改写后的话题（可空）"}}

待办原因：{reason}
待办话题：{topic or "无"}
聊天记录：
{chr(10).join(lines)}"""
        try:
            response = await self.llm.chat(
                [
                    {
                        "role": "system",
                        "content": "你是主动消息预检器，只输出 JSON。",
                    },
                    {"role": "user", "content": prompt},
                ]
            )
        except Exception as exc:  # noqa: BLE001 - 预检失败不阻塞主动消息
            logger.warning("主动思考预检失败，按原计划触发：%s", exc)
            return {"action": "fire", "reason": f"预检失败：{exc}"}

        content = str(response.content or "").strip()
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            logger.warning("主动思考预检返回无法解析，按原计划触发：%s", content[:200])
            return {"action": "fire", "reason": "预检返回无法解析"}
        try:
            payload = json.loads(content[start : end + 1])
        except (TypeError, ValueError):
            logger.warning("主动思考预检 JSON 解析失败，按原计划触发")
            return {"action": "fire", "reason": "预检 JSON 解析失败"}

        action = str(payload.get("action") or "").strip().lower()
        if action not in {"fire", "cancel", "revise"}:
            action = "fire"
        result = {
            "action": action,
            "reason": str(payload.get("reason") or "")[:200],
            "new_reason": str(payload.get("new_reason") or "").strip(),
            "new_topic": str(payload.get("new_topic") or "").strip(),
        }
        if action == "revise" and not result["new_reason"]:
            result["action"] = "fire"
            result["reason"] = "预检建议改写但未给新原因"
        logger.info(
            "主动思考预检 user=%s action=%s reason=%s",
            user_id,
            result["action"],
            result["reason"],
        )
        return result

    async def _plugin_values(
        self, user_id: int, plugin_id: str
    ) -> dict[str, Any] | None:
        if self.plugins is None:
            return None
        try:
            return await self.plugins.user_plugin_values(
                int(user_id), plugin_id
            )
        except Exception:  # noqa: BLE001 - per-user values are best effort
            logger.exception("读取插件用户配置失败：%s", plugin_id)
            return None

    async def _clean_outgoing_text(
        self,
        text: str,
        *,
        user_id: int,
        user_text: str | None,
        reasoning_parts: list[str],
        source: str,
    ) -> str:
        """发送前统一防线：剥离思考标签，并在检测到思考/草稿泄漏时自动净化。"""
        stripped, inline_reasoning = split_thinking_tags(text)
        if inline_reasoning:
            reasoning_parts.append(
                f"[{source} 思考标签已剥离]\n{inline_reasoning}"
            )
        cleaned = sanitize_outgoing_text(stripped)
        if not cleaned:
            return ""
        leak_reason = detect_thinking_leak(cleaned)
        if not leak_reason:
            return cleaned

        logger.warning(
            "检测到外发文本疑似混入思考过程，触发净化 user=%s source=%s reason=%s preview=%r",
            user_id,
            source,
            leak_reason,
            cleaned[:160],
        )
        reasoning_parts.append(
            f"[{source} 思考泄漏已拦截:{leak_reason}]\n{cleaned}"
        )

        rewritten = ""
        try:
            context_hint = (
                f"对方刚说：{user_text[:200]}\n\n" if user_text else ""
            )
            rewrite_prompt = (
                f"{context_hint}"
                "下面这段待发送聊天文本混入了模型的内心思考、犹豫、草稿或自我提醒。\n"
                "请只提取最后定稿要发给对方的话，删掉所有思考过程、括号自言自语和改稿痕迹。\n"
                "不要解释，不要加引号，不要编造新内容；如果整段纯属内心旁白没有要发的话，只输出空内容。\n\n"
                f"待净化文本：\n{cleaned}"
            )
            resp = await self.llm.chat(
                [
                    {
                        "role": "system",
                        "content": "你是聊天消息净化器。只输出最终要发给对方的话，绝不输出思考过程或解释。",
                    },
                    {"role": "user", "content": rewrite_prompt},
                ],
                tools=None,
                temperature=0.0,
                max_tokens=300,
            )
            rewritten_raw, _ = split_thinking_tags(str(resp.content or ""))
            rewritten = sanitize_outgoing_text(rewritten_raw)
        except Exception as exc:  # noqa: BLE001 - 净化失败回退到确定性清理
            logger.warning("思考泄漏二次净化失败，改用规则清理：%s", exc)
            rewritten = ""

        if (
            rewritten
            and not detect_thinking_leak(rewritten)
            and not is_stage_direction(rewritten)
        ):
            return rewritten
        return fallback_strip_thinking_leak(cleaned)

    async def _run_turn(
        self,
        user_id: int,
        trigger: str,
        messages: list[dict[str, Any]],
        *,
        now: float,
        summary: str,
        thought: dict[str, Any] | None = None,
        user_text: str | None = None,
    ) -> TurnResult:
        plugin_values: dict[str, dict[str, Any]] = {}
        if self.plugins is not None:
            for plugin_id in ("voice", "web", "proactive"):
                if plugin_id not in self.plugins.plugins:
                    continue
                values = await self._plugin_values(user_id, plugin_id)
                if values:
                    plugin_values[plugin_id] = values
        executor = ToolExecutor(
            self.db,
            self.settings,
            user_id,
            web=self.web,
            voice=self.voice,
            proactive=self.proactive,
            plugins=self.plugins,
            plugin_values=plugin_values,
            thought_topic=str((thought or {}).get("topic") or ""),
        )
        executor.reset(now)
        all_calls = []
        reasoning_parts: list[str] = []
        error: str | None = None
        no_op_seen = False
        tools = await self._tools_for(
            user_id, trigger=trigger, user_text=user_text
        )

        for _round in range(max(1, self.settings.max_tool_rounds)):
            try:
                response = await self.llm.chat(messages, tools=tools)
            except Exception as exc:  # noqa: BLE001 - fall back to a short text
                error = f"{type(exc).__name__}: {exc}"
                self.last_error = error
                logger.exception("模型调用失败，发送兜底文本")
                user = await users.get_user(self.db, user_id)
                role_id = (
                    user.get("persona_role_id") if user is not None else None
                )
                role_enabled = True
                if self.plugins is not None:
                    role_enabled = await self.plugins.is_enabled_for(
                        user_id, "role"
                    )
                if (
                    self.role is not None
                    and self.role.available
                    and role_enabled
                ):
                    bot_name = self.role.bot_name_for(user)
                    fallback = self.role.fallback_error_text(
                        user_id, bot_name, role_id
                    )
                elif self.role is not None:
                    bot_name = self.settings.bot_name
                    fallback = prompts.fallback_error_text(
                        self.settings,
                        bot_name=bot_name,
                        custom=False,
                    )
                else:
                    bot_name = users.bot_name_for(user, self.settings)
                    fallback = prompts.fallback_error_text(
                        self.settings,
                        bot_name=bot_name,
                        custom=False,
                    )
                await executor.execute(
                    "send_text",
                    {
                        "text": fallback,
                        "delay": 0,
                    },
                    now=now,
                )
                break

            if response.reasoning:
                reasoning_parts.append(response.reasoning)

            if response.tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": response.content or "",
                        "tool_calls": [call.to_openai() for call in response.tool_calls],
                    }
                )
                for call in response.tool_calls:
                    all_calls.append(call)
                    exec_args = call.arguments
                    if call.name in {"send_text", "send_voice"} and isinstance(
                        exec_args, dict
                    ):
                        guarded = await self._clean_outgoing_text(
                            str(exec_args.get("text") or ""),
                            user_id=user_id,
                            user_text=user_text,
                            reasoning_parts=reasoning_parts,
                            source=call.name,
                        )
                        exec_args = {**exec_args, "text": guarded}
                    elif call.name == "send_burst" and isinstance(
                        exec_args, dict
                    ):
                        raw_items = exec_args.get("messages")
                        if isinstance(raw_items, list):
                            cleaned_items = []
                            for item in raw_items:
                                if isinstance(item, dict):
                                    guarded = await self._clean_outgoing_text(
                                        str(item.get("text") or ""),
                                        user_id=user_id,
                                        user_text=user_text,
                                        reasoning_parts=reasoning_parts,
                                        source="send_burst",
                                    )
                                    if guarded:
                                        cleaned_items.append(
                                            {**item, "text": guarded}
                                        )
                                else:
                                    cleaned_items.append(item)
                            exec_args = {**exec_args, "messages": cleaned_items}
                    result = await executor.execute(
                        call.name, exec_args, now=now
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": json.dumps(result, ensure_ascii=False),
                        }
                    )
                names = {call.name for call in response.tool_calls}
                if "no_op" in names:
                    no_op_seen = True
                    break
                if any(name.startswith("send_") for name in names):
                    # The model already expressed its outgoing messages.
                    # Sending is terminal for this turn to avoid duplicate sends.
                    break
                # Bookkeeping only (remember/topic/tag/state): let the model
                # take one more round in case it wants to speak after updating.
                continue

            if response.content and not executor.outgoing and not no_op_seen:
                cleaned_content = await self._clean_outgoing_text(
                    response.content,
                    user_id=user_id,
                    user_text=user_text,
                    reasoning_parts=reasoning_parts,
                    source="content",
                )
                # 主动触发或刚做完后台动作时，若模型仅输出括号旁白（如“（刷着视频，没发消息）”），
                # 视为内部动作记录而非对外发言，避免把旁白泄露到 QQ。
                if cleaned_content and (
                    (trigger == "proactive" or bool(all_calls))
                    and is_stage_direction(cleaned_content)
                ):
                    logger.info(
                        "拦截纯旁白输出，不对外发送 user=%s trigger=%s",
                        user_id,
                        trigger,
                    )
                elif cleaned_content:
                    await executor.execute(
                        "send_text", {"text": cleaned_content, "delay": 0}, now=now
                    )
            break

        if self.tts_for is not None:
            tts = await self.tts_for(user_id)
        else:
            tts = self.tts
        if tts is not None:
            for item in executor.outgoing:
                if item.kind != "voice":
                    continue
                try:
                    audio = await tts.synthesize(
                        item.text, voice=item.voice or "siliconflow"
                    )
                    item.meta["audio_path"] = str(audio)
                except Exception as exc:  # noqa: BLE001 - fall back to text
                    item.meta["tts_error"] = f"{type(exc).__name__}: {exc}"
                    logger.warning("TTS 合成失败，将回退文字：%s", exc)
                message_id = item.meta.get("message_id")
                if message_id:
                    await self.db.update_message_meta(int(message_id), item.meta)

        await state.record_assistant_turn(
            self.db,
            user_id,
            now,
            proactive=(trigger == "proactive"),
            outgoing_count=len(executor.outgoing),
        )
        if executor.outgoing:
            try:
                await character_service.on_assistant_message(
                    self.db,
                    user_id,
                    "\n".join(item.text for item in executor.outgoing),
                    trigger=trigger,
                    now=now,
                )
            except Exception:  # noqa: BLE001 - character state is best effort
                logger.exception("人格/心情回复处理失败 user=%s", user_id)

        decision = {
            "trigger": trigger,
            "thought": thought,
            "calls": [
                {"name": call.name, "arguments": call.arguments} for call in all_calls
            ],
            "outgoing": [
                {
                    "kind": item.kind,
                    "text": item.text[:200],
                    "delay": item.delay,
                    "voice": item.voice,
                    "audio": bool(item.meta.get("audio_path")),
                    "tts_error": item.meta.get("tts_error"),
                }
                for item in executor.outgoing
            ],
            "error": error,
        }
        reasoning_text = "\n\n".join(
            part.strip() for part in reasoning_parts if part and part.strip()
        )[:6000]
        await self.db.log_decision(
            user_id,
            trigger,
            summary,
            decision,
            model="mock" if self.settings.mock_llm else self.settings.deepseek_model,
            reasoning=reasoning_text,
        )

        result = TurnResult(
            outgoing=executor.outgoing,
            tool_calls=all_calls,
            trigger=trigger,
            error=error,
            user_id=int(user_id),
        )
        if result.outgoing:
            self.bus.publish(result)
        return result

    def _tools(self) -> list[dict[str, Any]]:
        """核心工具 + 插件工具；联网插件停用时移除外部的 web 工具。"""
        tools = list(TOOLS)
        if self.plugins is not None:
            tools.extend(self.plugins.tool_definitions())
        if self.web is not None and not getattr(self.web, "available", True):
            disabled = {"web_search", "web_fetch"}
            tools = [
                tool
                for tool in tools
                if tool.get("function", {}).get("name") not in disabled
            ]
        return self._dedupe_tools(tools)

    async def _tools_for(
        self,
        user_id: int,
        *,
        trigger: str = "proactive",
        user_text: str | None = None,
    ) -> list[dict[str, Any]]:
        """按用户级插件开关与当前消息意图裁剪工具集；日常闲聊只挂载核心发送工具。"""
        tools = list(TOOLS)
        if self.plugins is not None:
            disabled: set[str] = set()
            for name, plugin_id in TOOL_PLUGIN.items():
                if not await self.plugins.is_enabled_for(user_id, plugin_id):
                    disabled.add(name)
            if disabled:
                tools = [
                    tool
                    for tool in tools
                    if tool.get("function", {}).get("name") not in disabled
                ]
            tools.extend(await self.plugins.tool_definitions_for(user_id))
        if self.web is not None and not getattr(self.web, "available", True):
            tools = [
                tool
                for tool in tools
                if tool.get("function", {}).get("name")
                not in {"web_search", "web_fetch"}
            ]
        unique = self._dedupe_tools(tools)
        if trigger == "user":
            allowed = self._allowed_tools_for_user_text(user_text)
            unique = [
                tool
                for tool in unique
                if str(tool.get("function", {}).get("name") or "") in allowed
            ]
        return unique

    @staticmethod
    def _allowed_tools_for_user_text(user_text: str | None) -> set[str]:
        """闲聊默认只暴露 6 个核心沟通工具，其余能力按消息意图按需挂载。"""
        from .life.service import needs_life_context

        allowed: set[str] = {
            "send_text",
            "send_voice",
            "send_burst",
            "search_stickers",
            "send_sticker",
            "no_op",
        }
        text = str(user_text or "").strip().lower()
        if not text:
            return allowed
        if needs_life_context(text):
            allowed.update(
                {
                    "update_status",
                    "update_schedule",
                    "lookup_life_profile",
                    "get_daily_schedule",
                }
            )
        if any(
            k in text
            for k in (
                "http", "www.", "查", "搜", "新闻", "论文", "天气", "官网", "链接",
                "多少钱", "是什么", "什么时候", "百科", "最新", "哪年", "真假",
            )
        ):
            allowed.update({"web_search", "web_fetch"})
        if any(
            k in text
            for k in (
                "claude", "agent", "研究", "写代码", "写个", "做个", "帮我查",
                "查一下", "调研", "综述", "任务", "系统学习",
            )
        ):
            allowed.update({"ask_claude", "check_claude_task"})
        if any(
            k in text
            for k in (
                "记住", "别忘", "记一下", "忘了", "别记", "忘掉", "删掉",
                "过敏", "生日", "我喜欢", "我不吃", "以后", "其实我",
            )
        ):
            allowed.update({"remember", "forget", "update_tag"})
        if any(
            k in text
            for k in (
                "提醒", "到时候", "几点", "明天", "后天", "下周", "约好",
                "等通知", "面试", "考试", "开会", "答辩", "复试",
            )
        ):
            allowed.update(
                {"schedule_think", "open_topic", "update_topic", "close_topic"}
            )
        if any(
            k in text
            for k in ("啥梗", "什么梗", "啥意思", "什么意思", "黑话", "缩写", "梗", "何意味")
        ):
            allowed.add("search_meme_wiki")
        if any(k in text for k in ("抖音", "刷视频", "短视频", "douyin")):
            allowed.add("browse_douyin")
        return allowed

    @staticmethod
    def _dedupe_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for tool in tools:
            name = str(tool.get("function", {}).get("name") or "")
            if name and name in seen:
                continue
            if name:
                seen.add(name)
            unique.append(tool)
        return unique
