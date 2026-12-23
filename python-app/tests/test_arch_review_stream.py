"""Regression coverage for fenced code pauses and chunk boundaries."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.chat import BlockStream


def test_open_fence_survives_long_quiet_pause_and_split_closing_delimiter():
    stream = BlockStream(quiet_after=0.25)
    content = "Intro text.\n\n```python\n  first = 1\n\n  second = 2\n```\n\nAfter text."
    chunks = [
        "Intro text.\n\n`", "``py", "thon\n  first = 1\n", "\n",
        "  second = 2\n`", "``", "\n\nAfter text.",
    ]
    emitted = []
    accumulated = ""
    now = 0.0
    for index, part in enumerate(chunks):
        accumulated += part
        emitted.extend(stream.feed(accumulated, now=now))
        now += 0.08
        if index in (3, 4):
            # Repeated flush ticks while the model is paused must not close a fence.
            before_pause = [block for block in emitted if block.kind == "code"]
            emitted.extend(stream.feed(accumulated, now=now + 1.0))
            assert [block for block in emitted if block.kind == "code"] == before_pause
            now += 1.1

    emitted.extend(stream.flush())
    codes = [block for block in emitted if block.kind == "code"]
    assert len(codes) == 1
    assert codes[0].lang == "python"
    assert codes[0].text == "  first = 1\n\n  second = 2"
    prose = [block.text for block in emitted if block.kind == "para"]
    assert "Intro text." in prose
    assert "After text." in prose
    assert len([block for block in emitted if block.kind == "code"]) == 1


def test_real_end_of_stream_closes_unterminated_fence_and_preserves_blank_lines():
    stream = BlockStream(quiet_after=0.1)
    assert stream.feed("Before.\n\n~~~txt\n  value\n\n", now=0.0)
    assert not [b for b in stream.feed("Before.\n\n~~~txt\n  value\n\n", now=9.0)
                if b.kind == "code"]
    result = stream.flush()
    code = next(block for block in result if block.kind == "code")
    assert code.text == "  value\n"


@pytest.mark.parametrize("fence", ["```", "~~~", "````", "~~~~"])
def test_every_delimiter_character_can_arrive_after_a_long_pause(fence):
    stream = BlockStream(quiet_after=0.1)
    accumulated = "Before text.\n\n"
    emitted = stream.feed(accumulated, now=0.0)
    code_text = "\n\tvalue = ' spaced '  \n\n  \t"
    remaining = fence + "python\n" + code_text + "\n" + fence + "\n\nAfter text.\n"
    now = 1.0
    for character in remaining:
        accumulated += character
        emitted += stream.feed(accumulated, now=now)
        emitted += stream.feed(accumulated, now=now + 5.0)
        if "\n" + fence + "\n" not in accumulated:
            assert not [block for block in emitted if block.kind == "code"]
        now += 10.0
    emitted += stream.flush()

    codes = [block for block in emitted if block.kind == "code"]
    assert [(block.lang, block.text) for block in codes] == [("python", code_text)]
    assert [block.text for block in emitted if block.kind == "para"] == ["Before text.", "After text."]
    assert stream.flush() == []


def test_mismatched_short_or_annotated_fences_remain_inside_the_open_block():
    stream = BlockStream(quiet_after=0.1)
    code_text = "  first\n```\n~~~\n````other\n\n\tlast"
    accumulated = "````python\n" + code_text + "\n"
    assert stream.feed(accumulated, now=0.0) == []
    assert stream.feed(accumulated, now=30.0) == []
    result = stream.feed(accumulated + "`````\nAfter.", now=31.0) + stream.flush()
    assert [(block.lang, block.text) for block in result if block.kind == "code"] == [
        ("python", code_text)
    ]
    assert [block.text for block in result if block.kind == "para"] == ["After."]


def test_real_end_of_stream_preserves_unterminated_code_trailing_whitespace():
    stream = BlockStream(quiet_after=0.1)
    code_text = "\n\tvalue  \n\n  \t"
    accumulated = "~~~text\n" + code_text
    assert stream.feed(accumulated, now=0.0) == []
    assert stream.feed(accumulated, now=30.0) == []
    assert [(block.kind, block.text) for block in stream.flush()] == [("code", code_text)]


def test_idle_ticks_do_not_recheck_unchanged_open_markup(monkeypatch):
    from core import chat

    calls = []
    original = chat.md.open_markup
    def record(value):
        calls.append(value)
        return original(value)
    monkeypatch.setattr(chat.md, "open_markup", record)
    stream = chat.BlockStream(quiet_after=0.5)
    opening = "A **bold start\n"
    assert stream.feed(opening, now=0) == []
    for now in (1, 2, 3, 4):
        assert stream.feed(opening, now=now) == []
    assert len(calls) == 1
    complete = opening + "and end**\n"
    assert stream.feed(complete, now=5) == []
    blocks = stream.feed(complete, now=6)
    assert len(calls) == 2
    assert [block.text for block in blocks] == [complete.rstrip()]
