from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from . import prompts, state, users
from .capabilities import render_capability_block
from .character import service as character_service
from .config import Settings
from .db import Database
from .media import image_part
from .memory_recall import build_memory_blocks

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _time_label(hour: int) -> str:
    if 5 <= hour <= 8:
        return "清晨"
    if 9 <= hour <= 11:
        return "上午"
    if 12 <= hour <= 13:
        return "中午"
    if 14 <= hour <= 17:
        return "下午"
    if 18 <= hour <= 22:
        return "晚上"
    return "深夜"


def _time_hint(hour: int) -> str:
    # 不按固定饭点写死，只提醒按真实时间理解日常说法。
    return (
        "吃饭、下班、早晚、日期等日常说法，要结合这里的真实时间理解，"
        "不要凭聊天内容自行脑补成别的时段。"
    )


def _season_label(month: int) -> str:
    if month in {12, 1, 2} or month == 11:
        return "冬季"
    if 3 <= month <= 5:
        return "春季"
    if 6 <= month <= 8:
        return "夏季"
    return "秋季"


def _clip(text: str, limit: int) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def _relative(ts: float | None, now: float) -> str:
    if not ts:
        return "未知"
    seconds = max(0.0, now - float(ts))
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{int(seconds // 60)} 分钟前"
    if seconds < 86400:
        return f"{int(seconds // 3600)} 小时前"
    return f"{int(seconds // 86400)} 天前"


def _until(ts: float | None, now: float) -> str:
    if not ts:
        return "未定"
    seconds = float(ts) - now
    if seconds <= 0:
        return "已到期"
    if seconds < 3600:
        return f"{int(seconds // 60)} 分钟后"
    if seconds < 86400:
        return f"{int(seconds // 3600)} 小时后"
    return f"{int(seconds // 86400)} 天后"


def _format_ts(ts: float | None, settings: Settings) -> str:
    if not ts:
        return "未定"
    return datetime.fromtimestamp(float(ts), settings.tz).strftime("%m-%d %H:%M")


def _text_len(content: Any) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(
            len(str(part.get("text") or ""))
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return 0


class ContextBuilder:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings
        self.plugins = None
        self.role = None

    async def build(
        self,
        user_id: int,
        trigger: str,
        *,
        user_text: str | None = None,
        thought: dict[str, Any] | None = None,
        media: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        now = time.time()
        mood, rel = await state.load_state(self.db, user_id)
        dynamic = await self._dynamic_blocks(
            user_id, trigger, user_text, thought, now, mood, rel
        )
        user = await users.get_user(self.db, user_id)
        role_id = user.get("persona_role_id") if user is not None else None
        role_enabled = True
        if self.plugins is not None:
            role_enabled = await self.plugins.is_enabled_for(user_id, "role")
        if (
            self.role is not None
            and self.role.available
            and role_enabled
        ):
            bot_name = self.role.bot_name_for(user)
            base_system = await self.role.stable_system(
                user_id, bot_name, role_id
            )
        elif self.role is not None:
            bot_name = self.settings.bot_name
            base_system = prompts.stable_system(
                self.settings, bot_name=bot_name, custom=False
            )
        else:
            bot_name = users.bot_name_for(user, self.settings)
            base_system = prompts.stable_system(
                self.settings,
                bot_name=bot_name,
                custom=False,
            )
        system = base_system + "\n\n" + dynamic
        history = await self._history(user_id, trigger, user_text)
        if media and trigger == "user":
            self._apply_media(history, media)

        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        messages.extend(history)
        if trigger == "proactive":
            now_text = self._now_text(now)
            if (
                self.role is not None
                and self.role.available
                and role_enabled
            ):
                cue = self.role.proactive_cue(
                    now_text, thought, user_id, role_id
                )
            elif self.role is not None:
                cue = prompts.proactive_cue(
                    self.settings, now_text, thought, custom=False
                )
            else:
                cue = prompts.proactive_cue(
                    self.settings, now_text, thought, custom=False
                )
            messages.append({"role": "user", "content": cue})

        total = sum(_text_len(m.get("content")) for m in messages)
        while total > self.settings.max_context_chars and len(history) > 6:
            removed = history.pop(0)
            total -= _text_len(removed.get("content"))
        return messages

    def _apply_media(
        self, history: list[dict[str, Any]], media: list[dict[str, Any]]
    ) -> None:
        index = None
        for i in range(len(history) - 1, -1, -1):
            if history[i].get("role") == "user":
                index = i
                break
        if index is None:
            return
        parts: list[dict[str, Any]] = [
            {"type": "text", "text": str(history[index].get("content") or "")}
        ]
        for item in media:
            kind = item.get("kind")
            if kind == "image":
                part = image_part(self.settings.data_dir, item.get("path"))
                if part is not None:
                    parts.append(part)
            elif kind == "video":
                frames = item.get("frames") or []
                transcript = str(item.get("transcript") or "").strip()
                duration = item.get("duration")
                note = "（对方发来一段视频"
                if duration:
                    note += f"，约 {int(float(duration))} 秒"
                note += f"，附 {len(frames)} 张关键帧截图"
                note += f"；音轨转写：{transcript}）" if transcript else "；没有识别到语音）"
                parts.append({"type": "text", "text": note})
                for frame in frames:
                    part = image_part(self.settings.data_dir, frame)
                    if part is not None:
                        parts.append(part)
        history[index]["content"] = parts

    def _now_text(self, now: float) -> str:
        dt = datetime.fromtimestamp(now, self.settings.tz)
        return (
            f"{dt.strftime('%Y-%m-%d %H:%M')} {WEEKDAYS[dt.weekday()]}"
            f"（{self.settings.timezone}）· {_time_label(dt.hour)} · {_season_label(dt.month)}"
        )

    async def _history(
        self, user_id: int, trigger: str, user_text: str | None
    ) -> list[dict[str, Any]]:
        rows = await self.db.recent_messages(user_id, self.settings.recent_messages)
        history: list[dict[str, Any]] = []
        for row in rows:
            role = row.get("role")
            text = str(row.get("text") or "").strip()
            if role not in {"user", "assistant"} or not text:
                continue
            if history and history[-1]["role"] == role:
                history[-1]["content"] += "\n" + text
            else:
                history.append({"role": role, "content": text})

        if trigger == "user":
            if user_text:
                if not history or history[-1]["role"] != "user":
                    history.append({"role": "user", "content": user_text})
                elif user_text not in history[-1]["content"]:
                    history[-1]["content"] += "\n" + user_text
            if history and history[0]["role"] == "assistant":
                history.insert(0, {"role": "user", "content": "（接着之前的聊天）"})
        return history

    async def _dynamic_blocks(
        self,
        user_id: int,
        trigger: str,
        user_text: str | None,
        thought: dict[str, Any] | None,
        now: float,
        mood: dict[str, float],
        rel: dict[str, float],
    ) -> str:
        behavior = await state.get_behavior(self.db, user_id)
        profile = await state.profile_summary(self.db, user_id, now)
        topics = await self.db.list_topics(user_id, ("open", "waiting"))
        thoughts = await self.db.list_pending_thoughts(user_id, 10)

        query = (user_text or "").strip()
        if not query:
            recent = await self.db.recent_messages(user_id, 4)
            for row in reversed(recent):
                if row.get("role") == "user" and str(row.get("text") or "").strip():
                    query = str(row["text"]).strip()
                    break
        if not query and thought:
            query = str(thought.get("topic") or thought.get("reason") or "").strip()
        if not query and topics:
            query = str(topics[0].get("name") or "").strip()

        blocks: list[str] = []
        blocks.append("[关系]\n" + state.render_relationship(rel))
        blocks.extend(
            await character_service.prompt_blocks(self.db, user_id, now=now)
        )
        blocks.append("[关于对方]\n" + profile)
        relationship_prompt = str(
            await self.db.get_state(user_id, "relationship_prompt", "") or ""
        ).strip()
        if relationship_prompt:
            blocks.append("[长期关系与相处]\n" + relationship_prompt)
        address_prompt = str(
            await self.db.get_state(user_id, "address_prompt", "") or ""
        ).strip()
        if address_prompt:
            blocks.append("[称呼]\n" + address_prompt)
        boundary_prompt = str(
            await self.db.get_state(user_id, "boundary_prompt", "") or ""
        ).strip()
        if boundary_prompt:
            blocks.append("[相处边界]\n" + boundary_prompt)
        capability_block = await render_capability_block(
            self.plugins, user_id
        )
        if capability_block:
            blocks.append(capability_block)
        if self.plugins is not None:
            plugin_blocks = await self.plugins.context_blocks(
                user_id=user_id,
                query=query,
                user_text=user_text,
                now=now,
            )
            blocks.extend(plugin_blocks)
        else:
            blocks.extend(
                await build_memory_blocks(
                    self.db,
                    self.settings,
                    user_id,
                    query,
                    user_text,
                )
            )

        if topics:
            lines = []
            for topic in topics:
                check = (
                    f"，下次可看 {_until(topic.get('next_check_at'), now)}"
                    if topic.get("next_check_at")
                    else ""
                )
                lines.append(
                    f"- {topic['name']}（{topic['status']}，重要度 {topic.get('importance', 3)}"
                    f"，上次提到 {_relative(topic.get('last_mentioned'), now)}{check}）"
                )
            blocks.append("[未完成话题]\n" + "\n".join(lines))

        if thoughts:
            proactive_enabled = True
            if self.plugins is not None:
                proactive_enabled = await self.plugins.is_enabled_for(
                    user_id, "proactive"
                )
            if not proactive_enabled:
                thoughts = []
        if thoughts:
            lines = []
            for item in thoughts:
                topic = f"（话题：{item['topic']}）" if item.get("topic") else ""
                lines.append(
                    f"- {_until(item.get('due_at'), now)}到期：{_clip(item.get('reason') or '', 80)}{topic}"
                )
            blocks.append("[待触发]\n" + "\n".join(lines))

        last_interaction = state.render_last_interaction(behavior, now)
        active = state.active_hours_summary(behavior.get("active_hours"))
        now_lines = [
            self._now_text(now),
            last_interaction,
            f"对方的活跃时段（推断）：{active}",
            "时间、季节和时段以这里为准；聊天里提到的“四点半天亮”“大清早”等可能是在说旧事、"
            "回忆或别的时间，不要把它们当成现在。",
        ]
        now_dt = datetime.fromtimestamp(now, self.settings.tz)
        now_label = _time_label(now_dt.hour)
        now_lines.append(_time_hint(now_dt.hour))
        if now_label not in {"清晨", "上午"}:
            now_lines.append(f"现在是{now_label}，不要称现在为“大清早/早上”。")
        if trigger == "proactive":
            now_lines.append("这次不是对方发消息，而是你自己醒来，想看看要不要主动找对方。")
            if thought:
                if thought.get("topic"):
                    now_lines.append(f"触发话题：{thought['topic']}")
                if thought.get("reason"):
                    now_lines.append(f"触发原因：{thought['reason']}")
        else:
            now_lines.append("对方刚发来一条消息。")
        blocks.append("[现在]\n" + "\n".join(now_lines))

        return "\n\n".join(blocks)
