"""Pool comparison for the Labs crew — 5 pools, 1 question, same settings.

Measures what the user asked for: token usage, report quality, error rate,
comparing nemotron-3.5-super-vl against dots-3-note.

Usage:  python experiments/pool_compare/run_compare.py [pool ...]
Writes: experiments/pool_compare/results.json  (one entry per pool)
        experiments/pool_compare/runs/<pool>/   (full artifacts per run)

Fairness: identical question, task_kind=research, budget_mode=eco,
run_experiments=False, deep=False, power=False, max_papers=8. Only the
text-role chains change; code roles stay [north, laguna-s, laguna-xs] in every
pool so the comparison isolates nemotron vs dots.
"""
from __future__ import annotations

import json
import re
import sys
import time
import traceback
from pathlib import Path

APP = Path(__file__).resolve().parents[2]          # python-app/
sys.path.insert(0, str(APP))

from core import budget as B          # noqa: E402
from core import crew as CR           # noqa: E402
from core import crew_qc as QC        # noqa: E402
from core import storage              # noqa: E402

QUESTION = ("Attention Is All You Need: Can Small Models beats Modern LLMs like "
            "claude and gpt? how to make strong small agent that can work in a "
            "laptop with least error and understand user question, context and "
            "know what to do in every situations.")

DOTS = "dots-studio/dots-3-note-preview:free"
XING = "xingchen-agi/xing4.0-29b-a4b:free"
ULTRA = "nvidia/nemotron-3-ultra-550b-a55b:free"
SUPER = "nvidia/nemotron-3.5-super-vl:free"
LIGHT = "nvidia/nemotron-3.5-lightning:free"
NORTH = "cohere/north-mini-code:free"
LAG_S = "poolside/laguna-s-2.1:free"
LAG_XS = "poolside/laguna-xs-2.1:free"

CODE_ROLES = ["coder", "runner"]
TEXT_ROLES = [r for r in B.ROLE_MODELS if r not in CODE_ROLES]
WRITE_ROLES = {"writer", "reporter", "synthesizer", "idea", "polish"}

# 5 combinations. P1/P4 isolate dots, P3 isolates nemotron, P2 is the current
# pool, P5 is the "best of both" hypothesis (nemotron analyses, dots writes).
POOLS = {
    "P1_dots_first": lambda role: [DOTS, XING, ULTRA],
    "P2_nemotron_first": lambda role: [SUPER, DOTS, ULTRA],
    "P3_nemotron_only": lambda role: [SUPER, ULTRA, LIGHT],
    "P4_dots_only": lambda role: [DOTS, XING, NORTH],
    "P5_mixed": lambda role: ([DOTS, SUPER, ULTRA] if role in WRITE_ROLES
                              else [SUPER, DOTS, ULTRA]),
}

SECTIONS = ("abstract", "introduction", "method", "result", "discussion",
            "conclusion", "reference")
KEY_TERMS = ("small model", "laptop", "agent", "attention", "error",
             "claude", "gpt", "context")


def _report_metrics(summary: dict) -> dict:
    """Deterministic quality signals — no extra requests."""
    d = Path(summary.get("dir") or "")
    rep = d / "08_report.md"
    text = rep.read_text(encoding="utf-8") if rep.is_file() else ""
    low = text.lower()
    words = len(re.findall(r"\w+", text))
    sections = [s for s in SECTIONS if s in low]
    cite_all = [int(n) for n in re.findall(r"\[(\d{1,3})\]", text)]
    cites = sorted(set(cite_all))
    ref_lines = len(re.findall(r"^\s*(?:\[\d+\]|\d+\.)\s+\S", text, flags=re.M))
    terms = [t for t in KEY_TERMS if t in low]
    try:
        findings = QC.scan_text(text, base_dir=d) if text else []
    except Exception:
        findings = []
    sev = {"high": 0, "medium": 0, "low": 0}
    for f in findings:
        sev[str(f.get("severity") or "low")] = sev.get(str(f.get("severity") or "low"), 0) + 1
    try:
        cite_findings = QC.scan_citation(text, getattr_crew_papers(summary)) if text else []
    except Exception:
        cite_findings = []
    heads = re.findall(r"^## .+$", text, flags=re.M)
    dup_headings = len(heads) - len(set(heads))
    counts: dict[int, int] = {}
    for n in cite_all:
        counts[n] = counts.get(n, 0) + 1
    cite_focus = (max(counts.values()) / sum(counts.values())) if counts else 0.0
    review = {}
    try:
        rv = json.loads((d / "peer_review.json").read_text(encoding="utf-8"))
        review = {"total": rv.get("total"), "verdict": rv.get("verdict"),
                  **(rv.get("scores") or {})}
    except Exception:
        review = {}
    return {
        "review": review,
        "dup_headings": dup_headings,
        "cite_focus": round(cite_focus, 2),
        "report_chars": len(text),
        "report_words": words,
        "sections": sections,
        "section_score": round(len(sections) / len(SECTIONS), 2),
        "citations": len(cites),
        "reference_lines": ref_lines,
        "terms": terms,
        "term_score": round(len(terms) / len(KEY_TERMS), 2),
        "qc_high": sev.get("high", 0),
        "qc_medium": sev.get("medium", 0),
        "qc_low": sev.get("low", 0),
        "citation_findings": len(cite_findings),
    }


