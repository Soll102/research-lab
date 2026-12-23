"""Measured run diagnostics, without self-grading."""
from __future__ import annotations

import json
import re
from pathlib import Path


def measure_run(summary: dict, qc: list | None = None, audit: dict | None = None,
                report: str | None = None, papers: list | None = None) -> dict:
    """Report observations. Citation recall needs a benchmark gold set, not all papers."""
    from . import crew_article as ARTICLE, crew_claims as CLAIMS, crew_revision as REV
    s = summary or {}
    citation = None
    if report is not None and papers is not None:
        _, sections = REV.split_sections(report, s.get("task_kind", "paper"))
        body = "\n".join(section["text"] for section in sections
                         if section["title"].casefold() not in {"references", "sources"}) if sections else report
        indices = CLAIMS.citation_indices(re.sub(r"```.*?```|`[^`]+`", "", body, flags=re.S))
        citation = {"registered": len(papers), "cited": len([n for n in indices if 1 <= n <= len(papers)]),
                    "bad_indices": sorted(n for n in indices if not 1 <= n <= len(papers)),
                    "precision": None, "must_cite_recall": None}
    identity = None
    if isinstance(audit, dict):
        checked, verified = audit.get("checked"), audit.get("verified")
        if type(checked) is int and type(verified) is int and 0 <= verified <= checked:
            identity = {"checked": checked, "verified": verified}
    execution = s.get("execution_status")
    usage = s.get("production_usage") or {}
    complete_usage = usage.get("usage_complete") is True
    return {"status": s.get("status", "unknown"), "execution_status": execution,
            "completed": execution == "complete" if execution is not None else None,
            "output_present": bool(report.strip()) if report is not None else None,
            "words": ARTICLE.word_count(report) if report is not None else None,
            "citation": citation, "reference_identity": identity,
            "qc_findings": len(qc) if isinstance(qc, list) else None,
            "calls": usage.get("requests", s.get("calls")),
            "tokens": usage.get("actual_tokens") if complete_usage else None,
            "reported_tokens": s.get("tokens"), "usage_complete": complete_usage,
            "seconds": s.get("seconds"),
            "independent_quality": None,
            "scope": "Descriptive diagnostics; reference identity and length do not establish claim support or writing quality."}


def aggregate(rows: list[dict], selected: int | None = None) -> dict:
    selected = len(rows) if selected is None else selected
    if type(selected) is not int or selected < len(rows):
        raise ValueError("Selected case count must include every recorded case")
    completed = sum(r.get("completed") is True for r in rows)
    failed = sum(r.get("completed") is False for r in rows)
    return {"selected": selected, "recorded": len(rows), "pending": selected - len(rows),
            "completed": completed, "failed": failed,
            "execution_unknown": len(rows) - completed - failed,
            "completion_rate": completed / selected if selected else None}


def to_markdown(rows: list[dict], agg: dict | None = None) -> str:
    lines = ["# Labs measured diagnostics", "",
             "No weighted total or internal reviewer grade is calculated.", ""]
    if agg:
        lines += [f"Selected: {agg['selected']} · completed: {agg['completed']} · "
                  f"failed: {agg['failed']} · pending: {agg['pending']}", ""]
    lines += ["| # | Topic | Status | Words | QC findings | Requests | Tokens |",
              "|---|---|---|---:|---:|---:|---:|"]
    def cell(value):
        return "unknown" if value is None else str(value).replace("|", r"\|").replace("\n", " ")
    for i, r in enumerate(rows, 1):
        values = [i, str(r.get("topic") or "")[:80], r.get("status"), r.get("words"),
                  r.get("qc_findings"), r.get("calls"), r.get("tokens")]
        lines.append("| " + " | ".join(cell(v) for v in values) + " |")
    return "\n".join(lines) + "\n"


def load_topics(path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("topics.json must be a list")
    return [{"id": t.get("id") or f"t{i + 1}", "question": t["question"],
             "kind": t.get("kind") or "paper", "domain": t.get("domain") or "cs"}
            for i, t in enumerate(data) if isinstance(t, dict) and t.get("question")]
