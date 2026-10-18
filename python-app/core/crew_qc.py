"""Deterministic QC for `08_report.md`. 0 requests, stdlib only.

Most important invariant: **NEVER raise false alarms**. A scanner that cries wolf
makes users drop the tool immediately, so every rule ships with an exclusion.

Xem spec: docs/superpowers/specs/2026-10-15-qc-polish-report-design.md
"""

import json
import re
import difflib
from pathlib import Path

# 8 issue kinds. `severity` is always in {high, medium, low}.
KINDS = frozenset({
    "terminology", "unit", "precision", "claim_drift",
    "citation", "spelling", "formatting", "ref_mismatch",
})

_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}

# Number + unit immediately after, e.g. "15%" / "15.0 %" / "5 ug".
_NUM_UNIT = re.compile(r"(\d+(?:[.,]\d+)?)\s*([a-zA-Zµμ°%‰]*)")

# Units often written several ways. Value = the CORRECT form.
_UNIT_CANON = {
    "ug": "μg", "µg": "μg", "μg": "μg",
    "mg": "mg", "kg": "kg", "g": "g",
    "kb": "KB", "mb": "MB", "gb": "GB", "tb": "TB",
    "ms": "ms", "s": "s", "h": "h",
    "cm": "cm", "mm": "mm", "km": "km", "m": "m",
}

# Synonym groups: technology/AI-ML domain only, matching the app topic.
_TERMS = [
    {"AI", "artificial intelligence"},
    {"CNN", "convolutional neural network"},
    {"RNN", "recurrent neural network"},
    {"NLP", "natural language processing"},
    {"LLM", "large language model"},
    {"ML", "machine learning"},
    {"DL", "deep learning"},
    {"GPU", "graphics processing unit"},
    {"CPU", "central processing unit"},
    {"API", "application programming interface"},
    {"DB", "database"},
    {"UI", "user interface"},
    {"TTFT", "time to first token"},
    {"batch", "mini-batch"},
    {"checkpoint", "save point"},
]


def _mk(line: int, col: int, kind: str, excerpt: str, message: str,
        severity: str = "low", fix_hint: str = "", scope: str = "text") -> dict:
    """One QC finding.

    ``scope`` separates what editing the report can fix from what it cannot:
    ``"text"`` (prose the writer can rewrite) vs ``"corpus"`` (a broken paper
    record — no amount of rewriting fixes a paper whose abstract belongs to a
    different work). `crew_polish` only rewrites ``"text"`` findings, so a
    corpus problem is reported instead of triggering a pointless LLM rewrite of
    the whole report.
    """
    return {"line": int(line), "col": int(col), "kind": kind,
            "excerpt": (excerpt or "")[:200], "message": message,
            "severity": severity, "fix_hint": fix_hint, "scope": scope}


def _is_table_row(line: str) -> bool:
    return line.lstrip().startswith("|")


def _num_key(raw: str) -> tuple:
    """(15.0, '%') for both '15%' and '15.0%' — that is why they must be grouped."""
    s = raw.replace(",", ".")
    try:
        val = float(s)
    except ValueError:
        return (raw, "")
    return (val,)


