"""Research crew: find papers → synthesize → propose experiment → write/run code
→ analyze → critic → report.

Design principles (drawn from the papers reviewed):

1. **Every request goes through `budget.Budget`** → never exceeds 20 RPM / 1000
   requests/day, always reserving a share for chat.
2. **Paper search costs no quota** — arXiv/Semantic Scholar/OpenAlex/HF are plain HTTP
   calls, not inference requests. Stage 1 is therefore nearly free, so we
   search *widely* (many sources, many query variants) before letting the LLM filter.
3. **Separate "generate" from "verify"**: the planner only writes the plan; the critic scores
   the plan before the coder is allowed to write code.
4. **Every claim about a paper must carry a citation** quoted verbatim from the abstract
   (VeriCite) — never let the model recall content from memory.
5. **Running code is the only risky action** → default OFF (`allow_run=False`).
   Runs in an isolated `-I` subprocess, hard timeout, writes only to the run folder.
   This is NOT a real sandbox (cannot block network/system files) — so by default
   it stays off; enabling it requires understanding the limits.
6. **Every call is logged** to `run.json` (model, role, stage, tokens, seconds,
   error) → after a run you immediately see which requests burn the budget.

Structure of a run (folder `crew/run-YYYYmmdd-HHMMSS/`):
    00_question.md   03_proposal.md   05_results.json   run.json
    01_papers.json   04_experiment.py  06_report.md
    02_literature.md
"""
from __future__ import annotations

import json
import math
import re
import shutil
import threading
import time
import traceback
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import budget as B
from . import crew_tools as T
from . import sandbox as SB
from . import config, services, storage
from .config import data_dir

STAGES = ["tim-paper", "tong-hop", "de-xuat", "code", "chay", "phan-tich", "critic", "bao-cao"]
STAGE_LABEL = {
    "tim-paper": "Literature Search", "tong-hop": "Method Synthesis", "de-xuat": "Experiment Proposal",
    "code": "Write Code", "chay": "Run Experiment", "phan-tich": "Result Analysis",
    "critic": "Critic Review", "bao-cao": "Report Writing",
}
JSON_RULES = (
    "ONLY return valid JSON, with no text added before or after, and do not wrap it "
    "in ```.\n"
    "Use exactly the requested keys. If unsure, return an empty array instead of "
    "making things up."
)

# Crew task kinds: research keeps the full DAG (with code); paper follows the
# paper skeleton; forecast drops the experiment branch (forecasts don't need code) and the writer follows
# a 5-10 year scenario frame; survey writes pure SURVEY/ANALYSIS (no code,
# no sandbox, section frame without Experiments/Results, the reviewer does not deduct points
# for missing data). Unknown values → research (old behavior, old tests unchanged).
TASK_KINDS = {"research": "Research", "paper": "Scientific Paper",
              "forecast": "Future Forecast", "survey": "Literature Survey"}
_VI_BASE_RE = re.compile("[ăâđêôơưĂÂĐÊÔƠƯ]")


def _has_vietnamese(text: str) -> bool:
    """Has Vietnamese diacritics. NFD normalize: tone marks become combining marks
    U+0300-U+036F (all tone marks in range), the 14 base letters listed in _VI_BASE_RE
    stay intact. Previously only those 14 base letters were checked, so words with
    tone marks were misdetected as English (bug seen in a live run)."""
    s = unicodedata.normalize("NFD", text or "")
    if _VI_BASE_RE.search(s):
        return True
    return any("\u0300" <= ch <= "\u036f" for ch in s)


def detect_lang(question: str) -> str:
    """Report language follows the question: Vietnamese diacritics → Vietnamese, otherwise
    (usually English) → English."""
    return "Vietnamese" if _has_vietnamese(question or "") else "English"

# Report structure — DEFINED ONCE. The writer prompt builds the frame
# of sections from here; harden_report matches sections from here too. Previously section names were scattered
# in 2 places (prompt wrote "## 4. Results" while the template said "## 5") so the hard
# rule missed the target — the model wrote fabricated numbers where nobody checked.
# Each section: key (stable for code) + title (shown in the report) + match (substring
# to find the heading, must be a substring of title.lower()) + desc (description for the prompt).
REPORT_SECTIONS = [
    {"key": "tom_tat", "title": "Abstract", "match": "abstract",
     "desc": "abstract: research question, methodology, key findings, limitations"},
    {"key": "gioi_thieu", "title": "1. Introduction", "match": "introduction",
     "desc": "background, research question, contribution of this report"},
    {"key": "tai_lieu", "title": "2. Related Work", "match": "related work",
     "desc": "structured synthesis, with [n] citations"},
    {"key": "phuong_phap", "title": "3. Methodology", "match": "methodology",
     "desc": "experiment design, baseline, metric, data"},
    {"key": "thi_nghiem", "title": "4. Experiments", "match": "experiments",
     "desc": "runtime environment, backend, duration"},
    {"key": "ket_qua", "title": "5. Results", "match": "results",
     "desc": None},   # section body decided by harden rules, no free description
    {"key": "thao_luan", "title": "6. Discussion", "match": "discussion",
     "desc": "what the results say, whether they support the hypothesis, and why"},
    {"key": "han_che", "title": "7. Limitations", "match": "limitations",
     "desc": "honest list of every weakness"},
    {"key": "ket_luan", "title": "8. Conclusion and Future Work", "match": "conclusion",
     "desc": None},
    {"key": "tham_khao", "title": "References", "match": "references",
     "desc": None},
]

# Section frame per task kind. research = original REPORT_SECTIONS (untouched:
# harden_report and old tests match these section strings). paper/forecast/survey have their own
# frames; harden_report only replaces the references section + attaches the estimate label (no experiments so no stubbed numbers). survey has NO ket_qua/thao_luan section so all
# so no stubbed numbers). survey has NO ket_qua/thao_luan section so all
# code using _sec("ket_qua", kind) must go through the has_numbers branch (survey never
# has numbers because it runs no code) — checked, safe.
REPORT_STRUCTURES = {
    "research": list(REPORT_SECTIONS),
    "paper": [
        {"key": "tom_tat", "title": "Abstract", "match": "abstract",
         "desc": "abstract: problem, methodology, key findings, significance"},
        {"key": "gioi_thieu", "title": "1. Introduction", "match": "introduction",
         "desc": "background, problem, contribution of this paper"},
        {"key": "tai_lieu", "title": "2. Literature Overview", "match": "literature overview",
         "desc": "related works, with [n] citations"},
        {"key": "phuong_phap", "title": "3. Methodology", "match": "methodology",
         "desc": "design, data, metric, baseline"},
        {"key": "ket_qua", "title": "4. Results and Discussion", "match": "results and discussion",
         "desc": None},
        {"key": "han_che", "title": "5. Limitations", "match": "limitations",
         "desc": "weaknesses, what could not be done"},
        {"key": "ket_luan", "title": "6. Conclusion", "match": "conclusion",
         "desc": None},
        {"key": "tham_khao", "title": "References", "match": "references",
         "desc": None},
    ],
    "forecast": [
        {"key": "tom_tat", "title": "Executive Summary", "match": "executive summary",
         "desc": "main conclusions for 5-10 years + confidence level"},
        {"key": "hien_trang", "title": "1. Current State and Drivers", "match": "current state",
         "desc": "starting point + the main driving forces"},
        {"key": "kich_ban", "title": "2. Scenarios 5–10 years", "match": "scenarios",
         "desc": "base / optimistic / pessimistic, each scenario with the conditions under which it occurs"},
        {"key": "moc_thoi_gian", "title": "3. Timeline", "match": "timeline",
         "desc": "expected milestones by year"},
        {"key": "rui_ro", "title": "4. Risks and Opportunities", "match": "risks",
         "desc": "what could push the scenario off course, which opportunities open up"},
        {"key": "khuyen_nghi", "title": "5. Recommendations", "match": "recommendations",
         "desc": "who should do what, starting today"},
        {"key": "han_che", "title": "6. Scope of the Analysis", "match": "scope",
         "desc": "which assumptions, if wrong, change the conclusion"},
        {"key": "tham_khao", "title": "Sources", "match": "sources",
         "desc": None},
    ],
    "survey": [
        {"key": "tom_tat", "title": "Abstract", "match": "abstract",
         "desc": "question, scope of the overview, key findings"},
        {"key": "gioi_thieu", "title": "1. Introduction", "match": "introduction",
         "desc": "background, question, scope and how sources were selected"},
        {"key": "tai_lieu", "title": "2. Literature Overview", "match": "literature overview",
         "desc": "structured synthesis by topic, with [n] citations"},
        {"key": "phan_tich", "title": "3. Analysis and Comparison", "match": "analysis",
         "desc": "compare the approaches, points of agreement and contradiction"},
        {"key": "khoang_trong", "title": "4. Gaps and Future Work",
         "match": "gaps",
         "desc": "what nobody has done, open questions ranked by importance"},
        {"key": "han_che", "title": "5. Limitations", "match": "limitations",
         "desc": "limits of this overview (scope, sources, time)"},
        {"key": "ket_luan", "title": "6. Conclusion", "match": "conclusion",
         "desc": None},
        {"key": "tham_khao", "title": "References", "match": "references",
         "desc": None},
    ],
}


def _sec(key: str, kind: str = "research") -> dict:
    return next(s for s in REPORT_STRUCTURES.get(kind, REPORT_SECTIONS) if s["key"] == key)


