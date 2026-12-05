"""Bound revision rollback preserves evidence, reviews and the rejected candidate."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_refinement as R, crew_protocol as P, storage
from core.crew import Crew


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    c = Crew("Compare methods", "test-key", out_dir=tmp_path / "run", workspace_base=tmp_path,
             article_quality=True, task_kind="survey", run_experiments=False)
    c.papers = []
    c.report = "# Draft\n\n## Abstract\n\nA scoped synthesis."
    c.article_audit = {"report_sha256": P.digest(c.report), "coverage_complete": True, "issues": 0}
    c._write("08_report.md", c.report)
    return c


def test_more_unresolved_findings_restore_previous_draft_without_inventing_accept(crew):
    context = {"review": {"total": 70, "must_fix": ["Keep reviewing"]}, "verdict": "Revise"}
    original = crew.report
    R.capture(crew, context)
    crew.report = original + "\n\nRevised wording."
    crew.article_audit = {"report_sha256": P.digest(crew.report), "coverage_complete": True, "issues": 0}
    crew._write("08_report.md", crew.report)
    context["review"]["total"] = 60
    context["review"]["must_fix"].append("Correct a new ungrounded claim")
    assert R.select(crew, context)
    assert crew.report == original and context["verdict"] == "Revise"
    assert list((crew.dir / "context/refinement/rejected").glob("*/08_report.md"))


def test_internal_score_cannot_select_a_revision(crew):
    context = {"review": {"total": 100, "must_fix": []}, "verdict": "Revise"}
    R.capture(crew, context)
    context["review"]["total"] = 0
    assert not R.select(crew, context)


def test_evidence_improvement_takes_priority_over_score_increase(crew):
    context = {"review": {"total": 90}, "verdict": "Revise"}
    crew.article_audit["issues"] = 3
    R.capture(crew, context)
    crew.article_audit["issues"] = 0
    context["review"]["total"] = 80
    assert not R.select(crew, context)


def test_a_changed_source_registry_blocks_rollback(crew):
    context = {"review": {"total": 70}}
    R.capture(crew, context)
    crew.papers = [{"title": "Another source"}]
    with pytest.raises(ValueError, match="registry changed"):
        R.select(crew, context)


def test_changed_venue_blocks_restoring_previous_review(crew):
    R.capture(crew,{})
    crew.venue_profile={'id':'changed'}
    with pytest.raises(ValueError,match='contract changed'):
        R.select(crew,{})
