"""Deep report writer: outline -> section by section -> assembly.

Why this exists: one 8k-token writer call truncates mid-section (every
experiment run showed a truncated "Methodology") and forces ~5k words across
ten sections. Writing each section in its own call gives every section a real
budget, keeps each prompt small enough that `fit_context` never trims it, and
makes truncation local (one section) instead of silent (the whole report).

Cost: ~11 requests (1 outline + 9 sections), ~9k words. On eco that is roughly
half of the 1,000/day budget for one run — the UI says so before starting.
"""
from __future__ import annotations

import json
import re

# (title, target words) — titles MUST match REPORT_SECTIONS so harden_report's
# section matchers keep working.
DEEP_SECTIONS: list[tuple[str, int]] = [
    ("Abstract", 250),
    ("1. Introduction", 900),
    ("2. Related Work", 2200),
    ("3. Methodology", 1800),
    ("4. Experiments", 700),
    ("5. Results", 400),
    ("6. Discussion", 1600),
    ("7. Limitations", 700),
    ("8. Conclusion and Future Work", 700),
    ("References", 0),
]
CODE_SECTIONS = {"5. Results", "References"}
DEFAULT_GOAL = {
    "Abstract": "question, what the literature establishes, what this report does, what is not concluded",
    "1. Introduction": "background, the exact research question, why it matters, contribution",
    "2. Related Work": "structured synthesis: one subsection (###) per retrieved paper, then a comparison of agreements/contradictions",
    "3. Methodology": "a reproducible protocol: data, baselines, metrics, procedure, analysis plan",
    "4. Experiments": "runtime environment and how the experiment would be executed (no results)",
    "5. Results": "left to the pipeline — no metrics yet",
    "6. Discussion": "what the literature implies, where it is silent, what would change the conclusion",
    "7. Limitations": "honest list of weaknesses of the evidence and of the plan",
    "8. Conclusion and Future Work": "direct answer to the question within the evidence, next steps",
    "References": "written by code from the retrieved list",
}


def _paper_index(crew) -> str:
    lines = []
    for i, p in enumerate(crew.papers or [], 1):
        bits = [b for b in ((p.get("venue") or p.get("source") or "").strip(),
                            (p.get("published") or "")[:4]) if b]
        lines.append(f"[{i}] {p.get('title', '').strip()}"
                     + (f" — {', '.join(bits)}" if bits else ""))
    return "\n".join(lines) or "(no papers)"


def _normalize(data: dict | None, crew) -> dict:
    """Force the outline onto DEEP_SECTIONS: order, titles, word budgets, cites."""
    n = len(crew.papers or [])
    by_title = {}
    for s in (data or {}).get("sections") or []:
        if isinstance(s, dict) and s.get("title"):
            by_title[str(s["title"]).strip()] = s
    sections = []
    for title, words in DEEP_SECTIONS:
        s = by_title.get(title) or {}
        cites = [int(c) for c in (s.get("cites") or []) if isinstance(c, int) or str(c).isdigit()]
        sections.append({
            "title": title,
            "goal": str(s.get("goal") or DEFAULT_GOAL.get(title, "")),
            "words": words,
            "cites": [c for c in cites if 1 <= c <= n][:8],
        })
    return {
        "title": str((data or {}).get("title") or crew.question[:120]),
        "thesis": str((data or {}).get("thesis") or ""),
        "sections": sections,
    }


def _outline(crew) -> dict:
    """1 request. Falls back to the static frame if the model returns junk."""
    titles = [t for t, _ in DEEP_SECTIONS]
    total = sum(w for _, w in DEEP_SECTIONS)
    sys = ("Plan a LONG research report. Return JSON only: "
           '{"title": str, "thesis": str, "sections": [{"title": str, "goal": str, '
           '"words": int, "cites": [int]}]}. '
           f"Use EXACTLY these titles, in this order: {titles}. "
           f"Total about {total} words; '5. Results' and 'References' get words=0. "
           f"Every paper [1..{len(crew.papers or [])}] must appear in at least one "
           "section's cites. 'goal' is one line: what that section must establish.")
    user = (f"Question: {crew.question}\n\n[PAPERS]\n{_paper_index(crew)}\n\n"
            f"[LITERATURE NOTES]\n{(crew.literature or '')[:9000]}\n\n"
            f"[PLAN]\n{(crew.proposal or '')[:4000]}")
    try:
        raw = crew.ask("writer", "bao-cao",
                       [{"role": "system", "content": sys},
                        {"role": "user", "content": user}], want_tokens=1400)
        m = re.search(r"\{.*\}", raw or "", re.S)
        data = json.loads(m.group(0)) if m else None
    except Exception:
        data = None
    return _normalize(data if isinstance(data, dict) else None, crew)


