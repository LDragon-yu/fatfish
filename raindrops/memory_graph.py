"""记忆图谱：抽取、激活、图谱数据与上下文注入。

`memories` 表是长期记忆的主存储；`facts` 只保留为旧库迁移来源。
关键词、关系边和证据链都围绕 memory 节点组织。
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from datetime import datetime
from typing import Any, Iterable

from .config import Settings
from .db import Database

logger = logging.getLogger(__name__)

TYPE_ORDER = [
    "episodic",
    "semantic",
    "preference",
    "relationship",
    "intention",
    "procedural",
    "emotion",
]

TYPE_META: dict[str, dict[str, str]] = {
    "episodic": {"label": "事件", "color": "#6ee7ff"},
    "semantic": {"label": "事实", "color": "#8af0b0"},
    "preference": {"label": "偏好", "color": "#ffd166"},
    "relationship": {"label": "关系", "color": "#ff8fd1"},
    "intention": {"label": "约定", "color": "#ffa86b"},
    "procedural": {"label": "经验", "color": "#b69cff"},
    "emotion": {"label": "情绪", "color": "#ff7b7b"},
}

TYPE_ALIASES = {
    "event": "episodic",
    "episode": "episodic",
    "fact": "semantic",
    "knowledge": "semantic",
    "impression": "relationship",
    "relation": "relationship",
    "plan": "intention",
    "goal": "intention",
    "promise": "intention",
    "skill": "procedural",
    "method": "procedural",
    "feeling": "emotion",
    "mood": "emotion",
    "preference": "preference",
    "semantic": "semantic",
    "episodic": "episodic",
    "relationship": "relationship",
    "intention": "intention",
    "procedural": "procedural",
    "emotion": "emotion",
}

TYPE_TO_LEGACY_KIND = {
    "episodic": "event",
    "semantic": "fact",
    "preference": "preference",
    "relationship": "impression",
    "intention": "intention",
    "procedural": "procedural",
    "emotion": "emotion",
}

STATUSES = {"active", "dormant", "archived", "pinned"}

SOURCE_LABELS = {
    "chat": "对话提取",
    "manual": "手动添加",
    "facts": "旧记忆导入",
    "import": "导入",
    "model": "我记下的",
    "archive": "归档重建",
}

HALF_LIVES = {
    "episodic": 45.0,
    "emotion": 30.0,
    "intention": 60.0,
    "procedural": 120.0,
    "semantic": 180.0,
    "preference": 365.0,
    "relationship": 240.0,
}
IMPORTANCE_FACTOR = {1: 0.6, 2: 0.8, 3: 1.0, 4: 1.3, 5: 1.7}
DECAY_FLOOR = {
    "episodic": 8.0,
    "emotion": 8.0,
    "intention": 15.0,
    "procedural": 20.0,
    "semantic": 35.0,
    "preference": 40.0,
    "relationship": 40.0,
}
DECAY_INTERVAL_SECONDS = 6 * 3600
DORMANT_BELOW = 22.0
ACTIVE_ABOVE = 30.0

_STOP_WORDS = {
    "的", "了", "是", "在", "我", "你", "他", "她", "它", "们",
    "和", "与", "就", "都", "也", "还", "很", "不", "有", "没",
    "这", "那", "一个", "什么", "怎么", "为什么", "因为", "所以",
    "然后", "可以", "现在", "今天", "昨天", "明天", "吗", "呢",
    "吧", "啊", "呀", "哦", "嗯", "我们", "你们", "他们", "自己",
    "这个", "那个", "时候", "已经", "真的", "可能", "如果", "一下",
    "以后", "以前", "觉得", "知道", "他说", "你说", "我说", "还是",
    "就是", "没有", "不是", "但是", "而且", "或者", "差不多",
}

# 这些词在检索里很有用，但不能单独证明一条记忆和当前问题相关；
# 否则“你不是喜欢某某吗”会把所有带“喜欢”的旧记忆都召回。
_ANCHOR_IGNORE = _STOP_WORDS | {
    "喜欢", "知道", "觉得", "感觉", "看看", "说说", "什么", "怎么",
    "是不是", "有没有", "咋了", "可以", "东西", "事情", "问题",
    "有点", "这么", "那么", "应该", "需要", "开始", "然后", "其实",
    "只是", "不会", "不能", "不要", "现在", "今天", "昨天", "明天",
    "真的", "可能", "如果", "以后", "以前", "已经", "这个", "那个",
    "一下", "memory", "记得", "忘了", "想不起来", "你的", "我的",
    "他的", "她的", "你们", "我们", "他们", "你的记忆", "记忆里",
    "好的", "好吧", "好呢", "好呀", "好哦", "嗯嗯", "哈哈", "哈哈哈",
    "晚安", "早安", "谢谢", "没事", "没关系", "行吧", "对呀", "是的",
    "确实", "认真", "在吗", "在呢", "干嘛", "醒啦", "知道啦", "知道了",
    "真的吗", "认真的", "没问题", "还行", "算了", "随便",
}

_TRAILING_PARTICLES = "啦啊呀呢吧哦嘛哈咧咯了的吗"

_CJK_RUN = re.compile(r"[0-9A-Za-z一-鿿]+")
_WORD = re.compile(r"[a-zA-Z][a-zA-Z0-9_\-]{2,}")
_PUNCT = re.compile(r"[，。！？、,.!?;；:：()\[\]{}<>《》\"'“”‘’\-_/\\|·]+")

_EXTRACT_PROMPT = """下面是你们最近的聊天（按时间顺序）：
{conversation}

已有的相关记忆（编号、类型、标题）：
{existing}

你们现在的关系近况（旧）：
{notes}

请只提取其中【新出现的、值得长期记住】的内容，并顺便更新关系近况。
输出 JSON 对象，不要解释：
{{"notes":"一两句话概括你们现在的关系状态，不超过120字；没有变化就留空","memories":[{{"type":"episodic|semantic|preference|relationship|intention|procedural|emotion","title":"不超过18字的标题","content":"一到两句话，完整具体，不写猜测","importance":1,"confidence":0.8,"keywords":[{{"text":"小白","kind":"entity"}}],"related_ids":[],"supersedes_ids":[],"quote":"聊天里最能支撑这条记忆的一句原话","happened_at":"YYYY-MM-DD 或留空"}}],"links":[{{"from":0,"to":1,"kind":"relation","weight":0.7,"note":"因为"}}]}}

