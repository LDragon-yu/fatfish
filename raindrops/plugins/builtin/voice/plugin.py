from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any, Mapping

from .... import voices
from ....asr import build_asr
from ....config import Settings
from ....tts import TTSService, build_tts
from ...base import Plugin, PluginContext, SettingField


def _text(value: Any, default: str = "") -> str:
    return str(value if value is not None else default).strip()


class VoicePlugin(Plugin):
    id = "voice"
    name = "语音"
    version = "1.0.0"
    description = "TTS / ASR provider、密钥、音色档案和语音概率；音色库在左侧独立入口。"
    data_page = "voices"
    default_enabled = True
    settings_schema = (
        SettingField(
            "siliconflow_api_key",
            "SiliconFlow API Key",
            "secret",
            "",
            help="TTS 与 ASR 共用；留空不修改。",
        ),
        SettingField(
            "siliconflow_base_url",
            "SiliconFlow Base URL",
            "text",
            "https://api.siliconflow.cn/v1",
        ),
        SettingField(
            "siliconflow_asr_model",
            "ASR 模型",
            "text",
            "FunAudioLLM/SenseVoiceSmall",
        ),
        SettingField(
            "siliconflow_tts_model",
            "SiliconFlow TTS 模型",
            "text",
            "FunAudioLLM/CosyVoice2-0.5B",
        ),
        SettingField(
            "siliconflow_tts_mode",
            "SiliconFlow 合成模式",
            "select",
            "references",
            options=("references", "upload", "auto"),
        ),
        SettingField(
            "siliconflow_tts_reference",
            "参考音频路径",
            "text",
            "",
            help="references 模式的参考音频；相对路径按项目根目录解析。",
        ),
        SettingField(
            "siliconflow_tts_reference_text",
            "参考音频逐字稿路径",
            "text",
            "",
        ),
        SettingField(
            "siliconflow_tts_speed",
            "SiliconFlow 语速",
            "float",
            0.8,
            min=0.5,
            max=1.5,
            step=0.05,
        ),
        SettingField(
            "siliconflow_voice_file",
            "上传音色缓存文件",
            "text",
            "",
        ),
        SettingField("mimo_api_key", "MiMo API Key", "secret", ""),
        SettingField(
            "mimo_base_url", "MiMo Base URL", "text", "https://api.xiaomimimo.com/v1"
        ),
        SettingField("mimo_tts_model", "MiMo TTS 模型", "text", "mimo-v2.5-tts"),
        SettingField("mimo_tts_voice", "MiMo 预置音色名", "text", "茉莉"),
        SettingField(
            "mimo_clone_model",
            "MiMo 克隆模型",
            "text",
            "mimo-v2.5-tts-voiceclone",
        ),
        SettingField("mimo_voice_sample", "MiMo 参考音频路径", "text", ""),
        SettingField("breeze_api_key", "Breeze Blue API Key", "secret", ""),
        SettingField(
            "breeze_base_url", "Breeze Base URL", "text", "https://api.breeze.blue"
        ),
        SettingField("breeze_tts_model", "Breeze TTS 模型", "text", "breeze-tts-2"),
        SettingField(
            "breeze_language_code",
            "Breeze 语言",
            "text",
            "zh",
            help="例如 zh、en。",
        ),
        SettingField(
            "tts_max_chars",
            "单条语音最大字数",
            "int",
            300,
            min=50,
            max=2000,
        ),
        SettingField(
            "voice_probability",
            "文字回复转语音概率",
            "float",
            0.2,
            min=0.0,
            max=1.0,
            step=0.05,
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self.voice_settings: Settings | None = None
        self.asr = None
        self._core: Settings | None = None
        self._db = None
        self._values: dict[str, Any] = {}
        self._tts_cache: dict[int, TTSService | None] = {}
        self._running = False

    def default_settings(self, core: Settings) -> dict[str, Any]:
        return {
            "siliconflow_api_key": core.siliconflow_api_key,
            "siliconflow_base_url": core.siliconflow_base_url,
            "siliconflow_asr_model": core.siliconflow_asr_model,
            "siliconflow_tts_model": core.siliconflow_tts_model,
            "siliconflow_tts_mode": core.siliconflow_tts_mode,
            "siliconflow_tts_reference": str(core.siliconflow_tts_reference),
            "siliconflow_tts_reference_text": str(core.siliconflow_tts_reference_text),
            "siliconflow_tts_speed": core.siliconflow_tts_speed,
            "siliconflow_voice_file": str(core.siliconflow_voice_file),
            "mimo_api_key": core.mimo_api_key,
            "mimo_base_url": core.mimo_base_url,
            "mimo_tts_model": core.mimo_tts_model,
            "mimo_tts_voice": core.mimo_tts_voice,
            "mimo_clone_model": core.mimo_clone_model,
            "mimo_voice_sample": str(core.mimo_voice_sample),
            "breeze_api_key": core.breeze_api_key,
            "breeze_base_url": core.breeze_base_url,
            "breeze_tts_model": core.breeze_tts_model,
            "breeze_language_code": core.breeze_language_code,
            "tts_max_chars": core.tts_max_chars,
            "voice_probability": core.voice_probability,
        }

    @property
    def available(self) -> bool:
        if not self._running or self.voice_settings is None:
            return False
        return bool(
            self.voice_settings.siliconflow_api_key
            or self.voice_settings.mimo_api_key
            or self.voice_settings.breeze_api_key
        )

    @property
    def voice_probability(self) -> float:
        try:
            value = float(self._values.get("voice_probability", 0.0))
        except (TypeError, ValueError):
            value = 0.0
        return max(0.0, min(1.0, value))

    @property
    def max_chars(self) -> int:
        try:
            return max(50, int(self._values.get("tts_max_chars", 300)))
        except (TypeError, ValueError):
            return 300

    def _build_settings(self) -> Settings:
        if self._core is None:
            raise RuntimeError("语音插件尚未启动")
        core = self._core
        values = self._values

        def text(key: str, default: str = "") -> str:
            return _text(values.get(key), default)

        def path(key: str, fallback: Path) -> Path:
            raw = text(key)
            if not raw:
                return fallback
            value = Path(raw).expanduser()
            return value if value.is_absolute() else (core.root / value)

        try:
            speed = float(values.get("siliconflow_tts_speed", core.siliconflow_tts_speed))
        except (TypeError, ValueError):
            speed = core.siliconflow_tts_speed
        speed = max(0.5, min(1.5, speed))
        try:
            max_chars = int(values.get("tts_max_chars", core.tts_max_chars))
        except (TypeError, ValueError):
            max_chars = core.tts_max_chars
        max_chars = max(50, min(2000, max_chars))
        try:
            probability = float(values.get("voice_probability", core.voice_probability))
        except (TypeError, ValueError):
            probability = core.voice_probability
        probability = max(0.0, min(1.0, probability))

        return dataclasses.replace(
            core,
            siliconflow_api_key=text("siliconflow_api_key", core.siliconflow_api_key),
            siliconflow_base_url=text(
                "siliconflow_base_url", core.siliconflow_base_url
            ).rstrip("/"),
            siliconflow_asr_model=text(
                "siliconflow_asr_model", core.siliconflow_asr_model
            ),
            siliconflow_tts_model=text(
                "siliconflow_tts_model", core.siliconflow_tts_model
            ),
            siliconflow_tts_mode=text(
                "siliconflow_tts_mode", core.siliconflow_tts_mode
            ),
            siliconflow_tts_reference=path(
                "siliconflow_tts_reference", core.siliconflow_tts_reference
            ),
            siliconflow_tts_reference_text=path(
                "siliconflow_tts_reference_text",
                core.siliconflow_tts_reference_text,
            ),
            siliconflow_tts_speed=speed,
            siliconflow_voice_file=path(
                "siliconflow_voice_file", core.siliconflow_voice_file
            ),
            mimo_api_key=text("mimo_api_key", core.mimo_api_key),
            mimo_base_url=text("mimo_base_url", core.mimo_base_url).rstrip("/"),
            mimo_tts_model=text("mimo_tts_model", core.mimo_tts_model),
            mimo_tts_voice=text("mimo_tts_voice", core.mimo_tts_voice),
            mimo_clone_model=text("mimo_clone_model", core.mimo_clone_model),
            mimo_voice_sample=path("mimo_voice_sample", core.mimo_voice_sample),
            breeze_api_key=text("breeze_api_key", core.breeze_api_key),
            breeze_base_url=text("breeze_base_url", core.breeze_base_url).rstrip("/"),
            breeze_tts_model=text("breeze_tts_model", core.breeze_tts_model),
            breeze_language_code=text(
                "breeze_language_code", core.breeze_language_code
            )
            or "zh",
            tts_max_chars=max_chars,
            voice_probability=probability,
        )

    async def start(self, ctx: PluginContext) -> None:
        self._core = ctx.settings
        self._db = ctx.db
        self._values = dict(ctx.values)
        self.voice_settings = self._build_settings()
        self.asr = build_asr(self.voice_settings)
        self._tts_cache.clear()
        self._running = True

    async def stop(self) -> None:
        self._running = False
        self.asr = None
        self._tts_cache.clear()

    async def on_settings_changed(self, values: Mapping[str, Any]) -> None:
        self._values = dict(values)
        if self._core is None:
            return
        self.voice_settings = self._build_settings()
        self._tts_cache.clear()
        if self._running:
            self.asr = build_asr(self.voice_settings)

    async def ensure_profile(self, user_id: int) -> dict[str, Any]:
        if not self.available or self._db is None:
            return {}
        return await voices.ensure_default_profile(
            self._db, self.voice_settings, int(user_id)
        )

    async def active_profile(self, user_id: int) -> dict[str, Any] | None:
        if self._db is None:
            return None
        return await voices.get_active(self._db, int(user_id))

    def build_tts_for_profile(self, profile: dict[str, Any] | None) -> TTSService | None:
        if not self.available or self.voice_settings is None:
            return None
        return build_tts(self.voice_settings, profile)

    async def tts_for(self, user_id: int) -> TTSService | None:
        if not self.available or self._db is None or self.voice_settings is None:
            return None
        user_id = int(user_id)
        if user_id in self._tts_cache:
            return self._tts_cache[user_id]
        profile = await voices.get_active(self._db, user_id)
        if profile is None:
            profile = await voices.ensure_default_profile(
                self._db, self.voice_settings, user_id
            )
        service = build_tts(self.voice_settings, profile) if profile else None
        self._tts_cache[user_id] = service
        return service

    async def reload(self, user_id: int | None = None) -> None:
        self._tts_cache.clear()
        if self._running and self.voice_settings is not None:
            self.asr = build_asr(self.voice_settings)
