from __future__ import annotations

import asyncio
import io
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

import raindrops.onebot as onebot_module
from raindrops import state, users
from raindrops.config import Settings
from raindrops.context import ContextBuilder
from raindrops.db import Database
from raindrops.engine import Engine
from raindrops.llm import MockLLM
from raindrops.models import Outgoing
from raindrops.onebot import (
    SILK_SAMPLE_RATE,
    OneBotAdapter,
    build_record_message,
    build_rich_message,
    build_text_message,
    face_label,
    is_silk_file,
    mface_label,
    parse_private_event,
    path_from_uri,
    split_text_segments,
    typing_delay_for,
)


def _event(user_id=123, message_type="private"):
    return {
        "post_type": "message",
        "message_type": message_type,
        "user_id": user_id,
        "message_id": 456,
        "message": [
            {"type": "text", "data": {"text": "你好"}},
            {"type": "record", "data": {"file": "a.amr"}},
            {"type": "image", "data": {"url": "https://example.com/a.png"}},
            {"type": "video", "data": {"url": "https://example.com/a.mp4"}},
            {"type": "face", "data": {"id": "14"}},
            {
                "type": "mface",
                "data": {
                    "emoji_package_id": 1,
                    "emoji_id": "abc",
                    "key": "k",
                    "summary": "笑死",
                },
            },
        ],
    }


def test_parse_private_event():
    parsed = parse_private_event(_event())
    assert parsed is not None
    assert parsed["text"] == "你好"
    assert len(parsed["records"]) == 1
    assert len(parsed["images"]) == 1
    assert len(parsed["videos"]) == 1
    assert len(parsed["faces"]) == 1
    assert len(parsed["mfaces"]) == 1
    assert parsed["message_id"] == 456


def test_face_labels():
    assert face_label({"id": "14"}) == "[QQ表情:微笑]"
    assert face_label({"id": "14", "chainCount": 3}) == "[QQ表情:微笑×3]"
    assert face_label({"id": "999999"}) == "[QQ表情:999999]"
    assert mface_label({"summary": "笑死"}) == "[表情包:笑死]"
    assert mface_label({"summary": "[动画表情]"}) == "[表情包]"


def test_build_rich_message_converts_face_markers():
    parts = build_rich_message("好呀 [QQ表情:调皮]")
    assert parts[0] == {"type": "text", "data": {"text": "好呀"}}
    assert parts[1]["type"] == "face"
    assert parts[1]["data"]["id"] == "12"

    parts = build_rich_message("[QQ表情:微笑×3]")
    assert [p["type"] for p in parts] == ["face", "face", "face"]

    assert build_rich_message("[表情包:笑死]") == []
    assert build_rich_message("普通文字") == [
        {"type": "text", "data": {"text": "普通文字"}}
    ]
    assert build_rich_message("好[QQ表情:不存在的表情]") == [
        {"type": "text", "data": {"text": "好"}}
    ]


