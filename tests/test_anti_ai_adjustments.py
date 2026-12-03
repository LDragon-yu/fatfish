from __future__ import annotations

import asyncio
import time

from raindrops import state, users
from raindrops.character import mbti, mood, service as character_service
from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database
from raindrops.engine import Engine
from raindrops.llm import MockLLM
from raindrops.models import LLMResponse, LLMToolCall
from raindrops.plugins.builtin.anti_ai.plugin import analyze_style_metrics
from raindrops.tools import is_stage_direction, sanitize_outgoing_text
from raindrops.tts import split_for_tts


def test_sanitize_outgoing_text_and_stage_direction():
    poetry = "地锅鸡可以\n\n贴饼子泡汤那口最上头\n\n\n吃完嘴里是不是一股蒜味"
    assert sanitize_outgoing_text(poetry) == (
        "地锅鸡可以\n贴饼子泡汤那口最上头\n吃完嘴里是不是一股蒜味"
    )
    assert sanitize_outgoing_text("这也太**离谱**了吧") == "这也太离谱了吧"
    code = "```\n**keep**\n```"
    assert "**keep**" in sanitize_outgoing_text(code)

    assert is_stage_direction("（刷着视频，没发消息，灯也没关）") is True
    assert is_stage_direction("(叹了口气继续发呆)") is True
    assert is_stage_direction("哈哈哈哈（笑死）") is False
    assert is_stage_direction("在呢") is False


def test_engine_suppresses_stage_direction_on_proactive_and_normalizes_text(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "90001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)

            # 1) proactive 回合只输出括号旁白 → 拦截不发
            proactive_llm = MockLLM(
                script=[LLMResponse(content="（刷着视频，没发消息，灯也没关）")]
            )
            engine = Engine(db, settings, proactive_llm, ContextBuilder(db, settings))
            res = await engine.handle_proactive(
                user_id, {"topic": "自主时间", "reason": "自主时间"}
            )
            assert res.outgoing == []

            # 2) 普通用户回合输出空行散文诗 → 自动压成单换行
            user_llm = MockLLM(script=[LLMResponse(content="不玩\n\n我打游戏很菜")])
            engine2 = Engine(db, settings, user_llm, ContextBuilder(db, settings))
            res2 = await engine2.handle_user_message(user_id, "玩不玩王者荣耀")
            assert len(res2.outgoing) == 1
            assert res2.outgoing[0].text == "不玩\n我打游戏很菜"

            # 3) 调完非发送工具后仅输出括号旁白 → 拦截不发
            tool_llm = MockLLM(
                script=[
                    LLMResponse(
                        content=None,
                        tool_calls=[
                            LLMToolCall(
                                id="t1",
                                name="remember",
                                arguments={"kind": "event", "content": "对方在打游戏"},
                            )
                        ],
                    ),
                    LLMResponse(content="（默默记下来了，先不打扰）"),
                ]
            )
            engine3 = Engine(db, settings, tool_llm, ContextBuilder(db, settings))
            res3 = await engine3.handle_user_message(user_id, "我先打游戏去了")
            assert res3.outgoing == []
        finally:
            await db.close()

    asyncio.run(scenario())


def test_context_truncation_history_normalization_and_slim_prompts(tmp_path):
    from types import SimpleNamespace

    class FakePlugins:
        async def is_enabled_for(self, user_id, plugin_id):
            return True

        def get(self, plugin_id):
            return SimpleNamespace(available=True)

        async def context_blocks(self, **kwargs):
            return []

    async def scenario():
        settings = Settings.for_test(tmp_path)
        settings.max_context_chars = 2600
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "90002")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)

            # 写入多轮较长历史，并混入旧的空行诗歌格式
            for idx in range(12):
                await db.add_message(user_id, "user", f"用户消息 {idx} " + "长" * 120)
                await db.add_message(
                    user_id,
                    "assistant",
                    f"回复 {idx} 第一行\n\n回复 {idx} 第二行\n\n" + "字" * 100,
                )

            builder = ContextBuilder(db, settings)
            builder.plugins = FakePlugins()
            messages = await builder.build(user_id, "user", user_text="玩不玩王者")
            system = str(messages[0]["content"])

            # 历史裁剪生效，不再保留全部 24 条消息
            assert len(messages) < 20
            # 历史中的多空行已被压平
            for msg in messages[1:]:
                assert "\n\n" not in str(msg["content"])
            # 闲聊回合不注入冗长能力说明书、塔罗/RPG 数值或重复的 [说话节奏]，只保留精简 [关系] 与 [情绪]
            assert "[能做的事]" not in system
            assert "【今日牌灵】" not in system
            assert "【你此刻的样子】" not in system
            assert "共 7 档" not in system
            assert "平均" not in system
            assert "[说话节奏]" not in system
            assert "[情绪]" in system

            # 带查询/工具意图的用户消息才注入能力地图
            messages_action = await builder.build(
                user_id, "user", user_text="帮我查下今天有什么新闻"
            )
            assert "[能做的事]" in str(messages_action[0]["content"])

            # 工具按需路由：闲聊只挂核心沟通工具，问日程/查资料时按需挂载对应工具
            engine = Engine(db, settings, MockLLM(), builder)
            casual_tools = {
                t["function"]["name"]
                for t in await engine._tools_for(user_id, trigger="user", user_text="知道啦")
            }
            assert "send_text" in casual_tools
            assert "no_op" in casual_tools
            assert "web_search" not in casual_tools
            assert "remember" not in casual_tools
            assert "update_state" not in casual_tools

            search_tools = {
                t["function"]["name"]
                for t in await engine._tools_for(
                    user_id, trigger="user", user_text="帮我查下今天有什么新闻"
                )
            }
            assert "web_search" in search_tools
            assert "web_fetch" in search_tools
        finally:
            await db.close()

    asyncio.run(scenario())


