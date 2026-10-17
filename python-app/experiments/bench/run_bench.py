"""Labs benchmark harness.

Usage:
  python experiments/bench/run_bench.py --mock            # offline plumbing check
  python experiments/bench/run_bench.py --live --limit 2  # real runs (costs requests)

Each run is scored 0-100 by core.crew_bench (completed / reviewer / coverage /
citation verification / QC / metrics / length). Results are written to
experiments/bench/results/.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from core import config, storage, crew_bench as BENCH  # noqa: E402
from core import crew_polish as CP  # noqa: E402
from core.crew import Crew  # noqa: E402


def _mock_run(topic: dict) -> dict:
    summary = {"status": "ok", "papers": 8, "review_score": 62, "cited": 6,
               "ran": False, "calls": 18, "tokens": 41000, "dir": ""}
    qc = [{"kind": "unit", "severity": "low", "message": "mock"}]
    audit = {"checked": 8, "verified": 6, "unverified": [], "cited_unverified": []}
    report = "# Mock\n\n" + ("word " * 1800)
    return {"topic": topic["question"], "topic_id": topic["id"],
            "kind": topic["kind"], "mock": True,
            **BENCH.score_run(summary, qc=qc, audit=audit, report=report)}


def _live_run(topic: dict, max_papers: int = 6) -> dict:
    key = storage.get_api_key()
    if not key:
        raise RuntimeError("No OpenRouter API key")
    crew = Crew(topic["question"], key, task_kind=topic["kind"],
                run_experiments=False, max_papers=max_papers,
                budget_mode="balanced", timeout_s=180)
    summary = crew.run()
    run_dir = Path(summary.get("dir") or "")
    report, qc, audit, words, papers = "", [], {}, None, []
    if run_dir.exists():
        try:
            pr = json.loads((run_dir / "peer_review.json").read_text(encoding="utf-8"))
            summary["review_score"] = pr.get("total") or 0
        except Exception:
            summary["review_score"] = 0
        try:
            papers = json.loads((run_dir / "01_papers.json").read_text(encoding="utf-8"))
        except Exception:
            papers = []
        res = CP.run_polish(topic["question"], key, run_dir,
                            task_kind=topic["kind"], crew=crew)
        report = res.get("report") or ""
        words = res.get("words")
        audit = res.get("audit") or {}
        try:
            qc = json.loads(Path(res["qc_path"]).read_text(encoding="utf-8"))
        except Exception:
            qc = []
        summary["review_score"] = summary.get("review_score") or 0
    scored = BENCH.score_run(summary, qc=qc, audit=audit, report=report,
                             words=words, papers=papers)
    return {"topic": topic["question"], "topic_id": topic["id"],
            "kind": topic["kind"], "mock": False,
            "calls": summary.get("calls"), "status": summary.get("status"),
            "run_dir": str(run_dir), **scored}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="offline plumbing check")
    ap.add_argument("--live", action="store_true", help="real runs (costs requests)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--papers", type=int, default=6)
    args = ap.parse_args()

    topics = BENCH.load_topics(HERE / "topics.json")
    if args.limit:
        topics = topics[: args.limit]
    rows = []
    for t in topics:
        print(f"[bench] {t['id']} ...", flush=True)
        try:
            rows.append(_mock_run(t) if not args.live else _live_run(t, args.papers))
        except Exception as e:  # noqa: BLE001
            print(f"  failed: {e}")
            rows.append({"topic": t["question"], "topic_id": t["id"], "score": 0,
                         "components": {}, "error": str(e)})

    agg = BENCH.aggregate(rows)
    out_dir = HERE / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (out_dir / f"bench-{stamp}.json").write_text(
        json.dumps({"aggregate": agg, "rows": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    md = BENCH.to_markdown(rows, agg)
    (out_dir / f"bench-{stamp}.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
