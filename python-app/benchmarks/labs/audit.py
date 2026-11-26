"""Read-only LabsPaperBench artifact audit. No model, Qt, or network imports.

Integrity is not scientific validity. This tool reports missing provenance and
confounded comparisons rather than silently rescoring historical experiments.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

MATCH_FIELDS = ("dataset", "track", "config", "case_ids")
AXES = ("grounding", "coverage", "synthesis", "comparability", "clarity", "limitations")
SCOPE = "Artifact integrity and evaluation coverage only; not semantic quality, novelty, or publication readiness."


def sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def registry_sha(papers) -> str:
    return sha(json.dumps(papers, sort_keys=True, ensure_ascii=False).encode("utf8"))


def audit_run(root: Path) -> dict:
    root = Path(root).resolve()
    findings = []

    def note(severity, code, message, path=None):
        findings.append({"severity": severity, "code": code, "message": message,
                         "path": str(path.relative_to(root)) if path is not None else None})

    def load(path):
        if not path.resolve().is_relative_to(root):
            note("error", "escaped_artifact", "Artifact resolves outside the run folder.", path)
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            note("error", "unreadable_json", f"Cannot read JSON: {exc}", path)
            return None

    result = load(root / "results.json")
    if not isinstance(result, dict) or not isinstance(result.get("manifest"), dict):
        note("error", "invalid_results", "Results need a manifest object.")
        return {"run": str(root), "manifest": {}, "summary": {}, "findings": findings, "scope": SCOPE}
    manifest = result["manifest"]
    if manifest.get("schema") == 2:
        try:
            import sys
            sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
            from benchmarks.labs.provenance import preflight_run
            preflight_run(root)
        except ValueError as exc:
            note("error", "schema2_preflight_failed", str(exc))
    if not isinstance(manifest.get("dataset"), dict):
        note("error", "invalid_dataset_manifest", "Manifest needs frozen input hashes.")
        manifest = {**manifest, "dataset": {}}
    disk_manifest = load(root / "manifest.json")
    if isinstance(disk_manifest, dict):
        for field in (*MATCH_FIELDS, "variant", "code"):
            if disk_manifest.get(field) != manifest.get(field):
                note("error", "manifest_mismatch", f"Saved manifests disagree on {field}.")

    inputs = {}
    for name in ("cases.json", "corpus.json"):
        path = root / "inputs" / name
        inputs[name] = load(path)
        if path.is_file() and sha(path.read_bytes()) != manifest.get("dataset", {}).get(name):
            note("error", "input_hash_mismatch", "Frozen input hash does not match the manifest.", path)
    suite, corpus = inputs["cases.json"], inputs["corpus.json"]
    cases = {}
    if isinstance(suite, dict) and isinstance(suite.get("cases"), list):
        for case in suite["cases"]:
            if isinstance(case, dict) and isinstance(case.get("id"), str):
                if case["id"] in cases:
                    note("error", "duplicate_fixture", f"Duplicate fixture ID: {case['id']}.")
                cases[case["id"]] = case
    else:
        note("error", "invalid_fixture_schema", "Frozen suite needs a cases list.")
    source_list = corpus.get("sources", []) if isinstance(corpus, dict) else []
    if not isinstance(source_list, list):
        note("error", "invalid_corpus_schema", "Frozen corpus needs a sources list.")
        source_list = []
    source_ids = [s.get("id") for s in source_list if isinstance(s, dict)]
    if any(not isinstance(s, str) for s in source_ids):
        note("error", "invalid_source_id", "Corpus source IDs must be strings.")
        source_ids = [s for s in source_ids if isinstance(s, str)]
    sources = {s["id"]: s for s in source_list if isinstance(s, dict) and isinstance(s.get("id"), str)}
    if len(source_ids) != len(set(source_ids)):
        note("error", "duplicate_source", "Frozen corpus has duplicate source IDs.")
    if source_list and all(isinstance(s, dict) and s.get("snapshot_scope") == "official_abstract" for s in source_list):
        note("warning", "abstract_only", "This run cannot establish full-text scientific claim support.")

    rows = result.get("cases", [])
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        note("error", "invalid_rows", "Case results must be a list of objects.")
        rows = []
    expected = manifest.get("case_ids", [])
    if not isinstance(expected, list) or any(not isinstance(s, str) for s in expected):
        note("error", "invalid_case_selection", "Manifest case IDs must be strings.")
        expected = []
    if len(expected) != len(set(expected)):
        note("error", "duplicate_selection", "Manifest repeats a selected case.")
    row_ids = [r.get("id") for r in rows]
    for sid, count in Counter(s for s in row_ids if isinstance(s, str)).items():
        if count > 1:
            note("error", "duplicate_result", f"Case {sid} has {count} scored rows.")
    missing = sorted(set(expected) - {s for s in row_ids if isinstance(s, str)})
    if missing:
        note("warning", "incomplete_suite", "Selected cases have no scored output: " + ", ".join(missing))
    completed = judged = 0
    for row in rows:
        sid = row.get("id")
        if not isinstance(sid, str) or sid not in cases or sid not in expected:
            note("error", "unknown_result", f"Result has an unknown or unselected case ID: {sid!r}.")
            continue
        # Use known fixture IDs, not arbitrary result-supplied paths or attempt_dir.
        if Path(sid).name != sid or sid in (".", "..") or "/" in sid or "\\" in sid or ":" in sid:
            note("error", "unsafe_case_id", "Case ID is not a directory name.")
            continue
        base = root / "cases" / sid
        if not base.resolve().is_relative_to(root):
            note("error", "escaped_case", "Case artifacts escape the run folder.")
            continue
        report_path = base / "benchmark_report.md"
        try:
            if not report_path.resolve().is_relative_to(root):
                raise ValueError("Manuscript resolves outside the run folder")
            report = report_path.read_text(encoding="utf8")
        except (OSError, ValueError) as exc:
            report = None
            note("error", "missing_report", f"{sid}: cannot read manuscript: {exc}", report_path)
        if report is not None and sha(report.encode("utf8")) != row.get("report_sha256"):
            note("error", "report_hash_mismatch", f"{sid}: manuscript changed after scoring.", report_path)
        papers = load(base / "benchmark_papers.json")
        if papers is not None and registry_sha(papers) != row.get("papers_sha256"):
            note("error", "registry_hash_mismatch", f"{sid}: assessed source registry changed.", base / "benchmark_papers.json")
        if isinstance(papers, list):
            for paper in papers:
                if not isinstance(paper, dict) or paper.get("id") not in source_ids:
                    note("error", "unknown_assessed_source", f"{sid}: a reference is outside the frozen corpus.")
                elif "abstract" in paper and paper["abstract"] != sources[paper["id"]].get("abstract"):
                    note("error", "source_text_mismatch", f"{sid}: assessed abstract differs from its frozen corpus source.")
        elif papers is not None:
            note("error", "invalid_registry", f"{sid}: source registry must be a list.")
        metrics = row.get("metrics") or {}
        if not isinstance(metrics, dict):
            note("error", "invalid_metrics", f"{sid}: metrics must be an object.")
            continue
        completed += metrics.get("completed") is True
        if metrics.get("completed") and not report:
            note("error", "empty_completed_output", f"{sid}: completion is recorded without a manuscript.")
        if manifest.get("track") == "pipeline":
            if "execution_status" not in metrics:
                note("warning", "missing_execution_status", f"{sid}: pipeline completion cannot be verified from the scored row.")
            elif metrics.get("completed") and metrics["execution_status"] != "complete":
                note("error", "false_pipeline_completion", f"{sid}: a non-complete DAG is scored as completed.")
        if metrics.get("bad_citation_indices"):
            note("warning", "invalid_citations", f"{sid}: invalid numeric references are present; check the recorded scorer version.")
        assessment = metrics.get("independent_quality")
        if assessment is not None:
            judged += 1
            if not isinstance(assessment, dict):
                note("error", "invalid_assessment", f"{sid}: independent assessment must be an object.")
                continue
            if report is not None and assessment.get("report_sha256") != sha(report.encode("utf8")):
                note("error", "stale_assessment", f"{sid}: independent score belongs to another manuscript.")
            scored_axes = (assessment.get("scores") or {})
            anchors = assessment.get("findings")
            if not isinstance(anchors, list):
                note("error", "invalid_judge_findings", f"{sid}: independent findings must be a list.")
                anchors = []
            anchored_axes = {f.get("axis") for f in anchors if isinstance(f, dict) and isinstance(f.get("axis"), str)}
            if not set(AXES) <= anchored_axes:
                note("warning", "unanchored_axes", f"{sid}: some scored axes have no recorded finding.")
            if not isinstance(scored_axes, dict) or not set(AXES) <= set(scored_axes):
                note("error", "missing_judge_axes", f"{sid}: independent score omits rubric axes.")
            elif any(type(scored_axes[a]) not in (int, float) or not math.isfinite(scored_axes[a])
                     or not 0 <= scored_axes[a] <= 5 for a in AXES):
                note("error", "invalid_judge_scores", f"{sid}: rubric scores must be finite numbers in 0..5.")
            else:
                total = assessment.get("total")
                if type(total) not in (int, float) or not math.isfinite(total) or abs(total - round(sum(scored_axes[a] for a in AXES) / 30 * 100, 2)) > .01:
                    note("error", "judge_total_mismatch", f"{sid}: independent total does not match the rubric scores.")
            if any(f.get("relation") == "supported" and f.get("axis") == "grounding"
                   and f.get("source_id") is None for f in anchors if isinstance(f, dict)):
                note("warning", "unbound_grounding_finding", f"{sid}: a supported grounding finding lacks a source identity; inspect it manually.")
            if not row.get("judge_uses_distinct_model"):
                note("warning", "judge_independence_unverified", f"{sid}: a distinct judging model is not recorded.")
    if judged < len(expected):
        note("warning", "incomplete_judging", f"Only {judged}/{len(expected)} selected cases have model assessments.")
    segments = manifest.get("resume_segments", [])
    if not isinstance(segments, list) or any(not isinstance(s, dict) for s in segments):
        note("error", "invalid_resume_segments", "Resume segments must be a list of objects.")
        segments = []
    versions = [manifest.get("code") or {}] + [s.get("code") or {} for s in segments]
    if not versions[0]:
        note("warning", "missing_code_provenance", "Generation code hashes are absent.")
    if any(v != versions[0] for v in versions[1:]):
        note("warning", "mixed_code_versions", "Resume segments changed code; per-case generation revisions are not recorded.")
    if not manifest.get("benchmark_sha256"):
        note("warning", "missing_harness_hash", "The manifest does not pin the generating benchmark harness.")
    counts = Counter(f["severity"] for f in findings)
    return {"run": str(root), "manifest": manifest,
            "summary": {"selected": len(expected), "recorded": len(rows), "missing": missing,
                        "completed": completed, "judged": judged,
                        "errors": counts["error"], "warnings": counts["warning"]},
            "findings": findings, "scope": SCOPE}


def audit_pair(left: dict, right: dict) -> dict:
    a, b = left["manifest"], right["manifest"]
    findings = []
    for field in MATCH_FIELDS:
        if a.get(field) != b.get(field):
            findings.append({"severity": "error", "code": "unmatched_configuration", "message": f"Different {field}."})
    if a.get("variant") == b.get("variant"):
        findings.append({"severity": "warning", "code": "same_variant", "message": "Both runs record the same drafting variant."})
    code_a, code_b = a.get("code") or {}, b.get("code") or {}
    changed = sorted(k for k in set(code_a) | set(code_b) if code_a.get(k) != code_b.get(k))
    if changed:
        findings.append({"severity": "warning", "code": "code_confound", "message": "Generation code differs: " + ", ".join(changed)})
    provenance_complete = bool(code_a and code_b and a.get("benchmark_sha256") and b.get("benchmark_sha256"))
    if not provenance_complete or a.get("benchmark_sha256") != b.get("benchmark_sha256"):
        findings.append({"severity": "warning", "code": "harness_equivalence_unverified", "message": "Identical generating harness revisions are not established."})
    mixed = any(f["code"] == "mixed_code_versions" for r in (left, right) for f in r["findings"])
    complete = all(r["summary"].get("selected", 0) > 0 and r["summary"].get("recorded") == r["summary"].get("selected") and
                   not r["summary"].get("missing") and r["summary"].get("errors") == 0 for r in (left, right))
    return {"left": left["run"], "right": right["run"], "changed_code_files": changed,
            "controlled_ablation_verified": bool(complete and provenance_complete and not mixed and not changed and not findings),
            "findings": findings, "scope": "Even a controlled ablation does not establish a scientific quality gain."}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+", help="One run, or two runs for a matched-pair audit")
    parser.add_argument("--output", type=Path, help="New JSON audit file; existing files are never replaced")
    args = parser.parse_args(argv)
    if len(args.runs) > 2:
        parser.error("Provide one or two run folders")
    reports = [audit_run(root) for root in args.runs]
    result = {"schema": 1, "runs": reports, "scope": SCOPE}
    if len(reports) == 2:
        result["comparison"] = audit_pair(*reports)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf8") as target:
            target.write(text)
        print(json.dumps({"output": str(args.output), "runs": [r["summary"] for r in reports],
                          "comparison": result.get("comparison"), "scope": SCOPE}, indent=2))
    else:
        print(text, end="")
    errors = any(f["severity"] == "error" for report in reports for f in report["findings"])
    errors |= any(f["severity"] == "error" for f in result.get("comparison", {}).get("findings", []))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
