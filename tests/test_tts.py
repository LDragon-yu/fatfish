from __future__ import annotations

import pytest

from raindrops.tts import TTSError, split_for_tts


def test_short_text_is_one_chunk():
    assert split_for_tts("今天有点累，陪我说会儿话嘛。") == [
        "今天有点累，陪我说会儿话嘛。"
    ]


def test_long_text_splits_by_sentence():
    text = "今天上课老师讲得特别快。" * 12
    chunks = split_for_tts(text, max_chars=30, total_max=1000)
    assert len(chunks) > 1
    assert all(len(chunk) <= 30 for chunk in chunks)
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")


def test_voice_splits_long_sentence_at_commas():
    text = "下班只是换个地方干活，我懂。这鸭子一脸生无可恋，挺配，那四份里有没有一份本来不是你的？"
    chunks = split_for_tts(text)
    assert len(chunks) == 3
    assert chunks[0].startswith("下班只是")
    assert chunks[1].startswith("这鸭子")
    assert chunks[2].startswith("那四份")


def test_short_sentences_are_merged_before_tts():
    assert split_for_tts("好呀。我在呢。") == ["好呀。我在呢。"]


def test_total_limit_is_enforced():
    with pytest.raises(TTSError):
        split_for_tts("a" * 301, total_max=300)
