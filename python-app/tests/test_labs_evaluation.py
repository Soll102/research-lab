"""Independent diagnostics cannot be replaced by self-grades or stale saved metrics."""
import copy
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmark_fixtures import BENCH, saved_run
from benchmarks.labs.inspection import inspect_benchmark
from core import crew_article_review as REVIEW, crew_bench as DIAGNOSTICS, crew_protocol as PROTOCOL


def test_self_scores_have_no_effect_on_internal_findings_or_readiness():
    findings = {"verdict": "Revise", "must_fix": ["Correct the source attribution."]}
    for total in (0, 100, float("nan")):
        result = REVIEW.preserving_validator()({**findings, "total": total, "scores": {"honesty": 25}})
        assert result["verdict"] == "Revise" and result["must_fix"] == findings["must_fix"]
        assert "total" not in result and "scores" not in result
    crew = SimpleNamespace(run_experiments=False, task_kind="survey", report="A bounded draft.")
    for total in (0, 100, None):
        state = PROTOCOL.readiness(crew, {"verdict": "Accept", "review": {"total": total, "must_fix": []}}, {"passed": True})
        assert state["state"] == "reviewed_draft" and state["publication_ready"] is False


def test_method_findings_block_ok_without_a_score():
    result = PROTOCOL.method_review({"verdict": "OK", "must_fix": ["Specify the held-out split."]})
    assert result["verdict"] == "REVISE" and result["scored"] is False
    assert PROTOCOL.method_review({"verdict": "OK", "must_fix": []})["verdict"] == "OK"


def test_model_response_repair_never_requests_self_grades(tmp_path, monkeypatch):
    from core import budget, services, storage
    from core.crew import Crew
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(budget, "BUDGET", budget.Budget())
    models = ["test/review-model:free", "test/review-repair:free"]
    for model in models:
        monkeypatch.setitem(budget.FREE_MODELS, model, budget.ModelInfo(model, "Review", 120000, 32768))
    crew = Crew("Compare supplied sources", "test-key", out_dir=tmp_path / "run", workspace_base=tmp_path,
                long_run=True, role_models={"reviewer": models})
    replies = iter(['{"verdict":"Revise","must_fix":["Correct the interpretation."],"section_fixes":"broken"}',
                    '{"verdict":"Accept","must_fix":[],"section_fixes":[]}'])
    calls = []
    def reply(messages, key, model, **kwargs):
        calls.append(messages)
        kwargs["stats"].update(finish="stop", usage={"prompt": 100, "total": 20, "usage_complete": True})
        return next(replies)
    monkeypatch.setattr(services, "chat_complete", reply)
    validate = REVIEW.preserving_validator()
    raw = crew.ask("reviewer", "phan-bien", [{"role": "user", "content": "Review the draft."}],
                   response_validator=validate)
    checked = validate(raw)
    assert len(calls) == 2 and checked["verdict"] == "Revise"
    assert "Correct the interpretation." in checked["must_fix"]
    feedback = calls[1][-1]["content"]
    assert "unscored revision-findings" in feedback and "Do not assign numerical scores" in feedback
    assert "with scores, total" not in feedback


def test_diagnostics_preserve_unknown_and_do_not_treat_bibliography_as_citations():
    unknown = DIAGNOSTICS.measure_run({"review_score": 100, "status": "ok"})
    assert unknown["completed"] is None and unknown["qc_findings"] is None
    assert unknown["tokens"] is None and not unknown["usage_complete"]
    assert unknown["independent_quality"] is None and "score" not in unknown
    report = "# Draft\n\n## Introduction\n\nA comparison [1, 4].\n\n## References\n\n[1] First\n[2] Unused"
    result = DIAGNOSTICS.measure_run({}, report=report, papers=[{"id": "a"}, {"id": "b"}], qc=[])
    assert result["citation"]["cited"] == 1 and result["citation"]["bad_indices"] == [4]
    assert result["citation"]["must_cite_recall"] is None and result["qc_findings"] == 0


