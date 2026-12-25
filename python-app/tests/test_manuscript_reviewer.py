"""R2: AI Research Reviewer tests — local checks, unit mismatch, staleness, human decisions and export."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.manuscript_reviewer import (
    apply_manuscript_staleness,
    check_locally,
    export_review_report,
    load_human_decisions,
    load_manuscript_and_sources,
    record_human_decision,
)
from core.research_project import sha


def test_review_identity_includes_version_sources_and_relative_path(tmp_path):
    (tmp_path / "a.md").write_text("The result was 20% [1].")
    (tmp_path / "source.txt").write_text("Trial one\n20%")
    text, digest, sources = load_manuscript_and_sources(tmp_path, "a.md", ["source.txt"])
    report = check_locally(text, sources, manuscript_path="a.md", version_id="v1")
    assert report["findings"][0]["source_quotes"][0]["line"] == 2
    decision = record_human_decision(
        tmp_path, manuscript_sha256=digest, finding_id="L001", reviewer="reviewer",
        decision="confirm", review_id=report["review_id"])
    assert decision in json.loads(export_review_report(report, [decision], fmt="json"))["human_decisions"]
    for path, version, refs in [("b.md", "v1", sources), ("a.md", "v2", sources), ("a.md", "v1", ())]:
        other = check_locally(text, refs, manuscript_path=path, version_id=version)
        assert not json.loads(export_review_report(other, [decision], fmt="json"))["human_decisions"]


def test_conflicting_units_across_cited_sources_are_not_silently_supported(tmp_path):
    (tmp_path / "a.md").write_text("The result was 20 ms [1, 2].")
    (tmp_path / "one.txt").write_text("20 ms")
    (tmp_path / "two.txt").write_text("20 s")
    text, _, sources = load_manuscript_and_sources(tmp_path, "a.md", ["one.txt", "two.txt"])
    finding = check_locally(text, sources)["findings"][0]
    assert finding["status"] == "uncertain"
    assert finding["source_ids"] == ["S1", "S2"]


def test_local_review_detects_unit_mismatch_and_out_of_range_citation(tmp_path):
    (tmp_path / "source1.csv").write_text(
        "trial,metric,value\ntrial-1,latency,14.2 ms\n",
        encoding="utf-8",
    )
    (tmp_path / "draft.md").write_text(
        "# Evaluation\n\n"
        "The baseline latency measured 14.2 s under load [1].\n"
        "A second claim cites a missing reference [9].\n"
        "The verified latency was 14.2 ms in the controlled run [1].\n",
        encoding="utf-8",
    )

    text, ms_sha, sources = load_manuscript_and_sources(tmp_path, "draft.md", ["source1.csv"])
    report = check_locally(text, sources)

    assert report["mode"] == "local_check"
    assert report["manuscript_sha256"] == ms_sha
    assert report["limitations"] == []

    by_cat = {f["category"]: f for f in report["findings"]}
    assert "unit_mismatch" in by_cat
    assert by_cat["unit_mismatch"]["status"] == "contradicted"
    assert by_cat["unit_mismatch"]["severity"] == "high"
    assert by_cat["unit_mismatch"]["source_quotes"][0]["matched_unit"] == "ms"
    assert by_cat["unit_mismatch"]["source_quotes"][0]["expected_unit"] == "s"

    assert "citation_out_of_range" in by_cat
    assert by_cat["citation_out_of_range"]["status"] == "missing_source"
    assert by_cat["citation_out_of_range"]["severity"] == "high"

    assert "measurement_verified" in by_cat
    assert by_cat["measurement_verified"]["status"] == "supported"


def test_local_review_without_sources_reports_limitations_and_keeps_working():
    draft = (
        "# Draft\n\n"
        "Observed throughput reached 42.5 ms in trial one [1].\n"
        "This sentence states a qualitative claim without citations.\n"
    )
    report = check_locally(draft, ())
    assert len(report["limitations"]) == 1
    assert "No sources were attached" in report["limitations"][0]
    assert report["summary"]["counts"]["missing_source"] >= 1
    assert report["summary"]["issues_count"] == 0
    assert any(row["category"] == "evidence_needed" for row in report["findings"])
    assert all(row["category"] != "citation_out_of_range" for row in report["findings"])


def test_manuscript_edit_invalidates_prior_review_and_separates_human_decisions(tmp_path):
    (tmp_path / "src.txt").write_text("Measured latency: 18.5 ms\n", encoding="utf-8")
    (tmp_path / "paper.md").write_text(
        "# Results\n\nObserved latency was 18.5 s in our test [1].\n",
        encoding="utf-8",
    )
    text, ms_sha, sources = load_manuscript_and_sources(tmp_path, "paper.md", ["src.txt"])
    report = check_locally(text, sources)
    finding = next(f for f in report["findings"] if f["category"] == "unit_mismatch")

    # Dismiss without reason must be rejected.
    with pytest.raises(ValueError, match="reason"):
        record_human_decision(
            tmp_path,
            manuscript_sha256=ms_sha,
            finding_id=finding["finding_id"],
            decision="dismiss",
            reviewer="dr-lee",
            reason="",
        )

    # Confirm and request revision are saved separately from automated findings.
    dec = record_human_decision(
        tmp_path,
        manuscript_sha256=ms_sha,
        finding_id=finding["finding_id"],
        decision="request_revision",
        reviewer="dr-lee",
        reason="Fix s -> ms to match src.txt",
    )
    loaded = load_human_decisions(tmp_path, manuscript_sha256=ms_sha)
    assert len(loaded) == 1 and loaded[0]["id"] == dec["id"]

    # Export in both JSON and Markdown keeps automated review and human decisions distinct.
    exported_json = json.loads(export_review_report(report, loaded, fmt="json"))
    assert exported_json["automated_review"]["manuscript_sha256"] == ms_sha
    assert len(exported_json["human_decisions"]) == 1

    exported_md = export_review_report(report, loaded, fmt="markdown")
    assert "## Automated Findings" in exported_md
    assert "`request_revision` by dr-lee" in exported_md
    assert "Fix s -> ms" in exported_md

    # Editing the manuscript marks the prior review stale and hides old decisions for the new version.
    edited_sha = sha(b"# Results\n\nObserved latency was 18.5 ms in our test [1].\n")
    stale_report = apply_manuscript_staleness(report, edited_sha)
    assert stale_report["stale"] is True
    assert all(f["status"] == "stale" and f["stale"] is True for f in stale_report["findings"])
    assert load_human_decisions(tmp_path, manuscript_sha256=edited_sha) == []


def test_manuscript_reviewer_has_no_qt_http_or_benchmark_imports():
    path = ROOT / "core" / "manuscript_reviewer.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = {"PySide6", "PyQt5", "PyQt6", "qtpy", "httpx", "requests", "urllib", "benchmarks", "providers", "services"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden
