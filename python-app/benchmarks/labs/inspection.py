"""Read-only inspection of a saved development benchmark."""
from __future__ import annotations

from pathlib import Path

from core.crew_bench import aggregate


def inspect_benchmark(root: Path, *, should_stop=None) -> dict:
    """Revalidate a frozen suite and recompute diagnostics from its actual outputs.

    Saved metric fields and aggregate grades are never trusted. Inspection is
    read-only, requires no credentials and does not run an evaluator model.
    """
    from benchmarks.labs import benchmark as B
    from benchmarks.labs.provenance import preflight_run, read_json, safe_path
    if should_stop and should_stop():
        raise InterruptedError("Benchmark inspection stopped")
    root = Path(root).absolute()
    saved = preflight_run(root)
    manifest = saved["manifest"]
    suite, _, _ = B.dataset(root / "inputs")
    cases = {c["id"]: c for c in suite["cases"]}
    recorded = {r["id"]: r for r in saved["cases"]}
    rows = []
    for sid in manifest["case_ids"]:
        if should_stop and should_stop():
            raise InterruptedError("Benchmark inspection stopped")
        row = recorded.get(sid)
        if row is None:
            rows.append({"id": sid, "status": "pending", "completed": None})
            continue
        report = safe_path(root, f"cases/{sid}/benchmark_report.md").read_text(encoding="utf8")
        papers = read_json(root, f"cases/{sid}/benchmark_papers.json")
        receipt = row["execution_receipt"]
        measured = B.evaluate(cases[sid], report, papers, receipt["status"], manifest["track"],
                              attempt_dir=safe_path(root, row["attempt_rel"]))
        measured["completed"] = bool(measured["completed"] and receipt["execution_status"] == "complete")
        citation = measured["citation"]
        # Use the same parsed body (including the preface) as the recomputed score.
        precision_n = citation['precision_denominator']
        recall_n = citation['recall_denominator']
        if not precision_n:
            citation["precision"] = None
        if not recall_n:
            citation["must_cite_recall"] = None
        if not precision_n or not recall_n:
            citation["f1"] = None
        usage = receipt["production_usage"]
        rows.append({"id": sid, **measured, "execution_status": receipt["execution_status"],
                     "calls": usage["requests"], "tokens": usage["actual_tokens"] if usage["usage_complete"] else None,
                     "usage_complete": usage["usage_complete"], "elapsed_seconds": receipt.get("elapsed_seconds")})
    return {"schema": 1, "suite": manifest["suite"], "track": manifest["track"], "variant": manifest["variant"],
            "config": manifest["production_config"], "dataset": manifest["dataset"],
            "generation_sha256": manifest["generation_sha256"],
            "summary": aggregate([r for r in rows if r["status"] != "pending"], selected=len(rows)),
            "cases": rows, "independent_quality": None,
            "scope": "Citation precision/recall use frozen reference labels; they do not measure semantic support. "
                     "Writing quality requires separate blinded review."}