def scan_numbers(text: str, jargon: set[str] | None = None) -> list[dict]:
    """Merge `precision` + `unit` + `terminology`.

    Skip table rows (starting with `|`) — multi-digit numbers in tables are intentional;
    flagging them is a false alarm.
    """
    ban = set(jargon or ())
    lines = (text or "").split("\n")
    out: list[dict] = []

    # ---- precision + unit -------------------------------------------------
    # key = (value, canonical unit) -> {spelling: (line, col)}
    groups: dict[tuple, dict[str, tuple]] = {}
    for ln_no, line in enumerate(lines, 1):
        if _is_table_row(line):
            continue
        for m in _NUM_UNIT.finditer(line):
            raw_num, raw_unit = m.group(1), m.group(2)
            if not raw_unit:
                continue
            # Exempt at TOKEN level: jargon may list "ug" (unit),
            # "15.0%" (whole phrase) or "15.0" (number) — all three must match.
            if (m.group(0) in ban or raw_num in ban or raw_unit in ban
                    or raw_unit.lower() in ban):
                continue
            canon = _UNIT_CANON.get(raw_unit.lower(), raw_unit)
            key = (_num_key(raw_num), canon)
            groups.setdefault(key, {}).setdefault(m.group(0), (ln_no, m.start() + 1))

    for (val, unit), variants in groups.items():
        # 1 spelling = consistent. Only flag when there are at least TWO different spellings.
        if len(variants) < 2:
            continue
        lit = sorted(variants)
        parts = [m for m in (_NUM_UNIT.fullmatch(x) for x in lit) if m]
        # `ug` vs `μg` → different ORIGINAL unit (though normalized the same) → unit issue.
        # `15` vs `15.0` → same original unit → numeric precision issue.
        raw_units = {(m.group(2) or "") for m in parts}
        kind = "unit" if len(raw_units) > 1 else "precision"
        message = ("Inconsistent unit spelling for the same quantity"
                   if kind == "unit" else
                   "Inconsistent numeric precision for the same quantity")
        hint = ("pick one form '%s' for the whole report" % unit if kind == "unit"
                else "pick one number format for the whole report")
        for text_form, (ln_no, col) in sorted(variants.items(), key=lambda kv: kv[1]):
            out.append(_mk(ln_no, col, kind, text_form, message,
                           severity="low", fix_hint=hint))

    # ---- terminology ------------------------------------------------------
    for grp in _TERMS:
        # Academic convention: spell out on first use "large language model (LLM)".
        # Flagging here is a false alarm — exactly what makes users drop the tool.
        caps = [t for t in grp if t.isascii() and t.isupper()]
        if len(caps) == 1:
            full = next((t for t in grp if t is not caps[0]), "")
            if full and re.search(r"%s\s*\(\s*%s\s*\)" % (re.escape(full),
                                                           re.escape(caps[0])),
                                  text or ""):
                continue
        present = [t for t in grp if t not in ban and _has_token(text, t)]
        if len(present) < 2:
            continue
        first = present[0]
        ln_no, col = _locate(text, first)
        out.append(_mk(
            ln_no, col, "terminology", " / ".join(present),
            "Same concept written several ways: %s" % ", ".join(present),
            severity="low",
            fix_hint="pick a single form, e.g. '%s'" % first))
    return out


def _tok_re(token: str):
    return re.compile(r"(?<![A-Za-zÀ-ỹ])%s(?![A-Za-zÀ-ỹ])" % re.escape(token))


def _has_token(text: str, token: str) -> bool:
    """Token present as a WHOLE WORD, not a substring.

    'AI' must match 'AI and ...' but NOT 'AIR' or 'MAIN'.

    Allow the first letter to be capitalized at sentence start — "Large language model" must
    match the dictionary entry "large language model". Only change the first letter, not the whole word:
    skipping this rule misses every capitalized term at sentence start.
    """
    if _tok_re(token).search(text or ""):
        return True
    if token[:1].isalpha():
        return bool(_tok_re(token[0].swapcase() + token[1:]).search(text or ""))
    return False


def _locate(text: str, token: str) -> tuple[int, int]:
    for cand in (token, token[:1].swapcase() + token[1:] if token[:1].isalpha()
                 else token):
        m = _tok_re(cand).search(text or "")
        if m:
            before = (text or "")[:m.start()]
            return before.count("\n") + 1, m.start() - before.rfind("\n")
    return 1, 1


def body_only(text: str) -> str:
    """Strip the References/Sources section.

    The reference list is a list of paper titles, not prose — comparing
    sentences there yields near-duplicate pairs and false alarms. `crew
    .coverage_gaps` cuts by exactly this rule; QC must cut identically, otherwise
    the two scanners disagree about the same sentence."""
    lines = (text or "").split("\n")
    cut = len(lines)
    for i, ln in enumerate(lines):
        if ln.startswith("## ") and "references" in ln.lower():
            cut = i
            break
    return "\n".join(lines[:cut])


def scan_claim_drift(text: str) -> list[dict]:
    """Two near-duplicate sentences with diverging conclusions (high/low, up/down...).

    Only sentences with >=6 words. Narrow 0.75-0.92 threshold to avoid flagging two genuinely
    different sentences; fully duplicated sentences (ratio >=0.95) are repetition, not an error.
    """
    out: list[dict] = []
    # Must keep the real LINE number of each sentence: Task 4 builds blocks around this finding,
    # returning (1,1) means patching the wrong block.
    sents: list[tuple[str, int]] = []
    for ln_no, line in enumerate(body_only(text).split("\n"), 1):
        for s in re.split(r"(?<=[.!?])\s+", line):
            s = s.strip()
            if len(s.split()) >= 6:
                sents.append((s, ln_no))
    for i, (a, la) in enumerate(sents):
        for b, lb in sents[i + 1:]:
            r = difflib.SequenceMatcher(None, a, b).ratio()
            if not (0.75 <= r < 0.95):
                continue
            wa, wb = a.split(), b.split()
            if not wa or not wb or wa[-1].lower().strip(".,!?:;") == \
                    wb[-1].lower().strip(".,!?:;"):
                continue
            out.append(_mk(lb, 1, "claim_drift", a,
                           "Two near-duplicate sentences with diverging conclusions",
                           severity="medium",
                           fix_hint="unify the conclusion: '%s' or '%s'"
                                    % (wa[-1], wb[-1])))
            break
    return out