def test_send_text_converts_face_marker(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        adapter = OneBotAdapter(None, settings, asr=None)  # type: ignore[arg-type]
        captured = []

        async def fake_call(action, params, timeout=30.0):
            captured.append(params)
            return {"retcode": 0, "status": "ok"}

        adapter._call_action = fake_call  # type: ignore[method-assign]
        await adapter._send_text(
            "好呀 [QQ表情:调皮]", {"platform_id": "10001"}
        )
        assert captured
        message = captured[0]["message"]
        assert message[0] == {"type": "text", "data": {"text": "好呀"}}
        assert message[1]["type"] == "face"
        assert captured[0]["user_id"] == 10001

    asyncio.run(scenario())


def test_send_sticker_as_image_segment(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        adapter = OneBotAdapter(None, settings, asr=None)  # type: ignore[arg-type]
        captured = []
        sticker = tmp_path / "sticker.gif"
        sticker.write_bytes(b"GIF89a")

        async def fake_call(action, params, timeout=30.0):
            captured.append(params)
            return {"retcode": 0, "status": "ok"}

        adapter._call_action = fake_call  # type: ignore[method-assign]
        await adapter._send_outgoing(
            Outgoing(
                kind="sticker",
                text="[表情包:无语]",
                meta={
                    "sticker_path": str(sticker),
                    "sticker_description": "无语",
                },
            ),
            {"platform_id": "10001"},
        )
        assert captured
        message = captured[0]["message"]
        assert message[0]["type"] == "image"
        assert message[0]["data"]["file"].startswith("file://")
        assert captured[0]["user_id"] == 10001

    asyncio.run(scenario())


def test_incoming_mface_uses_vision_description(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "30005")
            user_id = int(user["id"])
            captured = []

            async def fake_prepare(data, prepare_settings):
                path = tmp_path / "sticker.jpg"
                path.write_bytes(b"jpg")
                return path

            described = []

            async def fake_describe(path):
                described.append(path)
                return "无语"

            async def fake_handle(incoming_user_id, text, **kwargs):
                captured.append((incoming_user_id, text))

            engine = SimpleNamespace(
                db=db,
                settings=settings,
                plugins=None,
                describe_sticker=fake_describe,
                handle_user_message=fake_handle,
            )
            adapter = OneBotAdapter(engine, settings, asr=None)  # type: ignore[arg-type]
            adapter._prepare_image = fake_prepare  # type: ignore[method-assign]
            event = {
                "post_type": "message",
                "message_type": "private",
                "user_id": 30005,
                "message_id": 7001,
                "message": [
                    {
                        "type": "mface",
                        "data": {
                            "summary": "[动画表情]",
                            "url": "https://example.com/a.gif",
                        },
                    }
                ],
            }
            first = parse_private_event(event)
            second = parse_private_event({**event, "message_id": 7002})
            assert first is not None and second is not None
            await adapter._process_batch(user, [first])
            await adapter._process_batch(user, [second])
            assert len(described) == 1
            assert captured == [
                (user_id, "[表情包:无语]"),
                (user_id, "[表情包:无语]"),
            ]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_incoming_image_appends_ocr_text(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "30006")
            user_id = int(user["id"])
            captured = []

            async def fake_prepare(data, prepare_settings):
                path = tmp_path / "chat.jpg"
                path.write_bytes(b"jpg")
                return path

            async def fake_describe(path):
                return "一张聊天截图"

            async def fake_ocr(path):
                return "左：你连着三条没听清\n右：是我说话不清楚还是你故意"

            async def fake_handle(incoming_user_id, text, **kwargs):
                captured.append((incoming_user_id, text, kwargs.get("media")))

            engine = SimpleNamespace(
                db=db,
                settings=settings,
                plugins=None,
                describe_image=fake_describe,
                extract_image_text=fake_ocr,
                handle_user_message=fake_handle,
            )
            adapter = OneBotAdapter(engine, settings, asr=None)  # type: ignore[arg-type]
            adapter._prepare_image = fake_prepare  # type: ignore[method-assign]
            event = {
                "post_type": "message",
                "message_type": "private",
                "user_id": 30006,
                "message_id": 7101,
                "message": [
                    {"type": "image", "data": {"url": "https://example.com/a.png"}}
                ],
            }
            parsed = parse_private_event(event)
            assert parsed is not None
            await adapter._process_batch(user, [parsed])
            assert len(captured) == 1
            incoming_user_id, text, media = captured[0]
            assert incoming_user_id == user_id
            assert "[图片]一张聊天截图" in text
            assert "[图片文字]左：你连着三条没听清" in text
            assert media and media[0]["kind"] == "image"
        finally:
            await db.close()

    asyncio.run(scenario())


def test_typing_delay_for():
    assert typing_delay_for("你好呀") == 0.75
    assert typing_delay_for("好") == 0.6
    assert typing_delay_for("长" * 40) == 8.0
    assert typing_delay_for("好", floor=1.0) == 1.0
    assert typing_delay_for("  ") == 0.0


def test_incoming_face_reaches_engine_text(tmp_path, monkeypatch):
    monkeypatch.setattr(onebot_module, "INBOUND_DELAY_MIN", 0.01)
    monkeypatch.setattr(onebot_module, "INBOUND_DELAY_MAX", 0.02)

    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "20001")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            engine = Engine(
                db, settings, MockLLM(), ContextBuilder(db, settings)
            )
            adapter = OneBotAdapter(engine, settings, asr=None)
            await adapter._handle_message(
                {
                    "post_type": "message",
                    "message_type": "private",
                    "user_id": 20001,
                    "message_id": 9100,
                    "message": [
                        {"type": "face", "data": {"id": "14"}},
                        {
                            "type": "mface",
                            "data": {"summary": "笑死"},
                        },
                    ],
                }
            )
            await asyncio.sleep(0.1)
            rows = await db.recent_messages(user_id, 10)
            user_text = [row["text"] for row in rows if row["role"] == "user"][0]
            assert "[QQ表情:微笑]" in user_text
            assert "[表情包:笑死]" in user_text
            assert any(row["role"] == "assistant" for row in rows)
            assert await db.onebot_seen(user_id, "9100")
        finally:
            await db.close()

    asyncio.run(scenario())


def test_catchup_only_processes_new_incoming_messages(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "30001")
            user_id = int(user["id"])
            now = time.time()
            await db.add_message(
                user_id,
                "user",
                "更早",
                source_id="1000",
                ts=now - 300,
            )
            await db.add_message(
                user_id,
                "user",
                "已处理",
                source_id="1001",
                ts=now - 100,
            )
            adapter = OneBotAdapter(
                SimpleNamespace(db=db), settings, asr=None  # type: ignore[arg-type]
            )
            calls = []

            async def fake_call(action, params, timeout=30.0):
                calls.append((action, params))
                return {
                    "retcode": 0,
                    "status": "ok",
                    "data": {
                        "messages": [
                            {
                                "post_type": "message",
                                "message_type": "private",
                                "user_id": 30001,
                                "message_id": 1000,
                                "time": int(now - 300),
                                "sender": {"user_id": 30001},
                                "message": [
                                    {"type": "text", "data": {"text": "太旧"}}
                                ],
                            },
                            {
                                "post_type": "message",
                                "message_type": "private",
                                "user_id": 30001,
                                "message_id": 1001,
                                "time": int(now - 100),
                                "sender": {"user_id": 30001},
                                "message": [
                                    {"type": "text", "data": {"text": "已处理"}}
                                ],
                            },
                            {
                                "post_type": "message",
                                "message_type": "private",
                                "user_id": 30001,
                                "message_id": 1002,
                                "time": int(now - 10),
                                "sender": {"user_id": 30001},
                                "message": [
                                    {"type": "text", "data": {"text": "漏掉"}}
                                ],
                            },
                            {
                                "post_type": "message_sent",
                                "message_type": "private",
                                "user_id": 30001,
                                "message_id": 1003,
                                "time": int(now - 5),
                                "sender": {"user_id": 1},
                                "message": [
                                    {"type": "text", "data": {"text": "自己发的"}}
                                ],
                            },
                            {
                                "post_type": "message",
                                "message_type": "private",
                                "user_id": 30002,
                                "message_id": 1004,
                                "time": int(now - 4),
                                "sender": {"user_id": 30002},
                                "message": [
                                    {"type": "text", "data": {"text": "别人"}}
                                ],
                            },
                        ]
                    },
                }

            adapter._call_action = fake_call  # type: ignore[method-assign]
            processed = []

            async def fake_process(user_row, events):
                processed.extend(events)

            adapter._process_batch = fake_process  # type: ignore[method-assign]
            await adapter._catch_up_user(user, since=now - 3600)
            assert calls == [
                (
                    "get_friend_msg_history",
                    {"user_id": "30001", "message_seq": "0", "count": 50, "disable_get_url": True},
                )
            ]
            assert [item["text"] for item in processed] == ["漏掉"]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_catchup_skips_batch_range_and_seen_ids(tmp_path):
    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "30003")
            user_id = int(user["id"])
            now = time.time()
            await db.add_message(
                user_id,
                "user",
                "旧批量",
                source_id="batch-1000-1002",
                ts=now - 100,
            )
            await db.mark_onebot_seen(user_id, ["2001"])
            adapter = OneBotAdapter(
                SimpleNamespace(db=db), settings, asr=None  # type: ignore[arg-type]
            )

            async def fake_call(action, params, timeout=30.0):
                return {
                    "retcode": 0,
                    "status": "ok",
                    "data": {
                        "messages": [
                            {
                                "post_type": "message",
                                "message_type": "private",
                                "user_id": 30003,
                                "message_id": message_id,
                                "time": int(now - 10),
                                "sender": {"user_id": 30003},
                                "message": [
                                    {"type": "text", "data": {"text": text}}
                                ],
                            }
                            for message_id, text in (
                                (1001, "批量中间"),
                                (2001, "已标记"),
                                (2002, "新消息"),
                            )
                        ]
                    },
                }

            adapter._call_action = fake_call  # type: ignore[method-assign]
            processed = []

            async def fake_process(user_row, events):
                processed.extend(events)

            adapter._process_batch = fake_process  # type: ignore[method-assign]
            await adapter._catch_up_user(user, since=now - 3600)
            assert [item["text"] for item in processed] == ["新消息"]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_burst_messages_are_coalesced(tmp_path, monkeypatch):
    monkeypatch.setattr(onebot_module, "INBOUND_DELAY_MIN", 0.2)
    monkeypatch.setattr(onebot_module, "INBOUND_DELAY_MAX", 0.2)

    async def scenario():
        settings = Settings.for_test(tmp_path)
        db = Database(settings.db_path)
        await db.connect()
        try:
            user = await users.create_user(db, "20002")
            user_id = int(user["id"])
            await state.ensure_ready(db, user_id)
            engine = Engine(
                db, settings, MockLLM(), ContextBuilder(db, settings)
            )
            adapter = OneBotAdapter(engine, settings, asr=None)
            for message_id, text in ((9201, "第一条"), (9202, "第二条")):
                await adapter._handle_message(
                    {
                        "post_type": "message",
                        "message_type": "private",
                        "user_id": 20002,
                        "message_id": message_id,
                        "message": [
                            {"type": "text", "data": {"text": text}}
                        ],
                    }
                )
            await asyncio.sleep(0.6)
            rows = await db.recent_messages(user_id, 10)
            user_rows = [row for row in rows if row["role"] == "user"]
            assert len(user_rows) == 1
            assert "第一条" in user_rows[0]["text"]
            assert "第二条" in user_rows[0]["text"]
            assert any(row["role"] == "assistant" for row in rows)
        finally:
            await db.close()

    asyncio.run(scenario())