def _outline_md(outline: dict) -> str:
    lines = [f"# {outline['title']}", "", f"**Thesis.** {outline['thesis']}", "",
             "| section | words | cites | goal |", "|---|---|---|---|"]
    for s in outline["sections"]:
        lines.append(f"| {s['title']} | {s['words']} | "
                     f"{', '.join(f'[{c}]' for c in s['cites']) or '—'} | {s['goal']} |")
    return "\n".join(lines) + "\n"


def _relevant(crew, sec: dict, k: int = 4) -> str:
    """Excerpts for this section: its cited papers first, then keyword overlap."""
    papers = list(crew.papers or [])
    if not papers:
        return "(no papers)"
    words = set(re.findall(r"[a-z]{4,}", (sec["goal"] + " " + sec["title"]).lower()))
    scored = []
    for i, p in enumerate(papers, 1):
        if i in sec.get("cites", []):
            scored.append((100, i, p))
            continue
        text = f"{p.get('title','')} {p.get('abstract','')}".lower()
        overlap = len(words & set(re.findall(r"[a-z]{4,}", text)))
        scored.append((overlap, i, p))
    scored.sort(key=lambda t: (-t[0], t[1]))
    out = []
    for _, i, p in scored[:k]:
        abstract = str(p.get("abstract") or "")[:700]
        out.append(f"[{i}] {p.get('title','').strip()}\n{abstract}")
    return "\n\n".join(out)


def _section(crew, outline: dict, sec: dict) -> str:
    words = max(200, int(sec["words"]))
    sys = (f"Write ONE section of a long research report, in {crew.output_lang}, Markdown. "
           f"Start with '## {sec['title']}' and nothing before it. "
           f"Target {words} words (±15%). Write this section IN DEPTH — do not summarise "
           "the whole report, do not repeat the abstract. "
           "Cite only [n] from the paper list below; every factual claim needs [n]. "
           "Never invent numbers, authors or years; when the literature is silent write "
           "'not covered in the retrieved literature'.")
    user = (f"Question: {crew.question}\n\n[REPORT THESIS]\n{outline['thesis']}\n\n"
            f"[SECTION GOAL]\n{sec['goal']}\n\n"
            f"[PAPER LIST — cite only these]\n{_paper_index(crew)}\n\n"
            f"[EXCERPTS FOR THIS SECTION]\n{_relevant(crew, sec)}\n\n"
            f"[PLAN]\n{(crew.proposal or '')[:4000]}\n\n"
            f"[EVIDENCE]\n{(crew.evidence or '')[:1500]}\n\n"
            f"[CRITIC]\n{(crew.review or '')[:2500]}")
    want = min(7000, int(words * 1.9) + 400)
    return (crew.ask("writer", "bao-cao",
                     [{"role": "system", "content": sys},
                      {"role": "user", "content": user}], want_tokens=want) or "").strip()


def _references(crew) -> str:
    lines = ["## References", ""]
    for i, p in enumerate(crew.papers or [], 1):
        au = ", ".join(a for a in (p.get("authors") or [])[:3] if a)
        bits = [b for b in ((p.get("venue") or p.get("source") or "").strip(),
                            (p.get("published") or "")[:4]) if b]
        lines.append(f"[{i}] {p.get('title', '').strip()}."
                     + (f" {au}." if au else "")
                     + (f" {', '.join(bits)}." if bits else "")
                     + (f" {p.get('url', '')}" if p.get("url") else ""))
    return "\n".join(lines) + "\n"


def _results(crew) -> str:
    r = crew.results or {}
    metrics = r.get("metrics") or {}
    if r.get("ran") and metrics and not (len(metrics) == 1 and "ERROR" in metrics):
        body = ["Measured metrics (read from the run's stdout):", ""]
        body += [f"- `{k}`: {v}" for k, v in list(metrics.items())[:12]]
        return "## 5. Results\n\n" + "\n".join(body) + "\n"
    return ("## 5. Results\n\n**No experiment metrics yet** — this section is "
            "intentionally left blank: metrics are only recorded when the experiment "
            "actually runs and prints results.\n")


def write(crew) -> str:
    """Outline -> sections -> assembly. Returns the full markdown report."""
    outline = _outline(crew)
    crew._write("08a_outline.md", _outline_md(outline))
    crew._log("bao-cao", "Deep outline", ok=True,
              note=f"{len(outline['sections'])} sections · "
                   f"{sum(s['words'] for s in outline['sections'])} words target")

    parts: list[str] = []
    for idx, sec in enumerate(outline["sections"], 1):
        crew._check_stop()
        title = sec["title"]
        if title == "References":
            parts.append(_references(crew))
            continue
        if title == "5. Results":
            parts.append(_results(crew))
            continue
        txt = _section(crew, outline, sec)
        if not txt.startswith("## "):
            txt = f"## {title}\n\n{txt}"
        crew._write(f"08b_{idx:02d}_section.md", txt)
        words = len(re.findall(r"\w+", txt))
        crew._log("bao-cao", f"Section: {title}", ok=True,
                  note=f"{words} words (target {sec['words']})")
        parts.append(txt)
    return "\n\n".join(parts).strip() + "\n"