def signature(findings: list[dict]) -> str:
    """Signature for NON-CONVERGENCE detection.

    Deliberately DROP `line`/`col`: polish shifts lines, so keeping line numbers means
    two different rounds always produce different signatures and the loop never
    stops."""
    return json.dumps(sorted({(f.get("kind", ""), f.get("message", ""))
                              for f in (findings or [])}), ensure_ascii=False)


def _sort(findings: list[dict]) -> list[dict]:
    return sorted(findings or [],
                  key=lambda f: (_SEVERITY_RANK.get(f.get("severity", "low"), 3),
                                 f.get("line", 0), f.get("col", 0)))


def severity_weight(findings: list[dict]) -> int:
    """Count issues severe enough to justify an LLM round. `low` ones do not count."""
    return sum(1 for f in (findings or []) if f.get("severity") in ("high", "medium"))


# ---------------- spelling ----------------
# Diacritics only, real misspellings (missing/extra consonants); no accepted variants
# — flagging "văn hoá" vs "văn hóa" is just noise. Table kept for Vietnamese input.
# file, 0 request.
_SPELL: dict[str, str] = {
    "hiệu sất": "hiệu suất",
    "độ chính xá": "độ chính xác",
    "tương tấc": "tương tác",
    "hội tấc": "hội tác",
    "hiệu thực hoá": "hiện thực hóa",
    "lý do": "lý do",
}

_HEADING = re.compile(r"^(#{1,6})\s")
_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")
_TABLE_SEP = re.compile(r"^\s*\|[\s:|-]+\|\s*$")


def scan_text(text: str, jargon: set[str] | None = None,
              base_dir: Path | None = None) -> list[dict]:
    """`spelling` + `formatting`. Body only — the references section is not
    prose (see `body_only`).

    `base_dir` is the folder holding the report images (usually the run dir). By
    default it uses cwd — wrong for reports produced elsewhere, so `run_polish` must pass
    `base_dir` in."""
    ban = set(jargon or ())
    lines = body_only(text).split("\n")
    out: list[dict] = []

    # ---- spelling ----
    for ln_no, line in enumerate(lines, 1):
        for wrong, right in _SPELL.items():
            if wrong == right or wrong in ban:
                continue
            m = _tok_re(wrong).search(line)
            if m:
                out.append(_mk(ln_no, m.start() + 1, "spelling", m.group(0),
                               "Misspelled: %s" % right, severity="low",
                               fix_hint="change '%s' to '%s'" % (wrong, right)))

    # ---- formatting: heading level skip ----
    prev_lvl = 0
    for ln_no, line in enumerate(lines, 1):
        m = _HEADING.match(line)
        if not m:
            continue
        lvl = len(m.group(1))
        if prev_lvl and lvl > prev_lvl + 1:
            out.append(_mk(ln_no, 1, "formatting", line[:60],
                           "Heading level skip: h%d -> h%d" % (prev_lvl, lvl),
                           severity="medium",
                           fix_hint="add the missing heading level between h%d and h%d"
                                    % (prev_lvl, lvl)))
        prev_lvl = lvl

    # ---- formatting: unclosed $ ----
    if "\n".join(lines).count("$") % 2:
        out.append(_mk(1, 1, "formatting", "$",
                       "Math $...$ has an odd number of $ signs",
                       severity="medium", fix_hint="close/add the missing $ sign"))

    # ---- formatting: image points to missing file ----
    root = Path(base_dir) if base_dir else Path.cwd()
    for ln_no, line in enumerate(lines, 1):
        for m in _IMAGE.finditer(line):
            src = m.group(1)
            if "://" in src or src.startswith("data:"):
                continue
            if not (root / src).exists():
                out.append(_mk(ln_no, 1, "formatting", m.group(0),
                               "Image points to missing file: %s" % src,
                               severity="high",
                               fix_hint="create the image file or drop the image line"))

    out.extend(_scan_tables(lines))
    return _sort(out)


