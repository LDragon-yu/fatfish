from __future__ import annotations

import asyncio

from raindrops.douyin import (
    _aweme_info,
    _comment_texts,
    is_video_aweme,
    is_video_url,
    parse_cookie,
)
from raindrops.plugins.builtin.douyin.plugin import (
    DouyinPlugin,
    keywords_for,
)


def test_douyin_cookie_and_parsers():
    cookies = parse_cookie("Cookie: sessionid=abc; ttwid=xyz=1")
    assert {c["name"] for c in cookies} == {"sessionid", "ttwid"}
    assert cookies[1]["value"] == "xyz=1"

    collapsed_netscape = (
        "# Netscape HTTP Cookie File "
        ".douyin.com\tTRUE\t/\tTRUE\t1830258759\tenter_pc_once\t1 "
        ".douyin.com\tTRUE\t/\tTRUE\t1828542608\tUIFID_TEMP\tabc"
    )
    saved = parse_cookie(collapsed_netscape)
    assert {item["name"] for item in saved} == {"enter_pc_once", "UIFID_TEMP"}
    assert saved[1]["value"] == "abc"

    aweme = _aweme_info(
        {
            "aweme_id": "123456",
            "desc": "一条测试视频",
            "author": {"nickname": "作者"},
            "video": {"play_addr": {"url_list": ["https://example.com/a.mp4"]}},
            "statistics": {"comment_count": 3, "digg_count": 9},
        }
    )
    assert aweme is not None
    assert aweme["id"] == "123456"
    assert aweme["title"] == "一条测试视频"
    assert aweme["description"] == "一条测试视频"
    assert aweme["video_url"] == "https://example.com/a.mp4"
    assert aweme["source_url"].endswith("/123456")

    comments = _comment_texts(
        {
            "comments": [
                {"text": "第一条", "user": {"nickname": "甲"}, "digg_count": 2},
                {"text": "第一条", "user": {"nickname": "乙"}},
                {"text": "第二条", "user": {"nickname": "丙"}},
            ]
        },
        10,
    )
    assert [item["text"] for item in comments] == ["第一条", "第二条"]


def test_douyin_keywords_and_plugin_settings():
    assert keywords_for({"keywords": "AI、历史, 电影"}) == ["AI", "历史", "电影"]
    plugin = DouyinPlugin()
    schema = {field.key: field for field in plugin.settings_schema}
    assert schema["cookie"].type == "secret"
    assert schema["max_comments"].default == 20
    assert schema["mcp_url"].default == ""
    assert plugin.default_enabled is True


def test_douyin_filters_music_and_image_notes():
    assert is_video_url(
        "https://v26-web.douyinvod.com/video/tos/cn/abc"
    )
    assert is_video_url("https://example.com/a.mp4")
    assert not is_video_url(
        "https://lf9-music-east.douyinstatic.com/obj/ies-music/a.mp3"
    )
    assert not is_video_url("https://example.com/cover.jpg")

    note = _aweme_info(
        {
            "aweme_id": "200",
            "aweme_type": 68,
            "media_type": 2,
            "desc": "图文",
            "video": {
                "play_addr": {
                    "url_list": [
                        "https://lf9-music-east.douyinstatic.com/a.mp3"
                    ]
                }
            },
        }
    )
    assert note is not None
    assert note["video_url"] == ""
    assert is_video_aweme(note) is False

    video = _aweme_info(
        {
            "aweme_id": "201",
            "aweme_type": 0,
            "media_type": 4,
            "desc": "视频",
            "video": {
                "duration": 62000,
                "play_addr": {
                    "url_list": ["https://v26-web.douyinvod.com/video/tos/a"]
                },
            },
        }
    )
    assert video is not None
    assert video["duration_ms"] == 62000
    assert is_video_aweme(video) is True


def test_douyin_skips_uninteresting_candidates():
    class FakeLLM:
        def __init__(self, content):
            self.content = content

        async def chat(self, *args, **kwargs):
            return type("Reply", (), {"content": self.content})()

    candidates = [
        {"id": "1", "title": "AI 安全新论文", "author": "甲"},
        {"id": "2", "title": "搞笑猫猫", "author": "乙"},
        {"id": "3", "title": "电影解说", "author": "丙"},
    ]
    plugin = DouyinPlugin()

    chosen = asyncio.run(
        plugin._choose_videos(
            1,
            candidates,
            2,
            FakeLLM('{"ids":["1","3"],"reason":"对 AI 和电影感兴趣"}'),
        )
    )
    assert [item["id"] for item in chosen] == ["1", "3"]

    skipped = asyncio.run(
        plugin._choose_videos(
            1,
            candidates,
            2,
            FakeLLM('{"ids":[],"reason":"今天都不想看"}'),
        )
    )
    assert skipped == []
