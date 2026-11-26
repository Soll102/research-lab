"""Offline provenance audits must not rewrite results or manufacture quality."""
import importlib.util
import json
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("labs_artifact_audit", APP / "benchmarks/labs/audit.py")
AUDIT = importlib.util.module_from_spec(spec)
spec.loader.exec_module(AUDIT)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf8")


def fixture(root, variant="labs", code="revision-a"):
    suite = {"cases": [{"id": "example"}]}
    corpus = {"sources": [{"id": "source-a", "snapshot_scope": "official_abstract"}]}
    save(root / "inputs/cases.json", suite)
    save(root / "inputs/corpus.json", corpus)
    manifest = {"track": "writing", "variant": variant, "case_ids": ["example"],
                "config": {"model": "writer"}, "code": {"crew_deep.py": code},
                "benchmark_sha256": "harness-a",
                "dataset": {name: AUDIT.sha((root / "inputs" / name).read_bytes())
                            for name in ("cases.json", "corpus.json")}}
    papers = [{"id": "source-a"}]
    report = "# Draft\n\nA measured statement [1].\n"
    row = {"id": "example", "metrics": {"completed": True, "independent_quality": None},
           "report_sha256": AUDIT.sha(report.encode("utf8")), "papers_sha256": AUDIT.registry_sha(papers)}
    save(root / "manifest.json", manifest)
    save(root / "results.json", {"manifest": manifest, "cases": [row]})
    save(root / "cases/example/benchmark_papers.json", papers)
    (root / "cases/example/benchmark_report.md").write_text(report, encoding="utf8")
    return manifest, row


def codes(report):
    return {f["code"] for f in report["findings"]}


def test_valid_artifacts_are_read_only_and_do_not_imply_scientific_quality(tmp_path):
    fixture(tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    report = AUDIT.audit_run(tmp_path)
    assert report["summary"]["errors"] == 0
    assert {"abstract_only", "incomplete_judging"} <= codes(report)
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


@pytest.mark.parametrize("target,expected", [("report", "report_hash_mismatch"),
                                            ("papers", "registry_hash_mismatch"),
                                            ("inputs", "input_hash_mismatch")])
def test_changed_artifacts_are_detected(tmp_path, target, expected):
    fixture(tmp_path)
    if target == "report":
        (tmp_path / "cases/example/benchmark_report.md").write_text("Edited", encoding="utf8")
    elif target == "papers":
        save(tmp_path / "cases/example/benchmark_papers.json", [])
    else:
        save(tmp_path / "inputs/cases.json", {"cases": [{"id": "example", "changed": True}]})
    assert expected in codes(AUDIT.audit_run(tmp_path))


def test_duplicate_and_missing_cases_remain_visible(tmp_path):
    manifest, row = fixture(tmp_path)
    manifest["case_ids"].append("missing")
    save(tmp_path / "manifest.json", manifest)
    save(tmp_path / "results.json", {"manifest": manifest, "cases": [row, row]})
    report = AUDIT.audit_run(tmp_path)
    assert {"duplicate_result", "incomplete_suite"} <= codes(report)
    assert report["summary"]["missing"] == ["missing"]


def test_pipeline_status_and_judge_binding_are_audited_separately(tmp_path):
    manifest, row = fixture(tmp_path)
    manifest["track"] = "pipeline"
    row["metrics"].update(execution_status="error", independent_quality={
        "report_sha256": "stale", "total": 100, "scores": {a: 5 for a in AUDIT.AXES}, "findings": [
            {"axis": "grounding", "relation": "supported", "source_id": None}]})
    save(tmp_path / "manifest.json", manifest)
    save(tmp_path / "results.json", {"manifest": manifest, "cases": [row]})
    assert {"false_pipeline_completion", "stale_assessment", "unanchored_axes",
            "unbound_grounding_finding", "judge_independence_unverified"} <= codes(AUDIT.audit_run(tmp_path))


def test_code_changes_break_controlled_ablation_verification(tmp_path):
    fixture(tmp_path / "a")
    fixture(tmp_path / "b", variant="single-pass", code="revision-b")
    pair = AUDIT.audit_pair(AUDIT.audit_run(tmp_path / "a"), AUDIT.audit_run(tmp_path / "b"))
    assert "code_confound" in codes(pair)
    assert pair["changed_code_files"] == ["crew_deep.py"]
    assert not pair["controlled_ablation_verified"]


def test_matching_code_is_not_enough_if_harness_is_unpinned(tmp_path):
    fixture(tmp_path / "a")
    manifest, row = fixture(tmp_path / "b", variant="single-pass")
    manifest.pop("benchmark_sha256")
    save(tmp_path / "b/manifest.json", manifest)
    save(tmp_path / "b/results.json", {"manifest": manifest, "cases": [row]})
    pair = AUDIT.audit_pair(AUDIT.audit_run(tmp_path / "a"), AUDIT.audit_run(tmp_path / "b"))
    assert "harness_equivalence_unverified" in codes(pair)
    assert not pair["controlled_ablation_verified"]


def test_matched_artifacts_verify_design_not_quality(tmp_path):
    fixture(tmp_path / "a")
    fixture(tmp_path / "b", variant="single-pass")
    pair = AUDIT.audit_pair(AUDIT.audit_run(tmp_path / "a"), AUDIT.audit_run(tmp_path / "b"))
    assert pair["controlled_ablation_verified"]
    assert "quality gain" in pair["scope"]


def test_resume_code_drift_is_not_hidden(tmp_path):
    manifest, row = fixture(tmp_path)
    manifest["resume_segments"] = [{"code": {"crew_deep.py": "revision-b"}}]
    save(tmp_path / "manifest.json", manifest)
    save(tmp_path / "results.json", {"manifest": manifest, "cases": [row]})
    assert "mixed_code_versions" in codes(AUDIT.audit_run(tmp_path))


def test_audit_cli_never_overwrites_existing_output(tmp_path, capsys):
    fixture(tmp_path / "run")
    output = tmp_path / "audit.json"
    assert AUDIT.main([str(tmp_path / "run"), "--output", str(output)]) == 0
    original = output.read_bytes()
    with pytest.raises(FileExistsError):
        AUDIT.main([str(tmp_path / "run"), "--output", str(output)])
    assert output.read_bytes() == original


def test_missing_result_is_a_structured_failure(tmp_path):
    report = AUDIT.audit_run(tmp_path)
    assert {"unreadable_json", "invalid_results"} <= codes(report)


@pytest.mark.parametrize("score,total", [(True, 100), (float("nan"), 100), (5, 99)])
def test_saved_judge_arithmetic_is_validated(tmp_path, score, total):
    manifest, row = fixture(tmp_path)
    row["metrics"]["independent_quality"] = {"report_sha256": row["report_sha256"],
        "scores": {a: score for a in AUDIT.AXES}, "total": total, "findings": []}
    save(tmp_path / "results.json", {"manifest": manifest, "cases": [row]})
    assert {"invalid_judge_scores", "judge_total_mismatch"} & codes(AUDIT.audit_run(tmp_path))


def test_corpus_identity_does_not_certify_modified_source_text(tmp_path):
    manifest, row = fixture(tmp_path)
    papers = [{"id": "source-a", "abstract": "New unsupported contents"}]
    row["papers_sha256"] = AUDIT.registry_sha(papers)
    save(tmp_path / "cases/example/benchmark_papers.json", papers)
    save(tmp_path / "results.json", {"manifest": manifest, "cases": [row]})
    assert "source_text_mismatch" in codes(AUDIT.audit_run(tmp_path))
