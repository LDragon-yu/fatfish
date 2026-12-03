from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Capability:
    title: str
    tools: tuple[str, ...]
    plugin: str = ""
    help: str = ""


# 这是给模型看的“能力地图”，不是硬规则。工具是否真的可用还会由插件开关裁剪。
CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        "查新闻、资料、论文线索",
        ("web_search",),
        "web",
        "用关键词搜索，先看标题和链接；适合找最近的论文/新闻/事实。",
    ),
    Capability(
        "读论文、网页、长文",
        ("web_fetch",),
        "web",
        "把具体链接交给 web_fetch 读正文；论文详情页、博客、新闻都先试它。",
    ),
    Capability(
        "读多篇论文、系统研究、写综述",
        ("ask_claude",),
        "claude_bridge",
        "多步查证/读多篇/整理一个主题用 ask_claude（research/learn）；动作请求需批准。",
    ),
    Capability(
        "刷抖音",
        ("browse_douyin",),
        "douyin",
        "只读看视频和评论，需先在插件配置 Cookie；结果会进知识库，不是每次都要发消息。",
    ),
    Capability(
        "查网络梗",
        ("search_meme_wiki",),
        "memewiki",
        "想接梗/查梗时用。",
    ),
    Capability(
        "发表情包",
        ("search_stickers", "send_sticker"),
        "",
        "先按情绪/画面 search_stickers，再用 send_sticker 发一张。",
    ),
    Capability(
        "安排念头、记事实/标签、管话题",
        ("schedule_think",),
        "proactive",
        "想晚点再想、安排一次主动思考时用。",
    ),
    Capability(
        "记事实、观察他的习惯、管未完成话题",
        ("remember", "update_tag", "open_topic"),
        "memory",
        "长期事实、他的习惯、还没结束的话题都可以用这些工具维护。",
    ),
    Capability(
        "更新此刻状态与修改今日日程",
        ("update_status", "update_schedule"),
        "life",
        "决定换地方、去吃饭、摸鱼、开始做某事、去睡觉或临时改今天计划时，先调工具同步真实状态，绝不靠嘴编。",
    ),
    Capability(
        "查自己的校园档案与课程表",
        ("lookup_life_profile", "get_daily_schedule"),
        "life",
        "核对食堂档口菜品、教学/科研楼、图书馆、周边美食和今天/明天/本周固定课表时先查档案，不靠猜。",
    ),
    Capability(
        "想做但没有现成工具",
        ("record_autonomy_request",),
        "autonomy",
        "不要假装做到了；把愿望和需要的能力记下来，等主人批准。",
    ),
)


async def render_capability_block(
    plugins: Any, user_id: int
) -> str:
    """按当前用户实际启用的插件生成简短能力地图。"""
    if plugins is None:
        return ""
    lines: list[str] = []
    for cap in CAPABILITIES:
        if cap.plugin:
            try:
                enabled = await plugins.is_enabled_for(
                    int(user_id), cap.plugin
                )
            except Exception:  # noqa: BLE001
                enabled = False
            if not enabled:
                continue
            plugin = plugins.get(cap.plugin) if hasattr(plugins, "get") else None
            if plugin is not None and not getattr(plugin, "available", True):
                continue
        tools = " / ".join(cap.tools)
        lines.append(f"- {cap.title}：{tools}。{cap.help}")
    if not lines:
        return ""
    lines.append(
        "- 不要因为“不知道用什么工具”就直接 no_op；先按上面的能力试一次。"
        "普通查一条用 web_search，想读完整内容用 web_fetch，多篇/系统研究用 ask_claude。"
    )
    return "[能做的事]\n" + "\n".join(lines)
