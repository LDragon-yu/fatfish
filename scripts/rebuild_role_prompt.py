#!/usr/bin/env python3
"""用原始聊天归档重建 doki 的固定提示词与角色参数。

输出 8 个稳定模块（身份、性格、价值观、兴趣、情绪/关系、说话、原则、反模式），
并从她的真实发言中归纳十轴、关系基线、心情基线和关系近况。只写 staging/当前库，
应用前备份旧模块和 character 状态，不改 tarot。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from raindrops import memory_graph, roles, state  # noqa: E402
from raindrops.character import mood as character_mood  # noqa: E402
from raindrops.character import service as character_service  # noqa: E402
from raindrops.character import virtue as character_virtue  # noqa: E402
from raindrops.config import Settings  # noqa: E402
from raindrops.db import Database  # noqa: E402
from raindrops.llm import build_llm  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

LOG = logging.getLogger("role_rebuild")
MODULE_TITLES = (
    "身份与背景",
    "性格与动机",
    "价值观与判断",
    "兴趣与知识边界",
    "情绪与关系模式",
    "说话方式",
    "行为原则",
    "反模式与禁止项",
)
AXES = tuple(name for name, _ in character_virtue.AXES)
REL_KEYS = ("intimacy", "trust", "familiar", "interest", "reliance", "grudge")
BANNED = ("高雨潇", "北邮", "北京邮电", "QQ号", "身份证", "手机号")

PROMPT = """你在为 Raindrops 的角色 doki 重建固定提示词。请根据她在这段长期聊天中的真实说话方式，重写 8 个稳定模块，并估计她的十轴、关系和心情基线。

当前角色模块（可作为身份锚点，不要照抄，也不要沿用旧结构）：
{current}

她的真实发言样本（按时间抽样；只用于判断性格和说话方式，不要摘抄隐私）：
{samples}

统计：约 {message_count} 条她的发言，跨越 {days} 天；当前关系数值：{relationship}；当前关系近况：{notes}

必须输出恰好这 8 个模块，标题必须完全一致。这是角色提示词，不是摘要；每个模块至少 4–6 个具体观察，用短段落或条目写：
1. 身份与背景（300–450 字）：doki 的名字、年龄、身份、生活结构、稳定设定；保留现有人设里的身份锚点（24 岁、工科研究生、计算机/大模型安全方向、南京），不要写用户隐私。
2. 性格与动机（400–600 字）：气质、习惯、欲望、恐惧、矛盾、缺点；用行为倾向写，不要只贴 MBTI/大五标签。
3. 价值观与判断（300–450 字）：在意什么、反感什么、如何判断、边界和分寸；不要写说教。
4. 兴趣与知识边界（250–400 字）：真正的兴趣、专业、只是了解的领域、不懂就承认的领域。
5. 情绪与关系模式（350–550 字）：情绪基线、触发点、表达和恢复方式、亲密节奏、冲突/吃醋/冷淡时的表现；不写具体用户的隐私。
6. 说话方式（350–550 字）：句长、标点、语气、玩笑/毒舌尺度、表情和语音习惯、客服腔/复读/说教的禁区；给 2–3 个简短例子。
7. 行为原则（400–600 字）：先听还是先建议、什么时候主动/沉默、怎么收尾、如何用记忆和工具、如何保持边界。
8. 反模式与禁止项（250–400 字）：不要复读、不要编造记忆、不要 therapist 腔、不要暴露系统/AI、不要用自残威胁/道德绑架/冷暴力、不要每轮追问；每条写清楚替代做法。

另外输出：
- 十轴 virtue：{axis_names}，每项 -10～10；谦卑/仁爱/耐心/勤勉/慷慨/节制/贞洁/诚实/勇敢/好奇为正向，反向轴由系统换算。
- 关系基线：{rel_keys}，每项 0～100，结合这段聊天的整体互动估计，不要只看最后一天。
- 心情基线 mood_tier：0～6（0 非常愤怒、3 平静、6 十分开心）；只给稳定基线，不把最后一句的情绪当今天的心情。
- relationship_notes：120 字以内的当前关系近况。
- changes、evidence、confidence。

硬规则：
- 不出现具体学校、公司、住址、人名、电话、账号、分数、家庭隐私、日期；身份锚点只用上面允许的几项。
- 不写这段关系特有的约定、纪念日、称呼；这些属于每用户的关系提示，不属于固定角色。
- 不写工具名、系统提示、模型、数据库、AI 等实现细节。
- 用自然、具体的中文；模块之间不要重复。
- 只输出合法 JSON：
{{"modules":[{{"title":"身份与背景","content":"..."}}, ...],
 "virtue":{{"谦卑":0,"仁爱":0,"耐心":0,"勤勉":0,"慷慨":0,"节制":0,"贞洁":0,"诚实":0,"勇敢":0,"好奇":0}},
 "relationship":{{"intimacy":60,"trust":70,"familiar":80,"interest":80,"reliance":30,"grudge":0}},
 "mood_tier":3,"relationship_notes":"...","changes":["..."],"evidence":["..."],"confidence":0.0}}