def _scan_tables(lines: list[str]) -> list[dict]:
    out: list[dict] = []
    i = 0
    while i < len(lines) - 1:
        if not (_is_table_row(lines[i]) and _TABLE_SEP.match(lines[i + 1])):
            i += 1
            continue
        ncol = len(lines[i].strip().strip("|").split("|"))
        i += 2
        while i < len(lines) and _is_table_row(lines[i]):
            cells = len(lines[i].strip().strip("|").split("|"))
            if cells != ncol:
                out.append(_mk(i + 1, 1, "formatting", lines[i].strip()[:60],
                               "Table column mismatch: row has %d columns, header has %d"
                               % (cells, ncol), severity="medium",
                               fix_hint="add/remove cells to match %d columns" % ncol))
            i += 1
    return out


def scan_citation(text: str, papers: list[dict]) -> list[dict]:
    """Citation beyond the catalogue = fabrication. Reuses `crew.coverage_gaps` — same rule
    as the old pipeline, so the two checkers agree about the same sentence."""
    from .crew import coverage_gaps
    cov = coverage_gaps(text or "", papers or [])
    return [_mk(1, 1, "citation", "[%d]" % n,
                "Citation [%d] is beyond the catalogue (%d references) — this is a "
                "FABRICATED citation" % (n, len(papers or [])), severity="high",
                fix_hint="remove [n] or add the corresponding reference")
            for n in (cov.get("bad") or [])]


_TITLE_STOP = frozenset("""
a an the of for and or to in on with from by is are be as at that this these those
can could may might will would shall should small large model models study survey
review analysis using via toward towards new novel toward-based""".split())


def _head_vocab_covered(head: str, papers: list[dict], threshold: float = 0.5) -> bool:
    """Is the title's own vocabulary present in the retrieved corpus?

    Distinguishes a synthesis title we can defend ("A Synthesis of Efficient
    Attention for Small Models" — those words are all in our corpus) from a
    title that borrows a work we never retrieved ("Attention Is All You Need",
    whose words are not).
    """
    from .crew_citations import norm_title
    words = [w for w in norm_title(head).split() if len(w) > 2 and w not in _TITLE_STOP]
    if not words:
        return True
    corpus = " ".join(norm_title(str(p.get("title") or "")) for p in (papers or []))
    corpus_words = set(corpus.split())
    if not corpus_words:
        return False
    hit = sum(1 for w in words if w in corpus_words)
    return (hit / len(words)) >= threshold


