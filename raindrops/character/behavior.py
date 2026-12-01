from __future__ import annotations

from typing import Any

EVENT_LABELS: dict[str, str] = {
    "user_message": "对方发来消息",
    "assistant_message": "我发出消息",
    "tool_call": "调用工具",
    "thought_scheduled": "安排待触发",
    "thought_fired": "触发主动思考",
    "proactive_sent": "主动消息",
    "memory_extract": "整理记忆",
    "knowledge_note": "写知识笔记",
    "study_cycle": "自习",
    "douyin_study": "刷抖音学习",
    "douyin_skip": "刷抖音跳过",
    "autonomy_trigger": "安排自主时间",
    "autonomy_result": "自主时间结果",
    "autonomy_request": "自主能力请求",
    "anti_ai_review": "反 AI 腔检查",
    "web_search": "联网搜索",
    "web_fetch": "读取网页",
    "voice_sent": "发送语音",
    "sticker_collect": "收藏表情",
    "virtue_change": "性格数值变化",
    "mood_change": "心情变化",
    "mbti_refresh": "人格型码刷新",
    "tarot_draw": "抽今日牌灵",
    "admin_edit": "管理员修改",
    "error": "错误",
}

BEHAVIOR_LABELS: dict[str, str] = {
    "主动开口": "主动开口",
    "哄人": "哄人",
    "不改口": "不改口",
    "目的办成": "目的办成",
    "抓住矛盾": "抓住矛盾",
    "被追问理由": "被追问理由",
    "翻旧账": "翻旧账",
    "核对事实": "核对事实",
    "打了比方": "打了比方",
    "猜对动机": "猜对动机",
}

# 行为账本分级：0=日常（新事件不再写入，仅兼容旧数据），1=值得记，2=重要。
LEVEL_LABELS: dict[int, str] = {
    0: "日常",
    1: "记录",
    2: "重要",
}

# 这些是 MBTI 行为账本会读取的语义事件；其它事件只用于审计。
MBTI_BEHAVIOR_KINDS = tuple(BEHAVIOR_LABELS)


def level_label(level: Any) -> str:
    try:
        value = int(level)
    except (TypeError, ValueError):
        value = 1
    return LEVEL_LABELS.get(value, LEVEL_LABELS[1])


def label(kind: str) -> str:
    return EVENT_LABELS.get(str(kind), str(kind))


def serialize_event(row: dict[str, Any]) -> dict[str, Any]:
    try:
        level = int(row.get("level") or 0)
    except (TypeError, ValueError):
        level = 0
    return {
        "id": row.get("id"),
        "ts": row.get("ts"),
        "kind": row.get("kind"),
        "label": label(str(row.get("kind") or "")),
        "level": level,
        "level_label": level_label(level),
        "source": row.get("source") or "",
        "summary": row.get("summary") or "",
        "meta": row.get("meta") or {},
    }
