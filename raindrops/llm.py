from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from typing import Any, Awaitable, Callable, Protocol

from openai import AsyncOpenAI

from .config import Settings
from .models import LLMResponse, LLMToolCall

logger = logging.getLogger(__name__)

_THINK_BLOCK_RE = re.compile(
    r"<(think|thought|thinking|reasoning)\b[^>]*>(.*?)</\1>",
    re.IGNORECASE | re.DOTALL,
)
_THINK_CLOSE_RE = re.compile(
    r"</(?:think|thought|thinking|reasoning)\s*>",
    re.IGNORECASE,
)
_THINK_OPEN_RE = re.compile(
    r"<(?:think|thought|thinking|reasoning)\b[^>]*>",
    re.IGNORECASE,
)


def split_thinking_tags(text: str) -> tuple[str, str | None]:
    """从模型正文剥离显式思考标签（成对标签、孤立闭标签、截断未闭合开标签）。

    返回 (剥离后的正文, 抽出的思考文本或 None)。
    """
    raw = str(text or "")
    if not raw.strip():
        return "", None

    thoughts: list[str] = []

    def _collect(match: re.Match[str]) -> str:
        inner = match.group(2).strip()
        if inner:
            thoughts.append(inner)
        return ""

    cleaned = _THINK_BLOCK_RE.sub(_collect, raw)

    # 若模型省略开标签、直接输出「思考内容...</think>最终回复」，剥离最后一个闭标签及之前内容。
    close_matches = list(_THINK_CLOSE_RE.finditer(cleaned))
    if close_matches:
        last_close = close_matches[-1]
        prefix = cleaned[: last_close.start()].strip()
        if prefix:
            thoughts.append(prefix)
        cleaned = cleaned[last_close.end() :]

    # 若模型在思考中途被截断、留下未闭合 <think>...，剥离其后全部内容。
    open_match = _THINK_OPEN_RE.search(cleaned)
    if open_match:
        tail = cleaned[open_match.end() :].strip()
        if tail:
            thoughts.append(tail)
        cleaned = cleaned[: open_match.start()]

    cleaned = cleaned.strip()
    thought = "\n\n".join(part for part in thoughts if part).strip() or None
    return cleaned, thought


class LLMError(RuntimeError):
    pass


class LLMClient(Protocol):
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse: ...


class OpenAILLM:
    def __init__(
        self,
        settings: Settings,
        on_usage: Callable[[dict[str, int], str], Awaitable[None]] | None = None,
    ):
        self.settings = settings
        self.on_usage = on_usage
        self.client = AsyncOpenAI(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            timeout=90.0,
            max_retries=0,
        )

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.settings.deepseek_model,
            "messages": messages,
            "temperature": (
                self.settings.llm_temperature
                if temperature is None
                else max(0.0, min(2.0, float(temperature)))
            ),
            "max_tokens": int(max_tokens or self.settings.llm_max_tokens),
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = await self.client.chat.completions.create(**kwargs)
                if not response.choices:
                    raise LLMError("模型没有返回 choices")
                message = response.choices[0].message
                reasoning = getattr(message, "reasoning_content", None)
                if not reasoning:
                    extra = getattr(message, "model_extra", None) or {}
                    if isinstance(extra, dict):
                        reasoning = extra.get("reasoning_content")
                reasoning = str(reasoning or "").strip() or None
                tool_calls: list[LLMToolCall] = []
                for call in message.tool_calls or []:
                    raw_args = call.function.arguments or "{}"
                    try:
                        arguments = json.loads(raw_args)
                    except json.JSONDecodeError:
                        arguments = {"_raw": raw_args}
                    if not isinstance(arguments, dict):
                        arguments = {"_value": arguments}
                    tool_calls.append(
                        LLMToolCall(
                            id=call.id or f"call_{uuid.uuid4().hex[:8]}",
                            name=call.function.name,
                            arguments=arguments,
                        )
                    )
                content, inline_reasoning = split_thinking_tags(
                    message.content or ""
                )
                if inline_reasoning:
                    logger.warning("模型正文包含显式思考标签，已自动剥离")
                    reasoning = (
                        f"{reasoning}\n\n{inline_reasoning}"
                        if reasoning
                        else inline_reasoning
                    )
                if not content and not tool_calls:
                    raise LLMError("模型返回了空内容")
                usage = getattr(response, "usage", None)
                usage_dict = None
                if usage is not None:
                    usage_dict = {
                        "prompt_tokens": int(
                            getattr(usage, "prompt_tokens", 0) or 0
                        ),
                        "completion_tokens": int(
                            getattr(usage, "completion_tokens", 0) or 0
                        ),
                        "total_tokens": int(
                            getattr(usage, "total_tokens", 0) or 0
                        ),
                    }
                    if self.on_usage is not None:
                        await self.on_usage(
                            usage_dict, self.settings.deepseek_model
                        )
                return LLMResponse(
                    content=content or None,
                    tool_calls=tool_calls,
                    usage=usage_dict,
                    model=self.settings.deepseek_model,
                    reasoning=reasoning,
                )
            except Exception as exc:  # noqa: BLE001 - retry provider errors
                last_error = exc
                logger.warning("DeepSeek 调用失败（第 %s 次）：%s", attempt + 1, exc)
                if attempt < 2:
                    await asyncio.sleep(1.5 * (attempt + 1))

        raise LLMError(f"DeepSeek 调用失败：{last_error}")