"""


def _clip(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split()).strip()[:limit]


def _clean_block(value: Any, limit: int = 2400) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:limit].strip()


def _clamp(value: Any, low: float, high: float, default: float = 0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


async def _chat_json(llm, messages, max_tokens=8000):
    try:
        return await llm.chat(messages, temperature=0.35, max_tokens=max_tokens)
    except TypeError:
        return await llm.chat(messages, temperature=0.35)


async def build_context(db: Database, role_id: int, samples: int):
    modules = await roles.list_modules(db, role_id)
    current = "\n\n".join(
        f"## {item.get('title') or ''}\n{str(item.get('content') or '')[:4000]}"
        for item in modules
    )
    rows = await db.fetchall(
        "SELECT text, ts FROM messages WHERE channel='archive' AND role='assistant' "
        "AND LENGTH(text) BETWEEN 4 AND 500 ORDER BY ts, id"
    )
    rows = [
        row
        for row in rows
        if not str(row.get("text") or "").strip().startswith(
            ("[图片", "[视频", "[语音", "[表情")
        )
    ]
    if len(rows) > samples:
        step = max(1, len(rows) // samples)
        rows = rows[::step][:samples]
    sample_text = "\n".join(f"- {_clip(row.get('text'), 220)}" for row in rows)
    times = [float(row["ts"]) for row in rows if row.get("ts")]
    days = int((max(times) - min(times)) / 86400) if len(times) > 1 else 0
    return current, sample_text, len(rows), days


async def main_async(args) -> int:
    settings = Settings.load()
    db = Database(Path(args.db))
    await db.connect()
    try:
        role = await roles.get_role(db, int(args.role_id))
        if role is None:
            raise SystemExit(f"角色不存在：{args.role_id}")
        user = await db.fetchone("SELECT * FROM users WHERE id=?", (int(args.user_id),))
        if user is None:
            raise SystemExit(f"用户不存在：{args.user_id}")
        modules = await roles.list_modules(db, int(args.role_id))
        preserved = [
            item for item in modules
            if str(item.get("title") or "") in {"近期人设"}
        ]
        current, sample_text, sample_count, days = await build_context(
            db, int(args.role_id), int(args.samples)
        )
        if not sample_text.strip():
            raise SystemExit("没有 assistant 聊天样本")
        rel_row = await db.fetchone(
            "SELECT value FROM state WHERE user_id=? AND key='relationship'",
            (int(args.user_id),),
        )
        try:
            current_rel = json.loads(rel_row["value"]) if rel_row else {}
        except (TypeError, ValueError):
            current_rel = {}
        notes = str(
            await db.get_state(int(args.user_id), "relationship_notes", "") or ""
        )
        prompt = PROMPT.format(
            current=current[:9000] or "（还没有）",
            samples=sample_text,
            message_count=sample_count,
            days=days,
            relationship=json.dumps(current_rel, ensure_ascii=False),
            notes=notes[:300] or "（还没有）",
            axis_names="、".join(AXES),
            rel_keys="、".join(REL_KEYS),
        )
        llm = build_llm(settings)
        if settings.mock_llm or not settings.deepseek_api_key:
            raise SystemExit("没有可用的 DeepSeek key")
        response = await _chat_json(
            llm,
            [
                {"role": "system", "content": "你是角色编辑，只输出合法 JSON。"},
                {"role": "user", "content": prompt},
            ],
        )
        payload = memory_graph.parse_json_payload(
            str(getattr(response, "content", "") or "")
        )
        if payload is None:
            raise SystemExit("模型返回无法解析")
        module_payload = payload.get("modules")
        if not isinstance(module_payload, list):
            raise SystemExit("缺少 modules")
        by_title = {
            str(item.get("title") or "").strip(): item
            for item in module_payload
            if isinstance(item, dict)
        }
        new_modules = []
        for title in MODULE_TITLES:
            item = by_title.get(title)
            content = _clean_block(item.get("content") if item else "")
            if len(content) < 100:
                raise SystemExit(f"模块内容过短：{title}")
            if any(term in content for term in BANNED):
                raise SystemExit(f"模块包含禁止内容：{title}")
            new_modules.append({"title": title, "content": content})
        for item in preserved:
            new_modules.append(
                {"title": str(item.get("title")), "content": str(item.get("content") or "")}
            )
        virtue_raw = payload.get("virtue") if isinstance(payload.get("virtue"), dict) else {}
        virtue_axes = {
            name: max(-10, min(10, int(round(_clamp(virtue_raw.get(name, 0), -10, 10)))))
            for name in AXES
        }
        rel_raw = payload.get("relationship") if isinstance(payload.get("relationship"), dict) else {}
        relationship = {
            key: max(0, min(100, int(round(_clamp(rel_raw.get(key, current_rel.get(key, 30)), 0, 100)))))
            for key in REL_KEYS
        }
        mood_tier = max(0, min(6, int(round(_clamp(payload.get("mood_tier"), 0, 6, 3)))))
        new_notes = _clip(payload.get("relationship_notes"), 300)
        changes = payload.get("changes") if isinstance(payload.get("changes"), list) else []
        evidence = payload.get("evidence") if isinstance(payload.get("evidence"), list) else []
        changes = [_clip(item, 140) for item in changes[:10] if _clip(item, 140)]
        evidence = [_clip(item, 180) for item in evidence[:10] if _clip(item, 180)]
        confidence = _clamp(payload.get("confidence"), 0, 1, 0)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_dir = ROOT / "private" / "backup"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = backup_dir / f"role-rebuild-{args.role_id}-{stamp}.json"
        character_keys = (
            "character.virtue",
            "character.mood",
            "character.mbti",
            "character.tarot",
            "relationship",
            "relationship_notes",
        )
        character_state = {}
        for key in character_keys:
            row = await db.fetchone(
                "SELECT value FROM state WHERE user_id=? AND key=?",
                (int(args.user_id), key),
            )
            character_state[key] = row["value"] if row else None
        backup_path.write_text(
            json.dumps(
                {
                    "role": role,
                    "modules": modules,
                    "character_state": character_state,
                    "proposal": {
                        "modules": new_modules,
                        "virtue": virtue_axes,
                        "relationship": relationship,
                        "mood_tier": mood_tier,
                        "relationship_notes": new_notes,
                        "changes": changes,
                        "evidence": evidence,
                        "confidence": confidence,
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        try:
            os.chmod(backup_path, 0o600)
        except OSError:
            pass
        print(
            json.dumps(
                {
                    "role": role["name"],
                    "modules": [{"title": item["title"], "chars": len(item["content"])} for item in new_modules],
                    "virtue": virtue_axes,
                    "relationship": relationship,
                    "mood_tier": mood_tier,
                    "notes_chars": len(new_notes),
                    "changes": changes,
                    "confidence": confidence,
                    "backup": str(backup_path),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
        if not args.apply:
            print("预览完成；加 --apply 才写入角色模块和角色参数。", flush=True)
            return 0
        await roles.set_modules(db, int(args.role_id), new_modules)
        now = time.time()
        virtue_state = character_virtue.default_state(now)
        virtue_state["axes"] = virtue_axes
        virtue_state["updated_at"] = now
        virtue_state["decay_at"] = now
        virtue_state["last_reason"] = "归档重建"
        mood_state = character_mood.default_state(now)
        mood_state["tier"] = mood_tier
        mood_state["cause"] = "归档重建后的稳定基线"
        mood_state["since_at"] = now
        mood_state["specials"] = []
        mood_state["special"] = None
        mood_state["updated_at"] = now
        relationship_state = state.default_relationship()
        relationship_state.update({key: float(value) for key, value in relationship.items()})
        await db.set_state(int(args.user_id), "character.virtue", virtue_state)
        await db.set_state(int(args.user_id), "character.mood", mood_state)
        await db.set_state(int(args.user_id), "relationship", relationship_state)
        if new_notes:
            await db.set_state(int(args.user_id), "relationship_notes", new_notes)
        await character_service.load_snapshot(db, int(args.user_id), now=now)
        await character_service.record_event(
            db,
            int(args.user_id),
            "role_rebuild",
            source="archive",
            summary="根据原始聊天归档重建角色提示词与人格/关系基线",
            meta={
                "role_id": int(args.role_id),
                "modules": len(new_modules),
                "confidence": confidence,
                "changes": changes,
            },
            ts=now,
        )
        print("已写入 8 个角色模块和 character 状态。", flush=True)
        return 0
    finally:
        await db.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(ROOT / "private" / "raindrops.db"))
    parser.add_argument("--role-id", type=int, default=1)
    parser.add_argument("--user-id", type=int, default=1)
    parser.add_argument("--samples", type=int, default=160)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
