"""Offline regressions for bounded numerical abstention and goal-aware approval."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_article_review as R, crew_evidence as E, crew_graph as G, crew_task_validation as TASK, crew_verifier as V
from core.crew_entailment import support_issue


def audited(monkeypatch, claim, quote, verdict="supported"):
    source = {"id": "src-1", "source_ref": "P1A", "paper_idx": 1,
              "kind": "paper_abstract", "text": quote, "sha256": E._hash(quote),
              "path": "01_papers.json#/0/abstract", "provenance": "published_source"}
    monkeypatch.setattr(E, "ensure", lambda _: {"sources": [source]})
    crew = SimpleNamespace(task_kind="survey", article_audit="unchanged",
                           _write=lambda *a: pytest.fail("Offline audit must not write"))
    report = "# Study\n\n## 1. Introduction\n\n" + claim
    assigned = E.document_candidates(report, crew.task_kind)
    assert len(assigned) == 1
    refs = [row["quote_ref"] for row in json.loads(E.quote_prompt([source], claim))]
    result = E.audit(crew, [{"claim_ref": assigned[0]["claim_ref"], "verdict": verdict,
                            "quote_refs": refs}], report, assigned=assigned, persist=False)
    assert crew.article_audit == "unchanged"
    return result, result["claims"][0]


@pytest.mark.parametrize("claim,quote,expected", [
    ("In 2026, the new method had a 4% failure rate [1].",
     "In 2026, the new method had a 4% failure rate.", "supported"),
    ("In 2026, the baseline had a 12% failure rate [1].",
     "In 2026, the baseline had a 12% failure rate.", "supported"),
    ("In 2025, the baseline had a 7% failure rate [1].",
     "In 2025, the baseline had a 7% failure rate.", "supported"),
    ("In 2026, the new method had a 12% failure rate [1].",
     "In 2026, the new method had a 4% failure rate.", "uncertain"),
    ("In 2026, the baseline had a 7% failure rate [1].",
     "In 2025, the baseline had a 7% failure rate.", "uncertain"),
    ("The method was 20% faster [1].",
     "The method had a 4% failure rate.", "uncertain"),
])
def test_exact_citation_is_not_enough_for_changed_values(monkeypatch, claim, quote, expected):
    result, row = audited(monkeypatch, claim, quote)
    assert row["grounded"] and row["quote_found"] and row["citation_matches"]
    assert row["model_verdict"] == "supported" and row["verdict"] == expected
    if expected == "uncertain":
        assert row["entailment_issue"]
        assert result["issues"] == 1 and result["status"] == "needs_attention"
    else:
        assert not row.get("entailment_issue") and result["issues"] == 0


@pytest.mark.parametrize("claim,quote", [
    ("The failure rate was 4%.", "The failure rate was 4.0 percent."),
    ("The failure rate was 4 percent.", "The failure rate was 4 / 100."),
    ("The failure rate was 4 per cent.", "There were 4 out of 100 failures."),
    ("The failure rate was 33.33%.", "There were 1/3 failures."),
    ("The failure rate was 33.3%.", "There were 1/3 failures."),
    ("In 2026, the cohort was evaluated.", "The 2026 cohort was evaluated."),
    ("The Model2026 architecture was evaluated.", "This architecture was evaluated."),
])
def test_explicit_ratios_rounding_and_nonyear_identifiers(claim, quote):
    assert not support_issue(claim, [(1, quote)])


@pytest.mark.parametrize("claim,quote", [
    ("The failure rate was 4%.", "The failure rate was 4.4%."),
    ("The failure rate was 4%.", "There were 4/0 failures."),
    ("The failure rate was 34%.", "There were 1/3 failures."),
    ("The relative change was -4%.", "The relative change was 4%."),
    ("In 2026, the cohort was evaluated.", "The 2025 cohort was evaluated."),
])
def test_unmatched_percentage_or_year_abstains_without_asserting_falsehood(claim, quote):
    assert support_issue(claim, [(1, quote)])


@pytest.mark.parametrize("verdict", ["uncertain", "contradicted"])
def test_numeric_guard_never_upgrades_an_adverse_verdict(monkeypatch, verdict):
    _, row = audited(monkeypatch, "The method was 20% faster [1].",
                     "The method had a 4% failure rate.", verdict)
    assert row["verdict"] == row["model_verdict"] == verdict


def test_same_source_subject_swap_now_abstains():
    # Value presence alone cannot bind the result to the claimed subject.
    quote = "The new method had a 4% failure rate; the baseline had a 12% failure rate."
    assert support_issue("The new method had a 12% failure rate.", [(1, quote)])


@pytest.mark.parametrize("question,report,label", [
    ("Compare evidence for two retrieval methods.", "A bounded comparison.", "not automatically assessed"),
    ("Output a JSON array of integers.", "[1, 2]", "passed"),
    ("Output a JSON array of integers.", "A bounded comparison.", "failed"),
])
def test_final_approval_exposes_original_goal_and_actual_task_status(question, report, label):
    crew = SimpleNamespace(dir=Path("unused"), max_requests=12, budget_mode="fixed",
                           run_experiments=False, allow_run=False, question=question,
                           task_kind="survey", report=report)
    # Stale/legacy pass flags may not turn unassessed requirements into success.
    payload = G._gate_payload(crew, "quality", {
        "task_validation": {"passed": True, "assessment_status": "passed"},
        "readiness": {"state": "reviewed_draft"}})
    assert payload["items"][0] == "Question: " + question
    assert payload["items"][1] == f"Explicit task constraints: {label}; semantic goal still requires review."
    assert "08h_task_validation.json" in payload["artifacts"]
    if label == "not automatically assessed":
        assert TASK.check(question, report)["passed"]  # unchanged legacy behavior


def test_v3_false_abstract_range_complaint_rejected_without_erasing_real_issue():
    report = "# Study\n\n## Abstract\n\n" + " ".join(["evidence"] * 174)
    option = R.draft_excerpt_options(report, "survey")[0]
    false = ("Word count is 174, below the required 150-220 word prose paragraph range "
             "for an abstract; expand to at least 150 words while remaining one paragraph.")
    real = "State the limitation of the available evidence."
    validate = R.grounded_validator(report, "survey")
    with pytest.raises(ValueError, match="Measured current abstract has 174"):
        validate({"verdict": "Revise", "must_fix": [], "section_fixes": [
            {"section": option["section"], "excerpt_ref": option["excerpt_ref"],
             "issues": [false, real]}]})
    result = validate({"verdict": "Accept", "must_fix": [], "section_fixes": []})
    assert result["verdict"] == "Revise" and result["must_fix"] == [real]


def test_real_abstract_length_defect_is_retained():
    report = "# Study\n\n## Abstract\n\n" + " ".join(["evidence"] * 140)
    option = R.draft_excerpt_options(report, "survey")[0]
    issue = "Word count is 140, below the required 150-220 word range."
    result = R.grounded_validator(report, "survey")({
        "verdict": "Revise", "must_fix": [issue], "section_fixes": [
            {"section": option["section"], "excerpt_ref": option["excerpt_ref"],
             "issues": [issue]}]})
    assert result["must_fix"] == [issue]


def test_preliminary_verifier_uses_same_numeric_abstention():
    def reply(_, __, messages, **kwargs):
        claims = json.loads(messages[-1]["content"].split("Claims to verify:\n", 1)[1])
        return json.dumps({"verifications": [
            {"claim_index": i, "verdict": "SUPPORTS", "confidence": .9,
             "reason": "Stub semantic reviewer"}
            for i in range(len(claims))]})
    crew = SimpleNamespace(ask=reply, _check_stop=lambda: None)
    result = V.verify_all_claims("The method was 20% faster [1].",
                                [{"abstract": "The method had a 4% failure rate."}], crew)
    assert not result["verified"]
    row = result["not_mentioned"][0]
    assert row["model_verdict"] == "SUPPORTS"
    assert "20%" in row["reason"]


@pytest.mark.parametrize("joined", [False, True])
def test_false_format_cannot_erase_bundled_goal_critique(joined):
    report = "# Study\n\n## Abstract\n\n" + " ".join(["evidence"] * 184)
    option = R.draft_excerpt_options(report, "survey")[0]
    false = ("Abstract word count reported as 184 in structure but actual abstract body is "
             "157 words, below the required 150-220 range boundary should be rechecked")
    goal = ("abstract-level evidence is explicitly framed as unable to establish a "
            "head-to-head comparison, which directly answers the original comparative "
            "question with a gap rather than providing the requested comparison analysis.")
    issue = false + (" and " if joined else "; ") + goal
    validate = R.grounded_validator(report, "survey")
    with pytest.raises(ValueError, match="Measured current abstract"):
        validate({"verdict": "Revise", "must_fix": [], "section_fixes": [
            {"section": option["section"], "excerpt_ref": option["excerpt_ref"], "issues": [issue]}]})
    result = validate({"verdict": "Accept", "must_fix": [], "section_fixes": []})
    assert result["verdict"] == "Revise"
    # Separable goal clause survives unchanged; inseparable mixed wording is
    # conservatively retained in full rather than silently granting acceptance.
    assert result["must_fix"] == [issue if joined else goal]
