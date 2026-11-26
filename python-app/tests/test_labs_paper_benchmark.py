"""Benchmark failure accounting, source identity, blind comparison and judge validation."""
import importlib.util
import json
from pathlib import Path
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
spec = importlib.util.spec_from_file_location("labs_paper_benchmark", APP / "benchmarks/labs/benchmark.py")
BENCH = importlib.util.module_from_spec(spec)
spec.loader.exec_module(BENCH)


def full_findings(finding):
    source = finding.get('source_id') is not None
    primary = {'kind': 'source_claim' if source else 'editorial', 'message': 'Specific finding.',
               **({'relation': 'supported'} if source else {}), **finding}
    return [primary] + [{'axis': axis, 'kind': 'editorial', 'excerpt': 'Actual manuscript',
                         'message': 'Presentation finding.'} for axis in BENCH.AXES if axis != primary['axis']]


def test_dataset_has_paired_materials_and_real_source_snapshots():
    suite, sources, hashes = BENCH.dataset()
    assert len(suite["cases"]) == 10 and len(sources) == 8 and len(hashes) == 2
    cases = {c["id"]: c for c in suite["cases"]}
    for topic in ("attention", "retrieval", "peft", "quantization"):
        a, b = cases[topic + "-sparse"], cases[topic + "-dense"]
        assert a["question"] == b["question"] and a["materials"] != b["materials"]
        assert a["must_cite"] == b["must_cite"]


def test_retrieval_penalizes_distractors_and_missing_required_sources():
    metric = BENCH.citation_scores(["a", "distractor"], ["a", "b"], ["a", "b"])
    assert metric["precision"] == metric["must_cite_recall"] == metric["f1"] == .5


def test_reference_list_alone_cannot_earn_citation_recall():
    case = {"kind": "survey", "must_cite": ["a"], "relevant": ["a"], "concepts": ["attention"]}
    report = "# Report\n\n## 1. Introduction\n\nAttention discussed.\n\n## References\n\n[1] A."
    metrics = BENCH.evaluate(case, report, [{"id": "a", "title": "A"}], "draft_written")
    assert metrics["citation"]["must_cite_recall"] == 0
    assert metrics["independent_quality"] is None


def test_grouped_citations_are_counted_but_code_arrays_are_not():
    assert BENCH.citation_indices("Sources [1, 2, 3]. `items=[99]`\n```python\nx=[100]\n```") == {1, 2, 3}


def test_judge_resolves_literal_bank_references_and_rejects_wrong_source():
    sources = {"a": {"abstract": "Exact attention reduces transfers."}}
    report = "# Paper\n\nExact attention reduces transfers [1]."
    bank = BENCH.evidence_bank(report, sources)
    raw = {"scores": {a: 3 for a in BENCH.AXES}, "findings": full_findings({"axis": "grounding",
           "excerpt_ref": "D2", "source_id": "a", "source_ref": "S1", "relation": "supported"})}
    for finding in raw['findings'][1:]:
        finding['excerpt'] = report
    result = BENCH.judge_result(json.dumps(raw), report, sources, bank)
    assert result["findings"][0]["excerpt"] == "Exact attention reduces transfers [1]."
    assert result["findings"][0]["source_quote"] == sources["a"]["abstract"]
    raw["findings"][0]["source_id"] = "other"
    with pytest.raises(ValueError, match="different source"):
        BENCH.judge_result(json.dumps(raw), report, sources, bank)


def test_unmatched_bank_reference_cannot_turn_into_an_accepted_judgment():
    report = "Short manuscript"
    bank = BENCH.evidence_bank(report, {})
    raw = {"scores": {a: 5 for a in BENCH.AXES}, "findings": full_findings({"axis": "clarity", "excerpt_ref": "D99"})}
    with pytest.raises(ValueError, match="Unknown or stale"):
        BENCH.judge_result(json.dumps(raw), report, {}, bank)


def test_failed_outputs_stay_in_the_aggregate_denominator():
    def row(complete):
        return {"metrics": {"completed": complete, "citation": {"f1": 1}, "independent_quality": None}}
    result = BENCH.aggregate([row(True), row(False)])
    assert result["cases"] == 2 and result["failed"] == 1
    assert result["mean_citation_f1_all_cases"] == .5 and result["mean_judge_score"] is None


@pytest.mark.parametrize("score", [True, float("nan"), float("inf"), 6, -1])
def test_judge_rejects_invalid_scores(score):
    raw = json.dumps({"scores": {a: score for a in BENCH.AXES}, "findings": []})
    with pytest.raises(ValueError):
        BENCH.judge_result(raw, "A manuscript", {})


def test_judge_rejects_invented_manuscript_and_source_quotes():
    def raw(excerpt, quote):
        return json.dumps({"scores": {a: 3 for a in BENCH.AXES}, "findings": full_findings({
            "axis": "grounding", "excerpt": excerpt, "source_id": "a", "source_quote": quote})})
    sources = {"a": {"abstract": "Source says exact attention."}}
    with pytest.raises(ValueError):
        BENCH.judge_result(raw("Not in manuscript", "Source says exact attention."), "Actual manuscript", sources)
    with pytest.raises(ValueError):
        BENCH.judge_result(raw("Actual manuscript", "Invented source text"), "Actual manuscript", sources)
    good = BENCH.judge_result(raw("Actual manuscript", "Source says exact attention."), "Actual manuscript", sources)
    assert good["total"] == 60 and good["report_sha256"] == BENCH.digest("Actual manuscript")


def test_unknown_gold_ids_fail_dataset_validation(tmp_path):
    suite, sources, _ = BENCH.dataset()
    suite["cases"][0]["must_cite"] = ["nonexistent"]
    BENCH.write(tmp_path / "cases.json", suite)
    BENCH.write(tmp_path / "corpus.json", {"sources": list(sources.values())})
    with pytest.raises(ValueError, match="Unknown"):
        BENCH.dataset(tmp_path)


def test_comparison_refuses_different_models(tmp_path):
    from benchmark_fixtures import saved_run
    from benchmarks.labs.provenance import identity_sha256
    a, b = saved_run(tmp_path / 'a'), saved_run(tmp_path / 'b')
    result = BENCH.read(b / 'results.json')
    manifest = result['manifest']
    manifest['production_config']['model'] = 'different/catalog:free'
    manifest['generation']['production_config']['model'] = 'different/catalog:free'
    manifest['generation_sha256'] = identity_sha256(manifest['generation'])
    for row in result['cases']:
        row['generation_sha256'] = manifest['generation_sha256']
        row['execution_receipt']['generation_sha256'] = manifest['generation_sha256']
        row['execution_receipt_sha256'] = identity_sha256(row['execution_receipt'])
        BENCH.write(b / row['attempt_rel'] / 'execution_receipt.json', row['execution_receipt'])
    BENCH.write(b / 'manifest.json', manifest)
    BENCH.write(b / 'results.json', result)
    with pytest.raises(ValueError, match="config"):
        BENCH.compare(a, b, tmp_path / "comparison")


def test_comparison_never_overwrites_human_decisions(tmp_path):
    decisions = tmp_path / "review/decisions.json"
    BENCH.write(decisions, {"decision": "A"})
    with pytest.raises(ValueError, match="human decisions"):
        BENCH.compare(tmp_path / "a", tmp_path / "b", tmp_path)
    assert BENCH.read(decisions)["decision"] == "A"
