from __future__ import annotations

import asyncio

from raindrops import state, users
from raindrops.config import Settings
from raindrops.db import Database
from raindrops.llm import MockLLM
from raindrops.plugins.base import PluginContext
from raindrops.plugins.builtin.voice import VoicePlugin
from raindrops.tools import ToolExecutor


def test_voice_plugin_defaults_and_settings(tmp_path):
    settings = Settings.for_test(tmp_path)
    settings.siliconflow_api_key = "test-sf-key"
    settings.mimo_api_key = "test-mimo-key"
    settings.voice_probability = 0.4
    settings.tts_max_chars = 222

    plugin = VoicePlugin()
    defaults = plugin.default_settings(settings)
    assert defaults["siliconflow_api_key"] == "test-sf-key"
    assert defaults["mimo_api_key"] == "test-mimo-key"
    assert defaults["voice_probability"] == 0.4
    assert defaults["tts_max_chars"] == 222


def test_voice_plugin_builds_settings_and_tts(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.siliconflow_api_key = "core-key"
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            plugin = VoicePlugin()
            values = plugin.default_settings(settings)
            values["siliconflow_api_key"] = "plugin-key"
            values["voice_probability"] = 0.75
            values["tts_max_chars"] = 123
            ctx = PluginContext(
                db=db,
                settings=settings,
                llm=MockLLM(),
                user_id=user_id,
                values=values,
            )
            await plugin.start(ctx)
            try:
                assert plugin.available is True
                assert plugin.voice_settings is not None
                assert plugin.voice_settings.siliconflow_api_key == "plugin-key"
                assert plugin.voice_probability == 0.75
                assert plugin.max_chars == 123
                service = await plugin.tts_for(user_id)
                assert service is not None
                assert service.available()
            finally:
                await plugin.stop()
                assert plugin.available is False
        finally:
            await db.close()

    asyncio.run(scenario())


def test_tool_executor_uses_voice_plugin_and_downgrades_when_disabled(tmp_path):
    class FakeVoice:
        def __init__(self, available: bool):
            self.available = available
            self.voice_probability = 1.0
            self.max_chars = 100

    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            executor = ToolExecutor(db, settings, 1, voice=FakeVoice(True))
            result = await executor.execute("send_text", {"text": "你好"})
            assert result["kind"] == "voice"
            assert executor.outgoing[-1].kind == "voice"

            executor = ToolExecutor(db, settings, 1, voice=FakeVoice(False))
            result = await executor.execute("send_voice", {"text": "你好"})
            assert result["kind"] == "text"
            assert executor.outgoing[-1].kind == "text"
        finally:
            await db.close()

    asyncio.run(scenario())