规则：
- 只提取新信息；同一件事不要拆成多条；寒暄、重复、没有信息量的内容不要。
- type 七选一：episodic 事件、semantic 事实/知识、preference 偏好/态度、relationship 关系/印象、intention 计划/约定、procedural 经验/做法、emotion 情绪记忆。
- importance 1-5；confidence 0-1；keywords 1-5 个，kind 为 domain/entity/theme/emotion。
- related_ids 只能使用上面“已有记忆”里出现过的编号；没有就留空。
- supersedes_ids 只在【新信息纠正/取代旧记忆】时使用，例如偏好改变、约定取消、旧说法被更正；普通关联不要放。
- quote 尽量摘原话；happened_at 写这条记忆发生/被提到的日期，不确定就留空。
- 没有新内容就输出 {{"notes":"","memories":[],"links":[]}}。只输出 JSON。"""


def _clean_text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit].strip()


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_keyword(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip().lower()
    text = _PUNCT.sub(" ", text)
    text = " ".join(text.split()).strip(" -_/\\|")
    return text[:24]


def memory_title(value: Any, limit: int = 24) -> str:
    text = _clean_text(value, 160)
    for separator in ("。", "！", "？", "；", "\n"):
        if separator in text:
            text = text.split(separator)[0]
            break
    return _clean_text(text, limit) or _clean_text(value, limit)


def auto_keywords(value: Any, limit: int = 4) -> list[str]:
    """从文本里取高频二字词，给没有 topic 的旧记忆补关键词。"""
    runs = _CJK_RUN.findall(str(value or "").lower())
    counts: dict[str, int] = {}
    for run in runs:
        if len(run) < 2:
            continue
        for index in range(len(run) - 1):
            gram = run[index : index + 2]
            if gram in _STOP_WORDS or gram.isdigit():
                continue
            counts[gram] = counts.get(gram, 0) + 1
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], -len(pair[0])))
    return [keyword for keyword, _ in ordered[: max(1, int(limit))]]


def keyword_layer(kind: str) -> int:
    kind = str(kind or "").strip().lower()
    if kind == "domain":
        return 1
    if kind == "entity":
        return 2
    return 3


def memory_type(value: Any) -> str:
    key = str(value or "").strip().lower()
    return TYPE_ALIASES.get(key, "episodic")


def _norm(text: Any) -> str:
    return "".join(_CJK_RUN.findall(str(text or "").lower()))


def _bigrams(text: Any) -> set[str]:
    normalized = _norm(text)
    if len(normalized) < 2:
        return {normalized} if normalized else set()
    return {normalized[i : i + 2] for i in range(len(normalized) - 1)}


def _overlap(left: Any, right: Any) -> float:
    a = _bigrams(left)
    b = _bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / max(1, len(a))


def _parse_date(value: Any, tz) -> tuple[str, float]:
    text = str(value or "").strip()[:10]
    try:
        day = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=tz)
    except ValueError:
        now = datetime.now(tz)
        return now.strftime("%Y-%m-%d"), now.timestamp()
    if day.timestamp() > time.time() + 86400:
        now = datetime.now(tz)
        return now.strftime("%Y-%m-%d"), now.timestamp()
    return day.strftime("%Y-%m-%d"), day.replace(hour=12).timestamp()


def _format_memory_time(ts: Any, tz) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(float(ts), tz).strftime("%Y-%m-%d")


def _render_event(day: str, who: str, text: str) -> str:
    pronoun = {"她": "我", "他": "对方", "共同": "我们"}.get(who, "我们")
    body = text
    if who == "她" and body.startswith("她"):
        body = body[1:]
    elif who == "共同" and body.startswith(("他们", "两人")):
        body = body[2:]
    body = body.lstrip("：: ，,")
    return f"{day} · {pronoun}：{body}"


def _query_tokens(query: str) -> list[str]:
    raw = _PUNCT.sub(" ", str(query or "").lower())
    tokens: list[str] = []
    for part in raw.split():
        part = part.strip()
        if len(part) < 2 or part in _STOP_WORDS:
            continue
        if re.search(r"[一-鿿]", part) and len(part) > 3:
            for index in range(len(part) - 1):
                gram = part[index : index + 2]
                if gram not in _STOP_WORDS and gram not in tokens:
                    tokens.append(gram)
        elif part not in tokens:
            tokens.append(part)
    for word in _WORD.findall(raw):
        word = word.lower()
        if word not in tokens:
            tokens.append(word)
    return tokens[:32]


def _anchor_terms(query: str) -> list[str]:
    """Query terms that can anchor a memory, excluding generic conversational words."""
    terms: list[str] = []
    for token in _query_tokens(query):
        token = token.strip().lower()
        if len(token) < 2 or token in _ANCHOR_IGNORE:
            continue
        stripped = token.rstrip(_TRAILING_PARTICLES)
        if len(stripped) < 2 or stripped in _ANCHOR_IGNORE:
            continue
        if stripped not in terms:
            terms.append(stripped)
    return terms[:12]


async def _known_anchor_terms(
    db: Database, user_id: int, query: str
) -> list[str]:
    """用已有记忆关键词里出现过的词做锚点，避免把“喜欢”拆成一堆无意义二字词。"""
    rows = await db.fetchall(
        "SELECT DISTINCT keyword FROM memory_keywords WHERE user_id=?",
        (int(user_id),),
    )
    text = str(query or "").lower()
    terms: list[str] = []
    for row in rows:
        keyword = str(row.get("keyword") or "").strip().lower()
        if len(keyword) < 2 or keyword in _ANCHOR_IGNORE:
            continue
        if re.fullmatch(r"[a-z0-9_\-]+", keyword):
            # 英文关键词按词边界匹配，避免 emo 命中 memory。
            present = re.search(
                rf"(?<![a-z0-9_]){re.escape(keyword)}(?![a-z0-9_])", text
            )
        else:
            present = keyword in text
        if present and keyword not in terms:
            terms.append(keyword)
    terms.sort(key=lambda item: (-len(item), item))
    return terms[:12]




async def _chat_json(
    llm: Any,
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.2,
    max_tokens: int = 6000,
) -> Any:
    """记忆抽取需要更大的输出预算：deepseek-flash 会先消耗 reasoning token。"""
    try:
        return await llm.chat(
            messages, temperature=temperature, max_tokens=max_tokens
        )
    except TypeError:
        # 兼容测试里的简易 LLM（没有 max_tokens 参数）。
        return await llm.chat(messages, temperature=temperature)


def parse_json_payload(content: str) -> dict[str, Any] | None:
    text = str(content or "").strip()
    if not text:
        return None

    def _object_at(value: str) -> dict[str, Any] | None:
        start = value.find("{")
        end = value.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(value[start : end + 1])
            except (TypeError, ValueError):
                return None
            if isinstance(data, dict):
                if not ({"notes", "memories", "events", "links"} & set(data)):
                    if {"t", "content", "title"} & set(data):
                        return {"notes": "", "events": [data]}
                return data
        return None

    def _array_at(value: str) -> dict[str, Any] | None:
        start = value.find("[")
        end = value.rfind("]")
        if start >= 0 and end > start:
            try:
                data = json.loads(value[start : end + 1])
            except (TypeError, ValueError):
                return None
            if isinstance(data, list):
                return {"notes": "", "events": data}
        return None

    if text.startswith("["):
        return _array_at(text) or _object_at(text)
    return _object_at(text) or _array_at(text)



def _normalize_keywords(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in value:
        if isinstance(item, dict):
            keyword = normalize_keyword(item.get("text") or item.get("keyword"))
            kind = str(item.get("kind") or "theme").strip().lower()
        else:
            keyword = normalize_keyword(item)
            kind = "theme"
        if not keyword or keyword in seen:
            continue
        if kind not in {"domain", "entity", "theme", "emotion"}:
            kind = "theme"
        seen.add(keyword)
        result.append({"keyword": keyword, "kind": kind, "layer": keyword_layer(kind)})
        if len(result) >= 8:
            break
    return result


def _legacy_events(items: Any, tz) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    result: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = _clean_text(item.get("t") or item.get("title") or item.get("content"), 120)
        if len(text) < 4:
            continue
        day, ts = _parse_date(item.get("d") or item.get("happened_at"), tz)
        who = str(item.get("who") or "共同").strip()
        if who not in {"他", "她", "共同"}:
            who = "共同"
        tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        result.append(
            {
                "type": "episodic",
                "title": _clean_text(item.get("title") or text, 28),
                "content": _render_event(day, who, text),
                "importance": 4 if {"吵架", "感情", "礼物", "家人", "健康", "约定"}.intersection(tags) else 3,
                "confidence": 0.85,
                "keywords": [
                    {"keyword": normalize_keyword(tag), "kind": "theme", "layer": 3}
                    for tag in tags[:3]
                    if normalize_keyword(tag)
                ],
                "related_ids": [],
                "quote": "",
                "happened_at": ts,
                "has_date": bool(
                    str(item.get("d") or item.get("happened_at") or "").strip()
                ),
            }
        )
    return result


def _normalize_items(payload: dict[str, Any], tz) -> list[dict[str, Any]]:
    raw_items = payload.get("memories")
    if not isinstance(raw_items, list):
        raw_items = []
    if not raw_items and payload.get("events"):
        return _legacy_events(payload.get("events"), tz)
    result: list[dict[str, Any]] = []
    for item in raw_items[:20]:
        if not isinstance(item, dict):
            continue
        content = _clean_text(item.get("content") or item.get("t"), 500)
        title = _clean_text(item.get("title") or content, 28)
        if len(content) < 4 or not title:
            continue
        raw_date = item.get("happened_at") or item.get("d")
        _, happened_at = _parse_date(raw_date, tz)
        related: list[int] = []
        for value in item.get("related_ids") or []:
            try:
                related.append(int(value))
            except (TypeError, ValueError):
                continue
        supersedes: list[int] = []
        for value in item.get("supersedes_ids") or []:
            try:
                supersedes.append(int(value))
            except (TypeError, ValueError):
                continue
        result.append(
            {
                "type": memory_type(item.get("type")),
                "title": title,
                "content": content,
                "importance": max(1, min(5, _safe_int(item.get("importance"), 3))),
                "confidence": max(0.0, min(1.0, _safe_float(item.get("confidence"), 0.8))),
                "keywords": _normalize_keywords(item.get("keywords") or item.get("tags")),
                "related_ids": related[:8],
                "supersedes_ids": supersedes[:8],
                "quote": _clean_text(item.get("quote"), 240),
                "happened_at": happened_at,
                "has_date": bool(str(raw_date or "").strip()),
            }
        )
    return result


def _evidence_rows(
    rows: list[dict[str, Any]], quote: str, limit: int = 3
) -> list[dict[str, Any]]:
    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        text = str(row.get("text") or "").strip()
        if len(text) < 2:
            continue
        score = _overlap(quote, text) if quote else 0.0
        if quote and (quote in text or text in quote):
            score = max(score, 0.9)
        scored.append((score, row))
    scored.sort(key=lambda item: item[0], reverse=True)
    selected: list[dict[str, Any]] = []
    for score, row in scored:
        if score < 0.22 and selected:
            break
        selected.append(row)
        if len(selected) >= limit:
            break
    return selected


async def extract_from_conversation(
    db: Database,
    settings: Settings,
    llm: Any,
    user_id: int,
    rows: list[dict[str, Any]],
    *,
    max_items: int = 8,
    notes: str = "",
    conversation_limit: int = 20,
    source: str = "chat",
) -> tuple[int, str]:
    """从最近聊天抽取 memory 节点；返回 (新增条数, 关系近况)。"""
    conversation: list[str] = []
    for row in rows:
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        who = "对方" if row.get("role") == "user" else "我"
        conversation.append(f"{who}：{text[:300]}")
    if len(conversation) < 4:
        return 0, notes

    existing = await db.list_memories(user_id, limit=80)
    existing_lines = [
        f"#{int(item['id'])} [{TYPE_META.get(str(item.get('type')), {}).get('label', '记忆')}] "
        f"{str(item.get('title') or '')[:40]}"
        for item in existing
    ]
    prompt = _EXTRACT_PROMPT.format(
        conversation="\n".join(conversation[-max(4, int(conversation_limit)):]),
        existing="\n".join(existing_lines[-40:]) or "（还没有）",
        notes=str(notes or "")[:300] or "（还没有）",
    )
    try:
        response = await _chat_json(
            llm,
            [
                {"role": "system", "content": "你是记忆整理器，只输出合法 JSON。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            max_tokens=6000,
        )
    except Exception as exc:  # noqa: BLE001 - curation must not break chat
        logger.warning("记忆抽取调用失败 user=%s：%s", user_id, exc)
        return 0, notes

    payload = parse_json_payload(str(getattr(response, "content", "") or ""))
    if payload is None:
        logger.warning("记忆抽取返回无法解析 user=%s", user_id)
        return 0, notes

    new_notes = _clean_text(payload.get("notes"), 300)
    if new_notes and new_notes != notes:
        await db.set_state(user_id, "relationship_notes", new_notes)
        notes = new_notes

    items = _normalize_items(payload, settings.tz)
    if not items:
        return 0, notes

    existing_ids = {int(item["id"]) for item in existing}
    last_user_message = next(
        (
            int(row["id"])
            for row in reversed(rows)
            if row.get("role") == "user" and row.get("id")
        ),
        None,
    )
    added_ids: list[int] = []
    index_to_id: dict[int, int] = {}
    preexisting_ids = set(existing_ids)
    for index, item in enumerate(items[: max(1, int(max_items))]):
        text = f"{item['title']} {item['content']}"
        duplicate_id = 0
        best_overlap = 0.0
        new_norm = _norm(text)
        for existing_item in existing:
            existing_text = f"{existing_item.get('title') or ''} {existing_item.get('content') or ''}"
            score = _overlap(text, existing_text)
            title_norm = _norm(existing_item.get("title") or "")
            if len(title_norm) >= 4 and title_norm in new_norm:
                score = max(score, 0.8)
            if score > best_overlap:
                best_overlap = score
                duplicate_id = int(existing_item["id"])
        if (
            best_overlap >= 0.72
            and duplicate_id
            and not item.get("supersedes_ids")
        ):
            for keyword in item.get("keywords") or []:
                keyword_id = await db.ensure_memory_keyword(
                    user_id,
                    keyword.get("keyword") or keyword.get("text") or "",
                    kind=str(keyword.get("kind") or "theme"),
                    layer=int(keyword.get("layer") or 3),
                )
                if keyword_id:
                    await db.link_memory_keyword(
                        user_id, duplicate_id, keyword_id
                    )
            for related_id in item.get("related_ids") or []:
                if related_id in preexisting_ids and related_id != duplicate_id:
                    await db.add_memory_edge(
                        user_id,
                        duplicate_id,
                        related_id,
                        kind="relation",
                        weight=0.6,
                        note="合并关联",
                    )
            for row in _evidence_rows(rows, item.get("quote") or ""):
                await db.add_memory_evidence(
                    user_id,
                    duplicate_id,
                    message_id=int(row.get("id") or 0) or None,
                    role=str(row.get("role") or ""),
                    quote=str(row.get("text") or "")[:240],
                    ts=float(row.get("ts") or 0) or None,
                )
            await db.reinforce_memories(user_id, [duplicate_id], amount=2.0)
            index_to_id[index] = duplicate_id
            continue
        evidence = _evidence_rows(rows, item.get("quote") or "")
        happened_at = item["happened_at"]
        if (
            item["type"] == "episodic"
            and not item.get("has_date")
            and evidence
        ):
            happened_at = float(evidence[0].get("ts") or happened_at)
        memory_id = await db.add_memory(
            user_id,
            item["type"],
            item["title"],
            item["content"],
            importance=item["importance"],
            confidence=item["confidence"],
            source=str(source or "chat"),
            source_message_id=last_user_message,
            happened_at=happened_at,
            keywords=item["keywords"],
            meta={"extractor": str(source or "chat")},
        )
        if not memory_id:
            continue
        added_ids.append(memory_id)
        index_to_id[index] = memory_id
        if not evidence and item.get("quote"):
            await db.add_memory_evidence(
                user_id, memory_id, quote=item["quote"]
            )
        for row in evidence:
            await db.add_memory_evidence(
                user_id,
                memory_id,
                message_id=int(row.get("id") or 0) or None,
                role=str(row.get("role") or ""),
                quote=str(row.get("text") or "")[:240],
                ts=float(row.get("ts") or 0) or None,
            )
        for related_id in item.get("related_ids") or []:
            if related_id in existing_ids and related_id != memory_id:
                await db.add_memory_edge(
                    user_id,
                    memory_id,
                    related_id,
                    kind="relation",
                    weight=0.7,
                    note="抽取时关联",
                )
        for old_id in item.get("supersedes_ids") or []:
            if old_id in preexisting_ids and old_id != memory_id:
                await db.supersede_memory(
                    user_id,
                    old_id,
                    memory_id,
                    note=str(item.get("title") or "新记忆取代旧记忆"),
                )
        existing_ids.add(memory_id)
        existing.append(
            {
                "id": memory_id,
                "title": item["title"],
                "content": item["content"],
            }
        )

    links = payload.get("links")
    if isinstance(links, list):
        for link in links:
            if not isinstance(link, dict):
                continue
            try:
                source_index = int(link.get("from"))
                target_index = int(link.get("to"))
            except (TypeError, ValueError):
                continue
            source_id = index_to_id.get(source_index)
            target_id = index_to_id.get(target_index)
            if not source_id or not target_id or source_id == target_id:
                continue
            kind = str(link.get("kind") or "relation")
            if kind not in {"relation", "similarity", "contradiction"}:
                kind = "relation"
            await db.add_memory_edge(
                user_id,
                source_id,
                target_id,
                kind=kind,
                weight=max(0.1, min(1.0, _safe_float(link.get("weight"), 0.6))),
                note=_clean_text(link.get("note"), 80),
            )
    return len(added_ids), notes


async def apply_decay(
    db: Database,
    user_id: int,
    *,
    now: float | None = None,
    force: bool = False,
) -> int:
    """按类型半衰期衰减记忆强度；每 6 小时最多跑一次。"""
    user_id = int(user_id)
    now = time.time() if now is None else float(now)
    if not force:
        last = float(await db.get_stat(user_id, "memory_decay_at", 0) or 0)
        if now - last < DECAY_INTERVAL_SECONDS:
            return 0
    rows = await db.fetchall(
        "SELECT id,type,importance,strength,status,decayed_at FROM memories "
        "WHERE user_id=? AND status NOT IN ('archived','superseded')",
        (user_id,),
    )
    changed = 0
    for row in rows:
        status = str(row.get("status") or "active")
        if status == "pinned":
            continue
        started = float(row.get("decayed_at") or now)
        elapsed_days = max(0.0, (now - started) / 86400.0)
        if elapsed_days < 0.25:
            continue
        memory_type = str(row.get("type") or "episodic")
        importance = int(row.get("importance") or 3)
        half_life = HALF_LIVES.get(memory_type, 90.0) * IMPORTANCE_FACTOR.get(
            importance, 1.0
        )
        strength = float(row.get("strength") or 0)
        decayed = strength * (0.5 ** (elapsed_days / max(1.0, half_life)))
        floor = DECAY_FLOOR.get(memory_type, 10.0)
        if importance >= 5 and memory_type in {"preference", "relationship", "semantic"}:
            floor = max(floor, 55.0)
        new_strength = min(strength, max(floor, decayed))
        new_status = status
        if status == "active" and new_strength < DORMANT_BELOW:
            new_status = "dormant"
        elif status == "dormant" and new_strength >= ACTIVE_ABOVE:
            new_status = "active"
        if abs(strength - new_strength) < 0.05 and new_status == status:
            continue
        await db.execute(
            "UPDATE memories SET strength=?, status=?, decayed_at=? "
            "WHERE id=? AND user_id=?",
            (round(new_strength, 3), new_status, now, int(row["id"]), user_id),
        )
        changed += 1
    await db.set_stat(user_id, "memory_decay_at", now)
    return changed


async def activate(
    db: Database,
    user_id: int,
    query: str,
    *,
    limit: int = 36,
    hops: int = 2,
) -> dict[str, Any]:
    """关键词 + 关系边的 2 跳激活；返回给提示词和 3D 页面共用的结构。"""
    user_id = int(user_id)
    query = " ".join(str(query or "").split()).strip()
    await apply_decay(db, user_id)
    memories = await db.list_memories(user_id, limit=4000, include_archived=True)
    memory_by_id = {int(item["id"]): item for item in memories}
    keyword_map = await db.memory_keywords_for(
        user_id, [int(item["id"]) for item in memories]
    )
    edges = await db.list_memory_edges(user_id)
    adjacency: dict[int, list[dict[str, Any]]] = {}
    for edge in edges:
        source_id = int(edge["source_id"])
        target_id = int(edge["target_id"])
        adjacency.setdefault(source_id, []).append(
            {"id": target_id, "weight": float(edge.get("weight") or 0.5), "kind": str(edge.get("kind") or "relation")}
        )
        adjacency.setdefault(target_id, []).append(
            {"id": source_id, "weight": float(edge.get("weight") or 0.5), "kind": str(edge.get("kind") or "relation")}
        )
    keyword_memories: dict[int, list[tuple[int, float]]] = {}
    keyword_text: dict[int, str] = {}
    for memory_id, keywords in keyword_map.items():
        for keyword in keywords:
            keyword_id = int(keyword["id"])
            keyword_text[keyword_id] = str(keyword["keyword"])
            keyword_memories.setdefault(keyword_id, []).append(
                (int(memory_id), float(keyword.get("weight") or 1.0))
            )
    keyword_degree = {key: len(value) for key, value in keyword_memories.items()}

    tokens = _query_tokens(query)
    scores: dict[int, float] = {}
    reasons: dict[int, str] = {}
    direct_ids: set[int] = set()
    paths: dict[int, list[int]] = {}
    queue: list[tuple[int, float, list[int], int, bool]] = []

    def status_factor(memory: dict[str, Any]) -> float:
        status = str(memory.get("status") or "active")
        if status == "archived":
            return 0.12
        if status == "dormant":
            return 0.5
        if status == "pinned":
            return 1.06
        return 1.0

    def add_score(memory_id: int, score: float, reason: str, path: list[int], direct: bool) -> None:
        memory = memory_by_id.get(memory_id)
        if memory is None:
            return
        if str(memory.get("status") or "") in {"archived", "superseded"}:
            return
        score *= status_factor(memory)
        if score <= scores.get(memory_id, 0.0):
            return
        scores[memory_id] = score
        reasons[memory_id] = reason
        paths[memory_id] = path
        if direct:
            direct_ids.add(memory_id)
        queue.append((memory_id, score, path, len(path) - 1, direct))

    if tokens:
        for memory in memories:
            memory_id = int(memory["id"])
            keywords = keyword_map.get(memory_id, [])
            text = " ".join(
                [
                    str(memory.get("title") or ""),
                    str(memory.get("content") or ""),
                    " ".join(str(item.get("keyword") or "") for item in keywords),
                ]
            ).lower()
            hits = [token for token in tokens if token in text]
            if not hits:
                continue
            keyword_hits = [
                item
                for item in keywords
                if any(token in str(item.get("keyword") or "").lower() for token in tokens)
            ]
            coverage = len(set(hits)) / max(1, len(tokens))
            importance = int(memory.get("importance") or 3)
            strength = float(memory.get("strength") or 50)
            confidence = float(memory.get("confidence") or 0.8)
            score = (
                coverage * 0.62
                + importance * 0.028
                + strength / 100 * 0.08
                + confidence * 0.05
            )
            if keyword_hits:
                score += 0.04
            reason = "直接匹配：" + "、".join(list(dict.fromkeys(hits))[:4])
            if keyword_hits:
                reason += "；关键词：" + "、".join(
                    str(item.get("keyword")) for item in keyword_hits[:3]
                )
            add_score(memory_id, score, reason, [memory_id], True)
        for keyword_id, keyword in keyword_text.items():
            if any(token in keyword.lower() for token in tokens):
                degree = max(1, keyword_degree.get(keyword_id, 1))
                score = 0.5 / math.log2(2 + degree)
                scores[-keyword_id] = max(scores.get(-keyword_id, 0.0), score)
                for memory_id, weight in keyword_memories.get(keyword_id, [])[:16]:
                    add_score(
                        memory_id,
                        score * 0.55 * (0.6 + weight * 0.4),
                        f"关键词：{keyword}",
                        [memory_id],
                        False,
                    )
    else:
        top = sorted(
            memories,
            key=lambda item: (float(item.get("strength") or 0), float(item.get("importance") or 0)),
            reverse=True,
        )[:18]
        for memory in top:
            memory_id = int(memory["id"])
            score = 0.22 + float(memory.get("strength") or 50) / 200
            add_score(memory_id, score, "当前最强记忆", [memory_id], True)

    visited_depth: dict[int, int] = {}
    while queue:
        memory_id, score, path, depth, direct = queue.pop(0)
        if depth >= hops:
            continue
        if visited_depth.get(memory_id, -1) >= depth:
            continue
        visited_depth[memory_id] = depth
        for neighbor in adjacency.get(memory_id, [])[:16]:
            next_score = score * 0.5 * (0.65 + neighbor["weight"] * 0.5)
            if next_score < 0.035:
                continue
            next_path = path + [neighbor["id"]]
            next_reason = "关联传播：" + " → ".join(
                str(memory_by_id.get(item, {}).get("title") or f"#{item}") for item in next_path
            )
            add_score(
                neighbor["id"],
                next_score,
                next_reason,
                next_path,
                direct_ids.__contains__(neighbor["id"]),
            )
        for keyword in keyword_map.get(memory_id, [])[:4]:
            keyword_id = int(keyword["id"])
            degree = max(1, keyword_degree.get(keyword_id, 1))
            bridge = score * 0.38 / math.log2(2 + degree)
            if bridge < 0.035:
                continue
            for other_id, weight in keyword_memories.get(keyword_id, [])[:10]:
                if other_id == memory_id:
                    continue
                other_path = path + [other_id]
                add_score(
                    other_id,
                    bridge * (0.6 + weight * 0.4),
                    f"关键词「{keyword_text.get(keyword_id, '')}」关联",
                    other_path,
                    False,
                )

    items = sorted(
        (
            (memory_id, score)
            for memory_id, score in scores.items()
            if memory_id > 0 and memory_id in memory_by_id
        ),
        key=lambda pair: pair[1],
        reverse=True,
    )
    max_score = items[0][1] if items else 1.0
    normalized_items = []
    for memory_id, score in items[: max(1, int(limit))]:
        normalized = min(1.0, score / max_score)
        path = paths.get(memory_id) or [memory_id]
        normalized_items.append(
            {
                "id": f"m:{memory_id}",
                "score": round(normalized, 4),
                "direct": memory_id in direct_ids,
                "path": [f"m:{item}" for item in path],
                "reason": reasons.get(memory_id, ""),
            }
        )
    normalized_scores = {
        f"m:{memory_id}": round(min(1.0, score / max_score), 4)
        for memory_id, score in scores.items()
        if memory_id > 0 and memory_id in memory_by_id
    }
    for keyword_id, score in scores.items():
        if keyword_id < 0:
            normalized_scores[f"k:{-keyword_id}"] = round(
                min(1.0, score / max_score), 4
            )
    return {
        "query": query,
        "items": normalized_items,
        "scores": normalized_scores,
        "directIds": [f"m:{memory_id}" for memory_id in direct_ids],
        "linkedIds": [
            f"m:{memory_id}"
            for memory_id in scores
            if memory_id > 0 and memory_id not in direct_ids and memory_id in memory_by_id
        ],
        "seeds": [f"m:{memory_id}" for memory_id in direct_ids],
        "memory_ids": [memory_id for memory_id, _ in items[: max(1, int(limit))]],
    }


def _cluster_position(index: int, total: int, radius: float = 23.0) -> list[float]:
    y = 0.0 if total <= 1 else 1 - (index / (total - 1)) * 2
    ring = math.sqrt(max(0.0, 1 - y * y)) * radius
    angle = index * 2.399963 + 0.6
    return [math.cos(angle) * ring, y * radius * 0.72, math.sin(angle) * ring]


async def graph_data(
    db: Database,
    user_id: int,
    *,
    core_label: str = "Raindrops",
    core_subtitle: str = "自我与关系核心",
    limit: int = 1500,
    include_archived: bool = False,
    types: Iterable[str] | None = None,
) -> dict[str, Any]:
    user_id = int(user_id)
    memories = await db.list_memories(
        user_id,
        limit=limit,
        include_archived=include_archived,
        types=types,
    )
    memory_ids = [int(item["id"]) for item in memories]
    keyword_map = await db.memory_keywords_for(user_id, memory_ids)
    first_evidence = await db.memory_first_evidence(user_id)
    degrees = await db.memory_degrees(user_id)
    version_counts = await db.memory_version_counts(user_id)
    edges = await db.list_memory_edges(user_id, memory_ids)
    included = set(memory_ids)

    keyword_usage: dict[int, dict[str, Any]] = {}
    for memory in memories:
        memory_id = int(memory["id"])
        for keyword in keyword_map.get(memory_id, []):
            keyword_id = int(keyword["id"])
            entry = keyword_usage.setdefault(
                keyword_id,
                {
                    "id": keyword_id,
                    "keyword": str(keyword["keyword"]),
                    "kind": str(keyword["kind"]),
                    "layer": int(keyword["layer"]),
                    "count": 0,
                    "types": {},
                },
            )
            entry["count"] += 1
            entry["types"][str(memory.get("type"))] = (
                entry["types"].get(str(memory.get("type")), 0) + 1
            )
    keyword_nodes = sorted(
        keyword_usage.values(),
        key=lambda item: (item["count"], item["layer"]),
        reverse=True,
    )[:96]
    keyword_node_ids = {int(item["id"]) for item in keyword_nodes}
    keyword_by_id = {int(item["id"]): item for item in keyword_nodes}

    nodes: list[dict[str, Any]] = []
    for memory in memories:
        memory_id = int(memory["id"])
        memory_type = str(memory.get("type") or "episodic")
        if memory_type not in TYPE_META:
            memory_type = "episodic"
        keywords = keyword_map.get(memory_id, [])
        quote = first_evidence.get(memory_id, "")
        nodes.append(
            {
                "id": f"m:{memory_id}",
                "kind": "memory",
                "type": memory_type,
                "label": str(memory.get("title") or memory.get("content") or "记忆")[:60],
                "title": str(memory.get("title") or ""),
                "content": str(memory.get("content") or ""),
                "strength": round(float(memory.get("strength") or 50), 1),
                "importance": int(memory.get("importance") or 3),
                "confidence": round(float(memory.get("confidence") or 0.8), 2),
                "status": str(memory.get("status") or "active"),
                "occurredAt": int(
                    float(memory.get("happened_at") or memory.get("created_at") or time.time())
                    * 1000
                ),
                "createdAt": int(float(memory.get("created_at") or time.time()) * 1000),
                "updatedAt": int(
                    float(memory.get("updated_at") or memory.get("created_at") or time.time())
                    * 1000
                ),
                "clusterId": memory_type,
                "keywords": [str(item["keyword"]) for item in keywords],
                "source": SOURCE_LABELS.get(
                    str(memory.get("source") or "chat"),
                    str(memory.get("source") or "记忆"),
                ),
                "evidence": quote[:100] if quote else "",
                "degree": degrees.get(memory_id, 0) + len(keywords),
                "versionCount": version_counts.get(memory_id, 0),
            }
        )
    for keyword in keyword_nodes:
        dominant = sorted(
            keyword["types"].items(), key=lambda pair: pair[1], reverse=True
        )[0][0] if keyword["types"] else "episodic"
        if dominant not in TYPE_META:
            dominant = "episodic"
        nodes.append(
            {
                "id": f"k:{keyword['id']}",
                "kind": "keyword",
                "label": keyword["keyword"],
                "title": keyword["keyword"],
                "content": f"关键词「{keyword['keyword']}」，连接 {keyword['count']} 条记忆。",
                "strength": min(95, 32 + keyword["count"] * 9),
                "importance": 3,
                "confidence": 1,
                "status": "active",
                "occurredAt": int(time.time() * 1000),
                "clusterId": dominant,
                "keywords": [],
                "source": "关键词",
                "evidence": f"{keyword['count']} 条记忆",
            }
        )

    links: list[dict[str, Any]] = []
    link_seen: set[str] = set()

    def add_link(source: str, target: str, kind: str, weight: float, label: str = "") -> None:
        key = f"{kind}:{source}->{target}"
        if key in link_seen or source == target:
            return
        link_seen.add(key)
        links.append(
            {
                "id": key,
                "source": source,
                "target": target,
                "kind": kind,
                "weight": round(float(weight), 3),
                "label": label,
            }
        )

    for memory in memories:
        memory_id = int(memory["id"])
        for keyword in keyword_map.get(memory_id, []):
            keyword_id = int(keyword["id"])
            if keyword_id not in keyword_node_ids:
                continue
            add_link(
                f"m:{memory_id}",
                f"k:{keyword_id}",
                "keyword",
                float(keyword.get("weight") or 1.0) * 0.7,
                str(keyword["keyword"]),
            )
    for edge in edges:
        source_id = int(edge["source_id"])
        target_id = int(edge["target_id"])
        if source_id not in included or target_id not in included:
            continue
        kind = str(edge.get("kind") or "relation")
        if kind not in {"relation", "similarity"}:
            kind = "relation"
        add_link(
            f"m:{source_id}",
            f"m:{target_id}",
            kind,
            float(edge.get("weight") or 0.5),
            str(edge.get("note") or ""),
        )

    by_type: dict[str, list[dict[str, Any]]] = {}
    for node in nodes:
        if node["kind"] == "memory":
            by_type.setdefault(str(node["type"]), []).append(node)
    for type_key, type_nodes in by_type.items():
        strongest = sorted(
            type_nodes, key=lambda item: item["strength"], reverse=True
        )[:1]
        for node in strongest:
            add_link("core:self", str(node["id"]), "core", 0.7, "核心锚点")

    core = {
        "id": "core:self",
        "kind": "core",
        "type": "relationship",
        "label": str(core_label or "Raindrops"),
        "title": str(core_subtitle or "自我与关系核心"),
        "content": "当前角色与关系的核心锚点。它不是一条普通记忆，而是所有回忆被解释时的参照。",
        "strength": 100,
        "importance": 5,
        "confidence": 1,
        "status": "pinned",
        "occurredAt": int(time.time() * 1000),
        "clusterId": "core",
        "keywords": [],
        "source": "角色核心",
        "evidence": "人格锚点",
        "degree": len(by_type),
    }
    nodes.append(core)

    clusters = []
    cluster_radius = max(
        9.0, min(32.0, 4.0 + math.sqrt(max(1, len(memories))) * 1.8)
    )
    for index, type_key in enumerate(TYPE_ORDER):
        meta = TYPE_META[type_key]
        clusters.append(
            {
                "id": type_key,
                "type": type_key,
                "label": meta["label"],
                "color": meta["color"],
                "position": _cluster_position(
                    index, len(TYPE_ORDER), cluster_radius
                ),
                "count": len(by_type.get(type_key, [])),
            }
        )

    layout = await db.get_memory_layout(user_id)
    return {
        "user_id": user_id,
        "nodes": nodes,
        "links": links,
        "clusters": clusters,
        "core": core,
        "layout": layout,
        "stats": {
            "nodes": len(memories),
            "links": len(links),
            "keywords": len(keyword_nodes),
        },
    }


async def graph_node_detail(
    db: Database, user_id: int, node_id: str
) -> dict[str, Any] | None:
    text = str(node_id or "").strip()
    if text.startswith("m:"):
        try:
            memory_id = int(text[2:])
        except ValueError:
            return None
        memory = await db.get_memory(user_id, memory_id)
        if memory is None:
            return None
        evidence = await db.list_memory_evidence(user_id, memory_id, limit=8)
        versions = await db.list_memory_versions(user_id, memory_id, limit=10)
        edges = await db.list_memory_edges(user_id, [memory_id])
        neighbor_ids = []
        for edge in edges:
            other = (
                int(edge["target_id"])
                if int(edge["source_id"]) == memory_id
                else int(edge["source_id"])
            )
            neighbor_ids.append(other)
        neighbors = []
        for other_id in neighbor_ids[:20]:
            other = await db.get_memory(user_id, other_id)
            if other is not None:
                neighbors.append(
                    {
                        "id": f"m:{other_id}",
                        "title": other.get("title"),
                        "type": other.get("type"),
                    }
                )
        return {
            "node": {
                "id": text,
                "type": memory.get("type"),
                "title": memory.get("title"),
                "content": memory.get("content"),
                "importance": memory.get("importance"),
                "strength": memory.get("strength"),
                "confidence": memory.get("confidence"),
                "status": memory.get("status"),
                "source": memory.get("source"),
                "created_at": memory.get("created_at"),
                "happened_at": memory.get("happened_at"),
                "keywords": [item["keyword"] for item in memory.get("keywords", [])],
                "activation_count": memory.get("activation_count"),
            },
            "evidence": evidence,
            "versions": versions,
            "neighbors": neighbors,
        }
    if text.startswith("k:"):
        try:
            keyword_id = int(text[2:])
        except ValueError:
            return None
        row = await db.fetchone(
            "SELECT * FROM memory_keywords WHERE id=? AND user_id=?",
            (keyword_id, int(user_id)),
        )
        if row is None:
            return None
        links = await db.fetchall(
            "SELECT l.memory_id, m.title, m.type FROM memory_keyword_links l "
            "JOIN memories m ON m.id=l.memory_id WHERE l.user_id=? AND l.keyword_id=?",
            (int(user_id), keyword_id),
        )
        return {
            "node": {
                "id": text,
                "type": "keyword",
                "title": row["keyword"],
                "content": f"关键词「{row['keyword']}」",
                "keywords": [],
            },
            "memories": links,
        }
    return None


async def build_memory_blocks(
    db: Database,
    settings: Settings,
    user_id: int,
    query: str,
    user_text: str | None = None,
    *,
    core_limit: int = 0,
    recent_events: int = 0,
    recall_limit: int = 4,
    raw_limit: int = 2,
    max_lines: int = 5,
    include_notes: bool = True,
    recall_out: list[int] | None = None,
) -> list[str]:
    """构建 [关系近况] 与 [长期记忆]（图谱版；默认严格按话题命中才注入）。"""
    user_id = int(user_id)
    query = str(query or "").strip()
    blocks: list[str] = []
    if include_notes:
        notes = str(await db.get_state(user_id, "relationship_notes", "") or "").strip()
        if notes:
            blocks.append("[关系近况]\n" + notes)

    core_limit = max(0, int(core_limit))
    recent_events = max(0, int(recent_events))
    recall_limit = max(0, int(recall_limit))
    raw_limit = max(0, int(raw_limit))
    max_lines = max(1, int(max_lines))

    anchors = await _known_anchor_terms(db, user_id, query) if query else []
    recalled_memories: list[dict[str, Any]] = []
    recalled_ids: list[int] = []
    core_candidates: list[dict[str, Any]] = []
    if anchors or core_limit > 0 or recent_events > 0:
        core_candidates = await db.list_memories(user_id, limit=400)
    memory_by_id = {int(item["id"]): item for item in core_candidates}
    if anchors and recall_limit > 0:
        activation = await activate(db, user_id, query, limit=recall_limit)
        for item in activation["items"]:
            raw_id = str(item.get("id") or "")
            if not raw_id.startswith("m:"):
                continue
            memory_id = int(raw_id[2:])
            memory = memory_by_id.get(memory_id)
            if memory is None:
                memory = await db.get_memory(user_id, memory_id)
            if memory is None:
                continue
            keywords = memory.get("keywords") or []
            keyword_text = " ".join(
                str(keyword.get("keyword") or "")
                for keyword in keywords
                if isinstance(keyword, dict)
            ).lower()
            # 优先用记忆关键词做锚点，避免“喜欢”这种泛词把无关记忆带进来。
            haystack = keyword_text or " ".join(
                [
                    str(memory.get("title") or ""),
                    str(memory.get("content") or ""),
                ]
            ).lower()
            if not any(anchor in haystack for anchor in anchors):
                continue
            recalled_memories.append(memory)
            recalled_ids.append(memory_id)
        if recall_out is not None and query:
            direct_ids = {
                int(str(item.get("id") or "")[2:])
                for item in activation["items"]
                if str(item.get("id") or "").startswith("m:")
                and item.get("direct")
                and float(item.get("score") or 0) >= 0.35
            }
            recall_out.extend(
                list(dict.fromkeys(mid for mid in recalled_ids if mid in direct_ids))[:3]
            )

    core = (
        [
            item
            for item in core_candidates
            if str(item.get("type")) in {"preference", "relationship", "semantic"}
            and int(item.get("importance") or 0) >= 4
        ][:core_limit]
        if core_limit > 0
        else []
    )
    recent = (
        [
            item
            for item in sorted(
                core_candidates,
                key=lambda item: float(item.get("happened_at") or item.get("created_at") or 0),
                reverse=True,
            )
            if str(item.get("type")) == "episodic"
        ][:recent_events]
        if recent_events > 0
        else []
    )

    lines: list[str] = []
    seen: set[int] = set()

    def render(memory: dict[str, Any]) -> str:
        memory_id = int(memory.get("id") or 0)
        if memory_id in seen:
            return ""
        seen.add(memory_id)
        label = TYPE_META.get(str(memory.get("type")), {}).get("label", "记忆")
        stamp = _format_memory_time(
            memory.get("happened_at") or memory.get("created_at"), settings.tz
        )
        content = _clean_text(memory.get("content") or memory.get("title"), 140)
        if not content:
            return ""
        if stamp:
            if str(memory.get("type")) == "episodic":
                return f"- （{label}｜{stamp}）{content}"
            return f"- （{label}｜{stamp}）{content}"
        return f"- （{label}）{content}"

    for memory in recalled_memories:
        line = render(memory)
        if line:
            lines.append(line)
    # 仅在显式开启核心兜底（core_limit > 0）时补充无直接命中提示；按需模式下没命中直接不塞。
    if query and not recalled_memories and core_limit > 0:
        lines.append(
            "- （没有检索到与这句话直接相关的长期记忆；不确定就直说，不要编）"
        )
    for memory in core + recent:
        line = render(memory)
        if line:
            lines.append(line)

    # 仅当未命中结构化记忆且查询含实义锚点时才补充少量原话，避免泛词误召无关旧消息。
    query_anchors = _anchor_terms(query) if query else []
    if raw_limit > 0 and query_anchors and (not recalled_memories or core_limit > 0):
        raw = await db.search_messages(user_id, query, raw_limit)
        for row in raw:
            row_text = str(row.get("text") or "").strip()
            if not row_text:
                continue
            if user_text and row_text == str(user_text).strip():
                continue
            low = row_text.lower()
            if not any(term in low for term in query_anchors):
                continue
            who = "我" if row.get("role") == "assistant" else "对方"
            ts = row.get("ts")
            stamp = (
                datetime.fromtimestamp(float(ts), settings.tz).strftime("%m-%d %H:%M")
                if ts
                else "未知时间"
            )
            lines.append(
                f"- 原话（{stamp}，{who}）：{_clean_text(row_text, 100)}"
            )

    if lines:
        blocks.append("[长期记忆]\n" + "\n".join(lines[:max_lines]))
    return blocks
