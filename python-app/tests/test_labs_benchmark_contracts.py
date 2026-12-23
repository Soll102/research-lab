"""Offline regressions for provenance-aware article diagnostics and nullable metrics."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmark_fixtures import BENCH, saved_run
from benchmarks.labs.provenance import identity_sha256
from core import crew_article as ARTICLE, crew_editorial as EDIT


CASE = {"kind": "survey", "must_cite": ["dpr"], "relevant": ["dpr"], "concepts": ["passage"],
        "question": "Write an 800-1200 word explainer. Keep a single concise comparison block "
                    "in separate bullets, not a Markdown table."}
PAPERS = [{"id": "dpr", "title": "Synthetic retrieval source",
           "abstract": "Passage retrieval is evaluated separately from answer generation."}]


def example(headings=EDIT.EXPLAINER_HEADINGS, *, second_block=False, table=False):
    blocks = ["# Evaluate the retrieval layer\n"]
    for i, heading in enumerate(headings, 1):
        text = " ".join(f"Protocol step {i}.{j} compares passage coverage on a held-out set." for j in range(1, 21))
        blocks.append(f"## {heading}\n\n{text} [1]")
        if heading == EDIT.EXPLAINER_HEADINGS[1]:
            blocks[-1] += "\n\n- Measure top-k passages [1].\n\n- Measure answer accuracy separately."
            if second_block:
                blocks[-1] += "\n\nThis is a separate comparison.\n\n- Inspect another metric.\n- Repeat trial."
    if table:
        blocks[-1] += "\n\n| metric | label |\n| --- | --- |\n| top-k | passage |"
    blocks.append("## References\n\n[1] Synthetic retrieval source.")
    return "\n\n".join(blocks) + "\n"


def receipt(attempt, report, **changes):
    record = {"editorial_profile": "explainer", "target": 1000,
              "words": ARTICLE.word_count(report), "max_words": 1200,
              "report_sha256": BENCH.digest(report), **changes}
    BENCH.write(attempt / "08c_length_check.json", record)


def test_plain_survey_still_requires_its_full_sections():
    report = example()
    # Four exact headings cannot grant the explainer policy without a native receipt.
    plain = BENCH.evaluate(CASE, report, PAPERS, "draft_written")
    assert plain["article_profile"]["name"] == "default"
    assert "Abstract" in plain["article_validation"]["missing_sections"]
    assert plain["task_validation"]["status"] in {"partial", "passed"}


def test_digest_bound_explainer_has_its_native_sections_and_checks(tmp_path):
    report = example()
    receipt(tmp_path, report)
    measured = BENCH.evaluate(CASE, report, PAPERS, "needs_review", attempt_dir=tmp_path)
    assert measured["article_profile"] == {"name": "explainer", "status": "verified", "max_words": 1200}
    checks = measured["article_validation"]
    assert checks["explainer_length"]["passed"] and not checks["missing_sections"]
    assert not checks["editorial_issues"] and not measured["tooling_issues"]
    task = measured["task_validation"]
    assert task["passed"] is True and task["evaluated"] == 3
    assert {c["kind"] for c in task["requirements"]} == {"word_range", "single_comparison_bullet_block", "no_markdown_table"}
    assert measured["citation"]["f1"] == 1 and measured["independent_quality"] is None


@pytest.mark.parametrize("changes", [
    {"report_sha256": "0" * 64}, {"words": True}, {"target": False},
    {"max_words": 8000}, {"editorial_profile": "arbitrary"},
])
def test_bad_profile_artifact_is_a_tooling_issue_not_model_failure(tmp_path, changes):
    report = example()
    receipt(tmp_path, report, **changes)
    measured = BENCH.evaluate(CASE, report, PAPERS, "draft_written", attempt_dir=tmp_path)
    assert measured["article_profile"]["status"] == "unverified" and measured["tooling_issues"]
    assert measured["article_validation"] is None
    assert measured["completed"] is True and measured["independent_quality"] is None


def test_native_compact_missing_or_reordered_headings_are_not_waived(tmp_path):
    original = EDIT.EXPLAINER_HEADINGS
    report = example((original[1], original[0], *original[2:]))
    receipt(tmp_path, report)
    checked = BENCH.evaluate(CASE, report, PAPERS, "needs_review", attempt_dir=tmp_path)
    assert checked["article_validation"]["editorial_issues"]
    assert checked["article_profile"]["status"] == "verified" and not checked["tooling_issues"]


def test_task_ranges_and_comparison_block_are_independent_from_workflow(tmp_path):
    case = {**CASE, "question": CASE["question"].replace("800-1200", "1150–1200")}
    report = example(second_block=True, table=True)
    receipt(tmp_path, report)
    task = BENCH.evaluate(case, report, PAPERS, "needs_review", attempt_dir=tmp_path)["task_validation"]
    assert task["status"] == "failed" and task["evaluated"] == 3
    # Native and fallback diagnostic prose can differ, but all three defects are visible.
    text = " ".join(task["issues"]).casefold()
    assert all(marker in text for marker in ("1150", "comparison", "table"))


def test_missing_article_and_no_recognized_contract_are_unassessed():
    unknown = {**CASE, "question": "Explain the mechanism.", "concepts": []}
    empty = BENCH.evaluate(unknown, "", [], "error", "pipeline")
    assert empty["completed"] is False and empty["article_validation"] is None
    result = BENCH.evaluate(unknown, "# Draft\n\nA bounded response.", PAPERS, "draft_written")
    assert result["completed"] is True and result["concept_coverage"] is None
    for measured in (empty, result):
        task = measured["task_validation"]
        assert task["evaluated"] == 0 and task["status"] == "unassessed" and task["passed"] is None


def test_no_gold_sources_do_not_create_a_perfect_f1(tmp_path):
    g = {**CASE, "question": "Explain why no ranking is established.",
         "must_cite": [], "relevant": [], "concepts": []}
    report = "# Decision\n\nNo laptop specifications or measurements establish a ranking.\n"
    measured = BENCH.evaluate(g, report, [], "needs_review", "pipeline")
    for citation in (measured["citation"], measured["retrieval"]):
        assert citation["applicable"] is False
        assert citation["precision"] is None and citation["must_cite_recall"] is None and citation["f1"] is None
    bogus = BENCH.evaluate(g, report + "\nUnregistered source [9].", [], "needs_review", "pipeline")
    assert bogus["citation"]["bad_indices"] == [9]
    assert bogus["citation"]["precision"] == 0 and bogus["citation"]["f1"] is None
    eligible = BENCH.evaluate(CASE, example(), PAPERS, "needs_review")
    result = BENCH.aggregate([{"metrics": m} for m in (measured, eligible)], selected=3, citation_selected=2)
    assert result["completion_rate"] == pytest.approx(2 / 3)
    assert result["citation_f1_denominator"] == 2 and result["mean_citation_f1_applicable_cases"] == .5
    only_gap = BENCH.aggregate([{"metrics": measured}])
    assert only_gap["mean_citation_f1_all_cases"] is None and only_gap["citation_f1_denominator"] == 0
    BENCH.publish(tmp_path, {"track": "pipeline", "variant": "labs"},
                  [{"id": "gap", "calls": 0, "metrics": measured}])
    assert "| N/A | N/A | N/A |" in (tmp_path / "REPORT.md").read_text(encoding="utf8")
    rendered = (tmp_path / "REPORT.md").read_text(encoding="utf8")
    assert "Reference issues" in rendered and "not claim support" in rendered
    assert any(line.endswith("| 0 |") for line in rendered.splitlines() if line.startswith("| "))


def test_rescore_reads_only_the_verified_attempt_profile_and_preserves_history(tmp_path):
    from benchmarks.labs.scoring import rescore_run
    root = saved_run(tmp_path / "run", track="pipeline")
    result = BENCH.read(root / "results.json")
    row = result["cases"][0]
    base = root / row["attempt_rel"]
    actual_rel = row["attempt_rel"] + "/attempt-verified"
    # A deceiving neighboring artifact must not override the bound attempt.
    report = example()
    receipt(base, report, max_words=9000)
    actual = root / actual_rel
    receipt(actual, report)
    row["attempt_rel"], row["report_sha256"] = actual_rel, BENCH.digest(report)
    record = row["execution_receipt"]
    record.update(attempt_rel=actual_rel, report_sha256=row["report_sha256"])
    row["execution_receipt_sha256"] = identity_sha256(record)
    snapshot = json.dumps(record, sort_keys=True)
    BENCH.write(actual / "execution_receipt.json", record)
    BENCH.write(base / "benchmark_report.md", report)
    BENCH.write(root / "results.json", result)
    assessed = rescore_run(root)
    measured = assessed["cases"][0]["metrics"]
    assert measured["article_profile"]["status"] == "verified" and measured["completed"]
    assert not measured["article_validation"]["missing_sections"]
    assert measured["task_validation"]["passed"] is None
    assert json.dumps(BENCH.read(actual / "execution_receipt.json"), sort_keys=True) == snapshot
    assert BENCH.read(next((root / "assessments").glob("*/prior_results.json"))) == result


def test_current_native_checks_are_not_double_counted(tmp_path, monkeypatch):
    from core import crew_task_validation as TASK
    report = example()
    receipt(tmp_path, report)
    kinds = ["word_range", "single_comparison_bullet_block", "no_markdown_table"]
    native = {"requirements": [{"kind": kind} for kind in kinds],
              "passed": False, "issues": ["Native issue"]}
    monkeypatch.setattr(TASK, "check", lambda *args: native)
    checked = BENCH.evaluate(CASE, report, PAPERS, "needs_review", attempt_dir=tmp_path)["task_validation"]
    assert checked["evaluated"] == 3 and checked["status"] == "failed"
    assert checked["issues"] == ["Native issue"]


def test_native_inspector_uses_exact_attempt_and_preserves_no_gold(tmp_path):
    """Exercise the Qt inspector entry point without a provider or writes to the run."""
    from copy import deepcopy
    pytest.importorskip("PySide6")
    from benchmarks.labs.pipeline_bench_ui import BenchmarkInspectionWorker

    root = saved_run(tmp_path / "inspect", track="pipeline")
    fixture = BENCH.read(root / "results.json")
    manifest, donor = fixture["manifest"], fixture["cases"][0]
    manifest["case_ids"] = [donor["id"], "missing-evidence"]
    original = example()
    n = 959 - ARTICLE.word_count(original)
    assert n > 0
    article = original.replace("\n## References", ("\n" + " additional" * n + "\n\n## References"), 1)
    assert ARTICLE.word_count(article) == 959
    no_sources = ("# Decide what to test\n\n## What can be concluded\n\nNo data establish a ranking.\n\n"
                  "## What to measure\n\nRun matching trials on the same laptop.\n\n"
                  "## How to decide\n\nUse the observed paired runtimes.\n")
    rows = []
    for sid, report in zip(manifest["case_ids"], (article, no_sources)):
        path = root / f"cases/{sid}"
        rel = f"cases/{sid}/attempt-checked"
        row = deepcopy(donor)
        papers = BENCH.read(root / f"cases/{donor['id']}/benchmark_papers.json") if sid == donor["id"] else []
        row.update(id=sid, attempt_rel=rel, report_sha256=BENCH.digest(report),
                   papers_sha256=BENCH.digest(json.dumps(papers, sort_keys=True, ensure_ascii=False)))
        bound = row["execution_receipt"]
        bound.update(case_id=sid, attempt_rel=rel, report_sha256=row["report_sha256"],
                     papers_sha256=row["papers_sha256"])
        row["execution_receipt_sha256"] = identity_sha256(bound)
        BENCH.write(path / "benchmark_report.md", report)
        BENCH.write(path / "benchmark_papers.json", papers)
        BENCH.write(root / rel / "execution_receipt.json", bound)
        if sid == donor["id"]:
            receipt(path, report, max_words=9000)
            receipt(root / rel, report)
        rows.append(row)
    BENCH.publish(root, manifest, rows)
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    worker = BenchmarkInspectionWorker(root)
    events = []
    worker.done.connect(events.append)
    worker.run()
    assert len(events) == 1 and "error" not in events[0]
    compact, gap = events[0]["benchmark"]["cases"]
    assert compact["words"] == 959 and compact["article_profile"]["status"] == "verified"
    assert not compact["article_validation"]["missing_sections"]
    assert gap["completed"] and gap["citation"]["precision"] is None
    assert gap["citation"]["must_cite_recall"] is None and gap["citation"]["f1"] is None
    assert gap["task_validation"]["passed"] is None
    assert before == {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
