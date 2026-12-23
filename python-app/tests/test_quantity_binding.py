"""Private offline quantity-binding controls, including DPR Table 2 facts.

Table controls are field-preserving transcriptions, NOT additions to the frozen
A/B evidence packet. Primary source checked 2026-12-20:
https://aclanthology.org/2020.emnlp-main.550.pdf#page=5
Only semantic-model stubs run here; no network/provider call or quality score.
"""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.crew_entailment import quantity_grounding, support_assessment, support_issue
from test_claim_entailment_guard import audit


@pytest.mark.parametrize("claim,quote", [
    ("The new method had a 12% failure rate.", "The new method had a 4% failure rate; the baseline had a 12% failure rate."),
    ("The baseline had a 4% failure rate.", "The new method had a 4% failure rate; the baseline had a 12% failure rate."),
    ("The method had 4% accuracy.", "The method had a 4% failure rate."),
    ("The new method had 12% accuracy.", "The new method had 4% accuracy; the new method had a 12% failure rate."),
    ("The latency was 12 seconds.", "The latency was 12 ms."),
    ("The latency was 12 ms.", "The latency was 12 seconds."),
    ("In 2026 the new method had 4% accuracy.", "In 2025 the new method had 4% accuracy; in 2026 the baseline had 4% accuracy."),
    ("In 2026 the new method had 4% accuracy.", "The new method had 4% accuracy."),
    ("The new method had a 4% failure rate.", "The new method did not have a 4% failure rate."),
    ("The new method had a 4% failure rate.", "If the new method had a 4% failure rate, deployment would be possible."),
])
def test_wrong_binding_abstains_even_with_exact_numeric_string(claim, quote):
    result = support_assessment(claim, [(1, quote)])
    assert result["issue"]
    assert result["quantity_grounding"]["semantic_support"] == "not_determined"
    assert any(r["status"] == "unresolved" for r in result["quantity_grounding"]["quantities"])


@pytest.mark.parametrize("claim,quote", [
    ("The new method had a 4% failure rate.", "The new method had a 4% failure rate; the baseline had a 12% failure rate."),
    ("The baseline method had a 12% failure rate.", "The new method had a 4% failure rate; the baseline had a 12% failure rate."),
    ("The latency was 0.012 seconds.", "The latency was 12 ms."),
    ("The latency was 12 milliseconds.", "The latency was 0.012 s."),
    ("The latency was 12000 microseconds.", "The latency was 12 ms."),
    ("The runtime was 1 minute.", "The runtime was 60 seconds."),
    ("The failure rate was 3%.", "There were 6/200 failures."),
    ("The failure rate was 3%.", "There were 9 out of 300 failures."),
    ("The failure rate was 33.3%.", "There were 1/3 failures."),
    ("The failure rate was 4.0%.", "The failure rate was 4%."),
    ("In 2026 the new method had 4% accuracy.", "In 2026 the new method had 4% accuracy; in 2025 the baseline had 4% accuracy."),
    ("The new method had 4% accuracy whereas the baseline had 12% accuracy.", "The new method had 4% accuracy; the baseline had 12% accuracy."),
    ("The new method had 4% accuracy versus the baseline's 12% accuracy.", "The new method had 4% accuracy; the baseline had 12% accuracy."),
    ("The new method did not have a 12% failure rate.", "The new method had a 4% failure rate."),
    ("If the new method had a 12% failure rate, the conclusion would change.", "The new method had a 4% failure rate."),
])
def test_valid_units_ratios_contrasts_and_nonasserted_scope_are_not_rejected(claim, quote):
    assert not support_issue(claim, [(1, quote)])


DPR_TABLE2 = (
    "BM25 top-20 retrieval accuracy on NQ is 59.1%. "
    "Single DPR top-20 retrieval accuracy on NQ is 78.4%. "
    "Multi DPR top-20 retrieval accuracy on NQ is 79.4%. "
    "Single DPR top-20 retrieval accuracy on TriviaQA is 79.4%."
)
DPR_ABSTRACT_FRAGMENT = (
    "Our dense retriever outperforms a strong Lucene-BM25 system largely by "
    "9%-19% absolute in terms of top-20 passage retrieval accuracy."
)


@pytest.mark.parametrize("claim", [
    "Single DPR top-20 retrieval accuracy on NQ is 78.4%.",
    "BM25 top-20 retrieval accuracy on NQ is 59.1%.",
    "Multi DPR top-20 retrieval accuracy on NQ is 79.4%.",
    "Single DPR top-20 retrieval accuracy on TriviaQA is 79.4%.",
])
def test_dpr_exact_table_cells_keep_the_correct_binding(claim):
    assert not support_issue(claim, [(1, DPR_TABLE2)])
    assert support_issue(claim, [(1, DPR_ABSTRACT_FRAGMENT)])


@pytest.mark.parametrize("claim", [
    "Single DPR top-20 retrieval accuracy on NQ is 79.4%.",
    "Single DPR top-100 retrieval accuracy on NQ is 78.4%.",
    "Single DPR top-20 F1 on NQ is 78.4%.",
    "Single DPR top-20 retrieval accuracy on TriviaQA is 78.4%.",
])
def test_dpr_reused_numbers_do_not_establish_wrong_table_cells(claim):
    assert support_issue(claim, [(1, DPR_TABLE2)])


@pytest.mark.parametrize("claim", [
    "The top-20 retrieval accuracy rose from 59.1% to 78.4%, a 19.3 percentage points increase.",
    "The top-20 retrieval accuracy rose from 59.1% to 78.4%, a 32.66% relative increase.",
])
def test_explicit_dpr_arithmetic_does_not_confuse_percent_and_points(claim):
    result = support_assessment(claim, [(1, DPR_TABLE2)])
    assert not result["issue"]
    assert result["quantity_grounding"]["quantities"][-1]["status"] == "calculation_only"


@pytest.mark.parametrize("claim", [
    "The top-20 retrieval accuracy rose from 59.1% to 78.4%, a 19.3% relative increase.",
    "The top-20 retrieval accuracy rose from 59.1% to 78.4%, a 32.66 percentage points increase.",
])
def test_wrong_dpr_arithmetic_abstains(claim):
    assert support_issue(claim, [(1, DPR_TABLE2)])


@pytest.mark.parametrize("dash", ["-", "\u2013", " to "])
def test_absolute_range_is_points_not_relative_percentage(dash):
    claim = f"The top-20 passage retrieval accuracy improved by 9{dash}19 percentage points."
    assert not support_issue(claim, [(1, DPR_ABSTRACT_FRAGMENT)])
    assert support_issue(claim.replace("accuracy", "F1"), [(1, DPR_ABSTRACT_FRAGMENT)])
    assert support_issue("The top-20 passage retrieval accuracy was 19%.", [(1, DPR_ABSTRACT_FRAGMENT)])


def test_exact_spans_and_explicit_not_proof_for_structured_records(monkeypatch):
    claim = "The new method had a 4% failure rate [1]."
    _, row = audit(monkeypatch, claim, ["The new method had a 4% failure rate."])
    details = row["quantity_grounding"]
    assert row["verdict"] == row["model_verdict"] == "supported"
    assert details["semantic_support"] == "not_determined"
    quantity = details["quantities"][0]
    assert claim[quantity["start"]:quantity["end"]] == quantity["text"]
    found = quantity["evidence"][0]
    assert row["evidence"][0]["quote"][found["start"]:found["end"]] == found["text"]
    assert found["quote_ref"] == row["evidence"][0]["quote_ref"]
    assert found["source_sha256"] == row["evidence"][0]["source_sha256"]
    for anchor in found["field_spans"]:
        assert row["evidence"][0]["quote"][anchor["start"]:anchor["end"]]


def test_uncited_source_cannot_donate_the_right_number(monkeypatch):
    _, row = audit(monkeypatch, "The new method had a 12% failure rate [1].", [
        "The new method had a 4% failure rate.", "The new method had a 12% failure rate."])
    assert row["grounded"] and row["verdict"] == "uncertain"
    assert row["model_verdict"] == "supported"
    for q in row["quantity_grounding"]["quantities"]:
        assert all(e["paper_idx"] == 1 for e in q["evidence"])


@pytest.mark.parametrize("verdict", ["contradicted", "uncertain"])
def test_structured_match_never_upgrades_semantic_model(monkeypatch, verdict):
    _, row = audit(monkeypatch, "The new method had a 4% failure rate [1].", [
        "The new method had a 4% failure rate."], verdict=verdict)
    assert row["verdict"] == row["model_verdict"] == verdict
    assert row["quantity_grounding"]["semantic_support"] == "not_determined"


def test_unrecognised_metric_is_visible_as_partial_not_claimed_proven():
    result = quantity_grounding("The Zed indicator was 4%.", [(1, "The Zed indicator was 4%.")])
    assert not result["issues"]
    assert result["quantities"][0]["status"] == "partially_bound"
    assert result["semantic_support"] == "not_determined"


def test_comparator_is_not_mislabelled_as_measured_subject():
    claim = "DPR improves top-20 passage retrieval accuracy by 9-19 percentage points."
    result = support_assessment(claim, [(1, DPR_ABSTRACT_FRAGMENT)])
    assert not result["issue"]
    assert result["quantity_grounding"]["quantities"][0]["status"] == "partially_bound"
    found = result["quantity_grounding"]["quantities"][0]["evidence"][0]
    assert found["fields"]["entity"] == []
    assert any(s["field"] == "comparator" for s in found["field_spans"])


def test_publication_year_does_not_change_measurement_time_binding():
    claim = "In 2026 the new method had 4% accuracy."
    quote = "The 2019 paper reports that in 2026 the new method had 4% accuracy."
    assert not support_issue(claim, [(1, quote)])
    assert support_issue(claim, [(1, "The 2026 paper reports that in 2025 the new method had 4% accuracy.")])


def test_percent_whitespace_is_not_reclassified_as_seconds():
    assert not support_issue("The failure rate was 4 per  cent.", [(1, "The failure rate was 4%.")])