def test_character_prompts_remove_ai_slop_directives(tmp_path):
    # ENFJ 不再命令模型替对方把话说完再问对不对
    enfj_speak = " ".join(mbti.TYPE_CARDS["ENFJ"]["speak"])
    assert "替对方把话说完" not in enfj_speak

    # mood 平静态不含 RPG 档位和内部基线起因
    calm_state = mood.default_state()
    calm_state["cause"] = "归档重建后的稳定基线"
    calm_prompt = mood.prompt_block(calm_state)
    assert "共 7 档" not in calm_prompt
    assert "归档重建" not in calm_prompt

    # 平静基线下 character_service.prompt_blocks 保持极简，不灌入塔罗与冗余演戏块
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "90003")
            user_id = int(user["id"])
            blocks = await character_service.prompt_blocks(db, user_id)
            joined = "\n".join(blocks)
            assert "【今日牌灵】" not in joined
            assert "【此刻的我】" not in joined
        finally:
            await db.close()

    asyncio.run(scenario())


def test_tts_splits_newlines_and_strips_emoji_markers():
    # 短句按换行合并时补停顿逗号，防止“在\n说”粘成“在说”
    assert split_for_tts("在\n说") == ["在，说"]
    # 较长多行无句号文本按换行拆成自然语音段
    text = "地锅鸡确实挺香的\n贴饼子泡汤那口最上头\n你吃完嘴里是不是一股蒜味"
    chunks = split_for_tts(text)
    assert len(chunks) >= 2
    assert all("\n" not in c for c in chunks)
    # 剥离 QQ 表情标记，不让 TTS 朗读方括号
    assert split_for_tts("[QQ表情:菜狗] 笑死我了") == ["笑死我了"]


def test_anti_ai_style_metrics():
    samples = [
        {"text": "单机好\n\n没人催你\n\n别熬夜太晚"},
        {"text": "行吧\n那你去吧\n别摔键盘"},
        {"text": "（刷着视频，没发消息）"},
        {"text": "哈哈哈哈笑死"},
    ]
    metrics = analyze_style_metrics(samples)
    assert metrics["total"] == 4
    assert metrics["blank_line_msgs"] == 1
    assert metrics["multi_line_3plus"] == 2
    assert metrics["nag_bie"] == 2
    assert metrics["xing_starter"] == 1
    assert metrics["haha_or_emoji"] == 1
    assert metrics["stage_dirs"] == 1
    assert "含空行分段" in metrics["summary"]