# CJK characters (real model glitch: CJK characters glued into words in the Risks
# section). Scan Unified + Ext A + Compat — hiragana/katakana/hangul not scanned because reports
# may legitimately quote original terms; CJK in a Vietnamese/English report is always an error.
CJK_RE = re.compile("[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


def scrub_cjk(report: str) -> tuple[str, int]:
    """Replace each CJK run with `[font-error]`, keeping line/section structure so
    downstream section matchers still match. Returns (report, number of runs replaced)."""
    n = [0]

    def _sub(m):
        n[0] += 1
        return "[font-error]"
    return CJK_RE.sub(_sub, report or ""), n[0]


def report_structure_text(kind: str = "research") -> str:
    """Section frame for the writer prompt, built from REPORT_STRUCTURES (not hand-written)."""
    lines = ["# <title>"]
    for s in REPORT_STRUCTURES.get(kind, REPORT_SECTIONS):
        if s["desc"]:
            lines.append(f"## {s['title']} ({s['desc']})")
        else:
            lines.append(f"## {s['title']}")
    return "\n".join(lines)


def _skills_prompt_block(only: tuple[str, ...] | None = None) -> str:
    """Optional skills block for a prompt (empty when off/none).

    Skills live in python-app/skills/ (SKILL.md folders, the GitHub layout).
    `only` selects the skills relevant to that prompt; `crew_skills = false`
    disables them without deleting files.
    """
    try:
        if not storage.get_setting("crew_skills", True):
            return ""
        from . import skills as SK
        return SK.prompt_block(only=only)
    except Exception:
        return ""


class CrewStopped(RuntimeError):
    """User pressed Stop."""


class CrewError(RuntimeError):
    """Unrecoverable error (quota exhausted, no models left, script badly broken)."""


class CrewRejected(RuntimeError):
    """A human gate rejected the run (HITL). Artifacts produced so far are kept."""


# ============================== utilities ==============================

def _scan_balanced(text: str, start: int) -> str | None:
    """Cut a JSON block from the opening brace to the balanced closing brace, respecting strings
    (braces inside "..." don't count). Returns None if it never closes."""
    pairs = {"{": "}", "[": "]"}
    closer = pairs.get(text[start:start + 1])
    if not closer:
        return None
    stack = [closer]
    in_str, esc = False, False
    for i in range(start + 1, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in pairs:
            stack.append(pairs[c])
        elif c in "}]":
            if not stack or stack.pop() != c:
                return None
            if not stack:
                return text[start:i + 1]
    return None


def extract_json(text: str, default=None):
    """Extract JSON from a model reply (often wrapped in ``` or with a lead-in).

    Free models often return ```` ```json ... ``` ````, "Here is the result:", and
    even JSON with one extra `}` at the end — seen for real in the node manager (output
    looks perfect but `json.loads` reports "Extra data" at the last character). Without this function
    crew dies at the very first step.
    """
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s).strip()
    try:
        return json.loads(s)
    except Exception:
        pass
    # scan each opening-brace position in order, take the first balanced block that parses
    for m in re.finditer(r"[{[]", s):
        chunk = _scan_balanced(s, m.start())
        if not chunk:
            continue
        try:
            return json.loads(chunk)
        except Exception:
            continue
    return default


# ---- extract paper-search queries from the question ----
# Sending the raw question to arXiv is wrong: fetch_arxiv wraps it in `all:(...)`, so
# function words like "the", "from", "and" also enter the query → noisy results. A
# real run with the question "Research the evolution from GPT-1 to GPT-5 and open-source
# LLMs" returned 14 candidates and filtered down to 2, one of them a medical paper
# completely off-topic.
_STOPWORDS = {
    # English — function words
    "the", "and", "for", "with", "that", "this", "from", "into", "are", "was",
    "were", "have", "has", "had", "not", "but", "you", "your", "its", "their",
    "which", "what", "when", "where", "how", "why", "can", "will", "would",
    "should", "could", "than", "then", "they", "them", "our", "out", "about",
    "over", "under", "between", "each", "more", "most", "any", "all", "some",
    "very", "much", "many", "such", "only", "also", "does", "did", "to",
    # English — filler words "what is this about" (not topic keywords)
    "research", "study", "studies", "investigate", "analysis", "analyze",
    "explore", "overview", "paper", "papers", "literature", "review", "work",
    # Vietnamese
    "của", "và", "có", "là", "cho", "với", "các", "những", "một", "này",
    "đó", "được", "về", "như", "khi", "nếu", "từ", "trong", "ra", "thì", "mà",
    "nên", "tại", "theo", "để", "nào", "bao", "nhiêu", "so", "nghiên", "cứu",
    "tổng", "hợp", "phân", "tích", "đánh", "giá", "thử", "làm", "thực",
    # diacritic-free variants (questions without diacritics are very common; a live
    # attention run leaked "quan" from the overview word into every latin query → noise in
    # S2/Crossref). Just the diacritic-free forms of the words above + "quan"
    # (overview).
    "cua", "va", "co", "la", "voi", "cac", "nhung", "mot", "nay",
    "do", "duoc", "ve", "nhu", "neu", "tu", "thi", "ma",
    "nen", "tai", "de", "nao", "nhieu", "nghien", "cuu",
    "tong", "hop", "phan", "tich", "danh", "gia", "thu", "lam", "thuc",
    "quan", "đến", "den",
    # compound-word fragments Vietnamese often leaves over (mechanism, mode, speed):
    # meaningless on their own against English-indexed sources; keeping them only adds
    # query noise.
    "cơ", "chế", "độ", "tốc", "co", "che", "toc",
    # common compound verbs (compare, use/apply, build): split apart they are
    # fragments.
    "sánh", "sử", "dụng", "xây", "áp", "sanh", "su", "dung", "xay", "ap",
}
# \w is Unicode-aware so Vietnamese keywords with diacritics survive.
# An ASCII-only regex would silently drop them all — breaking exactly
# this app's language.
_KEEP_NGRAM = re.compile(r"^[\w][\w.+#-]*$", re.UNICODE)
_POSSESSIVE = re.compile(r"'s$")


def keyword_query(question: str, limit: int = 7) -> str:
    """Extract usable search keywords from a natural-language question.

    Keeps the word order of the question, drops function and filler words, keeps
    technical keywords (gpt-5, llm, rag, reranker, bge-m3) and numbers. Seen for real:
    "Research the evolution from GPT-1 to GPT-5 and open-source LLMs."
      → "evolution GPT-1 GPT-5 open-source LLMs"
    (previously the raw text was sent → arXiv returned garbage, 14 candidates yielded
    only 1 usable paper).

    For bilingual questions (e.g. "Nghiên cứu sự phát triển từ GPT-1 … Research the evolution
    from GPT-1 to GPT-5"), Vietnamese keywords would take up all the leading slots and
    push the important English words out — while arXiv/S2 index in English. So prefer
    words containing latin letters or digits, then reassemble in the question's
    original order.
    """
    q = " ".join(str(question or "").split())
    q = re.sub(r"[?!.,;:\"'()\[\]]+", " ", q)
    picked: list[tuple[int, int, str]] = []      # (score, position, word)
    seen: set[str] = set()
    for pos, w in enumerate(q.split()):
        lw = w.lower().strip()
        if not lw:
            continue
        # drop possessive form ("models'" -> "models") but NOT plurals
        lw = _POSSESSIVE.sub("", lw)
        if lw in _STOPWORDS or len(lw) < 2 or lw in seen:
            continue
        if not _KEEP_NGRAM.match(lw):
            continue
        seen.add(lw)
        # only "pure latin or containing digits" gets priority. Must check letters
        # WITH diacritics too, otherwise short Vietnamese words also count as technical because
        # p/h/t are all ASCII.
        pure_latin = all((not c.isalpha()) or c.isascii() for c in lw)
        tech = 2 if (pure_latin or any(c.isdigit() for c in lw)) else 1
        out_word = w if w.isupper() and len(w) > 1 else lw      # keep acronyms intact
        picked.append((-tech, pos, out_word))
    picked.sort()                                              # prioritize technical words
    chosen = picked[:limit]
    chosen.sort(key=lambda t: t[1])                             # reassemble in question order
    return " ".join(w for _, _, w in chosen)


_LEAD_STRIP = re.compile(
    r"^\s*(?:what|whats|how|why|when|where|which|who|whom|whose|is|are|does|do|did|"
    r"can|could|would|should|will|tell|explain|describe|compare|discuss|analyze|"
    r"analyse|give|list|find|show|write|research|investigate|explore)\b[\s,:;-]*",
    re.IGNORECASE)

# Cut the phrase at a clause boundary. A hyphen only ends the phrase when it
# stands alone ("attention - survey"); inside a word it is part of the term
# (GPT-1, F1-score, cross-encoder).
_PHRASE_TAIL = re.compile(r"[,:;?!\[\(].*$|\s[-–—]\s.*$")

# Words that can end a cut-off phrase. Kept separate from `_STOPWORDS` on
# purpose: "is" is deliberately absent from `_STOPWORDS` (the writer must keep
# it), yet a phrase ending in "is" is obviously truncated.
_TRAILING_DROP = frozenset(
    "is are was were be been being do does did has have had can could would "
    "should will shall may might must the a an of and or to in on at by for "
    "with that this these those it its their our your".split())


def title_probe_query(question: str, min_words: int = 3,
                      max_words: int = 7) -> str:
    """The phrase a scientific question opens with, kept VERBATIM.

    Real case (2026-10-18): the question was
    "what attention is all you need is, is there anyway to make small model ..."
    `keyword_query()` drops `_STOPWORDS`, and **"all" and "you" are stopwords**,
    so the famous title came out as *"attention is need there anyway make small"*.
    Searching that finds nothing relevant, the 2017 Transformer paper was never
    retrieved, and the run ended up citing PRISMA and a health-supplement paper
    instead.

    So take the opening of the question, strip only the leading interrogative,
    cut at the first punctuation, and hand the phrase over untouched. Questions
    that do not name a work simply return "" and cost nothing.
    """
    q = " ".join(str(question or "").split())
    if not q:
        return ""
    prev = None
    while prev != q:                       # "what is ...", "what are ..."
        prev = q
        q = _LEAD_STRIP.sub("", q, count=1)
    q = _PHRASE_TAIL.sub("", q).strip()
    words = q.split()
    # Drop trailing function words left by the cut: "…all you need is" -> "…all you need"
    while len(words) > min_words and words[-1].lower().strip(",;:?!") in _TRAILING_DROP:
        words.pop()
    if len(words) < min_words:
        return ""
    words = words[:max_words]
    # Truncating at max_words can also leave a dangling function word
    # ("…GPT-5 and"), so run the trim once more on the final slice.
    while len(words) > min_words and words[-1].lower().strip(",;:?!") in _TRAILING_DROP:
        words.pop()
    phrase = " ".join(words)
    # Only useful for English queries: arXiv/OpenAlex index in English, and a
    # Vietnamese phrase truncated at max_words would be meaningless ("Nghiên cứu
    # sự phát triển của mô"). Require at least min_words pure-latin words.
    latin = [w for w in phrase.split()
             if w.isascii() and any(c.isalpha() for c in w)]
    if len(latin) < min_words:
        return ""
    return phrase


def is_degenerate_query(q: str) -> bool:
    """Queries that carry no search intent — reject before spending a request.

    Observed for real: the expansion step returned ``["You research",
    "TinyBERT research"]``. Two words, one of which is a meta-word, is not a
    literature query; it only burns quota and pollutes the candidate pool.
    """
    words = [w for w in re.findall(r"[A-Za-z0-9\-]+", str(q or "").lower()) if len(w) > 1]
    if len(words) < 3:
        return True
    content = [w for w in words if w not in _STOPWORDS
               and w not in ("research", "study", "studies", "paper", "papers",
                             "review", "overview", "topic", "article")]
    return len(content) < 2


def search_queries(question: str) -> list[str]:
    """2 queries: pure keywords, and keywords + an overview angle.

    Do not trim keywords mid-way: in Vietnamese, word order carries meaning
    ("Vietnamese" != "Việt tiếng"), and trimming yields meaningless phrases.
    """
    kw = keyword_query(question)
    if not kw:
        return [str(question or "").strip()[:200]]
    out = [kw, f"{kw} survey review"]
    # Keep the question's opening phrase verbatim so a named work survives the
    # stopword filter (see title_probe_query). It goes in front because it is
    # the most literal reading of the question.
    probe = title_probe_query(question)
    if probe and probe not in out:
        out.insert(0, probe)
    return out


def norm_keep(pick) -> list[dict]:
    """Normalize the "list of papers to keep" from the many shapes models return.

    All of these have been seen for real: {"keep":[{...}]}, [{...}],
    {"keep":["arxiv-1","arxiv-2"]}, {"papers":[...]}. Without normalization, one
    reply in the wrong shape breaks the whole crew run.
    """
    items: list = []
    if isinstance(pick, dict):
        for k in ("keep", "papers", "kept", "selected", "results", "scored"):
            v = pick.get(k)
            if isinstance(v, list):
                items = v
                break
    elif isinstance(pick, list):
        items = pick
    out: list[dict] = []
    for it in items:
        if isinstance(it, str):
            out.append({"id": it})
        elif isinstance(it, dict):
            out.append(it)
    return out


MIN_KEEP = 3          # floor: always keep at least this many papers (unless there are no candidates)
KEEP_SCORE = 3        # relevance score threshold (0-5) to keep
PREFILTER_TOPN = 2    # round A keeps top (max_papers × this) for round B to score
JUDGE_BATCH = 12      # each judge request scores at most this many items (split into batches beyond that)
TRIAGE_BATCH = 25     # decisions scores 25 papers/request (1 score line per paper)
TRIAGE_KEEP = 1.0     # mercury scale is compressed (best paper ~4.3) — threshold equivalent to judge 3
TRIAGE_TOPN = 40      # max into the judge round after triage
DEEP_PER_SOURCE = 18  # deep mode: 18 per source (pool ~150 after dedup)
DEEP_PREFILTER_TOP = 60  # deep mode: prefilter keeps 60 for triage


def _score_of(item: dict) -> int:
    """Relevance score of 1 item. Items with no score (old response shape) get 4 —
    equivalent to "clearly selected", for backward compatibility."""
    try:
        return max(0, min(5, int(item.get("score", 4))))
    except Exception:
        return 4


def prefilter_candidates(papers: list[dict], keywords: str = "", top_n: int = 16,
                         pin_ids=()) -> list[dict]:
    """Round A rerank (0 requests): cheap code-based scoring, then cut to top_n for round B.

    score = keyword match (title ×3, abstract ×1) + freshness (2023+: 2, 2020+: 1) +
    has venue (+1) + log10(citations + 1). `pin_ids`: papers the user already
    selected (seed) are always kept and ranked first — cheap filtering must never
    discard the user's intent.
    Each item comes out with an extra key "pre_score" (for diagnostics, not for citation).
    """
    words = [w.lower() for w in re.split(r"\s+", keywords or "") if len(w) > 2]
    pins = {str(i) for i in (pin_ids or ())
            if str(i) not in ("", "None")}  # seed missing id → pin nothing at all
    scored = []
    for p in papers or []:
        if not isinstance(p, dict):
            continue
        t = (p.get("title") or "").lower()
        a = (p.get("abstract") or "").lower()
        hit_t = sum(1 for w in words if w in t)
        hit_a = sum(1 for w in words if w in a)
        yr = _as_year(p.get("published"))
        fresh = 2 if yr >= 2023 else (1 if yr >= 2020 else 0)
        venue = 1 if (p.get("venue") or "").strip() else 0
        try:
            cite = math.log10(int(p.get("citations") or 0) + 1)
        except Exception:
            cite = 0
        q = dict(p)
        q["pre_score"] = round(hit_t * 3 + hit_a + fresh + venue + cite, 2)
        scored.append(q)
    scored.sort(key=lambda p: -p["pre_score"])
    head = [p for p in scored if str(p.get("id")) in pins]
    rest = [p for p in scored if str(p.get("id")) not in pins]
    return (head + rest)[: max(1, int(top_n))]


def _chunks(items: list, n: int) -> list[list]:
    """Split a list into batches of ≤ n items (the judge LLM scores one batch at a time)."""
    n = max(1, int(n))
    return [list(items[i:i + n]) for i in range(0, len(items or []), n)]


def expand_queries(question: str, keywords: str) -> list[str]:
    """Expansion queries for the supplementary search round when the evidence base is thin (max 2).

    Use the latin form (new sources are picky about diacritics) + an overview suffix —
    different from the 2 original queries (pure keywords + survey review) so round 2
    surfaces new papers instead of duplicates.
    """
    kw = (keywords or "").strip()
    lat = T._ascii_keywords(kw) or kw
    out = []
    for suffix in ("systematic review", "recent advances"):
        q = f"{lat} {suffix}".strip()
        if q and q not in out:
            out.append(q)
    return out[:2]


def coverage_gaps(text: str, papers: list[dict]) -> dict:
    """Do [n] citations in the text match the reference list — checked in code,
    0 requests. Only scans the BODY (cuts off the References/Sources section at the end —
    otherwise the [n] numbers in the list itself would mark every paper as "cited").
    Returns {"cited": [...], "uncited": [titles never cited],
    "bad": [numbers beyond the list = fabricated citations]}."""
    body = (text or "").splitlines()
    cut = len(body)
    for i, ln in enumerate(body):
        if ln.startswith("## ") and ("references" in ln.lower()
                                     or "sources" in ln.lower()):
            cut = i
            break
    body = "\n".join(body[:cut])
    n = len(papers or [])
    used = sorted({int(m) for m in re.findall(r"\[(\d{1,3})\]", body)})
    bad = [m for m in used if m < 1 or m > max(1, n)]
    cited = [m for m in used if 1 <= m <= n]
    uncited = [(p.get("title") or "")[: 100] for i, p in enumerate(papers or [], 1)
               if i not in cited]
    return {"cited": cited, "uncited": uncited, "bad": bad}


TRIAGE_MODEL = "inception/mercury-decide:free"


def mercury_triage(papers: list[dict], question: str, api_key: str,
                   topn: int = TRIAGE_TOPN, batch: int = TRIAGE_BATCH,
                   keep: float = TRIAGE_KEEP, stop=None) -> list[dict]:
    """Cheap triage with the decisions model: 1 score line per paper 0-5, many questions
    packed into 1 request (measured: 3 papers/1 request, ~1.5s). Returns topn papers with
    score ≥ keep, plus key "tri_score". Out of quota → raise outward (stop the whole
    run); other errors → return [] so the judge round uses the prefilter results directly
    (never crash the run)."""
    items = [p for p in (papers or []) if isinstance(p, dict)]
    out: list[dict] = []
    for chunk in _chunks(items, batch):
        if stop is not None and stop():
            break
        qs = {}
        order: list[tuple[str, dict]] = []
        for i, p in enumerate(chunk):
            # Papers missing an id must still be scorable: position-based fallback key,
            # looked up correctly in both directions (previously an empty pid silently
            # dropped the paper).
            pid = str(p.get("id") or "")
            key = pid or ("__pos%d" % i)
            order.append((key, p))
            qs[key] = {
                "type": "score",
                "instructions":
                    "Paper '%s'. Abstract: %s. How directly relevant is it to: %s"
                    % ((p.get("title") or "")[:180],
                       (p.get("abstract") or "")[:500], (question or "")[:200]),
                "criteria": ["Completely off-topic", "Same broad field only",
                             "Indirectly related", "Partially relevant",
                             "Directly usable", "Answers exactly"],
            }
        B.BUDGET.wait_slot("crew", TRIAGE_MODEL, "tim-paper", "triage")
        try:
            res = services.decide_call(TRIAGE_MODEL, {"task": "rank papers"},
                                       qs, api_key)
            B.BUDGET.record(TRIAGE_MODEL, True, stage="tim-paper")
        except Exception as e:  # noqa: BLE001
            if isinstance(e, (B.BudgetExhausted, CrewStopped)):
                raise
            B.BUDGET.record(TRIAGE_MODEL, False, stage="tim-paper",
                            err=str(e)[:80])
            continue
        ans = (res.get("answers") or {})
        for key, p in order:
            a = ans.get(key) or {}
            try:
                s = float(a.get("score", -1))
            except (TypeError, ValueError):
                continue
            if s >= keep:
                q = dict(p)
                q["tri_score"] = round(s, 2)
                out.append(q)
    out.sort(key=lambda p: -p.get("tri_score", 0))
    return out[: max(1, int(topn))]


def _apply_source_cap(kept: list[dict], dropped: list[dict], cap: int,
                      max_papers: int) -> tuple[list[dict], list[dict]]:
    """No source may take more than `cap` slots. Drop the lowest-scoring paper of sources
    over the cap (below-threshold papers first), then refill from the dropped group by score."""
    from collections import Counter as _Counter
    cnt = _Counter(str(p.get("source") or "?") for p in kept)
    # drop order: lowest score first; on ties, below-threshold (below_bar) papers first
    for p in sorted(kept, key=lambda p: (p.get("score", 0),
                                        0 if p.get("below_bar") else 1)):
        s = str(p.get("source") or "?")
        if cnt[s] > cap:
            kept = [q for q in kept if id(q) != id(p)]
            dropped = dropped + [p]
            cnt[s] -= 1
    for p in sorted(dropped, key=lambda p: -p.get("score", 0)):
        if len(kept) >= max_papers:
            break
        s = str(p.get("source") or "?")
        if cnt[s] >= cap:
            continue
        kept = kept + [p]
        dropped = [q for q in dropped if id(q) != id(p)]
        cnt[s] += 1
    kept.sort(key=lambda p: -p.get("score", 0))
    return kept, dropped


def scored_keep(pick, max_papers: int, min_keep: int = MIN_KEEP,
                max_per_source: int = 0) -> tuple[list[dict], list[dict]]:
    """Split the filter output into (keep, dropped-by-score).

    - Keep every item with score >= KEEP_SCORE (at most max_papers), sorted by score descending.
    - If short of the min_keep floor, add the highest-scoring items to reach the floor
      (even if < KEEP_SCORE), marked so readers know these are weak papers.
    - Never exceed max_papers; the floor is also capped by max_papers.
    - max_per_source > 0: no source may take more than that many slots (source
      diversity; default 0 = old behavior).
    Returns (kept, dropped) — each item keeps its original dict plus key "score".
    """
    items = norm_keep(pick)
    for it in items:
        it["score"] = _score_of(it)
    items.sort(key=lambda t: -t["score"])
    floor = max(0, min(int(min_keep), int(max_papers)))
    kept = [it for it in items if it["score"] >= KEEP_SCORE][:max_papers]
    have = {id(x) for x in kept}
    for it in items:
        if len(kept) >= floor or len(kept) >= max_papers:
            break
        if id(it) not in have:
            it["below_bar"] = True
            kept.append(it)
            have.add(id(it))
    dropped = [it for it in items if id(it) not in have]
    if max_per_source and max_per_source > 0:
        kept, dropped = _apply_source_cap(kept, dropped, int(max_per_source),
                                          int(max_papers))
    return kept, dropped


STRONG_SCORE = 4        # "strong" paper: directly relevant, usable right away
STRONG_FLOOR = 3        # floor of strong papers so "thin evidence base" is not wrongly flagged


def assess_depth(kept: list[dict] | None, max_papers: int) -> str | None:
    """Warn when strong papers are missing (score≥STRONG_SCORE).

    Replaces the old rule (kept/pool ratio < 1/3): careful filtering of a wide pool
    also yields a low ratio while all papers score high — calling that "thin" is
    semantically wrong, while a pool of 8 papers all scoring 2 passes a 100% ratio.
    Returns None when deep enough.
    """
    papers = [p for p in (kept or []) if isinstance(p, dict)]
    try:
        strong = sum(1 for p in papers if int(p.get("score") or 0) >= STRONG_SCORE)
    except Exception:
        strong = 0
    floor = max(1, min(STRONG_FLOOR, int(max_papers or 1)))
    if strong < floor:
        return (f"Thin evidence base: only {strong}/{len(papers)} strongly relevant papers "
                f"(need ≥{floor}). Any claim beyond the scope of the papers listed under "
                "References is not considered grounded.")
    return None


def slug(text: str) -> str:
    t = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")
    return (t[:40] or "run")


def _as_year(iso) -> int:
    m = re.search(r"(20\d{2})", str(iso or ""))
    return int(m.group(1)) if m else 0


# ===================== block fabricated metrics / citations =====================
# Free models are very willing to "make up" results: the first report from a real run
# produced an nDCG@10 68.1 → 72.3 table with "p<0.01" while the experiment had NOT
# RUN, and invented [1] "Smith, J. — LLaMA as Reranker, arXiv:2310.12345" which does
# not exist. Prompts alone cannot be relied on, so these two spots were rebuilt in code.


def section_bounds(lines: list[str], keyword: str) -> tuple[int, int] | None:
    """(start, end) of the section `## ...keyword...` in the line list."""
    start = None
    for i, ln in enumerate(lines):
        if ln.startswith("## "):
            if start is not None:
                return (start, i)
            if keyword in ln.lower():
                start = i
    return (start, len(lines)) if start is not None else None


def replace_section(text: str, keyword: str, new_body: str) -> tuple[str, bool]:
    """Replace the body of the section `## ...keyword...`. Returns (text, whether replaced)."""
    lines = text.splitlines()
    b = section_bounds(lines, keyword)
    if not b:
        return text, False
    s, e = b
    out = lines[:s] + [lines[s], ""] + (new_body.splitlines() if new_body else []) + [""] + lines[e:]
    return "\n".join(out).strip() + "\n", True


def replace_subsection(text: str, keyword: str, new_body: str) -> tuple[str, bool]:
    """Like replace_section but for subsections `### ...keyword...`.

    Needs its own version because the `## ` matcher misses `###`: models like to hide
    fabricated tables in "### 4.2. Execution process and Results" sitting under
    "## 4. Experiments".
    Replaces ALL matching subsections (usually just 1).
    """
    lines = text.splitlines()
    out: list[str] = []
    i, n, changed = 0, len(lines), False
    while i < n:
        ln = lines[i]
        if ln.startswith("### ") and keyword in ln.lower():
            changed = True
            out.append(ln)
            out.append("")
            out.extend(new_body.splitlines() if new_body else [])
            i += 1
            while i < n and not lines[i].startswith("### ") \
                    and not lines[i].startswith("## "):
                i += 1
            continue
        out.append(ln)
        i += 1
    if not changed:
        return text, False
    return "\n".join(out).strip() + "\n", True


def _stub_conclusion_body(body_lines: list[str]) -> list[str]:
    """Conclusion section body when there are no metrics: replace everything with a stub, EXCEPT
    the "next steps" part (the list of next actions is valid content, keep it)."""
    start = None
    for i, ln in enumerate(body_lines):
        if "next steps" in ln.lower():
            start = i
            break
    stub = ["**No metrics yet, so no conclusion can be drawn.**"]
    if start is None:
        return stub
    return stub + [""] + body_lines[start:]


_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")


def clean_headings(report: str) -> tuple[str, int]:
    """Clean up headings the model writes messily (pure code, 0 requests).

    A real error in a premium RAG run: `## 6. Discussion (kết quả nói gì, có/không]</b>
    endors</b> giả thuyết, vì sao)` — the model copied the desc in parentheses from the prompt into
    the heading + inserted junk HTML tags. Clean up:
    1. HTML tags inside the heading line → delete.
    2. The `(...)` part at the END of the heading line → cut (that is the prompt desc, not
       the section name). Only cut when the closing paren is at the end of the line so body
       content is not damaged (only lines starting with `## ` are touched).
    Returns (report, number of headings cleaned).
    """
    n = [0]
    out_lines = []
    for ln in (report or "").splitlines():
        if ln.startswith("## "):
            new = _HTML_TAG_RE.sub("", ln)
            m = re.search(r"\s+\([^()]*\)\s*$", new)
            if m:
                new = new[: m.start()].rstrip()
            if new != ln:
                n[0] += 1
            out_lines.append(new)
        else:
            out_lines.append(ln)
    return "\n".join(out_lines), n[0]


# A sentence claims a measurement ("we measured", "45%", "p < 0.05") — the marker
# harden_report uses to decide whether a Discussion/Conclusion may survive when
# no experiment ran. Literature-only prose passes; measured claims do not.
_RESULT_CLAIM = re.compile(
    r"\b\d+(?:\.\d+)?\s?%|\bp\s*[<=>]\s*0?\.\d+|"
    r"\b(?:we|the experiment|our run)\s+(?:measured|observed|found|achieved|obtained)\b|"
    r"\bresults?\s+(?:show|shows|showed|confirm|confirms|confirmed|demonstrate|"
    r"demonstrated|cho thấy)\b|"
    # Vietnamese reports are first-class here (detect_lang): "kết quả đã khẳng
    # định", "đã chứng minh" are measurement claims even without a number.
    r"\b(?:kết quả|results?)\s+(?:thực tế\s+)?(?:đã\s+)?"
    r"(?:khẳng định|chứng minh|xác nhận)\b|"
    r"\bđã\s+(?:khẳng định|chứng minh|xác nhận)\b",
    re.I)


def harden_report(report: str, results: dict, papers: list[dict], question: str = "",
                  task_kind: str = "research") -> tuple[str, list[str]]:
    """Ensure the report contains no fabricated metrics and no fabricated citations.

    - research: as before (stub the metrics when the experiment has not run).
    - paper/forecast/survey: no experiment, so no metric stubs; only replace the
      references section with the papers actually retrieved, and forecast additionally
      gets the "estimate" label.
    Both branches also scan for FOREIGN CHARACTERS (CJK from model glitches) before any
     other processing — replaced with `[font-error]` so the reviewer catches the rewrite,
    none slipping into the output report.
    Returns (fixed report, list of warnings to show in the UI).
    """
    report, n_cjk = scrub_cjk(report)
    warns: list[str] = []
    if n_cjk:
        warns.append(f"FOREIGN CHARACTERS (suspected CJK) found in {n_cjk} places — "
                     "replaced with [font-error]; the reviewer must have them rewritten.")
    if task_kind in ("paper", "forecast", "survey"):
        return _harden_no_experiment(report, results, papers, task_kind, warns)
    # (research: continue as before below, keeping the warns already collected)
    r = results or {}
    ran = bool(r.get("ran"))
    metrics = r.get("metrics") or {}
    # "Has real metrics" means metrics were actually read; ERROR lines printed by the
    # code itself when it crashes do NOT count (seen for real: metrics={"ERROR": "No module named 'matplotlib'"}
    # but the report still wrote a full SFT 45% / PPO 71% table as if measured).
    has_numbers = bool(ran) and bool(metrics) and not (
        len(metrics) == 1 and "ERROR" in metrics)
    if not has_numbers:
        # The abstract is ONE prose paragraph, like an arXiv paper — the old
        # bullet template ("- Question: …", "- Experiments HAVE NO METRICS")
        # printed as a list in the PDF and read like a checklist, not an abstract.
        q = re.sub(r"[.?!\s]+$", "", (question or "").strip())
        lead = f"This report examines the question: {q}. " if q else ""
        if papers:
            body = (f"We reviewed {len(papers)} retrieved sources and propose an "
                    "experiment plan (Section 3). ")
        else:
            body = ("No sources could be retrieved, so this report only frames the "
                    "question and an experiment plan (Section 3). ")
        real = (lead + body
                + "The experiment has not produced metrics yet, so no quantitative "
                  "conclusion is drawn here; the observations below are a synthesis of "
                  "the reviewed literature, not yet verified by experiment.")
        report, done = replace_section(report, _sec("tom_tat")["match"], real)
        if done:
            warns.append("Abstract was replaced (removing unsourced metrics).")
        no_run = ("**No experiment metrics yet** — this section is intentionally left blank: "
                  "metrics are only recorded when the experiment actually runs and prints results.")
        report, done = replace_section(report, _sec("ket_qua")["match"], no_run)
        if done:
            warns.append("Removed the “Results” section because there are no metrics yet (fabricated metrics).")
        # Models like to hide fabricated numbers in the subsection "### 4.2 ... Results" (under ##
        # Experiments so the ## matcher misses it) — seen for real in a WSL run.
        report, done = replace_subsection(report, _sec("ket_qua")["match"], no_run)
        if done:
            warns.append("Removed the “Results” subsection nested inside another section (fabricated metrics).")
        # Without metrics, a Discussion that talks about measured findings is
        # fabrication — but a literature-only discussion is legitimate and is the
        # whole point of a deep report. Keep it when it carries no result claims,
        # with an explicit disclaimer; stub it otherwise.
        lines = report.splitlines()
        b = section_bounds(lines, _sec("thao_luan")["match"])
        disc_body = "\n".join(lines[b[0] + 1:b[1]]) if b else ""
        if disc_body.strip() and not _RESULT_CLAIM.search(disc_body):
            report, done = replace_section(
                report, _sec("thao_luan")["match"],
                "> No experiment has run yet: this section discusses the literature "
                "and the proposed plan, not measured results.\n\n" + disc_body.strip())
            if done:
                warns.append("Discussion kept (literature-only) with a no-metrics disclaimer.")
        else:
            stub_discuss = ("**No metrics yet, so findings cannot be discussed.** "
                            "This section will be rewritten after the experiment runs successfully.")
            report, done = replace_section(report, _sec("thao_luan")["match"], stub_discuss)
            if done:
                warns.append("Replaced the “Discussion” section (discussing nonexistent metrics).")
        lines = report.splitlines()
        b = section_bounds(lines, "conclusion")
        if b:
            s, e = b
            body = lines[s + 1:e]
            body_txt = "\n".join(body)
            if body_txt.strip() and not _RESULT_CLAIM.search(body_txt):
                new_body = ["", "> No experiment has run yet: this conclusion covers the "
                                "literature and the plan only.", ""] + body
                warns.append("Conclusion kept with a no-metrics disclaimer.")
            else:
                new_body = _stub_conclusion_body(body)
                warns.append("Replaced the “Conclusion” section (keeping the next-steps part).")
            report = ("\n".join(lines[:s] + [lines[s], ""] + new_body + [""] + lines[e:])
                      .strip() + "\n")
        report = ("\n".join([
            "> ⚠ **REPORT HAS NO EXPERIMENTAL METRICS.** The experiment did not run "
            "successfully, so there is no quantitative conclusion. The remaining parts are "
            "a synthesis of the literature.",
            "", report])).strip() + "\n"
    else:
        m = r.get("metrics") or {}
        stats = r.get("stats") or {}
        rows = stats.get("rows") or []
        if rows:
            body = ["Measured metrics (mean ± 95% CI over independent runs):", "",
                    "| Metric | Mean | 95% CI | Std | n |",
                    "|---|---|---|---|---|"]
            for row in rows[:12]:
                mean = row.get("mean", 0.0)
                std = row.get("std", 0.0)
                n = row.get("n", 1)
                ci = (f"{mean:.3f}" if n <= 1 or std <= 0
                      else f"{row.get('lo', mean):.3f} – {row.get('hi', mean):.3f}")
                body.append(f"| `{row.get('name', '?')}` | {mean:.3f} | {ci} | "
                            f"{std:.3f} | {n} |")
            if stats.get("chart"):
                body += ["", f"![Metric comparison]({stats['chart']})"]
        else:
            body = ["Measured metrics (read from the run's stdout):", ""]
            body += ([f"- `{k}`: {v}" for k, v in list(m.items())[:12]]
                     or ["- (no metric could be read)"])
        if r.get("result_json"):
            body += ["", "```json", json.dumps(r["result_json"], ensure_ascii=False)[:1200], "```"]
        try:
            from . import crew_stats as _STATS
            bad = _STATS.unverified_numbers(report, rows)
            if bad:
                body += ["", "_Numbers not present in the run's metrics (unverified): "
                         + ", ".join(bad) + "_"]
                warns.append(f"Unverified numbers in the draft: {bad}")
        except Exception:
            pass
        report, done = replace_section(report, _sec("ket_qua")["match"], "\n".join(body))
        if done:
            warns.append("The “Results” section was replaced with metrics read for real from the run.")
    refs = []
    for i, p in enumerate(papers or [], 1):
        au = ", ".join(a for a in (p.get("authors") or [])[:3] if a)
        bits = [b for b in ((p.get("venue") or p.get("source") or "").strip(),
                            (p.get("published") or "")[:4]) if b]
        refs.append(f"[{i}] {p.get('title','').strip()}."
                    + (f" {au}." if au else "")
                    + (f" {', '.join(bits)}." if bits else "")
                    + (f" {p.get('url','')}" if p.get("url") else ""))
    if refs:
        report, done = replace_section(report, _sec("tham_khao")["match"], "\n".join(refs))
        if done:
            warns.append("The “References” section was replaced with the papers actually retrieved.")
    else:
        report, done = replace_section(
            report, "references",
            "_No papers were retrieved; there are no references to cite._")
        if done:
            warns.append("Removed the references section because there are no real papers.")
    return report, warns


def _harden_no_experiment(report: str, results: dict, papers: list[dict],
                          task_kind: str,
                          warns: list[str] | None = None) -> tuple[str, list[str]]:
    """Safety net for paper/forecast: replace the references section with real
    papers (models like to fabricate authors/years); forecast additionally gets the estimate
    label. If a real experiment was run (paper keeps the code branch), the Results section is
    also replaced with measured metrics — like the research branch, so fabricated numbers
    never survive."""
    warns = list(warns or [])
    r = results or {}
    metrics = r.get("metrics") or {}
    has_numbers = bool(r.get("ran")) and bool(metrics) and not (
        len(metrics) == 1 and "ERROR" in metrics)
    if has_numbers:
        m = metrics
        body = ["Measured metrics (read from the run's stdout):", ""]
        body += ([f"- `{k}`: {v}" for k, v in list(m.items())[:12]]
                 or ["- (no metric could be read)"])
        if r.get("result_json"):
            body += ["", "```json", json.dumps(r["result_json"], ensure_ascii=False)[:1200], "```"]
        report, done = replace_section(report, _sec("ket_qua", task_kind)["match"],
                                       "\n".join(body))
        if done:
            warns.append("The Results section was replaced with metrics read for real from the run.")
    refs = []
    for i, p in enumerate(papers or [], 1):
        au = ", ".join(a for a in (p.get("authors") or [])[:3] if a)
        bits = [b for b in ((p.get("venue") or p.get("source") or "").strip(),
                            (p.get("published") or "")[:4]) if b]
        refs.append(f"[{i}] {p.get('title','').strip()}."
                    + (f" {au}." if au else "")
                    + (f" {', '.join(bits)}." if bits else "")
                    + (f" {p.get('url','')}" if p.get("url") else ""))
    match = _sec("tham_khao", task_kind)["match"]
    if refs:
        report, done = replace_section(report, match, "\n".join(refs))
        if done:
            warns.append("The references section was replaced with the papers actually retrieved.")
    else:
        report, done = replace_section(
            report, match, "_No papers were retrieved; there are no references to cite._")
        if done:
            warns.append("Removed the references section because there are no real papers.")
    if task_kind == "forecast":
        report = ("\n".join([
            "> 🔮 **FORECAST ANALYSIS — every number in this piece is an ESTIMATE, not a "
            "measured metric.** Scenarios change when the underlying assumptions change.",
            "", report])).strip() + "\n"
    return report, warns


def _metadata_context(metadata, timeline) -> str:
    """The [METADATA]/[TIMELINE] block injected into the literature prompt (M3).
    Empty → returns "" so the prompt is identical to before. Total cut at 6000 characters."""
    parts = []
    if isinstance(metadata, list) and metadata:
        lines = []
        for m in metadata[:8]:
            if not isinstance(m, dict):
                continue
            claims = "; ".join(str(c)[:120] for c in (m.get("key_claims") or [])[:3])
            lines.append(f"- [{m.get('idx')}] ({m.get('type', '?')}): "
                         f"{(m.get('contribution') or '')[:150]}"
                         + (f" | claims: {claims}" if claims else ""))
        if lines:
            parts.append("[EXTRACTED METADATA — use these claims instead of guessing "
                         "from the abstract]\n" + "\n".join(lines))
    if isinstance(timeline, dict) and (timeline.get("years") or timeline.get("narrative")):
        parts.append("[TIMELINE]\n"
                     + str(timeline.get("narrative") or "")[:300])
    if not parts:
        return ""
    return "\n\n" + "\n\n".join(parts)[:6000]


# ============================== Crew class ==============================

@dataclass
class Step:
    stage: str
    title: str
    ok: bool = False
    note: str = ""
    seconds: float = 0.0
    model: str = ""
    calls: int = 0
    tokens: int = 0
    reasoning: str = ""   # raw model thinking (only when want_reasoning is on)
    output: str = ""      # raw reply (truncated; see the artifact for the full text)


class Crew:
    """Run 1 research task. Call `run()` in a QThread; watch progress via `log`."""

    def __init__(self, question: str, api_key: str, out_dir: Path | None = None,
                 allow_run: bool = False, timeout_s: int = 120, should_stop=None,
                 max_papers: int = 8, log=None, power: bool = False,
                 power_cap: int = 32768, power_step_timeout: int = 900,
                 chat_context: str = "", seed_papers: list | None = None,
                 task_kind: str = "research", want_reasoning: bool = False,
                 deep: bool = False, deep_report: bool = False,
                 budget_mode: str = "balanced",
                 run_experiments: bool = True, max_requests: int = 0,
                 gate=None):
        self.question = (question or "").strip()
        self.api_key = api_key
        # Task kind: research (full, with code) / paper / forecast (no code).
        # Unknown value → research to keep the old behavior.
        self.task_kind = task_kind if task_kind in TASK_KINDS else "research"
        self.output_lang = detect_lang(self.question)  # the report follows the question's language
        # Budget mode (Idea 6 - Phase 1): eco / balanced / premium
        self.budget_mode = budget_mode if budget_mode in ["eco", "balanced", "premium"] else "balanced"
        # Show AI thinking: when on, every request asks for reasoning back to display in the UI
        # (OFF by default — costs tokens, easily cuts off long replies).
        self.want_reasoning = bool(want_reasoning)
        # Deep mode: pool ~150 (18 per source) + mercury triage before the judge round.
        # Costs ~4-6 extra requests/run — only enable when deep digging is needed.
        self.deep = bool(deep)
        # Deep report: outline -> one call per section (~9k words, ~11 requests).
        self.deep_report = bool(deep_report)
        # Foreign-character flag: if harden finds CJK, the reviewer must have it rewritten.
        self.cjk_found = False
        self.allow_run = allow_run
        # HITL gate callback: gate(stage: str, payload: dict) -> bool.
        # None (default) = never pause — old behavior, tests unchanged.
        self.gate = gate
        # Whether to run the experiment branch (write + execute code). Off → DAG drops the
        # experiment node like forecast: the paper is pure literature analysis, saving
        # ~3 requests and needing no sandbox. Default True keeps the old behavior
        # for tests; the UI lets the user choose (OFF by default).
        self.run_experiments = bool(run_experiments)
        self.timeout_s = int(timeout_s)
        self.should_stop = should_stop or (lambda: False)
        self.max_papers = max(1, min(int(max_papers), 20))
        # Request cap for EACH run. I reviewed every `while` in core/: there are
        # no infinite loops (every loop has a counter, a time bound, or a
        # return/raise). This cap is a defensive layer for other things: a broken run
        # can still burn all 1000 requests/day if the nodes keep redoing
        # finished work. `0` = default per budget_mode.
        self.max_requests = int(max_requests) if int(max_requests or 0) > 0 else \
            int(config.CREW_BUDGET_MODES.get(budget_mode, {}).get("max_requests", 120))
        self.requests = 0
        # --- context from the AI chat page: conversation + selected sections ---
        # Not a citation source (the writer is told this explicitly); it only helps the Manager
        # split sub-questions close to what the user is discussing, and keeps selected papers.
        self.chat_context = (chat_context or "")[: 6000]
        self.seed_papers = [p for p in (seed_papers or []) if isinstance(p, dict)]
        # --- maximum-effort mode: strongest thinking + extremely large budget ---
        # On :free models TOKENS COST NOTHING, only the request count is capped, so
        # this experiment is nearly free. The real constraint is TIME: 524k
        # tokens at ~40 tokens/s is several hours. Hence a time-based cap.
        self.power = bool(power)
        self.power_cap = int(power_cap)
        self.power_step_timeout = int(power_step_timeout)
        self.ts = time.strftime("%Y%m%d-%H%M%S")
        self.dir = Path(out_dir) if out_dir else (data_dir() / "crew" / f"run-{self.ts}")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.run_id = f"run-{self.ts}"
        self.log_fn = log or (lambda step: None)
        self.steps: list[Step] = []
        self.calls = 0
        self.tokens = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.reasoning_tokens = 0      # only measurable in maximum-effort mode
        self.models_used: dict[str, int] = {}
        self.papers: list[dict] = []
        self.literature = ""
        self.proposal = ""
        self.code = ""
        self.results: dict = {}
        self.analysis = ""
        self.review = ""
        self.report = ""
        self.error = ""
        self.ideas = ""                 # the idea node (crew_graph) writes here
        self.data_text = ""             # data node: synthesis of actual data
        self.evidence = ""              # evidence node: verification summary
        self.reviewer_feedback = ""     # revise round: the reviewer's requested fixes
        self.warnings: list[str] = []       # quality warnings (thin evidence base…)
        self.token_mem = B.TokenMemory()   # remember the token budget per model/role
        self._lock = threading.RLock()     # graph runs nodes in parallel → lock the state

    # ---------- internal utilities ----------
    def _log(self, stage: str, title: str, **kw):
        s = Step(stage=stage, title=title, **kw)
        with self._lock:
            self.steps.append(s)
        try:
            self.log_fn(s)
        except Exception:
            pass
        return s

    def _check_stop(self):
        if self.should_stop():
            raise CrewStopped("User pressed Stop.")

    def _write(self, name: str, text: str) -> Path:
        p = self.dir / name
        p.write_text(text or "", encoding="utf-8")
        return p

    def _write_usage(self, summary: dict) -> None:
        """Token/request report for this run: 10_usage.json + 10_usage.md.

        Written right after run.json, so the figures are final — writing the
        report itself spends tokens, so anything measured earlier is short.
        A separate file on purpose: the paper and its PDF stay untouched.
        Never fatal: a usage report must not fail a completed run.
        """
        try:
            from . import crew_usage as USG
            usage = USG.build_usage(summary)
            self._write("10_usage.json",
                        json.dumps(usage, ensure_ascii=False, indent=2))
            self._write("10_usage.md", USG.render_md(usage))
        except Exception as e:  # noqa: BLE001
            self._log("ket", "Usage report skipped", ok=False, note=str(e)[:160])

    def _charge(self) -> None:
        """Subtract 1 request from the per-run cap. Split out from `ask` so tests can
        call it directly — calling it inside `ask` forces tests to monkeypatch `ask`, which
        tests the fake instead of the real code."""
        self.requests += 1
        if self.max_requests and self.requests > self.max_requests:
            raise B.BudgetExhausted(
                "Hit the %d request cap for one run — stopping to avoid burning the "
                "whole daily allowance." % self.max_requests)

    def ask(self, role: str, stage: str, messages: list[dict], want_tokens: int = 3000,
            max_try: int = 4) -> str:
        # Block BEFORE each model attempt: blocking only at successful requests lets a
        # 4-model retry round slip past the cap.
        self._charge()
        """Call 1 role: wait for quota → try models in turn → return text.

        Four error types, handled differently:
        - **Truncated** (`finish_reason=length`): retry once with a token budget
          1.8× larger. Whether truncation happens depends on each run's content, so no
          fixed number fits every question; retrying costs nothing, and only costs
          1 request (free models don't bill per token).
        - **Provider 429** (model overloaded): retry the SAME model after a few
          seconds, at most 2 times. Switching models immediately means the whole pool is
          overloaded at that moment and the crew dies. Only lock the model after all
          retries are exhausted.
        - **403/404/400** (model not usable with this account): skip that model
          immediately, no wasted requests.
        - **Empty content**: `chat_complete` retries on its own without reasoning; still empty
          → switch model.
        """
        models = B.ROLE_MODELS.get(role) or list(B.FREE_MODELS)
        effort = "high" if self.power else B.ROLE_EFFORT.get(role, "none")
        # In maximum-effort mode, also return reasoning so we can MEASURE how much the model thinks
        # (the reply still only takes `content` — reasoning never leaks into the report).
        # Same when the user enables "Show AI thinking": ask for reasoning back to SHOW
        # it in the UI (costs tokens, off by default).
        exclude_rs = (not self.power) and (not self.want_reasoning)
        http_timeout = (20, self.power_step_timeout) if self.power else (20, 300)
        skip: set[str] = set()
        last_err = ""
        cut_retried = False
        # Reply budget = the role's threshold + prompt size + memory from previous rounds
        base_need = want_tokens
        prompt_est = B.estimate_prompt_tokens(messages)
        mem = self.token_mem
        for attempt in range(max_try):
            self._check_stop()
            cand = B.BUDGET._usable_models(role, skip) or \
                [m for m in models if m not in skip] or models[:1]
            model = cand[0]
            if self.power:
                cap = (B.FREE_MODELS.get(model).max_out if model in B.FREE_MODELS else 32768)
                need = max(int(base_need + prompt_est), min(self.power_cap, cap - 512))
            else:
                need = max(base_need + prompt_est, mem.hint(model, role))
            need = B.fit_output(model, need)
            # ---- quota block (out of it → raise outward, don't try another model) ----
            B.BUDGET.wait_slot("crew", model, stage, role)
            with self._lock:
                self.calls += 1
                self.models_used[model] = self.models_used.get(model, 0) + 1
            t0 = time.time()
            for hop in range(3):            # hop 0,1: retry when the provider returns 429
                self._check_stop()
                stats: dict = {}
                try:
                    out = services.chat_complete(
                        B.fit_context(messages, model), self.api_key, model,
                        max_tokens=need, should_stop=self.should_stop,
                        stats=stats, effort=effort,
                        exclude_reasoning=exclude_rs, timeout=http_timeout)
                    u = stats.get("usage") or {}
                    tok = int(u.get("prompt", 0)) + int(u.get("total", 0))
                    with self._lock:
                        self.tokens += tok
                        self.tokens_in += int(u.get("prompt", 0))
                        self.tokens_out += int(u.get("total", 0))
                        if int(u.get("reasoning", 0)):
                            self.reasoning_tokens += int(u.get("reasoning", 0))
                    rs_tok = int(u.get("reasoning", 0))
                    B.BUDGET.record(model, True, int(u.get("prompt", 0)),
                                    int(u.get("total", 0)), stage)
                    if not self._ok_text(out):
                        last_err = "model returned empty"
                        break
                    # remember the actual token count so the next round doesn't retry due to truncation
                    mem.remember(model, role, int(u.get("total", 0)))
                    # truncated by max_tokens → widen the budget and retry once
                    if stats.get("finish") == "length" and not cut_retried and \
                            need < 20000:
                        cut_retried = True
                        need = B.fit_output(model, int(need * 1.8))
                        B.BUDGET.record(model, False, stage=stage, err="cut")
                        self._log(stage, f"{B.ROLE_LABEL.get(role, role)} — truncated, retrying",
                                  ok=False, model=model, calls=1,
                                  seconds=round(time.time() - t0, 1),
                                  note=f"widened to {need} tokens")
                        continue
                    cut = " · ⚠ truncated (out of max_tokens)" if stats.get("finish") == "length" else ""
                    if rs_tok:
                        cut += f" · thinking {rs_tok:,}tok"
                    self._log(stage, B.ROLE_LABEL.get(role, role), ok=True,
                              model=model, calls=1, tokens=tok,
                              seconds=round(time.time() - t0, 1),
                              note=f"{tok:,} tokens · {time.time() - t0:.1f}s{cut}",
                              reasoning=(stats.get("reasoning_text") or "")[:4000],
                              output=(out or "")[:4000])
                    return out
                except CrewStopped:
                    raise
                except B.BudgetExhausted:
                    raise
                except RuntimeError as e:
                    last_err = str(e)
                    busy = "429" in last_err or "out of daily quota" in last_err
                    # The model only thought, did not answer → already burned both time and
                    # the request for nothing. Lock it IMMEDIATELY (including in the branch below),
                    # otherwise the next round picks the same model again.
                    talkative = "only thought" in last_err
                    if talkative:
                        B.BUDGET.note_model_failure(model, 300.0)
                    if busy and hop < 2:
                        B.BUDGET.record(model, False, stage=stage, err="busy")
                        self._log(stage, f"{B.ROLE_LABEL.get(role, role)} — waiting for the model",
                                  ok=False, model=model, calls=1,
                                  seconds=round(time.time() - t0, 1),
                                  note="provider 429, retrying")
                        self._nap(5.0 * (hop + 1))
                        continue
                    B.BUDGET.record(model, False, stage=stage, err=last_err)
                    skip.add(model)
                    if not talkative:
                        B.BUDGET.note_model_failure(model, 60.0)
                    self._log(stage, f"{B.ROLE_LABEL.get(role, role)} — trying another model",
                              ok=False, model=model, calls=1,
                              seconds=round(time.time() - t0, 1), note=last_err[:160])
                    break
                except Exception as e:  # noqa: BLE001
                    # Raw network errors (ChunkedEncodingError, ConnectionError, DNS...):
                    # chat_complete usually wraps them as RuntimeError, but a broken chunk
                    # stream mid-way throws the original exception straight out — seen for real in
                    # live run 2, crashing the whole run. Treat it as a transient model error:
                    # lock temporarily and try another model; never crash a run over 1 chunk.
                    # (CrewStopped/BudgetExhausted were raised above, they don't reach here.)
                    last_err = f"{type(e).__name__}: {e}"[:200]
                    B.BUDGET.record(model, False, stage=stage, err=last_err)
                    skip.add(model)
                    B.BUDGET.note_model_failure(model, 60.0)
                    self._log(stage, f"{B.ROLE_LABEL.get(role, role)} — trying another model",
                              ok=False, model=model, calls=1,
                              seconds=round(time.time() - t0, 1),
                              note=f"raw network error, {last_err[:120]}")
                    break
        raise CrewError(f"Role '{role}' failed after {max_try} models: {last_err}")

    def _nap(self, seconds: float):
        """Wait while remaining interruptible (instead of a plain time.sleep)."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.should_stop():
                raise CrewStopped("User pressed Stop.")
            time.sleep(0.2)

    @staticmethod
    def _ok_text(t: str) -> bool:
        return bool((t or "").strip())

    # ======================= STAGE 1: find papers (all 8 sources) =======================
    # Costs no reasoning quota: only calls the paper-lookup APIs.
    def stage1_papers(self) -> list[dict]:
        self._check_stop()
        t0 = time.time()
        queries = search_queries(self.question)
        lists: list[list[dict]] = []
        errors: list[str] = []
        seen_q = set()
        # Budget mode (Phase 1 - Idea 6): eco searches less, premium searches
        # wider. deep=True (the old checkbox) still takes top priority to keep the old behavior.
        try:
            from .config import CREW_BUDGET_MODES as _MODES
            _pps = int(_MODES.get(getattr(self, "budget_mode", "balanced"), {}).get(
                "paper_per_source", 6))
        except Exception:
            _pps = 6
        # premium + deep checkbox: the deep mode pool ~150 stays as is
        if self.deep and getattr(self, "budget_mode", "balanced") == "premium":
            from .config import CREW_BUDGET_MODES as _M2
            _deep_flag = bool(_M2.get("premium", {}).get("deep_papers", True))
            per_source = DEEP_PER_SOURCE if _deep_flag else max(4, _pps)
        else:
            per_source = DEEP_PER_SOURCE if self.deep else max(1, min(_pps, 12))
        for qq in queries:
            if qq in seen_q:
                continue
            seen_q.add(qq)
            ps, errs = T.tool_search_papers(qq, per_source=per_source)
            lists.append(ps)
            errors += errs
        cand = T.merge_papers(lists)
        # Papers the user already selected on the chat/AI page go straight into the candidate pool
        # (at the front for priority when duplicated) and still go through the usual filtering rounds —
        # no privilege to skip the filters.
        pin_ids: set = set()
        if self.seed_papers:
            pin_ids = {str(p.get("id")) for p in self.seed_papers
                       if isinstance(p, dict)}
            cand = T.merge_papers([self.seed_papers, cand])
        full_n = len(cand)
        # Save the raw pool (with sources) too, to diagnose which sources contribute what —
        # real runs showed all 8 sources returning results while the filter step kept only
        # 1-2 sources; without this file you'd never know.
        try:
            from collections import Counter as _Counter
            pool_info = [{"source": p.get("source", "?"), "title": (p.get("title") or "")[: 100],
                          "year": (p.get("published") or "")[: 4],
                          "citations": p.get("citations", 0)}
                         for p in cand]
            self._write("01b_pool.json", json.dumps(
                {"queries": queries,
                 "per_source": dict(_Counter(p.get("source", "?") for p in cand)),
                 "prefilter_topn": self.max_papers * PREFILTER_TOPN,
                 "candidates": pool_info}, ensure_ascii=False, indent=2))
        except Exception:
            pass
        # Round A rerank (0 requests): cheap code-based scoring, only the top goes to round B —
        # 8 sources × 2 queries can yield ~100 candidates; the judge LLM can't read them all.
        pre_top = DEEP_PREFILTER_TOP if self.deep else self.max_papers * PREFILTER_TOPN
        cand = prefilter_candidates(cand, " ".join(queries),
                                    top_n=pre_top,
                                    pin_ids=pin_ids)
        if self.deep and len(cand) > 20:
            # Deep: mercury triage (score with probabilities, ~25 papers/request)
            # before the judge round — a large pool judged entirely would blow the quota.
            tri = mercury_triage(cand, self.question, self.api_key,
                                 topn=TRIAGE_TOPN, stop=self.should_stop)
            if tri:
                errors.append(f"deep triage: {len(cand)} → {len(tri)} (threshold {TRIAGE_KEEP})")
                cand = tri
            else:
                errors.append("deep triage broken → judge the prefilter results directly")
        kept: list[dict] = []
        if cand:
            # Deep: judge the whole triage top (40), don't cut to 16 — otherwise
            # the triage request is wasted (scored then discarded).
            _brief_top = TRIAGE_TOPN if self.deep else self.max_papers * PREFILTER_TOPN
            brief = T.brief_papers(cand, 400, _brief_top)
            batches = _chunks(brief, JUDGE_BATCH)
            raws = []
            batch_picks: list[dict] = []
            JSYS = ("You filter research literature. SCORE each paper 0-5 by its "
                    "DIRECT relevance to the question (not a broad field):\n"
                    "5 = answers the question exactly; 4 = method/results immediately usable; "
                    "3 = partially relevant (context/adjacent technique); "
                    "2 = indirect (only shares keywords); 1 = same broad field only; "
                    "0 = completely off-topic.\n"
                    "Example: a question about the history of language models that hits a paper "
                    "on clinical applications gets 0-1, EVEN IF the abstract contains 'language model'.\n"
                    "On score ties, prefer NEWER papers (2023+) and papers with a clear venue/journal "
                    "over sourceless preprints. Every kept item MUST "
                    "have a one-sentence \"why\".\n"
                    "Score EVERY item in the list, even if you think none "
                    "qualifies — the system takes the top scores if there aren't enough.\n"
                    "Return ONLY JSON: {\"scored\":[{\"idx\":<ordinal number>,"
                    "\"score\":0-5,\"why\":\"reason, 1 sentence\","
                    "\"claim\":\"key finding, 1 sentence\"}]}\n"
                    + JSON_RULES)

            def _judge(chunk, tag):
                ans = self.ask("extract", "tim-paper", [
                    {"role": "system", "content": JSYS},
                    {"role": "user", "content":
                        f"Research question: {self.question}\n\n"
                        f"Paper list ({tag} — score all {len(chunk)} items, "
                        f"keep at most {self.max_papers}):\n"
                        f"{json.dumps(chunk, ensure_ascii=False)}"},
                ], want_tokens=2500)
                # Save the raw output to diagnose why things were kept/dropped (once kept 1 off-topic paper
                # while dropping 10 on-topic ones — without this file you'd never know).
                raws.append(f"--- {tag} ---\n{ans}")
                return list(norm_keep(extract_json(ans, {}) or {}))

            try:
                for bi, chunk in enumerate(batches, 1):
                    batch_picks += _judge(chunk, f"batch {bi}/{len(batches)}")
                self._write("01c_filter_raw.md", "\n\n".join(raws))
                cap = max(2, (self.max_papers + 1) // 2)  # no source takes more than half
                judged_ids = {str(b.get("id")) for b in brief}
                kept_items, dropped = scored_keep({"scored": batch_picks},
                                                 self.max_papers,
                                                 max_per_source=cap)
                # Compare thinly against the ORIGINAL pool (full_n), not the pool after prefilter/
                # triage — keeping 6/16 looks fine, but 6/100 is thin (a big pool with
                # only 16 scored means truncation, not a lack of good papers).
                thin_base = full_n
                if thin_base and len(kept_items) * 3 < thin_base:
                    # SELF-EXPANSION (hard cap of 1 round/run): if fewer than 1/3 of the pool are kept,
                    # search for more via expanded queries and score the NEW part separately (old
                    # rounds aren't rescored), merged at the final filter.
                    kw_all = " ".join(queries)
                    extra_q = [q for q in expand_queries(self.question, kw_all)
                               if q not in queries]
                    new_lists = []
                    for qq in extra_q[:2]:
                        self._check_stop()
                        ps2, errs2 = T.tool_search_papers(qq, per_source=4)
                        new_lists.append(ps2)
                        errors += [f"expansion: {e}" for e in errs2]
                    full2 = T.merge_papers([cand, *new_lists])
                    pool2 = [p for p in full2 if str(p.get("id")) not in judged_ids]
                    pins = {str(p.get("id")) for p in (self.seed_papers or [])
                            if isinstance(p, dict)}
                    cand2 = prefilter_candidates(pool2, kw_all,
                                                top_n=self.max_papers, pin_ids=pins)
                    errors.append(f"expansion round 2: pool {len(cand)} → {len(full2)}, "
                                  f"scored {len(cand2)} more")
                    try:
                        self._write("01b_pool.json", json.dumps(
                            {"queries": queries, "expand_queries": extra_q,
                             "per_source": dict(_Counter(p.get("source", "?")
                                                         for p in full2)),
                             "prefilter_topn": self.max_papers * PREFILTER_TOPN,
                             "candidates": [
                                 {"source": p.get("source", "?"),
                                  "title": (p.get("title") or "")[: 100],
                                  "year": (p.get("published") or "")[: 4],
                                  "citations": p.get("citations", 0)}
                                 for p in full2]}, ensure_ascii=False, indent=2))
                    except Exception:
                        pass
                    for chunk in _chunks(T.brief_papers(cand2, 400, self.max_papers),
                                        JUDGE_BATCH):
                        # round-2 indices must CONTINUE globally (round 1 already took 1..N) —
                        # otherwise the match step `cand[i-1]` points at a round-1 paper.
                        for b in chunk:
                            b["idx"] = int(b.get("idx", 0)) + len(cand)
                        batch_picks += _judge(chunk, "expansion round 2")
                    cand = T.merge_papers([cand, cand2])  # keep order: round 1 first
                    self._write("01c_filter_raw.md", "\n\n".join(raws))
                    kept_items, dropped = scored_keep({"scored": batch_picks},
                                                     self.max_papers,
                                                     max_per_source=cap)
                n_low = sum(1 for it in kept_items if it.get("below_bar"))
                if n_low:
                    errors.append(f"{n_low} papers below the threshold, kept to reach the floor of {MIN_KEEP}")
                for it in kept_items:
                    pid = str(it.get("id") or "")
                    src = next((p for p in cand if str(p.get("id")) == pid), None)
                    if src is None:                      # try matching by ordinal number
                        try:
                            i = int(it.get("idx"))
                        except Exception:
                            i = 0
                        if 1 <= i <= len(cand):
                            src = cand[i - 1]
                    if src is None:
                        continue
                    src = dict(src)
                    src["why"] = it.get("why", "")
                    src["claim"] = it.get("claim", "")
                    src["score"] = it.get("score", 0)
                    kept.append(src)
            except (CrewError, B.BudgetExhausted) as e:
                errors.append(f"filter: {e}")
            if not kept:
                # Model filter empty (or out of quota) → do NOT leave the whole run empty:
                # keep the newest / most-cited papers. The survey is still written,
                # with a note that this is a metrics-based selection, not an LLM one.
                errors.append("model filter empty → keep by recency + citations")
                kept = sorted(cand, key=lambda p: (-_as_year(p.get("published", "")),
                                                   -int(p.get("citations") or 0))
                              )[:self.max_papers]
                for p in kept:
                    p["why"] = "(selected by recency + citation count, not yet LLM-filtered)"
                    p["claim"] = ""
        self.papers = kept
        # Read full-text (Introduction + Conclusion via ar5iv) for top-scored papers.
        # The abstract is only ~5% of a paper — a survey from abstracts alone is inherently shallow.
        # Only for the top by score, to avoid burning time waiting on the network.
        if kept:
            ranked = sorted(kept, key=lambda p: -int(p.get("score") or 0))
            for i, p in enumerate(ranked[:5]):
                self._check_stop()
                aid = (p.get("arxiv_id") or "").strip()
                if not aid:
                    continue
                ext = T.tool_fulltext(aid)
                if ext:
                    p["extended"] = ext
                    safe = re.sub(r"[^a-zA-Z0-9]+", "_", aid)[: 40]
                    self._write(f"01d_fulltext_{i + 1}_{safe}.txt",
                                f"# {p.get('title', '')}\n# {p.get('url', '')}\n\n{ext}")
            n_ext = sum(1 for p in kept if p.get("extended"))
            if n_ext:
                errors.append(f"read full-text {n_ext}/{len(kept)} papers")
        # A thin evidence base is the single most likely cause of a wrong report. Measure it for real:
        # 14 candidates → keep 2 (one completely off-topic) and the crew still writes a
        # 20k-character report as if the literature were sufficient.
        # Warn by NUMBER OF STRONG PAPERS (score≥4), not by the kept/pool ratio:
        # careful filtering of a wide pool also yields a low ratio — that is good selectivity (a live
        # attention run kept 8/161 all on-topic papers yet was wrongly flagged "thin").
        if cand:
            _thin = assess_depth(kept, self.max_papers)
            if _thin:
                self.warnings.append(_thin)
        self._write("01_papers.json", json.dumps(kept, ensure_ascii=False, indent=2))
        note = "no reasoning request needed for the search part"
        if self.warnings:
            note = self.warnings[-1]
        if errors:
            note += f" · errors: {'; '.join(errors[:2])}"
        self._log("tim-paper", f"Searched {full_n} → kept {len(kept)} papers",
                  ok=True, seconds=round(time.time() - t0, 1), note=note)
        return kept

    # ======================= STAGE 2: synthesis =======================
    def stage2_literature(self, focus: str = "", metadata=None,
                          timeline=None) -> str:
        """Review the literature. `focus`: sub-question from the Manager (crew_graph) so the
        literature has a focus instead of rambling synthesis. `metadata`/`timeline`
        (M3, optional): structured extraction results — when present the writer uses real
        numbers instead of abstract summaries; None → write as before (backward compatible)."""
        self._check_stop()
        if not self.papers:
            self.literature = "_No papers were found._\n"
            self._write("02_literature.md", self.literature)
            return self.literature
        digest = []
        for i, p in enumerate(self.papers, 1):
            digest.append(
                f"### [{i}] {p.get('title','')}\n"
                f"- year: {(p.get('published') or '')[:4]} | citations: {p.get('citations',0)}"
                f" | source: {p.get('source','')} {(p.get('venue') or '')}\n"
                f"- abstract: {(p.get('abstract') or '(none)')[:900]}\n"
                f"- url: {p.get('url','')}")
        out = self.ask("synthesize", "tong-hop", [
            {"role": "system", "content":
                f"You are a synthesis researcher. Write a literature survey in {self.output_lang}.\n"
                "Mandatory structure:\n"
                "## 1. Research question\n## 2. Existing approaches\n"
                "   (per approach: method description, pros/cons, which papers follow that approach — "
                "write [n] by the numbers above, NEVER invent numbers)\n"
                "## 3. Comparison of methods\n## 4. Research gaps\n"
                "## 5. Open research questions, recommendations\n\n"
                "Every claim must carry an [n] pointing to a paper. Do not speculate on content beyond "
                "the abstract and the provided full-text extract (extended). Papers with an extended "
                "extract should use it in preference to the abstract alone. If the material is too short to "
                "conclude, say 'not enough data'.\n"
                 "Do not use Markdown tables."},
            {"role": "user", "content":
                f"Question: {self.question}\n\n"
                + (f"Focus (from the roadmap):\n{focus}\n\n" if focus else "")
                + "Paper list:\n" + "\n".join(digest)
                + _metadata_context(metadata, timeline)},
        ], want_tokens=6000)
        self.literature = out
        self._write("02_literature.md", out)
        return out

    # ======================= STAGE 4: write code =======================
    def stage4_code(self, plan_text: str = "") -> str:
        """Write the experiment code. `plan_text`: spec from the Manager (crew_graph); empty
        → use `self.proposal` like the old linear flow."""
        self._check_stop()
        plan = plan_text or self.proposal
        out = self.ask("coder", "code", [
            {"role": "system", "content":
                "You write a SINGLE Python file, runnable via `python file.py`.\n"
                f"IMPORT: {SB.CODE_IMPORTS_HINT}. Any library outside this list "
                "(torch, gymnasium, transformers, datasets, ...) does NOT run "
                "because the sandbox has no network and pip install is impossible — code importing "
                "them dies with ModuleNotFoundError immediately, do not use them.\n"
                "Rules:\n"
                "- Return code ONLY inside ONE ```python block, with no extra explanation.\n"
                "- Seed every random function (random.seed/np.random.seed).\n"
                "- Print results to stdout as `KEY: value` lines so machines can read them "
                "(e.g. `ACC: 0.812`), and also print the final JSON on one line "
                "starting with `RESULT_JSON: `.\n"
                "- Do not read/write files outside the current directory, do not use network, "
                "do not install packages, do not run subprocess.\n"
                "- When done, print `DONE: ok`.\n"
                "- If there are comparison metrics (≥2 methods or ≥2 parameter levels): also plot "
                "`figure.png` with matplotlib (Agg backend is available, no need for "
                "plt.show()), a single figure summarizing the main results.\n"
                "- Self-check errors: use try/except and print `ERROR: ...` instead of crashing."},
            {"role": "user", "content":
                f"Research question: {self.question}\n\n"
                f"Plan approved by the critic:\n{plan[:12000]}"},
        ], want_tokens=6000)
        code = self._extract_code(out)
        self.code = code
        self._write("04_experiment.py", code)
        self._write("04_raw_model_output.md", out)
        return code

    @staticmethod
    def _extract_code(text: str) -> str:
        """Extract code from the reply (drop the outer ```, drop lead-in/outro text)."""
        s = (text or "").strip()
        blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", s, re.S)
        if blocks:
            return max(blocks, key=len).strip() + "\n"
        # no fence → take from the first import/def line
        lines = s.splitlines()
        start = next((i for i, l in enumerate(lines)
                      if l.startswith(("import ", "from ", "def ", "class ", "#"))), 0)
        return "\n".join(lines[start:]).strip() + "\n"

    # ======================= STAGE 5: run (off by default, research only) =======================
    def stage5_run(self) -> dict:
        """Run the experiment code in the sandbox — ONLY when the user enables
        "Real experiments" (allow_run=True). Otherwise keep the old behavior exactly:
        write empty results; the report replaces the Results section itself (harden_report).

        Failures with a fixable cause trigger the self-healing loop (crew_repair):
        diagnose -> patch -> AST re-scan -> rerun, capped at 3 attempts."""
        self._check_stop()
        if not (self.allow_run and self.run_experiments):
            self.results = {"ran": False,
                            "note": "Scientific research mode: code is not executed in the sandbox."}
            self._write("05_results.json", json.dumps(self.results, ensure_ascii=False, indent=2))
            self._log("chay", "Skipped (research mode)", ok=True, note="code not executed")
            return self.results
        # ---- real run: scan first (sandbox.run blocks dangerous imports itself) ----
        workdir = self.dir / "work"
        workdir.mkdir(parents=True, exist_ok=True)
        self._log("chay", "Run code in the sandbox", ok=True,
                  note=f"timeout {self.timeout_s}s · {self.dir.name}/work")
        from . import crew_repair as REPAIR
        code, res, history = REPAIR.run_with_repair(
            self, self.code or "", workdir, self.timeout_s)
        if code.strip() and code.strip() != (self.code or "").strip():
            self.code = code
            self._write("04_experiment.py", code)
            self._write("04b_fixed.md",
                        "# Repaired experiment code\n\n"
                        f"Attempts: {len(history)} · "
                        f"last outcome: {history[-1].get('kind') if history else '?'}\n\n"
                        "```python\n" + code + "\n```\n")
            self._log("sua-code", "Experiment code repaired and saved", ok=True,
                      note=f"{len(history)} attempts")
        stdout = res.get("stdout") or ""
        # The coder prompt's print protocol: `KEY: value` lines + the final
        # `RESULT_JSON: {...}` line. Parse leniently; if broken, keep stdout_tail.
        metrics: dict = {}
        result_json = None
        for line in stdout.splitlines():
            line = line.strip()
            if line.startswith("RESULT_JSON:"):
                try:
                    result_json = json.loads(line[len("RESULT_JSON:"):].strip())
                    if isinstance(result_json, dict):
                        metrics = dict(result_json.get("metrics") or result_json)
                except Exception:
                    result_json = None
            elif ":" in line and not line.startswith(("ERROR", "Traceback")):
                k, _, v = line.partition(":")
                k = k.strip()
                v = v.strip()
                if k and v and len(k) <= 40 and k.replace("_", "").replace("-", "").isalnum():
                    try:
                        metrics[k] = float(v)
                    except ValueError:
                        metrics[k] = v
        fig_src = workdir / "figure.png"
        has_figure = fig_src.exists()
        if has_figure:
            try:
                shutil.copyfile(fig_src, self.dir / "figure.png")
            except Exception:
                pass
        ok = bool(res.get("ok"))
        self.results = {
            "ran": ok,
            "backend": res.get("backend"),
            "exit": res.get("exit"),
            "timeout": bool(res.get("timed_out")),
            "seconds": res.get("seconds"),
            "metrics": metrics,
            "result_json": result_json,
            "has_figure": has_figure,
            "stdout_tail": stdout[-2000:],
            "sandbox_note": res.get("note") or "",
            "is_real": ok,
            "attempts": len(history),
            "repaired": len(history) > 1 and ok,
        }
        if len(history) > 1:
            self.results["repair_history"] = history
        # Statistical summary (mean/std/n, 95% CI, chart) — no LLM calls.
        try:
            from . import crew_stats as STATS
            _st = STATS.build(self.results, self.dir)
            self.results["stats"] = {
                "rows": _st["rows"],
                "chart": Path(_st["chart"]).name if _st.get("chart") else "",
            }
        except Exception:
            self.results["stats"] = {"rows": [], "chart": ""}
        self._write("05_results.json", json.dumps(self.results, ensure_ascii=False, indent=2))
        blocked = res.get("blocked") or []
        if blocked:
            self._log("chay", "Sandbox blocked the code", ok=False,
                      note="; ".join(blocked)[:150])
        else:
            self._log("chay", ("Experiments done" if ok else "Code failed"),
                      ok=ok,
                      note=f"backend {res.get('backend')} · exit {res.get('exit')}"
                           + (f" · {len(metrics)} metrics" if metrics else "")
                           + (f" · {len(history)} attempts" if len(history) > 1 else ""))
        return self.results

    # ======================= STAGE 6: analysis + final scoring =======================
    def stage6_analyse(self) -> str:
        self._check_stop()
        r = self.results or {}
        if not r.get("ran"):
            self.analysis = ("_The experiment has not run, so there are no results to analyze._\n"
                             "The research focuses on theoretical analysis and scientific literature.")
            self._write("06_analysis.md", self.analysis)
            return self.analysis
        out = self.ask("analyst", "phan-tich", [
            {"role": "system", "content":
                "You analyze experiment results. Say plainly whether the results do or do not support "
                "the hypothesis, even when it fails. Clearly distinguish: (a) the hypothesis is wrong, "
                "(b) the experiment design is wrong, (c) not enough data to conclude.\n"
                "State the limitations of the measurement and propose the next verification step. "
                "Do not use Markdown tables."},
            {"role": "user", "content":
                f"Hypothesis:\n{self.proposal[:6000]}\n\n"
                f"Run Results (exit={r.get('exit')}, {r.get('seconds')}s):\n"
                f"{json.dumps({k: v for k, v in r.items() if k != 'stdout_tail'}, ensure_ascii=False)[:3000]}\n\n"
                f"End of stdout:\n{(r.get('stdout_tail') or '')[-2500:]}"},
        ], want_tokens=4500)
        self.analysis = out
        self._write("06_analysis.md", out)
        return out

    def stage7_critic(self) -> str:
        self._check_stop()
        rev = self.ask("critic", "critic", [
            {"role": "system", "content":
                "You are a strict reviewer, reading like a conference reviewer. Point out every spot "
                "lacking evidence, overclaiming, or with contradictory metrics. In particular: "
                "every claim about a paper must have a valid [n]; every number must trace back "
                "to real run results. When you suspect a paper's identifiers (arXiv/DOI/year) are wrong: "
                "only note 'identifier [n] needs to be cross-checked against the list', and you must "
                "ABSOLUTELY NOT offer a replacement code/year/name from memory. Return Markdown with "
                "these sections: "
                "## Strengths / ## Critical issues / ## Errors to fix / "
                "## Conclusion (trustworthy / needs caution / do not trust). Do not use tables."},
            {"role": "user", "content":
                f"Question: {self.question}\n\n--- LITERATURE REVIEW ---\n{(self.literature or '')[:12000]}"
                f"\n\n--- PLAN ---\n{(self.proposal or '')[:6000]}"
                f"\n\n--- ANALYSIS ---\n{(self.analysis or '')[:6000]}"},
        ], want_tokens=6000)
        self.review = rev
        self._write("07_review.md", rev)
        return rev

    # ======================= STAGE 7: report =======================
    def stage8_report(self) -> str:
        self._check_stop()
        r = self.results or {}
        ran = bool(r.get("ran"))
        kind = self.task_kind
        # The list of papers retrieved, put straight into the prompt: without it, the model invents
        # [1] "Smith, J. — arXiv:2310.12345" (this has really happened).
        reflist = "\n".join(
            f"[{i}] {p.get('title','').strip()} | {(p.get('authors') or ['?'])[0]} | "
            f"{(p.get('published') or '')[:4]} | {p.get('url','')}"
            for i, p in enumerate(self.papers, 1)) or "(no papers)"
        role = "writer" if kind in ("paper", "forecast", "survey") else "reporter"
        struct = report_structure_text(kind)
        if kind == "paper":
            sys = (f"Write a complete SCIENTIFIC PAPER. The final report MUST be between 3,000 and 8,000 words to ensure comprehensive coverage. You MUST cite every paper in the provided findings list at least once using [n] notation in {self.output_lang}, Markdown, "
                   "following exactly the structure below (keep the section names unchanged, in the "
                   "correct order):\n"
                   + struct + "\n\n"
"HARD RULES (violating them gets the paper rejected):\n"
                   "- You MUST cite every single paper from the provided findings list at least once using [n] bracket notation. Failing to cite any paper results in automatic rejection.\n"
                   "- The final paper MUST be between 3,000 and 8,000 words. Papers shorter than 3,000 words will be rejected.\n"
                   + (f"- Experiments HAVE NOT RUN. Section '4. Results and Discussion' may only "
                      "synthesize from the retrieved literature; it must NOT contain new measurements (no "
                      "% accuracy, no p-value). NEVER make up numbers or draw metric "
                      "tables.\n"
                      if not ran else
                      "- Only use the exact metrics in the [RESULTS] section below.\n")
                   + ("- There is a figure file `figure.png` generated by the code: the Results section must contain the line "
                      "`![Experiment results](figure.png)`.\n"
                      if r.get("has_figure") else "")
                   + f"- Citations may only use [n] numbers present in the list of [{len(self.papers)} "
                     "papers] below, and the 'References' section must list exactly that "
                     "list. NEVER fabricate authors/years/URLs.\n"
                   "- Do not use Markdown tables.\n"
                   "- Do not speculate: if the literature does not say, write 'not covered in the literature'.")
        elif kind == "forecast":
            sys = (f"Write a 5–10 YEAR FORECAST ANALYSIS in {self.output_lang}, Markdown, "
                   "following exactly the structure below (keep the section names unchanged, in the "
                   "correct order):\n"
                   + struct + "\n\n"
"HARD RULES (violating them gets the analysis rejected):\n"
                   "- You MUST cite every single paper from the provided findings list at least once using [n] bracket notation.\n"
                   "- The final analysis MUST be between 3,000 and 8,000 words.\n"
                   "- Every number is an ESTIMATE — each number must carry the word 'estimate' or "
                   "a range (e.g. 'roughly 30–50%'). Never write numbers as if already measured.\n"
                   "- The Scenarios section must have at least 3 scenarios (base / optimistic / pessimistic), "
                   "each stating the CONDITIONS under which it occurs.\n"
                    "- No certain claims about the future ('will') — use 'may', "
                    "'expected', 'likely'.\n"
                    f"- Citations may only use [n] numbers present in the list of [{len(self.papers)} "
                    "papers] below, and the 'Sources' section must list exactly that "
                    "list. NEVER fabricate authors/years/URLs.\n"
                    "- Do not use Markdown tables.")
        elif kind == "survey":
            sys = (f"Write a RESEARCH SURVEY in {self.output_lang}, Markdown, "
                    "following exactly the structure below (keep the section names unchanged, in the "
                    "correct order):\n"
                    + struct + "\n\n"
"HARD RULES (violating them gets the survey rejected):\n"
                    "- You MUST cite every single paper from the provided findings list at least once using [n] bracket notation.\n"
                    "- The final survey MUST be between 3,000 and 8,000 words.\n"
                    "- This is a literature survey, NOT an experiment — do not "
                    "write measurement-oriented Experiments/Results sections, do not fabricate numbers "
                    "(no % accuracy, no p-value, no metric tables). Any numbers "
                    "present must be NUMBERS FROM THE PAPER already retrieved (with [n]), keeping the "
                    "original wording.\n"
                    "- Section '3. Analysis and Comparison' must show points of agreement and "
                    "contradiction BETWEEN PAPERS, each observation with [n].\n"
                    f"- Citations may only use [n] numbers present in the list of [{len(self.papers)} "
                    "papers] below, and the 'References' section must list exactly that "
                    "list. NEVER fabricate authors/years/URLs.\n"
                    "- Do not use Markdown tables.\n"
                    "- Do not speculate: if the literature does not say, write 'not covered in the literature'.")
        else:
            sys = (f"Write the final RESEARCH REPORT in {self.output_lang}, Markdown, "
                   "following exactly the structure below (keep the section names unchanged, in the "
                   "correct order):\n"
                   + struct + "\n\n"
"HARD RULES (violating them gets the report rejected):\n"
                   "- You MUST cite every single paper from the provided findings list at least once using [n] bracket notation.\n"
                   "- The final report MUST be between 3,000 and 8,000 words.\n"
                   + (f"- Experiments HAVE NOT RUN. The sections below must NOT contain any result "
                      "numbers (no % accuracy, no episode counts, no latency, "
                      "no p-value): '## 4. Experiments' (describe the environment only), "
                      "'## 5. Results' (write exactly one sentence: 'The experiment has not "
                      "run, so there are no metrics yet.'), '## 6. Discussion' and '## 8. Conclusion' (no "
                      "claiming the hypothesis is supported/rejected). NEVER "
                      "make up numbers or draw metric tables.\n"
                      if not ran else
                      "- Only use the exact metrics in the [RESULTS] section below.\n")
                   + ("- There is a figure file `figure.png` generated by the code: the Results section must contain the line "
                      "`![Experiment results](figure.png)`.\n"
                      if r.get("has_figure") else "")
                   + f"- Citations may only use [n] numbers present in the list of [{len(self.papers)} "
                     "papers] below, and the 'References' section must list exactly that "
                     "list. NEVER fabricate authors/years/URLs.\n"
                   "- Do not use Markdown tables. Write metrics as bullets: "
                   "`- nDCG@10: A 68.1 → B 72.3`.\n"
                   "- Do not speculate: if the literature does not say, write 'not covered in the literature'.")
        user = (f"Question: {self.question}\n\n"
                f"[LITERATURE REVIEW]\n{(self.literature or '')[:14000]}\n\n"
                + (f"[ACTUAL DATA]\n{(self.data_text or '')[:4000]}\n\n"
                   if (self.data_text or "").strip() else ""))
        if kind not in ("forecast", "survey"):
            user += (f"[PLAN]\n{(self.proposal or '')[:6000]}\n\n"
                     f"[RUN RESULTS] {'(experiment ran, real metrics)' if ran else '(NOT RUN)'}\n"
                     f"{json.dumps(r.get('metrics') or {}, ensure_ascii=False)}\n\n"
                     f"[ANALYSIS]\n{(self.analysis or '')[:6000]}\n\n")
        user += (f"[VERIFICATION]\n{(self.evidence or '')[:1500]}\n\n"
                 f"[CRITIC]\n{(self.review or '')[:5000]}\n\n"
                 + (f"[IDEAS THAT PASSED THE CRITIC]\n{(self.ideas or '')[:4000]}\n\n"
                    if (self.ideas or "").strip() else "")
                 + (f"[REVIEWER'S REQUIRED FIXES — MUST BE APPLIED]\n"
                    f"{(self.reviewer_feedback or '')[:2000]}\n\n"
                    if (self.reviewer_feedback or "").strip() else "")
                 + f"[RETRIEVED PAPER LIST — cite only within this list]\n{reflist}")
        if getattr(self, "deep_report", False):
            # One 8k-token call truncates mid-section; the deep writer gives each
            # section its own budget and a small prompt (see core/crew_deep.py).
            from . import crew_deep as DEEP
            out = DEEP.write(self)
        else:
            out = self.ask(role, "bao-cao", [
            {"role": "system", "content": sys
             # Abstract shape: one prose paragraph, never a bullet checklist.
             # (harden_report rewrites it when no metrics exist; both paths
             # must agree or the PDF looks like a form.)
             + "\n- The 'Abstract' section is ONE paragraph of 150-220 words in plain "
               "prose: no bullet points, no '- Question: …' prefix, no numbered list. "
               "It states the question, what was reviewed/proposed, and what is (or "
               "is not) concluded."
             + f"\n- Use {self.output_lang} only: NEVER insert CJK "
               "or other foreign characters (including in section names) — any sentence with foreign "
               "characters will be rejected."
             + f"\n- The whole piece uses {self.output_lang} only (except professional terms "
               "and proper names already internationalized like Transformer, F1-score, arXiv ID): "
               "no mixing of other languages; headings and transitions in the report's "
               "language — mixing an English phrase into a Vietnamese piece (or vice "
               "versa) is a formatting error."
             # 2026-10-18: a run titled itself after a paper it never retrieved
             # ("Attention Is All You Need: ..." while the 8 kept papers were
             # Local Linear Attention / Parallax / Lightning Attention). The title
             # is now checked by crew_qc.scan_title_grounding, so warn up front.
             + "\n- The title (# heading) MUST be justified by the RETRIEVED PAPER "
               "LIST below. Name one of those papers, or make it a synthesis title "
               "whose wording comes from them. NEVER name a paper that is not in "
               "that list — a famous work you did not retrieve cannot be the title, "
               "and citing it in the text without it being in the list is fabrication."
             # Skills from python-app/skills/ (GitHub SKILL.md layout). Capped and
             # subordinate to the hard rules above; empty when the folder has none.
             + _skills_prompt_block(only=("paper-writing", "deslop-writing"))},
            {"role": "user", "content": user},
        ], want_tokens=8000)
        out, n_clean = clean_headings(out)
        if n_clean:
            self._log("bao-cao", "Clean headings (drop desc/HTML tags the model inserted)", ok=True,
                      note=f"{n_clean} headings")
        out, warns = harden_report(out, r, self.papers, self.question, kind)
        self.cjk_found = any("FOREIGN CHARACTERS" in w for w in warns)
        # quality warnings (thin/off-topic literature) sit right under the metrics warning
        for w in self.warnings:
            if w not in warns:
                warns.append(w)
        if any("Thin evidence base" in w for w in warns):
            head, _, rest = out.partition("\n\n")
            out = (f"{head}\n\n> ⚠ **THIN EVIDENCE BASE.** "
                   f"{[w for w in warns if 'Thin evidence base' in w][0]}\n\n{rest}")
        for w in warns:
            self._log("bao-cao", "Check report quality", ok=True, note=w[:180])
        self.report = out
        self._write("08_report.md", out)
        if warns:
            self._write("08b_warnings.txt", "\n".join(warns))
        return out

    # ======================= full run (DAG diagram) =======================
    def run(self) -> dict:
        """Run the whole DAG diagram (see core/crew_graph.py). Keeps the old summary
        format so the UI and tests don't have to change."""
        from . import crew_graph as G
        t0 = time.time()
        status = "ok"
        ctx: dict = {}
        try:
            ctx = G.run_graph(self)
        except CrewRejected as e:
            status = "rejected"
            self.error = str(e)
            self._log("gate", f"Rejected at gate: {e}", ok=False,
                      note="artifacts kept; report not finalized")
        except (CrewStopped, B.BudgetExhausted, CrewError) as e:
            status = "stopped" if isinstance(e, CrewStopped) else "error"
            self.error = str(e)
            self._log("ket", f"Stop: {e}", ok=False, note=str(e)[:200])
        except Exception as e:  # noqa: BLE001
            status = "error"
            self.error = f"{e}"
            self._log("ket", "Unexpected error", ok=False, note=traceback.format_exc()[-300:])
        summary = {
            "id": self.run_id, "question": self.question, "ts": self.ts,
            "status": status, "error": self.error,
            "seconds": round(time.time() - t0, 1),
            "calls": self.calls, "tokens": self.tokens,
            "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
            "reasoning_tokens": self.reasoning_tokens,
            "power": self.power, "power_cap": self.power_cap if self.power else 0,
            "budget_mode": getattr(self, "budget_mode", "balanced"),
            "task_kind": self.task_kind, "want_reasoning": self.want_reasoning,
            "warnings": list(self.warnings),
            "verdict": ctx.get("verdict", ""),
            "revise_rounds": ctx.get("revise_rounds", 0),
            "models": self.models_used,
            "papers": len(self.papers),
            "steps": [{"stage": s.stage, "title": s.title, "ok": s.ok, "model": s.model,
                       "seconds": s.seconds, "tokens": s.tokens, "note": s.note,
                       "reasoning": (s.reasoning or "")[:1500],
                       "output": (s.output or "")[:1500]}
                      for s in self.steps],
            "dir": str(self.dir),
            "has_report": bool(self.report),
        }
        self._write("run.json", json.dumps(summary, ensure_ascii=False, indent=2))
        self._write_usage(summary)
        storage.save_crew_run({k: summary[k] for k in
                               ("id", "question", "ts", "status", "error", "seconds",
                                "calls", "tokens", "reasoning_tokens", "power", "models",
                                "papers", "dir", "has_report", "task_kind", "verdict",
                                "revise_rounds", "warnings")})
        self._write_reproduce(summary)
        try:
            from . import crew_lessons as LES
            LES.record_run(self, summary)
        except Exception:
            pass
        return summary

    def _write_reproduce(self, summary: dict) -> None:
        """Reproduction package: anyone holding this run folder + the same question can
        re-run it. Written in code (costs no requests): question, code, run commands,
        environment, measured metrics. This is what separates a "professional report" from a draft.
        """
        try:
            from . import sandbox as _SB
            pkgs = ", ".join(_SB.WSL_PKGS)
        except Exception:
            pkgs = "numpy, scikit-learn, matplotlib, pandas"
        r = self.results or {}
        lines = [
            f"# Reproduce run {self.run_id}",
            "",
            f"Question: {self.question}",
            "",
            "## Re-run the experiment",
            "",
            "```powershell",
            "cd work",
            "python experiment.py",
            "```",
            "",
            "## Required environment",
            "",
            f"- Python 3 (WSL sandbox: dedicated user, no network, timeout {self.timeout_s}s)",
            f"- Pip packages: {pkgs} (see the 'Prepare Sandbox' button on the Crew page)",
            "- Seed: the code contract requires seeding every random function "
            "(`random.seed`/`np.random.seed`)",
            "- Backend used: " + str(r.get("backend") or "(not run)"),
            "",
            "## Metrics measured in this run",
            "",
        ]
        m = r.get("metrics") or {}
        if m:
            lines += [f"- `{k}`: {v}" for k, v in list(m.items())[:12]]
        else:
            lines.append("- (no metrics in this run — see 05_results.json for why)")
        lines += ["",
                  f"## Trace ({len(self.steps)} steps, see run.json for details)",
                  "",
                  f"- Models used: {summary.get('models') or {}}",
                  f"- Total requests: {summary.get('calls')}, tokens: {summary.get('tokens')}",
                  f"- Peer review: {summary.get('verdict') or '?'}",
                  f"- Artifact: 00_question.md, 01_papers.json, 04_experiment.py, "
                  "05_results.json, 08_report.md, run.json",
                  ""]
        try:
            self._write("REPRODUCE.md", "\n".join(lines))
        except Exception:
            pass
