from __future__ import annotations

import asyncio
import dataclasses
import logging
from typing import Any

from . import prompt_review, state, user_settings, users, voices
from .config import Settings
from .context import ContextBuilder
from .db import Database
from .engine import Engine
from .llm import build_llm
from .onebot import OneBotAdapter
from .plugins import PluginRegistry
from .qwen_vision import QwenVision
from .scheduler import Scheduler
from .tts import TTSService


class Runtime:
    """Holds the long-lived services and swaps them on config changes."""

    def __init__(self) -> None:
        self.settings = Settings.load()
        self.db = Database(self.settings.db_path)
        self.context = ContextBuilder(self.db, self.settings)
        self.llm = build_llm(self.settings)
        self.vision_llm = self._build_vision_llm(self.llm)
        self.qwen_vision = QwenVision(self.settings)
        self.asr = None
        self.tts: TTSService | None = None
        self.web = None
        self.engine = Engine(
            self.db,
            self.settings,
            self.llm,
            self.context,
            tts=None,
        )
        self.engine.vision_llm = self.vision_llm
        self.engine.qwen_vision = self.qwen_vision
        self.scheduler = Scheduler(self.engine, self.db, self.settings)
        self.scheduler.engine_for = self.engine_for
        self.plugins = PluginRegistry(self.db, self.settings, self.llm)
        self.scheduler.plugin_values_for = self.plugins.user_plugin_values
        self.voice = self.plugins.get("voice")
        self.web = self.plugins.get("web")
        self.role = self.plugins.get("role")
        self.proactive = self.plugins.get("proactive")
        self.life = self.plugins.get("life")
        self.engine.plugins = self.plugins
        self.engine.voice = self.voice
        self.engine.web = self.web
        self.engine.role = self.role
        self.engine.proactive = self.proactive
        self.scheduler.proactive = self.proactive
        self.scheduler.life = self.life
        self.context.plugins = self.plugins
        self.context.role = self.role
        self.onebot = OneBotAdapter(self.engine, self.settings, asr=None)
        self.onebot.engine_for = self.engine_for
        self._engines: dict[int, Engine] = {}
        self._llm_cache: dict[tuple[Any, ...], Any] = {}
        self._prompt_review_task: asyncio.Task[None] | None = None
        self._started = False

    @property
    def started(self) -> bool:
        return self._started

    @property
    def voice_settings(self) -> Settings:
        if self.voice is not None and self.voice.voice_settings is not None:
            return self.voice.voice_settings
        return self.settings

    @property
    def voice_available(self) -> bool:
        return bool(self.voice is not None and self.voice.available)

    @property
    def web_available(self) -> bool:
        return bool(
            self.web is not None and getattr(self.web, "available", False)
        )

    @property
    def role_available(self) -> bool:
        return bool(self.role is not None and self.role.available)

    @property
    def proactive_active(self) -> bool:
        if self.proactive is not None:
            return bool(self.proactive.available)
        return bool(self.settings.proactive_enabled)

    @property
    def default_bot_name(self) -> str:
        if self.role_available:
            return self.role.default_bot_name
        return self.settings.bot_name

    def bot_name_for(self, user: dict[str, Any] | None) -> str:
        if self.role is not None:
            if self.role.available:
                return self.role.bot_name_for(user)
            return self.settings.bot_name
        return users.bot_name_for(user, self.settings)

    def _build_vision_llm(self, base_llm):
        if self.settings.vision_model == self.settings.deepseek_model:
            return base_llm
        vision_settings = dataclasses.replace(
            self.settings, deepseek_model=self.settings.vision_model
        )
        return build_llm(vision_settings)

    def _sync_voice(self) -> None:
        self.voice = self.plugins.get("voice")
        available = bool(self.voice is not None and self.voice.available)
        self.asr = self.voice.asr if available else None
        self.engine.voice = self.voice
        self.engine.tts_for = self.tts_for
        self.onebot.asr = self.asr

    def sync_voice(self) -> None:
        """插件启停/配置变更后，把 TTS/ASR 状态同步给 Engine/OneBot。"""
        self._sync_voice()

    def _sync_web(self) -> None:
        self.web = self.plugins.get("web")
        self.engine.web = self.web

    def _sync_role(self) -> None:
        self.role = self.plugins.get("role")
        self.engine.role = self.role
        self.context.role = self.role

    def _sync_proactive(self) -> None:
        self.proactive = self.plugins.get("proactive")
        self.life = self.plugins.get("life")
        self.engine.proactive = self.proactive
        self.scheduler.proactive = self.proactive
        self.scheduler.life = self.life

    def sync_web(self) -> None:
        """插件启停/配置变更后，把联网服务同步给 Engine。"""
        self._sync_web()

    def sync_plugins(self) -> None:
        self._sync_voice()
        self._sync_web()
        self._sync_role()
        self._sync_proactive()

    async def ensure_scheduler(self) -> None:
        active = self.proactive_active
        if active and not self.scheduler.is_running:
            await self.scheduler.start()
        elif not active and self.scheduler.is_running:
            await self.scheduler.stop()

    def _wire(self) -> None:
        self.engine.settings = self.settings
        self.engine.llm = self.llm
        self.engine.vision_llm = self.vision_llm
        self.engine.qwen_vision = self.qwen_vision
        self.engine.tts = self.tts
        self.engine.tts_for = self.tts_for
        self.engine.voice = self.voice
        self.engine.web = self.web
        self.engine.role = self.role
        self.engine.proactive = self.proactive
        self.engine.context.settings = self.settings
        self.engine.context.plugins = self.plugins
        self.engine.context.role = self.role
        self.plugins.update_runtime(self.db, self.settings, self.llm)
        self.plugins.set_user_context_providers(
            self.settings_for, self.llm_for
        )
        self.onebot.settings = self.settings
        self.onebot.engine_for = self.engine_for
        self.onebot.asr = self.asr
        self.scheduler.settings = self.settings
        self.scheduler.proactive = self.proactive
        self.scheduler.life = self.life
        self.scheduler.engine_for = self.engine_for
        self.scheduler.plugin_values_for = self.plugins.user_plugin_values

    async def settings_for(self, user_id: int) -> Settings:
        overrides = await user_settings.get_overrides(self.db, int(user_id))
        return user_settings.settings_for(self.settings, overrides)

    def _usage_callback(self, user_id: int):
        async def record(usage: dict[str, int], model: str) -> None:
            try:
                await self.db.record_token_usage(
                    int(user_id),
                    source="llm",
                    model=model,
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(
                        usage.get("completion_tokens") or 0
                    ),
                    total_tokens=int(usage.get("total_tokens") or 0),
                )
            except Exception:  # noqa: BLE001 - usage must not break chat
                logging.getLogger(__name__).exception(
                    "记录 token 用量失败 user=%s", user_id
                )

        return record

    async def llm_for(self, user_id: int):
        settings = await self.settings_for(int(user_id))
        key = (
            int(user_id),
            settings.deepseek_base_url,
            settings.deepseek_api_key,
            settings.deepseek_model,
            settings.mock_llm,
            settings.llm_temperature,
            settings.llm_max_tokens,
        )
        cached = self._llm_cache.get(key)
        if cached is not None:
            return cached
        llm = build_llm(settings, on_usage=self._usage_callback(int(user_id)))
        self._llm_cache[key] = llm
        return llm

    async def vision_llm_for(self, user_id: int):
        settings = await self.settings_for(int(user_id))
        if settings.vision_model == settings.deepseek_model:
            return await self.llm_for(int(user_id))
        vision_settings = dataclasses.replace(
            settings, deepseek_model=settings.vision_model
        )
        key = (
            int(user_id),
            "vision",
            vision_settings.deepseek_base_url,
            vision_settings.deepseek_api_key,
            vision_settings.deepseek_model,
            vision_settings.mock_llm,
        )
        cached = self._llm_cache.get(key)
        if cached is not None:
            return cached
        llm = build_llm(
            vision_settings, on_usage=self._usage_callback(int(user_id))
        )
        self._llm_cache[key] = llm
        return llm

    async def engine_for(self, user_id: int) -> Engine:
        user_id = int(user_id)
        cached = self._engines.get(user_id)
        if cached is not None:
            return cached
        settings = await self.settings_for(user_id)
        llm = await self.llm_for(user_id)
        vision = await self.vision_llm_for(user_id)
        context = ContextBuilder(self.db, settings)
        context.plugins = self.plugins
        context.role = self.role
        engine = Engine(self.db, settings, llm, context, tts=None)
        engine.vision_llm = vision
        engine.qwen_vision = self.qwen_vision
        engine.plugins = self.plugins
        engine.voice = self.voice
        engine.web = self.web
        engine.role = self.role
        engine.proactive = self.proactive
        engine.tts_for = self.tts_for
        engine.bus = self.engine.bus
        self._engines[user_id] = engine
        return engine

    def invalidate_user(self, user_id: int | None = None) -> None:
        if user_id is None:
            self._engines.clear()
            self._llm_cache.clear()
        else:
            self._engines.pop(int(user_id), None)
            self._llm_cache = {
                key: value
                for key, value in self._llm_cache.items()
                if not (key and key[0] == int(user_id))
            }

    async def tts_for(self, user_id: int) -> TTSService | None:
        if self.voice is None or not self.voice.available:
            return None
        if not await self.plugins.is_enabled_for(int(user_id), "voice"):
            return None
        return await self.voice.tts_for(int(user_id))

    async def ensure_user(self, user_id: int) -> None:
        user_id = int(user_id)
        await state.ensure_ready(self.db, user_id)
        if self.voice is not None and self.voice.available:
            profile = await self.voice.ensure_profile(user_id)
            current = await users.get_user(self.db, user_id)
            if (
                profile is not None
                and current is not None
                and current.get("voice_profile_id") is None
            ):
                await voices.assign_profile(
                    self.db, user_id, int(profile["id"])
                )

    async def start(self) -> None:
        if self.db.conn is None:
            await self.db.connect()
        owner = await users.ensure_owner(self.db, self.settings)
        self._wire()
        await self.plugins.start()
        self.sync_plugins()
        for user in await users.active_users(self.db):
            await self.ensure_user(int(user["id"]))
        if owner is not None:
            self.tts = await self.tts_for(int(owner["id"]))
        await self.ensure_scheduler()
        if self._prompt_review_task is None or self._prompt_review_task.done():
            self._prompt_review_task = asyncio.create_task(
                self._prompt_review_loop(), name="raindrops-prompt-review"
            )
        self._started = True

    async def apply_settings(self, new_settings: Settings) -> None:
        self.settings = new_settings
        logging.getLogger().setLevel(
            getattr(logging, new_settings.log_level, logging.INFO)
        )
        if self.db.conn is not None:
            await users.ensure_owner(self.db, new_settings)
        self.llm = build_llm(new_settings)
        self.vision_llm = self._build_vision_llm(self.llm)
        self.qwen_vision = QwenVision(new_settings)
        self.invalidate_user()
        self._wire()
        if self.db.conn is not None:
            await self.plugins.reload_all()
            self.sync_plugins()
            await self.reload_voice()
        await self.ensure_scheduler()

    async def reload_voice(self, user_id: int | None = None) -> None:
        if self.voice is not None and self.voice.available:
            await self.voice.reload()
            await self.voice.ensure_profile(0)
        self._sync_voice()
        owner = await users.owner(self.db)
        self.tts = await self.tts_for(int(owner["id"])) if owner else None

    async def stop(self) -> None:
        if self._prompt_review_task is not None:
            self._prompt_review_task.cancel()
            try:
                await self._prompt_review_task
            except (asyncio.CancelledError, Exception):
                pass
            self._prompt_review_task = None
        await self.plugins.stop()
        self.voice = self.plugins.get("voice")
        self.sync_plugins()
        await self.scheduler.stop()
        await self.db.close()
        self._started = False

    async def _prompt_review_loop(self) -> None:
        while True:
            try:
                if self.plugins is not None:
                    result = await prompt_review.run_due(
                        self.db,
                        settings_for=self.settings_for,
                        llm_for=self.llm_for,
                        values_for=self.plugins.user_plugin_values,
                        enabled_for=self.plugins.is_enabled_for,
                    )
                    if result.get("runs"):
                        logging.getLogger(__name__).info(
                            "定期关系复盘：%s 个用户已更新", result["runs"]
                        )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - background review must not stop runtime
                logging.getLogger(__name__).exception("定期关系复盘循环异常")
            await asyncio.sleep(1800)


runtime = Runtime()