def test_parse_rejects_group_and_accepts_any_private_user():
    assert parse_private_event(_event(message_type="group")) is None
    # 白名单/用户解析由 OneBotAdapter 负责，解析层不再按 owner 过滤
    assert parse_private_event(_event(user_id=999)) is not None


def test_build_messages():
    text_message = build_text_message("hi")
    assert text_message == [{"type": "text", "data": {"text": "hi"}}]

    record_message = build_record_message(Path("/tmp/a.wav"))
    assert record_message[0]["type"] == "record"
    assert record_message[0]["data"]["file"].startswith("file://")


def test_split_text_segments():
    assert split_text_segments("第一句\n\n第二句\n") == ["第一句", "第二句"]
    assert split_text_segments("  \n ") == []
    assert split_text_segments("  单行  ") == ["单行"]

    long = "\n".join(f"m{index}" for index in range(30))
    segments = split_text_segments(long)
    assert len(segments) == 20
    assert segments[0] == "m0"
    assert segments[-1].startswith("m19")


def test_path_from_uri():
    assert path_from_uri("file:///C:/tmp/a.amr") == "C:/tmp/a.amr"
    assert path_from_uri("file://C:/tmp/a.amr") == "C:/tmp/a.amr"
    assert path_from_uri(r"C:\tmp\a.amr") == r"C:\tmp\a.amr"


