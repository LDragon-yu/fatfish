from __future__ import annotations

import re
from typing import Any, Iterable

_PRAISE_SKILL = re.compile(r"(厉害|聪明|做得好|真棒|你行啊|不错啊|学得快|居然会|竟然会|成了吧|办成了)")
_PRAISE_LOOK = re.compile(r"(可爱|好看|漂亮|乖|喜欢你|想你|抱抱|亲一下|么么|软乎乎|圆滚滚)")
_BLAME = re.compile(r"(你(?:说|发|弄|搞|记)错|搞错|弄错|发错地方|不是这么|又忘|笨死|你怎么这样|明明不对|说反了)")
_POSTPONE = re.compile(r"(改天|下次吧|再说吧|以后吧|等有空|先不(?:了|去)|今天算了|不去了|来不了)")
_WITH_OTHER = re.compile(r"(聊得|跟他|跟她|陪他|陪她|和他玩|和她玩|夸他|夸她|见了一面|约了|送他|送她)")

_SELF_SULK = re.compile(r"(哼|才不|不稀罕|谁稀罕|懒得管|随便你|不打扰|你忙你的|你忙吧|行吧你忙)")
_SELF_PROUD = re.compile(r"(我厉害|我早说|你看吧|早跟你说了|(?:我|这招|这手).{0,4}不错吧(?!.{0,2}觉得)|我做到了|也不看看是谁|我懂了)")
_SELF_DOWN = re.compile(
    r"(算了(?:吧)?[，,。！!\s]*(?:不用了|不问了|不说了|当我没说|没事)|"
    r"不用了|没事 我不问了|随它吧|也就那样)"
)
_SELF_CORRECTION = re.compile(
    r"(说成|说错|说反|改口|更正|脑子抽|记错|不是那个意思)"
)
_SELF_SORRY = re.compile(r"(对不起|是我错|我弄错|我不该|是我不好|说错了)")
_SELF_SHY = re.compile(r"(你、你|别这么说|那个…|那个\.\.\.|哎呀你别|我去喝口水|我才没有脸红)")

_SOOTHE_JEALOUS = re.compile(r"(就夸你|只夸你|你最|我就喜欢你|别酸|跟他没关系|就随便聊聊|只有你|哪有人比得上你)")
_SOOTHE_LOST = re.compile(r"(现在就陪你|我来了|说到做到|补给你|这就去办|现在就去)")
_SOOTHE_IGNORED = re.compile(r"(我来了|刚忙完|在呢|抱歉让你等|久等了|怎么不理我了)")
_SOOTHE_GUILT = re.compile(r"(没事|不怪你|别自责|没关系的|原谅你|这有啥|我不介意)")
_SOOTHE_SHY = re.compile(r"(说正经的|不逗你了|好了好了)")


def detect_emotion_triggers(
    text: str,
    *,
    is_owner: bool = True,
    names: Iterable[str] | None = None,
) -> list[dict[str, str]]:
    value = str(text or "")
    if not value.strip():
        return []
    found: list[dict[str, str]] = []

    def push(special_id: str, cause: str) -> None:
        if not any(item["id"] == special_id for item in found):
            found.append({"id": special_id, "cause": cause})

    # 认错优先：被指出错了，先认错，不该同时得意
    if _BLAME.search(value):
        push("愧疚", "被指出来做错了")
        return found

    # 吃醋：提到已知的人 + 有亲热/夸奖的迹象
    other = next(
        (
            name
            for name in (names or [])
            if name and name in value
        ),
        "",
    )
    if is_owner and other and _WITH_OTHER.search(value):
        push("吃醋", f"主人跟{other}那边热络")
        return found

    # 害羞 vs 得意：夸本人 → 害羞；夸本事 → 得意
    if _PRAISE_LOOK.search(value):
        push("害羞", "被夸到不好意思")
    if _PRAISE_SKILL.search(value) and not _PRAISE_LOOK.search(value):
        push("得意", "本事被承认了")

    # 失落：答应的事往后拖
    if _POSTPONE.search(value):
        push("失落", "期待的事往后拖了")

    return found


def detect_self_emotions(text: str) -> list[dict[str, str]]:
    value = str(text or "")
    if not value.strip():
        return []
    found: list[dict[str, str]] = []

    def push(special_id: str, cause: str) -> None:
        if not any(item["id"] == special_id for item in found):
            found.append({"id": special_id, "cause": cause})

    if _SELF_SORRY.search(value):
        push("愧疚", "她自己认了错")
        return found
    if _SELF_SHY.search(value):
        push("害羞", "她自己说不利索了")
    if _SELF_PROUD.search(value):
        strong = re.search(
            r"(我厉害|我早说|我做到了|也不看看是谁|我懂了|你看吧|早跟你说了)",
            value,
        )
        hedged = re.search(r"(觉得|感觉|以为)", value)
        if strong or not hedged:
            push("得意", "她自己在邀功")
    if _SELF_DOWN.search(value) and not _SELF_CORRECTION.search(value):
        push("失落", "她自己把话收回去了")
    if _SELF_SULK.search(value):
        third_party = re.search(
            r"(别人|旁人|其他人|跟谁|和谁|你俩|你们俩|两个人|你和她|你和他|你跟她|你跟他|你和别|你跟别|新认识|群里|同事|同学|朋友|那个女|那个男|她找|他找)",
            value,
        )
        sulk_wait = re.search(r"(你忙|不打扰|随便你|懒得管)", value)
        tsundere = re.search(r"(谁要|才不|不稀罕|谁稀罕|哼)", value) and re.search(
            r"(哄|夸|管|理|陪)", value
        )
        if sulk_wait:
            push("被冷落的怨", "她自己说你忙吧")
        elif third_party:
            push("吃醋", "她自己说酸话（提到了别人）")
        elif tsundere:
            push("害羞", "她自己嘴硬，其实被哄到了")
    return found


def detect_soothing_clears(
    text: str,
    *,
    is_owner: bool = True,
    has: Iterable[str] | None = None,
) -> list[dict[str, str]]:
    value = str(text or "")
    current = set(has or [])
    if not value.strip() or not current:
        return []
    found: list[dict[str, str]] = []

    def push(special_id: str, why: str) -> None:
        if special_id in current and not any(item["id"] == special_id for item in found):
            found.append({"id": special_id, "why": why})

    if _SOOTHE_JEALOUS.search(value):
        push("吃醋", "被解释/被夸了")
    if _SOOTHE_LOST.search(value):
        push("失落", "那件事补上了")
    if _SOOTHE_IGNORED.search(value):
        push("被冷落的怨", "他终于来了")
    if _SOOTHE_GUILT.search(value):
        push("愧疚", "被原谅了")
    if is_owner and _SOOTHE_SHY.search(value):
        push("害羞", "被放过了")
    return found
