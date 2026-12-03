from __future__ import annotations

import asyncio

from raindrops import state, users
from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database
from raindrops.engine import Engine
from raindrops.llm import MockLLM, split_thinking_tags
from raindrops.models import LLMResponse, LLMToolCall
from raindrops.tools import (
    detect_thinking_leak,
    fallback_strip_thinking_leak,
    sanitize_outgoing_text,
)


REAL_LEAK_SAMPLE = (
    "这么早就下班了？上的是夜班吧\n"
    "（我要不要发\"这么快\"之类的）\n"
    "嗯，那就回：这个点下班 是夜班？\n"
    "不过前面聊健身房，可能他是轮班。简单自然一点。这个点就下班了？你这是上的夜班吧"
)


def test_split_thinking_tags_handles_paired_orphan_and_unclosed():
    text, thought = split_thinking_tags("<think>先想一下时间线</think>\n刚下班啊")
    assert text == "刚下班啊"
    assert thought == "先想一下时间线"

    text2, thought2 = split_thinking_tags("时间不对，可能是夜班</think>\n这个点下班啊？")
    assert text2 == "这个点下班啊？"
    assert thought2 == "时间不对，可能是夜班"

    text3, thought3 = split_thinking_tags("<thought>思考被截断了")
    assert text3 == ""
    assert thought3 == "思考被截断了"

    text4, thought4 = split_thinking_tags("哈哈哈哈笑死")
    assert text4 == "哈哈哈哈笑死"
    assert thought4 is None


def test_detect_and_fallback_strip_thinking_leak():
    assert detect_thinking_leak(REAL_LEAK_SAMPLE) == "paren_meta"
    assert (
        fallback_strip_thinking_leak(REAL_LEAK_SAMPLE)
        == "这个点就下班了？你这是上的夜班吧"
    )

    multi_line_final = (
        "（我要不要回他呢）\n"
        "简单自然一点。\n"
        "刚下班啊\n"
        "赶紧去吃饭吧"
    )
    assert detect_thinking_leak(multi_line_final) == "paren_meta"
    assert fallback_strip_thinking_leak(multi_line_final) == "刚下班啊\n赶紧去吃饭吧"

    en_leak = "User just said he got off work.\nLight response.\n这个点就下班啦？"
    assert detect_thinking_leak(en_leak) == "en_meta"
    assert fallback_strip_thinking_leak(en_leak) == "这个点就下班啦？"

    # 显式思考标签会在 sanitize_outgoing_text 直接剥离
    assert sanitize_outgoing_text("<think>内心活动</think>\n我也在吃饭") == "我也在吃饭"

    # 正常口语括号吐槽不能误判
    assert detect_thinking_leak("点了什么\n（虽然我今晚可能也就一碗面）") is None
    assert detect_thinking_leak("（别接我这茬 你先吃）") is None
    assert detect_thinking_leak("直接去看模型推理的时候注意力怎么分布的") is None


def test_engine_guards_content_and_tool_thinking_leaks(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "91001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)

            # 1) content 含显式 <think> 标签 → 自动剥离并写入 decision.reasoning
            llm_tag = MockLLM(
                script=[
                    LLMResponse(
                        content="<think>现在是上午，可能是夜班</think>\n这个点下班啊"
                    )
                ]
            )
            engine1 = Engine(db, settings, llm_tag, ContextBuilder(db, settings))
            res1 = await engine1.handle_user_message(user_id, "我下班啦")
            assert [item.text for item in res1.outgoing] == ["这个点下班啊"]
            decisions1 = await db.recent_decisions(user_id, 1)
            assert "现在是上午，可能是夜班" in decisions1[0]["reasoning"]

            # 2) content 含自然语言思考泄漏 + 二次净化成功
            llm_rewrite = MockLLM(
                script=[
                    LLMResponse(content=REAL_LEAK_SAMPLE),
                    LLMResponse(content="这个点就下班了？你这是上的夜班吧"),
                ]
            )
            engine2 = Engine(db, settings, llm_rewrite, ContextBuilder(db, settings))
            res2 = await engine2.handle_user_message(user_id, "我下班啦")
            assert [item.text for item in res2.outgoing] == [
                "这个点就下班了？你这是上的夜班吧"
            ]
            decisions2 = await db.recent_decisions(user_id, 1)
            assert "思考泄漏已拦截" in decisions2[0]["reasoning"]

            # 3) content 含自然语言思考泄漏 + 二次净化不可用 → 规则兜底提取最终定稿
            llm_fallback = MockLLM(script=[LLMResponse(content=REAL_LEAK_SAMPLE)])
            engine3 = Engine(db, settings, llm_fallback, ContextBuilder(db, settings))
            res3 = await engine3.handle_user_message(user_id, "我下班啦")
            assert [item.text for item in res3.outgoing] == [
                "这个点就下班了？你这是上的夜班吧"
            ]

            # 4) send_voice / send_burst 工具参数中混入思考泄漏 → 同样被拦截清洗
            llm_tool = MockLLM(
                script=[
                    LLMResponse(
                        content=None,
                        tool_calls=[
                            LLMToolCall(
                                id="call_voice_1",
                                name="send_voice",
                                arguments={"text": REAL_LEAK_SAMPLE, "delay": 0},
                            )
                        ],
                    )
                ]
            )
            engine4 = Engine(db, settings, llm_tool, ContextBuilder(db, settings))
            res4 = await engine4.handle_user_message(user_id, "我下班啦")
            assert len(res4.outgoing) == 1
            assert res4.outgoing[0].kind == "voice"
            assert res4.outgoing[0].text == "这个点就下班了？你这是上的夜班吧"
        finally:
            await db.close()

    asyncio.run(scenario())
