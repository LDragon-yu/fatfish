from __future__ import annotations

import base64
import logging
from pathlib import Path

from openai import AsyncOpenAI

from .config import Settings
from .media import (
    OCR_PROMPT,
    clean_description,
    clean_ocr_text,
    image_part_for_path,
)

logger = logging.getLogger(__name__)

MAX_FRAMES = 6
DEFAULT_MODEL = "qwen3-vl-plus"


class QwenVision:
    """阿里云百炼 OpenAI 兼容接口，用于动图和视频的多帧理解。"""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.api_key = str(settings.qwen_api_key or "").strip()
        self.base_url = str(settings.qwen_base_url or "").strip().rstrip("/")
        self.model = str(settings.qwen_vl_model or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        self.client = (
            AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout=90.0,
                max_retries=0,
            )
            if self.api_key and self.base_url
            else None
        )

    @property
    def available(self) -> bool:
        return self.client is not None

    async def describe_frames(
        self,
        frames: list[Path],
        prompt: str,
        *,
        max_frames: int = MAX_FRAMES,
        max_tokens: int = 220,
    ) -> str:
        if self.client is None or not frames:
            return ""
        selected = frames
        if len(selected) > max_frames:
            step = max(1, len(selected) // max_frames)
            selected = selected[::step][:max_frames]
        encoded: list[str] = []
        for frame in selected:
            part = image_part_for_path(frame)
            if part is not None:
                encoded.append(str(part["image_url"]["url"]))
        if not encoded:
            return ""
        if len(encoded) > 1:
            # Qwen3-VL 支持把一组帧作为 video 输入，保留时间顺序。
            frame_part = {"type": "video", "video": encoded}
        else:
            frame_part = {
                "type": "image_url",
                "image_url": {"url": encoded[0]},
            }
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        frame_part,
                    ],
                }
            ],
            temperature=0.2,
            max_tokens=max_tokens,
        )
        return self._response_text(response)

    async def describe_video_file(
        self,
        path: Path,
        prompt: str,
        *,
        max_bytes: int = 20 * 1024 * 1024,
        max_tokens: int = 220,
    ) -> str:
        """直接发送本地视频，让 Qwen 自己做服务端抽帧。"""
        if self.client is None:
            return ""
        try:
            if not path.is_file() or path.stat().st_size > max_bytes:
                return ""
            suffix = path.suffix.lower()
            mime = {
                ".mp4": "video/mp4",
                ".m4v": "video/mp4",
                ".mov": "video/quicktime",
                ".webm": "video/webm",
                ".avi": "video/x-msvideo",
                ".mkv": "video/x-matroska",
            }.get(suffix)
            if not mime:
                return ""
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        except OSError:
            return ""
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "video_url",
                            "video_url": {
                                "url": f"data:{mime};base64,{encoded}",
                            },
                        },
                    ],
                }
            ],
            temperature=0.2,
            max_tokens=max_tokens,
        )
        return self._response_text(response)

    async def extract_text(self, path: Path, *, max_tokens: int = 1600) -> str:
        """逐字提取图片文字，不做 120 字摘要截断。"""
        if self.client is None or not Path(path).is_file():
            return ""
        part = image_part_for_path(Path(path))
        if part is None:
            return ""
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": OCR_PROMPT},
                        part,
                    ],
                }
            ],
            temperature=0.0,
            max_tokens=max_tokens,
        )
        return clean_ocr_text(self._raw_text(response))

    @staticmethod
    def _raw_text(response) -> str:
        if not response.choices:
            return ""
        text = response.choices[0].message.content
        if isinstance(text, list):
            text = " ".join(
                str(item.get("text") or "")
                for item in text
                if isinstance(item, dict)
            )
        return str(text or "").strip()

    @classmethod
    def _response_text(cls, response) -> str:
        return clean_description(cls._raw_text(response))

