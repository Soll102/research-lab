"""Two-Stage Literature (Idea 2) - Phase 3.

Split the literature into: Taxonomy (classify papers into Core/Context/Methods/Contrast)
+ Deep Reader (deep-read the top Core papers, extract claims/methods/results with numbers).
The Literature Synthesizer then writes according to the taxonomy; Core papers must use numbers
from deep_read instead of shallow abstract summaries.

Cost: +4 requests (1 taxonomy + 3 deep read). Only enabled in premium mode.
"""
from __future__ import annotations

import json
from typing import Any


GROUPS = ("core", "context", "methods", "contrast")

GROUP_BUDGET = {"core": 3, "context": 3, "methods": 4, "contrast": 2}


def classify_papers(
    papers: list[dict],
    question: str,
    crew,
) -> dict[str, Any]:
    """Taxonomy Agent: classify papers into 4 groups. Returns a dict of group → [paper id].

    Safe fallback: dump everything into core (keeps the old behavior — literature written sequentially).
    """
    from . import crew as C
    from . import crew_tools as T

    if not papers:
        return {"groups": {g: [] for g in GROUPS}, "note": "no papers"}
    brief = T.brief_papers(papers, 400, min(16, len(papers)))
    prompt_sys = (
        "You classify research documents into 4 groups. Return JSON only:\n"
        '{"groups": {"core": [<id>], "context": [<id>], '
        '"methods": [<id>], "contrast": [<id>]}, "note": "1 sentence"}\n'
        "- core: DIRECTLY answers the question (at most 3) — must NOT be left empty "
        "when there are high-scoring papers; the most on-topic paper must go into core\n"
        "- context: background (at most 3)\n"
        "- methods: applicable techniques (at most 4)\n"
        "- contrast: comparison/contrast (at most 2)\n"
        "Use exactly the \"id\" field from the list. " + C.JSON_RULES)
    try:
        ans = crew.ask("taxonomy", "tim-paper", [
            {"role": "system", "content": prompt_sys},
            {"role": "user", "content":
                f"Question: {question}\n\nPapers:\n"
                f"{json.dumps(brief, ensure_ascii=False)}"},
        ], want_tokens=2000)
        data = C.extract_json(ans, {}) or {}
        groups = (data.get("groups") or {}) if isinstance(data, dict) else {}
        valid_ids = {str(p.get("id")) for p in papers}
        out: dict[str, list] = {g: [] for g in GROUPS}
        for g in GROUPS:
            for pid in (groups.get(g) or [])[: GROUP_BUDGET[g]]:
                if str(pid) in valid_ids and str(pid) not in sum(out.values(), []):
                    out[g].append(str(pid))
        # Any unassigned paper → dumped into context (no paper is lost)
        assigned = {pid for lst in out.values() for pid in lst}
        for p in papers:
            pid = str(p.get("id"))
            if pid not in assigned and len(out["context"]) < GROUP_BUDGET["context"] + 4:
                out["context"].append(pid)
        return {"groups": out, "note": str(data.get("note", ""))[: 200]}
    except Exception as e:  # noqa: BLE001
        return {"groups": {"core": [str(p.get("id")) for p in papers[:3]],
                           "context": [str(p.get("id")) for p in papers[3:6]],
                           "methods": [str(p.get("id")) for p in papers[6:10]],
                           "contrast": []},
                "note": f"taxonomy fallback: {e}"[: 200]}


DEEP_READER_SYS = (
    "You deep-read 1 research paper. Extract in a STRUCTURED way, keeping figures exactly as "
    "in the original text (no rounding, no unit conversion). Return JSON only:\n"
    '{"claims": [{"text": "...", "confidence": 0.0-1.0}], '
    '"methods": [{"name": "...", "params": "..."}], '
    '"results": [{"metric": "...", "value": "...", "condition": "..."}], '
    '"limitations": ["..."]}\n'
    "When unsure use low confidence, do NOT invent numbers. ")