def getattr_crew_papers(summary: dict) -> list:
    """papers.json of the run, if present."""
    d = Path(summary.get("dir") or "")
    p = d / "01_papers.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _quality(m: dict) -> float:
    """Heuristic 0-10, documented and deliberately simple.

    4 * section completeness + 3 * question-term coverage + 2 * citation
    density (8 refs = full marks) + 1 * length fit (4k-20k chars) minus QC
    findings (high .05 / medium .02 / low .005). Report quality is subjective;
    the components are in the table so the score can be audited.
    """
    length_fit = 1.0 if 4_000 <= m["report_chars"] <= 20_000 else 0.0
    q = (4 * m["section_score"] + 3 * m["term_score"]
         + 2 * min(1.0, m["reference_lines"] / 8) + 1 * length_fit)
    q -= 0.05 * m["qc_high"] + 0.02 * m["qc_medium"] + 0.005 * m["qc_low"]
    return round(max(0.0, min(10.0, q)), 2)


def run_pool(name: str, chain, out_root: Path) -> dict:
    key = storage.get_api_key()
    if not key:
        raise SystemExit("no OpenRouter key in storage")

    saved = {r: list(v) for r, v in B.ROLE_MODELS.items()}
    for r in TEXT_ROLES:
        B.ROLE_MODELS[r] = chain(r)
    for r in CODE_ROLES:
        B.ROLE_MODELS[r] = [NORTH, LAG_S, LAG_XS]

    run_dir = out_root / name
    chain_extract = list(chain("extract"))
    t0 = time.time()
    try:
        crew = CR.Crew(QUESTION, key, out_dir=run_dir, task_kind="research",
                       budget_mode="eco", run_experiments=False, max_papers=8,
                       deep=False, power=False, want_reasoning=False)
        summary = crew.run()
    except BaseException as e:  # noqa: BLE001 — one pool must not kill the batch
        summary = {"status": "harness_error", "error": f"{type(e).__name__}: {e}",
                   "traceback": traceback.format_exc()[-1200:], "dir": str(run_dir),
                   "calls": 0, "tokens": 0, "tokens_in": 0, "tokens_out": 0,
                   "reasoning_tokens": 0, "seconds": round(time.time() - t0, 1),
                   "steps": [], "models": {}, "papers": 0, "verdict": ""}
    finally:
        B.ROLE_MODELS.clear()
        B.ROLE_MODELS.update(saved)

    steps = summary.get("steps") or []
    failed = [s for s in steps if not s.get("ok", True)]
    m = _report_metrics(summary)
    m.update({
        "pool": name,
        "status": summary.get("status"),
        "error": summary.get("error") or "",
        "seconds": summary.get("seconds"),
        "calls": summary.get("calls", 0),
        "tokens": summary.get("tokens", 0),
        "tokens_in": summary.get("tokens_in", 0),
        "tokens_out": summary.get("tokens_out", 0),
        "reasoning_tokens": summary.get("reasoning_tokens", 0),
        "tokens_per_call": round((summary.get("tokens") or 0) / max(1, summary.get("calls") or 0), 1),
        "papers": summary.get("papers", 0),
        "verdict": summary.get("verdict") or "",
        "revise_rounds": summary.get("revise_rounds", 0),
        "steps_total": len(steps),
        "steps_failed": len(failed),
        "error_rate": round(len(failed) / max(1, len(steps)), 3),
        "failed_steps": [{"stage": s.get("stage"), "note": (s.get("note") or "")[:160]}
                         for s in failed][:10],
        "models": summary.get("models") or {},
        "dir": summary.get("dir"),
    })
    m["quality_score"] = _quality(m)
    m["chain_text"] = chain_extract
    return m


def main(argv: list[str]) -> int:
    out_root = APP / "experiments" / "pool_compare"
    (out_root / "runs").mkdir(parents=True, exist_ok=True)
    names = [n for n in (argv or POOLS) if n in POOLS]
    results_path = out_root / "results.json"
    results = {}
    if results_path.is_file():
        try:
            results = json.loads(results_path.read_text(encoding="utf-8"))
        except Exception:
            results = {}

    for name in names:
        print(f"\n=== {name} ===", flush=True)
        t0 = time.time()
        m = run_pool(name, POOLS[name], out_root / "runs")
        m["wall_seconds"] = round(time.time() - t0, 1)
        results[name] = m
        results_path.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                                encoding="utf-8")
        print(f"  status={m['status']} calls={m['calls']} tokens={m['tokens']} "
              f"in={m['tokens_in']} out={m['tokens_out']} "
              f"steps_failed={m['steps_failed']}/{m['steps_total']} "
              f"words={m['report_words']} quality={m['quality_score']} "
              f"({m['wall_seconds']}s)", flush=True)

    print("\nDONE ->", results_path, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