def report_title(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def _wordset(text: str) -> set:
    from .crew_citations import norm_title
    return {w for w in norm_title(text or "").split() if len(w) > 3}


def scan_paper_metadata(papers: list[dict]) -> list[dict]:
    """Papers whose own metadata is broken cannot be cited as evidence.

    Real case (2026-10-18, run-20261018-101227), two kept papers were unusable:
      * "AI-Assisted Pipeline for Dynamic Generation of Trustworthy Health
        Supplement Content at Scale" had an abstract about *geospatial question
        answering* — title and abstract describe different papers entirely.
      * "Subjectivity and the Embedded Politics of Transformation..." had **no
        abstract at all**, so nothing could judge its relevance.
    Both were scored and kept, then cited. A relevance score computed over an
    empty or mismatched abstract is not evidence of relevance.
    """
    out: list[dict] = []
    for p in (papers or []):
        title = str(p.get("title") or "").strip()
        abstract = str(p.get("abstract") or p.get("summary") or "").strip()
        if not title:
            continue
        if not abstract:
            out.append(_mk(1, 1, "paper_metadata", title[:90],
                           "Kept paper has NO abstract — it cannot be assessed for "
                           "relevance, so citing it as evidence is unsound",
                           severity="high",
                           fix_hint="drop this paper, or re-fetch its metadata",
                           scope="corpus"))
            continue
        tw, aw = _wordset(title), _wordset(abstract)
        # Need enough text on both sides before claiming a mismatch, otherwise a
        # perfectly good paper with a 3-word abstract gets flagged.
        if len(aw) >= 5 and len(tw) >= 2:
            if not (tw & aw):
                out.append(_mk(1, 1, "paper_metadata", title[:90],
                               "Title and abstract describe different works (no "
                               "shared topic words) — this record is mismatched",
                               severity="high",
                               fix_hint="drop this paper, or re-fetch its metadata",
                               scope="corpus"))
    return out


_ETAL_RE = re.compile(r"\b([A-Z][A-Za-z\-]{2,})\s+et\s+al\.?\s*\((\d{4}[a-z]?)\)")


def scan_uncited_names(text: str) -> list[dict]:
    """"X et al. (YYYY)" in the body whose work is not in the reference list.

    The `[n]` audit cannot see these: it validates numbered markers, not author
    names written in prose. Real case: the abstract credited "Vaswani et al.
    (2017)" while the reference list held 8 completely different papers — the
    famous Transformer paper had never been retrieved.
    """
    from .crew_citations import norm_title
    lines = (text or "").splitlines()
    cut = len(lines)
    for i, ln in enumerate(lines):
        if ln.startswith("## ") and ("references" in ln.lower()
                                     or "sources" in ln.lower()
                                     or "bibliography" in ln.lower()):
            cut = i
            break
    body = "\n".join(lines[:cut])
    refs = norm_title("\n".join(lines[cut:]))
    ref_tokens = set(refs.split())
    out: list[dict] = []
    seen: set[str] = set()
    for m in _ETAL_RE.finditer(body):
        name, year = m.group(1), m.group(2)
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        surname = key.split()[-1]
        # surname (or initial+surname) appears anywhere in the reference list?
        if surname in ref_tokens or f"{name[0].lower()} {surname}" in ref_tokens \
                or name.lower() in ref_tokens:
            continue
        out.append(_mk(1, m.start(), "uncited_name", m.group(0),
                       f'"{m.group(0)}" is discussed in the text but that work is '
                       f"NOT in the reference list — an uncited source",
                       severity="high",
                       fix_hint=f"add {name} ({year}) to References, or remove the mention"))
    return out


def scan_title_grounding(text: str, papers: list[dict]) -> list[dict]:
    """The report title must be justified by the retrieved corpus.

    Real case (2026-10-18): the writer produced
    "Attention Is All You Need: Can Small Models Match Modern LLMs?" while the
    8 kept papers were Local Linear Attention, Parallax, Lightning Attention-2,
    Various Lengths/Constant Speed, PRISMA, a Generative-AI review and two
    off-topic items. The famous 2017 Transformer paper was **never retrieved**,
    yet it became the title and the abstract discussed "Vaswani et al. (2017)".
    The citation audit passed (8/8 verified) because [1]-[8] were all real — it
    never checks the title.

    Rule: take the head of the title (before the first ``:`` or ``—``, which is
    where a subtitle starts) and require it to be grounded in at least one kept
    paper title. A synthesis title that names its subject papers therefore
    passes; a title borrowed from a work outside the corpus does not.
    """
    title = report_title(text)
    if not title or not papers:
        return []
    from .crew_citations import norm_title, title_similarity
    head = re.split(r"[:\u2014\u2013]", title)[0].strip()
    if not head:
        return []
    hn = norm_title(head)
    best, best_t = 0.0, ""
    for p in (papers or []):
        pt = str(p.get("title") or "").strip()
        if not pt:
            continue
        pn = norm_title(pt)
        # containment either way, or high fuzzy similarity
        if hn and (hn in pn or pn in hn):
            sim = 1.0
        else:
            sim = title_similarity(head, pt)
        if sim > best:
            best, best_t = sim, pt
    if best >= 0.62:
        return []
    # A survey title is allowed to be a synthesis rather than a paper title, as
    # long as its vocabulary comes from the corpus we actually retrieved.
    # "Attention Is All You Need" does not: those words are not in our corpus.
    if _head_vocab_covered(head, papers):
        return []
    return [_mk(1, 1, "title_grounding", title,
                "Report title is not justified by the retrieved corpus "
                f"(closest kept paper: {best_t[:70] or 'n/a'}, similarity {best:.2f}) "
                f"— the work '{head[:60]}' was never retrieved",
                severity="high",
                fix_hint=f"rename the title after a kept paper, or make it a synthesis "
                         f"title that names the papers you actually used")]


def scan(text: str, papers: list[dict] | None = None,
         jargon: set[str] | None = None,
         base_dir: Path | None = None) -> list[dict]:
    """Single entry point: merge all scanners, sort by severity."""
    out = scan_numbers(text, jargon)
    out += scan_claim_drift(text)
    out += scan_text(text, jargon, base_dir)
    out += scan_uncited_names(text)
    if papers is not None:
        out += scan_citation(text, papers)
        out += scan_title_grounding(text, papers)
        out += scan_paper_metadata(papers)
    return _sort(out)