"""Benchmark scoring for Labs runs (AutoResearchClaw ARC-Bench equivalent, smaller).

Pure code: turns a finished run (summary + QC result + citation audit + report)
into a 0-100 score with transparent components, so quality changes are measurable
across topics and across code versions.
"""
from __future__ import annotations

import json
from pathlib import Path

WEIGHTS = {
    "completed": 15,      # run finished with status ok
    "reviewer": 30,       # reviewer score (0-100) scaled
    "coverage": 15,       # cited / kept papers
    "verified": 15,       # citation audit verified / checked
    "qc_clean": 10,       # deterministic QC findings
    "metrics": 10,        # real experiment numbers present
    "length": 5,          # report length inside the target window
}


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def score_run(summary: dict, qc: list | None = None, audit: dict | None = None,
              report: str = "", words: int | None = None,
              papers: list | None = None) -> dict:
    """Score one run. Missing inputs simply contribute 0 to their component."""
    s = summary or {}
    comp: dict[str, float] = {}
    comp["completed"] = WEIGHTS["completed"] if s.get("status") == "ok" else 0.0

    try:
        rev = float(s.get("review_score") or 0)
    except Exception:
        rev = 0.0
    comp["reviewer"] = WEIGHTS["reviewer"] * _clamp(rev / 100.0)

    kept = int(s.get("papers") or 0)
    cited = int((s.get("cited") or 0)) if s.get("cited") is not None else 0
    if not cited and kept and papers:
        try:
            from .crew import coverage_gaps
            cited = len((coverage_gaps(report, papers).get("cited") or []))
        except Exception:
            cited = 0
    comp["coverage"] = WEIGHTS["coverage"] * _clamp(cited / kept) if kept else 0.0

    checked = int((audit or {}).get("checked") or 0)
    verified = int((audit or {}).get("verified") or 0)
    comp["verified"] = WEIGHTS["verified"] * _clamp(verified / checked) if checked else 0.0

    n_findings = len(qc or [])
    # None means QC was never supplied, not that a scan found no defects.
    comp["qc_clean"] = 0.0 if qc is None else (
        WEIGHTS["qc_clean"] if n_findings == 0 else
        max(0.0, WEIGHTS["qc_clean"] - 2.0 * n_findings))

    comp["metrics"] = WEIGHTS["metrics"] if (s.get("ran") or s.get("has_metrics")) else 0.0

    w = words if words is not None else len((report or "").split())
    comp["length"] = WEIGHTS["length"] if 2500 <= w <= 9000 else 0.0

    total = round(sum(comp.values()), 1)
    return {"score": total, "components": {k: round(v, 1) for k, v in comp.items()},
            "max": sum(WEIGHTS.values()), "words": w}


def aggregate(rows: list[dict]) -> dict:
    rows = [r for r in rows if isinstance(r, dict) and "score" in r]
    if not rows:
        return {"n": 0, "mean": 0.0, "min": 0.0, "max": 0.0}
    scores = [float(r["score"]) for r in rows]
    return {"n": len(scores), "mean": round(sum(scores) / len(scores), 1),
            "min": round(min(scores), 1), "max": round(max(scores), 1)}


def to_markdown(rows: list[dict], agg: dict | None = None) -> str:
    lines = ["# Labs benchmark report", ""]
    if agg:
        lines += [f"**Runs:** {agg['n']} · **mean {agg['mean']}** · "
                  f"min {agg['min']} · max {agg['max']} (scale 0–100)", ""]
    lines += ["| # | Topic | Score | Completed | Reviewer | Coverage | Verified | QC | Metrics | Words |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        c = r.get("components") or {}
        lines.append(f"| {i} | {str(r.get('topic') or '')[:60]} | **{r.get('score')}** | "
                     f"{c.get('completed', 0)} | {c.get('reviewer', 0)} | "
                     f"{c.get('coverage', 0)} | {c.get('verified', 0)} | "
                     f"{c.get('qc_clean', 0)} | {c.get('metrics', 0)} | {r.get('words', 0)} |")
    return "\n".join(lines) + "\n"


def load_topics(path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("topics.json must be a list")
    out = []
    for t in data:
        if isinstance(t, dict) and t.get("question"):
            out.append({"id": t.get("id") or f"t{len(out) + 1}",
                        "question": t["question"],
                        "kind": t.get("kind") or "paper",
                        "domain": t.get("domain") or "cs"})
    return out