def deep_read_paper(paper: dict, crew) -> dict[str, Any]:
    """Deep-read 1 paper (abstract + extended fulltext). Fallback: empty claims."""
    from . import crew as C

    content = ((paper.get("extended") or "") + "\n" + (paper.get("abstract") or ""))[: 6000]
    try:
        ans = crew.ask("deep_reader", "tim-paper", [
            {"role": "system", "content": DEEP_READER_SYS + C.JSON_RULES},
            {"role": "user", "content":
                f"Title: {paper.get('title', '')[: 200]}\n\nContent:\n{content}"},
        ], want_tokens=2500)
        data = C.extract_json(ans, {}) or {}
        if not isinstance(data, dict):
            raise ValueError("deep_read JSON has the wrong shape")
        for k in ("claims", "methods", "results", "limitations"):
            if not isinstance(data.get(k), list):
                data[k] = []
        return data
    except Exception as e:  # noqa: BLE001
        return {"claims": [], "methods": [], "results": [],
                "limitations": [f"deep_read fallback: {e}"[: 150]]}


def ensure_core(papers: list[dict], taxonomy: dict, top_n: int = 3) -> dict:
    """Pure-code safety net: the classifying model often leaves CORE empty (seen for real in the
    quantization run: GPTQ/AWQ are clearly core yet the core group = []). In that case take the
    top by overall score into core (and remove them from their old group to avoid duplicates).

    Returns the fixed taxonomy (mutate + return the same object). 0 requests.
    """
    groups = (taxonomy.get("groups") or {}) if isinstance(taxonomy, dict) else {}
    core = list(groups.get("core") or [])
    if core:
        return taxonomy
    ranked = sorted(papers or [], key=lambda p: -int((p or {}).get("score") or 0))
    fill = []
    for p in ranked[: max(1, top_n)]:
        pid = str((p or {}).get("id") or "")
        if pid and pid not in fill:
            fill.append(pid)
    if not fill:
        return taxonomy
    for g in GROUPS:
        if g == "core":
            continue
        groups[g] = [pid for pid in (groups.get(g) or []) if pid not in set(fill)]
    groups["core"] = fill
    taxonomy["groups"] = groups
    note = str(taxonomy.get("note") or "")
    taxonomy["note"] = (note + " [auto-fill core: model left it empty]").strip()
    return taxonomy


def deep_read_core_papers(
    papers: list[dict],
    taxonomy: dict,
    crew,
    top_n: int = 3,
) -> list[dict]:
    """Run the deep reader on the top core papers. Returns a list with paper_id."""
    core_ids = ((taxonomy or {}).get("groups") or {}).get("core") or []
    by_id = {str(p.get("id")): p for p in papers}
    targets = [by_id[pid] for pid in core_ids[:top_n] if pid in by_id]
    if not targets:
        # Fallback: top papers by score
        ranked = sorted(papers, key=lambda p: -int(p.get("score") or 0))
        targets = ranked[:top_n]
    out = []
    for p in targets:
        crew._check_stop()
        reading = deep_read_paper(p, crew)
        reading["paper_id"] = str(p.get("id"))
        reading["title"] = (p.get("title") or "")[: 150]
        out.append(reading)
    return out


def format_taxonomy_report(taxonomy: dict, deep_reads: list[dict]) -> str:
    """Human-readable artifact for the UI: taxonomy + summarized deep reads."""
    lines = ["# Taxonomy & Deep Reading", ""]
    groups = (taxonomy or {}).get("groups") or {}
    for g in GROUPS:
        ids = groups.get(g) or []
        lines.append(f"## {g.upper()} ({len(ids)})")
        for pid in ids:
            lines.append(f"- {pid}")
        lines.append("")
    if deep_reads:
        lines.append("## Deep reads")
        for dr in deep_reads:
            lines.append(f"### {dr.get('title', '')[: 100]}")
            for r in (dr.get("results") or [])[: 5]:
                lines.append(f"- {r.get('metric', '?')}: {r.get('value', '?')} "
                             f"({r.get('condition', '')})")
            for lim in (dr.get("limitations") or [])[: 3]:
                lines.append(f"  - Limitation: {lim}")
            lines.append("")
    return "\n".join(lines)