def test_inspection_recomputes_metrics_and_receipts_without_writing(tmp_path):
    root = saved_run(tmp_path / "suite")
    saved = BENCH.read(root / "results.json")
    for row in saved["cases"]:
        row["calls"] = 999
        row["tokens"] = 999999
        row["metrics"]["citation"]["must_cite_recall"] = 1
        row["metrics"]["independent_quality"] = {"total": 100}
    BENCH.write(root / "results.json", saved)
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    record = inspect_benchmark(root)
    assert record["summary"]["completed"] == 2
    for row in record["cases"]:
        assert row["citation"]["must_cite_recall"] == 0
        assert row["citation"]["required_cited"] == 0 and row["citation"]["recall_denominator"] == 2
        assert row["calls"] == 1 and row["tokens"] == 160
        assert row["independent_quality"] is None
    assert before == {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_failed_and_pending_cases_remain_in_selected_denominator(tmp_path):
    from benchmarks.labs.provenance import identity_sha256
    root = saved_run(tmp_path / "suite", track="pipeline")
    saved = BENCH.read(root / "results.json")
    row = saved["cases"][0]
    row["metrics"].update(completed=False, execution_status="failed")
    row["execution_receipt"]["execution_status"] = "failed"
    row["execution_receipt_sha256"] = identity_sha256(row["execution_receipt"])
    BENCH.write(root / row["attempt_rel"] / "execution_receipt.json", row["execution_receipt"])
    BENCH.publish(root, saved["manifest"], [row])
    record = inspect_benchmark(root)
    assert record["summary"]["selected"] == 2 and record["summary"]["failed"] == 1
    assert record["summary"]["pending"] == 1 and record["summary"]["completion_rate"] == 0
    assert record["cases"][1] == {"id": "attention-dense", "status": "pending", "completed": None}


def test_changed_manuscript_blocks_benchmark_inspection(tmp_path):
    root = saved_run(tmp_path / "suite")
    (root / "cases/attention-sparse/benchmark_report.md").write_text("Different article", encoding="utf8")
    with pytest.raises(ValueError, match="report changed"):
        inspect_benchmark(root)


def test_cli_inspection_counts_introductory_citations_once_without_writes(tmp_path):
    text = '# Draft\n\nPreface [2].\n\n## 1. Introduction\n\nBody.\n\n## References\n\n[3] Reference.\n'
    root = saved_run(tmp_path / 'suite', report=text)
    before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
    result = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', BENCH.__file__, 'inspect', str(root)],
                            cwd=tmp_path, capture_output=True, text=True, encoding='utf8', timeout=45)
    assert result.returncode == 0, result.stderr
    for row in json.loads(result.stdout)['cases']:
        citation = row['citation']
        assert citation['required_cited'] == citation['precision_denominator'] == 1
        assert citation['must_cite_recall'] == 0.5
        assert citation['precision'] == 1.0
    assert before == {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}


def test_absent_reference_denominators_are_unmeasured(tmp_path):
    root = saved_run(tmp_path / "suite")
    saved = BENCH.read(root / "results.json")
    suite = BENCH.read(root / "inputs/cases.json")
    for case in suite["cases"]:
        case["must_cite"] = []
    BENCH.write(root / "inputs/cases.json", suite)
    saved["manifest"]["dataset"] = BENCH.dataset(root / "inputs")[2]
    BENCH.publish(root, saved["manifest"], saved["cases"])
    record = inspect_benchmark(root)
    assert all(row["citation"]["must_cite_recall"] is None and row["citation"]["f1"] is None
               for row in record["cases"])


def test_incomplete_usage_is_unknown_instead_of_an_allowance(tmp_path):
    from core.run_budget import RunBudget
    from benchmarks.labs.provenance import identity_sha256
    root = saved_run(tmp_path / "suite")
    saved = BENCH.read(root / "results.json")
    row = saved["cases"][0]
    ledger = RunBudget()
    ledger.reserve("uncertain", 100, 100)
    row["production_usage"] = ledger.snapshot()
    row["execution_receipt"]["production_usage"] = ledger.snapshot()
    row["execution_receipt_sha256"] = identity_sha256(row["execution_receipt"])
    BENCH.write(root / row["attempt_rel"] / "execution_receipt.json", row["execution_receipt"])
    BENCH.publish(root, saved["manifest"], saved["cases"])
    actual = inspect_benchmark(root)["cases"][0]
    assert actual["tokens"] is None and actual["calls"] == 1 and not actual["usage_complete"]


def test_stopped_suite_is_unsuccessful_and_does_not_mutate_model_pools(tmp_path, monkeypatch):
    from argparse import Namespace
    from core import budget, storage
    original = copy.deepcopy(budget.ROLE_MODELS)
    monkeypatch.setattr(storage, "get_api_provider", lambda: "custom")
    monkeypatch.setattr(storage, "get_api_key", lambda: "offline-test-key")
    args = Namespace(data=BENCH.DATA, output=tmp_path / "stopped", case=["attention-sparse"], resume=False,
                     track="writing", variant="labs", model="offline-model", judge_model=None,
                     words=3000, requests=80, tokens=250000, step_seconds=180, minutes=20)
    assert BENCH.run(args, should_stop=lambda: True) == 1
    assert budget.ROLE_MODELS == original
    record = inspect_benchmark(args.output)
    assert record["summary"]["pending"] == 1 and record["summary"]["completed"] == 0


def test_inspection_honors_cancellation_before_io(tmp_path):
    with pytest.raises(InterruptedError):
        inspect_benchmark(tmp_path / "missing", should_stop=lambda: True)


def test_same_writer_judge_is_refused_before_credential_access(tmp_path, monkeypatch):
    from argparse import Namespace
    from core import storage
    monkeypatch.setattr(storage, "get_api_key", lambda: pytest.fail("No credential access expected"))
    root = saved_run(tmp_path / "suite")
    model = BENCH.read(root / "manifest.json")["production_config"]["model"]
    monkeypatch.setattr("core.model_policy.require_free_model", lambda _: None)
    args = Namespace(run=root, model=model, calibration=None, step_seconds=180, case=None,
                     judge_requests=30, judge_tokens=250000, judge_minutes=20)
    with pytest.raises(ValueError, match="different model"):
        BENCH.review(args)
