from __future__ import annotations

import asyncio
import time

from raindrops import users
from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database


def test_context_contains_blocks_and_memory(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await db.add_message(user_id, "user", "明天上午要面试，有点紧张")
            await db.add_message(user_id, "assistant", "明天几点呀？")
            await db.add_fact(
                user_id,
                "event",
                "11-24 上午面试，他有点紧张",
                topic="面试",
                importance=4,
            )
            await db.upsert_tag(
                user_id,
                "喜欢语音",
                "是",
                confidence=0.8,
                evidence="7/10 条是语音",
            )
            await db.upsert_topic(
                user_id, "面试", importance=4, next_check_at=time.time() + 3600
            )

            builder = ContextBuilder(db, settings)
            messages = await builder.build(
                user_id, "user", user_text="我有点担心面试"
            )
            system = messages[0]["content"]

            assert "[关系]" in system
            assert "[情绪]" in system
            assert "[长期记忆]" in system
            assert "[未完成话题]" in system
            assert "面试" in system
            # 与当前话题无关的用户标签不在闲聊回合硬塞
            assert "喜欢语音" not in system
            assert "[现在]" in system
            assert messages[-1]["role"] == "user"
            assert sum(
                1
                for m in messages
                if m["role"] == "user"
                and "我有点担心面试" in str(m["content"])
            ) == 1

            # 话题提到语音时才按需带出相关标签
            voice_msgs = await builder.build(
                user_id, "user", user_text="一会儿发语音聊吗"
            )
            assert "[关于对方]" in voice_msgs[0]["content"]
            assert "喜欢语音" in voice_msgs[0]["content"]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_context_injects_relationship_notes_and_core_facts(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await db.set_state(user_id, "relationship_notes", "最近聊得比较近，他常熬夜。")
            await db.add_fact(user_id, "fact", "你在南京读书。", importance=5)
            await db.add_fact(
                user_id, "event", "2026-11-20 · 他：去看了演唱会", importance=3
            )

            builder = ContextBuilder(db, settings)
            # 日常无关闲聊不硬塞无关记忆与重复关系近况
            casual = await builder.build(user_id, "user", user_text="知道啦")
            casual_sys = casual[0]["content"]
            assert "[关系近况]" not in casual_sys
            assert "你在南京读书" not in casual_sys
            assert "去看了演唱会" not in casual_sys

            # 话题命中时精准召回相关长期记忆
            matched = await builder.build(user_id, "user", user_text="你在南京读书累不累")
            assert "你在南京读书" in matched[0]["content"]

            # 主动思考回合带出关系近况
            proactive = await builder.build(user_id, "proactive")
            assert "[关系近况]" in proactive[0]["content"]
            assert "最近聊得比较近" in proactive[0]["content"]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_proactive_context_has_cue_and_no_duplicate_user(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await db.add_message(user_id, "user", "今天好累")
            await db.add_message(user_id, "assistant", "那早点休息")
            thought = {"id": 1, "reason": "看看他面试怎么样", "topic": "面试"}

            builder = ContextBuilder(db, settings)
            messages = await builder.build(user_id, "proactive", thought=thought)
            assert messages[-1]["role"] == "user"
            assert "系统触发" in messages[-1]["content"]
            assert "不是对方发来的消息" in messages[-1]["content"]
            assert "面试" in messages[-1]["content"]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_context_attaches_images_and_video_frames(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await db.add_message(user_id, "user", "[图片] 你看")
            media_dir = tmp_path / "media" / "images"
            media_dir.mkdir(parents=True)
            (media_dir / "a.jpg").write_bytes(b"fake-jpeg")
            frames_dir = tmp_path / "media" / "frames"
            frames_dir.mkdir(parents=True)
            (frames_dir / "f1.jpg").write_bytes(b"fake-frame")

            builder = ContextBuilder(db, settings)
            messages = await builder.build(
                user_id,
                "user",
                user_text="[图片] 你看",
                media=[
                    {"kind": "image", "path": "media/images/a.jpg"},
                    {
                        "kind": "video",
                        "path": "media/videos/v.mp4",
                        "frames": ["media/frames/f1.jpg"],
                        "transcript": "他说今天吃面",
                        "duration": 6.4,
                    },
                ],
            )
            last = messages[-1]
            assert last["role"] == "user"
            assert isinstance(last["content"], list)
            assert last["content"][0]["type"] == "text"
            image_parts = [p for p in last["content"] if p["type"] == "image_url"]
            assert len(image_parts) == 2
            assert all(
                p["image_url"]["url"].startswith("data:image/jpeg;base64,")
                for p in image_parts
            )
            texts = " ".join(
                p.get("text", "") for p in last["content"] if p["type"] == "text"
            )
            assert "音轨转写：他说今天吃面" in texts
        finally:
            await db.close()

    asyncio.run(scenario())


def test_autonomy_thought_uses_autonomy_cue(tmp_path):
    from raindrops import prompts

    settings = Settings.for_test(tmp_path)
    cue = prompts.proactive_cue(
        settings,
        "2026-11-27 09:00 上午",
        {"topic": "自主时间", "reason": "自主时间：做点自己的事"},
        custom=False,
    )
    assert "自主时间" in cue
    assert "不要默认发消息" in cue
    assert "画画" in cue
    normal = prompts.proactive_cue(
        settings,
        "2026-11-27 09:00 上午",
        {"topic": "面试", "reason": "问问他面试"},
        custom=False,
    )
    assert "想看看要不要主动找对方" in normal


def test_context_injects_address_prompt(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            await db.set_state(
                user_id,
                "address_prompt",
                "你是 Doki；对方叫余长龙。记忆里统一用“我/对方”。",
            )
            await db.set_state(
                user_id,
                "boundary_prompt",
                "对方说各自忙时，不要每条都回，也不要反复检查。",
            )
            builder = ContextBuilder(db, settings)
            messages = await builder.build(
                user_id,
                "proactive",
                thought={"topic": "自主时间", "reason": "自主时间：做点自己的事"},
            )
            system = str(messages[0]["content"])
            assert "[关系]" in system
            assert "你是 Doki" in system
            assert "[关于对方]" in system
            assert "不要每条都回" in system
        finally:
            await db.close()

    asyncio.run(scenario())


def test_context_injects_capability_map(tmp_path):
    from types import SimpleNamespace

    from raindrops.capabilities import render_capability_block

    class FakePlugins:
        async def is_enabled_for(self, user_id, plugin_id):
            return True

        def get(self, plugin_id):
            return SimpleNamespace(available=True)

        async def context_blocks(self, **kwargs):
            return []

    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "10001")
            user_id = int(user["id"])
            builder = ContextBuilder(db, settings)
            builder.plugins = FakePlugins()
            messages = await builder.build(
                user_id,
                "proactive",
                thought={"topic": "自主时间", "reason": "自主时间：想读论文"},
            )
            system = str(messages[0]["content"])
            assert "[能做的事]" in system
            assert "web_search" in system
            assert "web_fetch" in system
            assert "ask_claude" in system
            assert "不要因为" in system
        finally:
            await db.close()

    asyncio.run(scenario())


def test_time_hint_is_general():
    from raindrops.context import _time_hint

    text = _time_hint(12)
    assert "真实时间" in text
    assert "不要凭聊天内容" in text
    assert "午饭" not in text