def test_is_silk_file_detects_tencent_silk(tmp_path):
    silk = tmp_path / "voice.amr"
    silk.write_bytes(b"\x02#!SILK_V3" + b"\x00" * 32)
    normal = tmp_path / "voice.wav"
    normal.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")
    assert is_silk_file(silk) is True
    assert is_silk_file(normal) is False
    assert is_silk_file(tmp_path / "missing.amr") is False


def test_to_wav_decodes_silk_voice(tmp_path):
    pysilk = pytest.importorskip("pysilk")

    async def scenario():
        settings = Settings.for_test(tmp_path)
        adapter = OneBotAdapter(None, settings, asr=None)  # type: ignore[arg-type]
        pcm = (1000).to_bytes(2, "little") * SILK_SAMPLE_RATE
        silk_path = tmp_path / "voice.amr"
        with silk_path.open("wb") as out, io.BytesIO(pcm) as src:
            pysilk.encode(src, out, SILK_SAMPLE_RATE, SILK_SAMPLE_RATE)
        assert is_silk_file(silk_path) is True

        wav = await adapter._to_wav(silk_path)
        try:
            with wave.open(str(wav), "rb") as handle:
                assert handle.getnchannels() == 1
                assert handle.getsampwidth() == 2
                assert handle.getframerate() == SILK_SAMPLE_RATE
                assert handle.getnframes() > 0
        finally:
            wav.unlink(missing_ok=True)

    asyncio.run(scenario())