def _call(tool_name: str, **arguments: Any) -> LLMToolCall:
    return LLMToolCall(
        id=f"mock_{uuid.uuid4().hex[:8]}",
        name=tool_name,
        arguments=arguments,
    )


class MockLLM:
    """Deterministic model for local development and tests.

    Accepts an optional script of LLMResponse objects; when the script runs out
    it falls back to simple heuristics.
    """

    def __init__(self, script: list[LLMResponse] | None = None):
        self.script = list(script or [])

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        if self.script:
            return self.script.pop(0)

        last_user = ""
        for message in reversed(messages):
            if message.get("role") == "user":
                last_user = str(message.get("content") or "")
                break

        if "系统触发" in last_user:
            return LLMResponse(
                content=None,
                tool_calls=[
                    _call("no_op", reason="mock：现在先不主动", next_think_minutes=60)
                ],
            )
        if "面试" in last_user or "考试" in last_user or "明天" in last_user:
            return LLMResponse(
                content=None,
                tool_calls=[
                    _call("send_text", text="明天几点呀？", delay=0),
                    _call("send_voice", text="别太紧张，你准备得挺认真的。", delay=1.2),
                    _call("open_topic", name="面试", importance=4, next_check_minutes=1080),
                    _call(
                        "remember",
                        kind="event",
                        content=f"他说：{last_user[:120]}",
                        topic="面试",
                        importance=4,
                    ),
                    _call(
                        "update_state",
                        emotion_deltas={"worry": 2},
                        relationship_deltas={"trust": 1},
                    ),
                ],
            )
        if "语音" in last_user or "声音" in last_user or "晚安" in last_user:
            return LLMResponse(
                content=None,
                tool_calls=[_call("send_voice", text="好呀，你听。", delay=0)],
            )
        if "记住" in last_user:
            return LLMResponse(
                content=None,
                tool_calls=[
                    _call("remember", kind="fact", content=last_user[:200], importance=3),
                    _call("send_text", text="记住啦。", delay=0),
                ],
            )
        if last_user.strip():
            return LLMResponse(
                content=None,
                tool_calls=[_call("send_text", text="嗯嗯，我在听。", delay=0)],
            )
        return LLMResponse(content=None, tool_calls=[_call("no_op", reason="mock：没有输入")])


def build_llm(
    settings: Settings,
    on_usage: Callable[[dict[str, int], str], Awaitable[None]] | None = None,
) -> LLMClient:
    if settings.mock_llm or not settings.deepseek_api_key:
        logger.info("使用 mock 模型（没有 DEEPSEEK_API_KEY 或 RAINDROPS_MOCK_LLM=1）")
        return MockLLM()
    logger.info("使用 DeepSeek 模型：%s", settings.deepseek_model)
    return OpenAILLM(settings, on_usage=on_usage)
