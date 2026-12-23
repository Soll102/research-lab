"""Pure-logic chat layer (no Qt): turns accumulated AI text into display blocks.

The problem being solved: the old version redrew the whole label every ~90ms so the AI
"typed letter by letter", which was very hard to read. The approach here: **only finalize
what is already complete and show it as a whole block, once** — never revise already
displayed content (append-only), so it is both smooth and never jumps layout midway.

A block is only finalized when:
  1. it closes with a blank line / a new block (paragraph, quote, code), or
  2. the line no longer has an open markdown mark (`md.open_markup`), and
  3. `quiet_after` seconds of silence have passed (the model is slow / paused midway).

The crux of (2): a line `**Background:**` with no text after the `**` is not shown yet —
wait for the next chunk to close it. That way the reader never sees dangling `**`
or an open ` ``` ` swallowing every following segment.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import md

QUIET_AFTER = 0.55     # seconds with no new characters → finalize the open part
CODE_MIN_LINES = 3     # code longer than that gets finalized too (the reader has waited long enough)


@dataclass
class Block:
    """One display block: heading / paragraph / bullet / number / quote / code / horizontal rule."""
    kind: str
    text: str
    level: int = 0
    indent: int = 0
    num: int = 0
    lang: str = ""


@dataclass
class _Open:
    kind: str = "none"
    lines: list = field(default_factory=list)
    lang: str = ""


class BlockStream:
    """Eats accumulated text, emits finalized blocks. Used for both streaming and
    rebuilding an old answer (see `blocks_of`)."""

    def __init__(self, quiet_after: float = QUIET_AFTER):
        self.quiet_after = quiet_after
        self._seen = ""      # all text received so far (so only the new part is processed)
        self._buf = ""       # everything after the last newline (the half-written line)
        self._open = _Open()
        self._last_new = time.monotonic()
        self._tried_quiet_release = False
        self.count = 0       # number of finalized blocks (measured)

    # ---------- API ----------
    def feed(self, text: str, now: float | None = None) -> list[Block]:
        """`text` is the ENTIRE content the AI has returned (not just the new part)."""
        now = time.monotonic() if now is None else now
        if text != self._seen:
            if text.startswith(self._seen):
                self._buf += text[len(self._seen):]
            else:
                self._buf = text          # stream diverged (stream switched) → restart from the beginning
                self._seen = ""
            self._seen = text
            self._last_new = now
            self._tried_quiet_release = False
            out = self._drain()
        else:
            out = []  # No newly completed lines to classify on an idle tick.
        # The UI's render loop calls feed() again with the same text while the AI is silent — that
        # is exactly when the open segment should be finalized, so this part must sit OUTSIDE
        # the "text unchanged" branch (it previously returned early → never finalized).
        # An open fence is a structural boundary, not a quiet paragraph. A model
        # may pause between lines (including a blank line) or split its delimiter
        # over transport chunks; only a closing fence or flush() may release it.
        if (self._open.kind != "none" and self._open.kind != "code"
                and now - self._last_new >= self.quiet_after):
            if not self._tried_quiet_release:
                self._tried_quiet_release = True
                out += self._release()
        if out:
            self.count += len(out)
        return out

    def flush(self) -> list[Block]:
        """Stream ended → finalize the remainder (stray marks are dropped when rendering)."""
        out: list[Block] = []
        if self._buf:
            out += self._line(self._buf)
        self._buf = ""
        out += self._close()
        if out:
            self.count += len(out)
        return out

    def pending(self) -> str:
        """The unfinalized part (to show the 'writing…' status)."""
        return "\n".join(self._open.lines + ([self._buf] if self._buf.strip() else []))

    def is_idle(self) -> bool:
        return self._open.kind == "none" and not self._buf.strip()

    # ---------- internal ----------
    def _drain(self) -> list[Block]:
        out: list[Block] = []
        if "\n" not in self._buf:
            return out
        parts = self._buf.split("\n")
        self._buf = parts[-1]
        for line in parts[:-1]:
            out += self._line(line)
        return out

    def _line(self, line: str) -> list[Block]:
        o = self._open
        # --- trong code fence ---
        if o.kind == "code":
            o.lines.append(line)
            if self._is_closing_fence(line, o.lines[0]):
                return self._close()
            return []
        if md.is_fence(line):
            out = self._close()
            o.kind, o.lines, o.lang = "code", [line], md.fence_lang(line)
            return out

        kind, p = md.classify(line)
        if kind == "blank":
            return self._close()
        if kind == "hr":
            return self._close() + [Block("hr", "")]
        if kind == "head":
            return self._close() + [Block("head", p["text"], level=p["level"])]
        if kind in ("bullet", "number"):
            return self._close() + [Block(kind, p["text"],
                                         indent=p["indent"], num=p.get("num", 1))]
        if kind == "quote":
            return self._close() + [Block("quote", p["text"])]
        # paragraph: gather consecutive lines, wait for the closing mark to finalize
        if o.kind == "para":
            o.lines.append(p["text"])
        else:
            self._close()
            o.kind, o.lines = "para", [p["text"]]
        return []

    def _release(self) -> list[Block]:
        """Finalize after enough silence — but never cut in the middle of an open markdown mark."""
        o = self._open
        if o.kind in ("para", "quote"):
            joined = "\n".join(o.lines)
            if md.open_markup(joined):
                return []                      # marks still open → wait more
            return self._close()
        return []

    @staticmethod
    def _is_closing_fence(line: str, opening: str) -> bool:
        opened = md.FENCE_RE.match(opening or "")
        closing = md.FENCE_RE.match(line or "")
        return bool(opened and closing and not closing.group(2)
                    and closing.group(1)[0] == opened.group(1)[0]
                    and len(closing.group(1)) >= len(opened.group(1)))

    def _close(self) -> list[Block]:
        o = self._open
        lines, kind, lang = o.lines, o.kind, o.lang
        opening = lines[0] if lines else ""
        o.kind, o.lines, o.lang = "none", [], ""
        if kind == "none" or not lines:
            return []
        if kind == "code":
            if lines and md.is_fence(lines[0]):
                lines = lines[1:]                      # drop the opening fence line
            if lines and self._is_closing_fence(lines[-1], opening):
                lines = lines[:-1]                    # drop the closing fence line
            return [Block("code", "\n".join(lines), lang=lang)] if lines else []
        text = "\n".join(lines).strip()
        return [Block(kind, text)] if text else []


def blocks_of(text: str) -> list[Block]:
    """Rebuild all blocks from one complete answer (reopening history)."""
    s = BlockStream(quiet_after=0)
    return s.feed(text or "") + s.flush()


def visible_text(blocks) -> str:
    """Reassemble the text of the blocks (test: must match the original text with marks stripped)."""
    out = []
    for b in blocks:
        if b.kind == "hr":
            continue
        if b.kind in ("bullet", "number"):
            out.append(("• " if b.kind == "bullet" else f"{b.num}. ") + b.text)
        else:
            out.append(b.text)
    return "\n".join(out)
