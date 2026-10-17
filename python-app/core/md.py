"""Lightweight markdown for AI answers — self-written parser, no external dependency.

Why self-written: answers arrive IN SEGMENTS at a time so there is always unclosed
markdown (`**`, ` ``` `, `*`). Commonmark-style markdown libraries swallow the rest of
the text into one bold/code block, or throw the marks away entirely. The principles
here:

  - Only render what is balanced: `open_markup()` reports "still an open mark" → BlockStream keeps
    that line waiting for the next chunk (see chat.py).
  - Stray marks (open without close) are DROPPED, never show the literal `**` in the UI.
  - Always escape HTML before insertion → model content cannot inject style/script.

Only supports what the prompt asks the model to use: `#` headings, bullets,
numbers, `>` quotes, code fences, bold/italic/strikethrough, inline code,
links, and bare links. No tables: Markdown tables break easily when streaming and
a broken table is even harder to read.
"""
from __future__ import annotations

import re

# ---- block-recognition regexes ----
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*([A-Za-z0-9_+#.-]*)\s*$")
HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(\S.*?)\s*#*\s*$")
BULLET_RE = re.compile(r"^(\s{0,6})[-*+]\s+(\S.*)$")
ORDERED_RE = re.compile(r"^(\s{0,6})(\d{1,4})[.)]\s+(\S.*)$")
QUOTE_RE = re.compile(r"^\s{0,3}>\s?(.*)$")
HR_RE = re.compile(r"^\s{0,3}(?:-\s*-[\s-]*|\*\s*\*[\s*]*|_\s*_[_\s]*)$")
LINK_RE = re.compile(r"\[([^\]\n]*)\]\(\s*([^)\s]+?)\s*(?:\"[^\"]*\")?\s*\)")
URL_RE = re.compile(r"https?://[^\s<>\"'`\\]+")
# Inline opener characters: need per-character handling. 'h' catches bare links (https://...).
_SPECIAL_RE = re.compile(r"[\\`*_~\[]|https?://")
_TICK_RE = re.compile(r"`+")
# Valid italic close: a lone `*` (not part of `**`).
_STAR_CLOSE = re.compile(r"(?<!\*)\*(?!\*)")
# A '[' opened at the END of a line without a following '](...)' → the line still has an open mark.
_OPEN_BRACKET_TAIL = re.compile(r"\[[^\]\n]*$")

_ESC = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}
SAFE_SCHEMES = ("http://", "https://")


def esc(s: str) -> str:
    """Escape HTML — always called before inserting any model content into HTML."""
    return "".join(_ESC.get(c, c) for c in s or "")


# ============================ block recognition ============================

def is_fence(line: str) -> bool:
    return bool(FENCE_RE.match(line or ""))


def fence_char(line: str) -> str:
    m = FENCE_RE.match(line or "")
    return m.group(1)[0] if m else ""


def fence_lang(line: str) -> str:
    m = FENCE_RE.match(line or "")
    return m.group(2) if m else ""


def classify(line: str) -> tuple[str, dict]:
    """Classify 1 line → (kind, payload).

    kind: blank | hr | head | bullet | number | quote | para
    (fence is not handled here — BlockStream deals with it separately because it is multi-line state)
    """
    s = (line or "").rstrip()
    if not s.strip():
        return "blank", {}
    if HR_RE.match(s):
        return "hr", {}
    m = HEADING_RE.match(s)
    if m:
        return "head", {"level": len(m.group(1)), "text": m.group(2)}
    m = QUOTE_RE.match(s)
    if m:
        return "quote", {"text": m.group(1).strip()}
    m = BULLET_RE.match(s)
    if m:
        return "bullet", {"indent": len(m.group(1)) // 2, "text": m.group(2).strip()}
    m = ORDERED_RE.match(s)
    if m:
        return "number", {"indent": len(m.group(1)) // 2,
                          "num": int(m.group(2)), "text": m.group(3).strip()}
    return "para", {"text": s.strip()}


# ============================ inline ============================

def _safe_url(url: str) -> bool:
    u = (url or "").strip()
    return u.lower().startswith(SAFE_SCHEMES)


def _literal(text: str, i: int, ch: str) -> bool:
    """Whether the mark `ch` at position i is a normal character (not a md mark).

    Keep: `snake_case`, `a_b`, `3 * 4` (multiplication), `a * b` (multiplying two numbers).
    Drop: `**`, a dangling `*` — exactly the "stray marks causing md bugs" we want to clean.
    """
    prev = text[i - 1] if i else ""
    nxt = text[i + 1] if i + 1 < len(text) else ""
    if ch == "_":
        return prev.isalnum() or prev == "_" or nxt.isalnum() or nxt == "_"
    return (prev.isspace() and nxt.isspace()) or (prev.isdigit() and nxt.isdigit())


def _find_close(text: str, start: int, ch: str) -> int:
    """The position of the next valid closing mark `ch` from `start`, or -1.

    A closing mark may be followed by whitespace (`*italic* very` is very common),
    but it must not be preceded by whitespace. For `*` it must also be a lone `*` —
    not part of `**` — otherwise `*italic* **extra` would be read as italic starting
    from "italic* **".
    """
    n = len(text)
    if ch == "*":
        for m in _STAR_CLOSE.finditer(text, start):
            j = m.start()
            if j == start or text[j - 1].isspace():
                continue
            return j
        return -1
    for j in range(start, n):
        if text[j] != ch or j == start:
            continue
        prev, nxt = text[j - 1], text[j + 1] if j + 1 < n else ""
        if prev.isspace() or nxt == ch:
            continue
        if ch == "_" and (prev.isalnum() or nxt.isalnum()):
            continue
        return j
    return -1


def _fence_run(text: str, i: int, run: str) -> bool:
    """A backtick run >=3 at the start of a line opens a code fence, not inline code."""
    return len(run) >= 3 and (i == 0 or text[i - 1] == "\n")


def _plain_span(text: str, a: int, b: int) -> str:
    """The content inside a pair of marks, already balanced → clean plain version."""
    return strip_strays(text[a:b])


def _iter_nested(text: str, a: int, b: int):
    """Slice text[a:b] (marks known to be balanced) then render the inside."""
    return render_inline(text[a:b])


def render_inline(text: str) -> str:
    """Plain text → safe HTML. An opening mark without a closing mark gets the mark DROPPED, text kept.

    Never swallows what follows: `**bold` → `bold` (not
    `bold` + everything else in the text).
    """
    text = text or ""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        m = _SPECIAL_RE.search(text, i)
        if not m:
            out.append(esc(text[i:]))
            break
        if m.start() > i:
            out.append(esc(text[i:m.start()]))
            i = m.start()
        if text[i] == "\\" and i + 1 < n:
            out.append(esc(text[i + 1]))
            i += 2
            continue
        if text[i] == "`":
            run = _TICK_RE.match(text, i).group(0)
            j = -1 if _fence_run(text, i, run) else text.find(run, i + len(run))
            if j != -1:
                out.append(f"<code>{esc(text[i + len(run):j].strip())}</code>")
                i = j + len(run)
            else:
                i += len(run)          # stray mark / open fence → drop
            continue
        if text.startswith("**", i) or text.startswith("__", i):
            mk = text[i:i + 2]
            j = text.find(mk, i + 2)
            if j != -1 and text[i + 2:j].strip():
                out.append(f"<b>{_iter_nested(text, i + 2, j)}</b>")
                i = j + 2
            else:
                i += 2                  # stray marks → drop
            continue
        if text.startswith("~~", i):
            j = text.find("~~", i + 2)
            if j != -1 and text[i + 2:j].strip():
                out.append(f"<s>{_iter_nested(text, i + 2, j)}</s>")
                i = j + 2
            else:
                i += 2
            continue
        if text[i] in "*_":
            ch = text[i]
            if _literal(text, i, ch):
                out.append(esc(ch))
                i += 1
                continue
            j = _find_close(text, i + 1, ch)
            if j != -1:
                out.append(f"<i>{_iter_nested(text, i + 1, j)}</i>")
                i = j + 1
            else:
                i += 1                  # stray mark → drop
            continue
        if text[i] == "[":
            lm = LINK_RE.match(text, i)
            if lm and _safe_url(lm.group(2)):
                out.append(f'<a href="{esc(lm.group(2))}">{render_inline(lm.group(1))}</a>')
                i = lm.end()
            else:
                out.append("[")
                i += 1
            continue
        um = URL_RE.match(text, i)
        if um:
            url, tail = um.group(0), ""
            while url and url[-1] in ".,;:!?)]}'\"":
                tail, url = url[-1] + tail, url[:-1]
            if url.lower().startswith(SAFE_SCHEMES):
                out.append(f'<a href="{esc(url)}">{esc(url)}</a>{esc(tail)}')
                i = um.end()
                continue
            out.append(esc(text[i]))
            i += 1
            continue
        out.append(esc(text[i]))
        i += 1
    return "".join(out)


def strip_strays(text: str) -> str:
    """Drop every unclosed opening markdown mark, keep the text (used for Copy).

    Shares the scanning machinery with render_inline so the result matches exactly what the
    reader just saw on screen.
    """
    text = text or ""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            out.append(text[i + 1])
            i += 2
            continue
        if c == "`":
            run = _TICK_RE.match(text, i).group(0)
            j = -1 if _fence_run(text, i, run) else text.find(run, i + len(run))
            if j != -1:
                out.append(_plain_span(text, i + len(run), j))
                i = j + len(run)
            else:
                i += len(run)
            continue
        if text.startswith("**", i) or text.startswith("__", i):
            mk = text[i:i + 2]
            j = text.find(mk, i + 2)
            if j != -1 and text[i + 2:j].strip():
                out.append(_plain_span(text, i + 2, j))
                i = j + 2
            else:
                i += 2
            continue
        if text.startswith("~~", i):
            j = text.find("~~", i + 2)
            if j != -1 and text[i + 2:j].strip():
                out.append(_plain_span(text, i + 2, j))
                i = j + 2
            else:
                i += 2
            continue
        if c in "*_":
            if _literal(text, i, c):
                out.append(c)
                i += 1
                continue
            j = _find_close(text, i + 1, c)
            if j != -1:
                out.append(_plain_span(text, i + 1, j))
                i = j + 1
            else:
                i += 1
            continue
        if c == "[":
            lm = LINK_RE.match(text, i)
            if lm:
                url = lm.group(2) if _safe_url(lm.group(2)) else ""
                label = _plain_span(text, lm.start(1), lm.end(1))
                out.append(f"{label} ({url})" if url else label)
                i = lm.end()
                continue
            out.append("[")
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def open_markup(text: str) -> bool:
    """True if the string still has an OPEN markdown mark at the end → the block is not ready to be finalized.

    This is the function deciding "typing letter by letter" or not: a line with an open mark is
    held back, waiting for the next chunk to close it. That way the reader never sees dangling `**`.
    """
    text = text or ""
    i, n = 0, len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if text[i] == "`":
            run = _TICK_RE.match(text, i).group(0)
            j = text.find(run, i + len(run))
            if j == -1:
                return True
            i = j + len(run)
            continue
        if text.startswith("**", i) or text.startswith("__", i):
            mk = text[i:i + 2]
            j = text.find(mk, i + 2)
            if j == -1:
                return True
            i = j + 2
            continue
        if text.startswith("~~", i):
            j = text.find("~~", i + 2)
            if j == -1:
                return True
            i = j + 2
            continue
        if text[i] in "*_":
            ch = text[i]
            if _literal(text, i, ch):
                i += 1
                continue
            j = _find_close(text, i + 1, ch)
            if j == -1:
                return True
            i = j + 1
            continue
        if text[i] == "[":
            lm = LINK_RE.match(text, i)
            if lm:
                i = lm.end()
                continue
            if _OPEN_BRACKET_TAIL.search(text, i):
                return True
            i += 1
            continue
        i += 1
    return False


# ============================ block rendering ============================

_HEAD_COLORS = {1: "#F2F4F8", 2: "#DCE7F5", 3: "#DCE7F5", 4: "#C7CEDA", 5: "#C7CEDA", 6: "#C7CEDA"}


def block_html(block) -> str:
    """Block (chat.py) → HTML. Returns "" for kind='code' (code is shown via a plain
    monospace text label — Qt RichText does not handle `<pre>` reliably)."""
    kind = block.kind
    if kind == "code":
        return ""
    if kind == "head":
        lv = max(1, min(int(getattr(block, "level", 2) or 2), 6))
        size = {1: 15, 2: 14, 3: 13.5, 4: 13, 5: 13, 6: 13}[lv]
        col = _HEAD_COLORS.get(lv, "#DCE7F5")
        weight = 700 if lv <= 2 else 600
        body = render_inline(block.text)
        return (f'<span style="font-size:{size}px;font-weight:{weight};color:{col}">'
                f"{body}</span>")
    if kind in ("bullet", "number"):
        indent = int(getattr(block, "indent", 0) or 0)
        mark = "•" if kind == "bullet" else f"{int(getattr(block, 'num', 1) or 1)}."
        pad = 14 + indent * 16
        return (f'<span style="padding-left:{pad}px">'
                f'<span style="color:#378ADD">{mark}</span>&nbsp; '
                f"{render_inline(block.text)}</span>")
    if kind == "quote":
        # Qt RichText does not draw border-left on <span> → use a "▸" marker + text color
        # so quote blocks are still distinguishable from paragraphs.
        return (f'<span style="color:#9AA3B2">▸&nbsp; {render_inline(block.text)}</span>')
    if kind == "hr":
        return '<span style="color:#3A3D45">──────────</span>'
    # para
    return render_inline(block.text).replace("\n", "<br>")


def _plain_prose(s: str) -> str:
    """Strip block marks + stray marks from prose sections (do NOT touch code)."""
    s = re.sub(r"^\s{0,3}(#{1,6})\s+", "", s, flags=re.M)
    s = re.sub(r"^\s{0,6}[-*+]\s+", "• ", s, flags=re.M)
    s = re.sub(r"^\s{0,6}(\d{1,4})[.)]\s+", r"\1. ", s, flags=re.M)
    s = re.sub(r"^\s{0,3}>\s?", "▸ ", s, flags=re.M)
    s = strip_strays(s)
    # stray marks removed between two spaces → collapse back to one, avoiding "x  y".
    # (?<=\S) keeps the indentation of the first line (code) from sticking.
    return re.sub(r"(?<=\S) {2,}", " ", s)


def to_plain(text: str) -> str:
    """Plain text version for copying: strip extra markdown marks, keep the text.

    Used when pressing "Copy" and when saving history — so the user's paste never
    carries dangling `**` or ``` marks. Links keep the "label (url)" form because this is
    a research app; losing the URL loses the reference.

    Text inside code fences is KEPT VERBATIM character by character (`x ** 2` must keep
    its `**` — removing it would copy out wrong code).
    """
    # Capture group required: re.split only returns the part between when the pattern has a group — we need it to
    # know when we are inside code (and to keep the exact line count when dropping fences).
    parts = re.split(r"^[ \t]{0,3}(`{3,}|~{3,})[^\n]*$", text or "", flags=re.M)
    out: list[str] = []
    in_code = False
    for p in parts:
        if FENCE_RE.match(p.strip()) and p.strip():
            in_code = not in_code
            out.append("")               # keep the line count, only drop the fences
            continue
        out.append(p if in_code else _plain_prose(p))
    s = "\n".join(out)
    s = re.sub(r"\n{4,}", "\n\n\n", s)
    return s.strip()
