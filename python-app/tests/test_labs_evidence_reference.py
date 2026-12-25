"""EVID-01, cases 01–30. Synthetic expected answers pending independent human review.

The supplied model votes are inputs. These checks exercise address resolution,
numeric guards, staleness invalidation and the read-only review view, not model accuracy.
"""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_evidence as evidence
from core.crew_protocol import digest
from core.research_quality_data import claim_review
from labs_sprint_fixtures import CORRECT_UNIT_CLAIM, REPEATED_CLAIM, WRONG_UNIT_CLAIM


LOCAL = "The sample was measured locally."
LATENCY = "The latency was 12 ms."


def _bind(report, *quotes, verdict="supported"):
    """Address the final paragraph and each quoted passage by exact offsets."""
    sources, refs = [], []
    for index, quote in enumerate(quotes, 1):
        ref = f"P{index}A"
        text = quote + "\n\nUnrelated material outside the selected excerpt."
        sources.append({"id": f"source-{index}", "source_ref": ref, "paper_idx": index,
                        "kind": "paper_abstract", "path": "synthetic", "provenance": "published_source",
                        "text": text, "sha256": digest(text)})
        refs.append(f"{ref}:0:{len(quote)}")
    start = report.rfind("\n\n") + 2 if "\n\n" in report else 0
    check = {"claim_ref": f"D{start}:{len(report)}", "quote_refs": refs, "verdict": verdict}
    claim, = evidence.normalize_checks([check], sources, report)
    return claim, sources


def _save(folder, report, claim, sources, *, pending=False):
    audit = {"report_sha256": digest(report), "assigned": 1, "assessed": int(not pending),
             "unresolved": [claim["claim_ref"]] if pending else [], "coverage_complete": not pending,
             "claims": [claim]}
    (folder / "08_report.md").write_text(report, encoding="utf8")
    (folder / "08d_article_audit.json").write_text(json.dumps(audit), encoding="utf8")
    (folder / "evidence_ledger.json").write_text(json.dumps({"sources": sources}), encoding="utf8")


def test_01_second_occurrence_after_non_bmp_character(tmp_path):
    report = f"{REPEATED_CLAIM}\n\n🧪\n\n{REPEATED_CLAIM}"
    _save(tmp_path, report, *_bind(report, LOCAL))
    row, = claim_review(tmp_path, "original", report)["rows"]
    assert (row["status"], row["line"]) == ("Supported", 5)
    context, (start, end) = row["context"]
    encoded = context.encode("utf-16-le")
    assert encoded[:2 * start].decode("utf-16-le") == REPEATED_CLAIM + "\n\n🧪\n\n"
    assert encoded[2 * start:2 * end].decode("utf-16-le") == REPEATED_CLAIM


def test_02_ambiguous_legacy_claim_must_not_jump_to_first_occurrence():
    report = f"{REPEATED_CLAIM}\n\n{REPEATED_CLAIM}"
    _, sources = _bind(report, LOCAL)
    vote = {"claim": REPEATED_CLAIM, "quote": LOCAL, "paper_idx": 1, "verdict": "supported"}
    row, = evidence.normalize_checks([vote], sources, report)
    assert row["claim_span"] is None and row["verdict"] == "uncertain"


def test_03_matching_latency_has_a_precise_source_span(tmp_path):
    claim, sources = _bind(CORRECT_UNIT_CLAIM, LATENCY)
    _save(tmp_path, CORRECT_UNIT_CLAIM, claim, sources)
    row, = claim_review(tmp_path, "original", CORRECT_UNIT_CLAIM)["rows"]
    assert row["status"] == "Supported"
    quantity, = claim["quantity_grounding"]["quantities"]
    match, = quantity["evidence"]
    assert LATENCY[match["start"]:match["end"]] == "12 ms"
    assert match["source_sha256"] == sources[0]["sha256"]


def test_04_same_number_wrong_unit_is_not_supported(tmp_path):
    claim, sources = _bind(WRONG_UNIT_CLAIM, LATENCY)
    _save(tmp_path, WRONG_UNIT_CLAIM, claim, sources)
    row, = claim_review(tmp_path, "original", WRONG_UNIT_CLAIM)["rows"]
    assert claim["grounded"] and claim["model_verdict"] == "supported"
    assert row["status"] == "Uncertain" and row["reason"]
    assert claim["quantity_grounding"]["quantities"][0]["status"] == "unresolved"


def test_05_two_citations_show_two_excerpts_only(tmp_path):
    report = "The samples were measured locally [1, 2]."
    second = "The second sample was measured locally."
    _save(tmp_path, report, *_bind(report, LOCAL, second))
    row, = claim_review(tmp_path, "original", report)["rows"]
    assert row["status"] == "Supported"
    assert row["quotes"] == [f"P{i}A · paper abstract · characters 1–{len(q)}\n{q}"
                             for i, q in enumerate((LOCAL, second), 1)]


def test_06_duplicate_source_identity_is_unverified(tmp_path):
    claim, sources = _bind(REPEATED_CLAIM, LOCAL)
    _save(tmp_path, REPEATED_CLAIM, claim, sources + sources)
    row, = claim_review(tmp_path, "original", REPEATED_CLAIM)["rows"]
    assert (row["status"], row["quotes"]) == ("Unverified", [])


def test_07_replaced_source_invalidates_even_an_unchanged_quote(tmp_path):
    claim, sources = _bind(REPEATED_CLAIM, LOCAL)
    sources[0]["text"] += " Revised source."
    sources[0]["sha256"] = digest(sources[0]["text"])
    _save(tmp_path, REPEATED_CLAIM, claim, sources)
    review = claim_review(tmp_path, "original", REPEATED_CLAIM)
    row, = review["rows"]
    assert (row["status"], row["quotes"]) == ("Unverified", [])
    assert "totals withheld" in review["summary"]


def test_08_revised_draft_cannot_inherit_original_assessment(tmp_path):
    _save(tmp_path, CORRECT_UNIT_CLAIM, *_bind(CORRECT_UNIT_CLAIM, LATENCY))
    (tmp_path / "08_report_polished.md").write_text(WRONG_UNIT_CLAIM, encoding="utf8")
    with pytest.raises(ValueError, match="No matching claim assessment"):
        claim_review(tmp_path, "revised", WRONG_UNIT_CLAIM)


def test_09_no_eligible_source_is_not_a_model_verdict(tmp_path):
    claim, sources = _bind(REPEATED_CLAIM, verdict="uncertain")
    claim["assessment_status"] = "no_eligible_evidence"
    _save(tmp_path, REPEATED_CLAIM, claim, sources, pending=True)
    row, = claim_review(tmp_path, "original", REPEATED_CLAIM)["rows"]
    assert (row["status"], row["quotes"]) == ("Missing evidence", [])


def test_10_exact_quotation_does_not_override_a_contradiction(tmp_path):
    opposite = "The sample was measured remotely."
    _save(tmp_path, REPEATED_CLAIM, *_bind(REPEATED_CLAIM, opposite, verdict="contradicted"))
    row, = claim_review(tmp_path, "original", REPEATED_CLAIM)["rows"]
    assert row["status"] == "Contradicted"
    assert row["quotes"][0].endswith(opposite)


def test_11_third_occurrence_after_vietnamese_and_non_bmp_characters(tmp_path):
    report = f"{REPEATED_CLAIM}\n\nThử nghiệm độ trễ 🔬🚀\n\n{REPEATED_CLAIM}\n\n{REPEATED_CLAIM}"
    _save(tmp_path, report, *_bind(report, LOCAL))
    row, = claim_review(tmp_path, "original", report)["rows"]
    assert (row["status"], row["line"]) == ("Supported", 7)
    context, (start, end) = row["context"]
    encoded = context.encode("utf-16-le")
    assert encoded[2 * start:2 * end].decode("utf-16-le") == REPEATED_CLAIM


def test_12_out_of_bounds_claim_ref_is_unverified(tmp_path):
    claim, sources = _bind(REPEATED_CLAIM, LOCAL)
    claim["claim_ref"] = "D0:9999"
    claim["claim_span"] = [0, 9999]
    _save(tmp_path, REPEATED_CLAIM, claim, sources)
    row, = claim_review(tmp_path, "original", REPEATED_CLAIM)["rows"]
    assert row["status"] in ("Unverified", "Uncertain")


def test_13_decimal_latency_matching_unit_is_supported(tmp_path):
    claim_text = "The observed latency was 12.5 ms [1]."
    quote = "Measured latency reached 12.5 ms in trial one."
    claim, sources = _bind(claim_text, quote)
    _save(tmp_path, claim_text, claim, sources)
    row, = claim_review(tmp_path, "original", claim_text)["rows"]
    assert row["status"] == "Supported"
    assert quote in row["quotes"][0]


def test_14_decimal_latency_wrong_unit_is_not_supported(tmp_path):
    claim_text = "The observed latency was 12.5 s [1]."
    quote = "Measured latency reached 12.5 ms in trial one."
    claim, sources = _bind(claim_text, quote)
    _save(tmp_path, claim_text, claim, sources)
    row, = claim_review(tmp_path, "original", claim_text)["rows"]
    assert row["status"] == "Uncertain"


def test_15_seconds_unit_matching_source_is_supported(tmp_path):
    claim_text = "Total runtime was 2.5 s [1]."
    quote = "Total runtime was 2.5 s across the run."
    claim, sources = _bind(claim_text, quote)
    _save(tmp_path, claim_text, claim, sources)
    row, = claim_review(tmp_path, "original", claim_text)["rows"]
    assert row["status"] == "Supported"


def test_16_two_quantities_one_wrong_unit_blocks_support(tmp_path):
    claim_text = "Mean latency was 12 ms and peak latency was 40 s [1]."
    quote = "Mean latency was 12 ms and peak latency was 40 ms."
    claim, sources = _bind(claim_text, quote)
    _save(tmp_path, claim_text, claim, sources)
    row, = claim_review(tmp_path, "original", claim_text)["rows"]
    assert row["status"] == "Uncertain"


def test_17_three_citations_show_three_exact_excerpts(tmp_path):
    report = "Three independent trials confirmed local measurement [1, 2, 3]."
    q1, q2, q3 = "Trial one measured locally.", "Trial two measured locally.", "Trial three measured locally."
    _save(tmp_path, report, *_bind(report, q1, q2, q3))
    row, = claim_review(tmp_path, "original", report)["rows"]
    assert row["status"] == "Supported"
    assert len(row["quotes"]) == 3
    assert all("Unrelated material" not in q for q in row["quotes"])


def test_18_second_source_modified_invalidates_claim_and_withholds_totals(tmp_path):
    report = "Both samples were measured locally [1, 2]."
    q1, q2 = "Sample one was measured locally.", "Sample two was measured locally."
    claim, sources = _bind(report, q1, q2)
    sources[1]["text"] += " Modified."
    sources[1]["sha256"] = digest(sources[1]["text"])
    _save(tmp_path, report, claim, sources)
    review = claim_review(tmp_path, "original", report)
    row, = review["rows"]
    assert (row["status"], row["quotes"]) == ("Unverified", [])
    assert "totals withheld" in review["summary"]


def test_19_missing_source_ref_in_ledger_is_unverified(tmp_path):
    claim, sources = _bind(REPEATED_CLAIM, LOCAL)
    _save(tmp_path, REPEATED_CLAIM, claim, [])
    row, = claim_review(tmp_path, "original", REPEATED_CLAIM)["rows"]
    assert (row["status"], row["quotes"]) == ("Unverified", [])


def test_20_missing_evidence_ledger_file_keeps_claim_unverified(tmp_path):
    claim, sources = _bind(REPEATED_CLAIM, LOCAL)
    _save(tmp_path, REPEATED_CLAIM, claim, sources)
    (tmp_path / "evidence_ledger.json").unlink()
    row, = claim_review(tmp_path, "original", REPEATED_CLAIM)["rows"]
    assert (row["status"], row["quotes"]) == ("Unverified", [])


def test_21_single_character_edit_to_original_rejects_stale_audit(tmp_path):
    _save(tmp_path, CORRECT_UNIT_CLAIM, *_bind(CORRECT_UNIT_CLAIM, LATENCY))
    edited = CORRECT_UNIT_CLAIM + " "
    with pytest.raises(ValueError, match="selected draft changed"):
        claim_review(tmp_path, "original", edited)


def test_22_two_claims_supported_and_contradicted_keep_distinct_lines_and_statuses(tmp_path):
    c1 = "First sample was measured locally [1]."
    c2 = "Second sample was measured remotely [2]."
    report = f"{c1}\n\n{c2}"
    q1 = "First sample was measured locally."
    q2 = "Second sample was measured locally, not remotely."
    sources = [
        {"id": "source-1", "source_ref": "P1A", "paper_idx": 1, "kind": "paper_abstract",
         "path": "synthetic", "provenance": "published_source", "text": q1, "sha256": digest(q1)},
        {"id": "source-2", "source_ref": "P2A", "paper_idx": 2, "kind": "paper_abstract",
         "path": "synthetic", "provenance": "published_source", "text": q2, "sha256": digest(q2)},
    ]
    checks = [
        {"claim_ref": f"D0:{len(c1)}", "quote_refs": [f"P1A:0:{len(q1)}"], "verdict": "supported"},
        {"claim_ref": f"D{len(c1) + 2}:{len(report)}", "quote_refs": [f"P2A:0:{len(q2)}"], "verdict": "contradicted"},
    ]
    claims = evidence.normalize_checks(checks, sources, report)
    audit = {"report_sha256": digest(report), "assigned": 2, "assessed": 2,
             "unresolved": [], "coverage_complete": True, "claims": claims}
    (tmp_path / "08_report.md").write_text(report, encoding="utf8")
    (tmp_path / "08d_article_audit.json").write_text(json.dumps(audit), encoding="utf8")
    (tmp_path / "evidence_ledger.json").write_text(json.dumps({"sources": sources}), encoding="utf8")
    rows = claim_review(tmp_path, "original", report)["rows"]
    assert [(r["status"], r["line"]) for r in rows] == [("Supported", 1), ("Contradicted", 3)]


def test_23_percentage_matching_source_is_supported(tmp_path):
    claim_text = "Accuracy reached 95.2% on the held-out set [1]."
    quote = "The model achieved 95.2% accuracy on the held-out set."
    claim, sources = _bind(claim_text, quote)
    _save(tmp_path, claim_text, claim, sources)
    row, = claim_review(tmp_path, "original", claim_text)["rows"]
    assert row["status"] == "Supported"


def test_24_percentage_mismatch_blocks_support(tmp_path):
    claim_text = "Accuracy reached 99.0% on the held-out set [1]."
    quote = "The model achieved 95.2% accuracy on the held-out set."
    claim, sources = _bind(claim_text, quote)
    _save(tmp_path, claim_text, claim, sources)
    row, = claim_review(tmp_path, "original", claim_text)["rows"]
    assert row["status"] == "Uncertain"


def test_25_mid_source_quote_reports_exact_character_range(tmp_path):
    prefix = "Background sentence before evidence. "
    quote = "Latency stayed at 12 ms."
    full_text = prefix + quote + " Trailing sentence."
    sources = [{
        "id": "source-1", "source_ref": "P1A", "paper_idx": 1, "kind": "paper_abstract",
        "path": "synthetic", "provenance": "published_source", "text": full_text, "sha256": digest(full_text),
    }]
    start_q, end_q = len(prefix), len(prefix) + len(quote)
    check = {"claim_ref": f"D0:{len(CORRECT_UNIT_CLAIM)}", "quote_refs": [f"P1A:{start_q}:{end_q}"], "verdict": "supported"}
    claim, = evidence.normalize_checks([check], sources, CORRECT_UNIT_CLAIM)
    _save(tmp_path, CORRECT_UNIT_CLAIM, claim, sources)
    row, = claim_review(tmp_path, "original", CORRECT_UNIT_CLAIM)["rows"]
    assert row["status"] == "Supported"
    assert f"characters {start_q + 1}–{end_q}" in row["quotes"][0]
    assert row["quotes"][0].endswith(quote)


def test_26_uncertain_model_verdict_is_preserved_even_with_valid_quote(tmp_path):
    _save(tmp_path, REPEATED_CLAIM, *_bind(REPEATED_CLAIM, LOCAL, verdict="uncertain"))
    row, = claim_review(tmp_path, "original", REPEATED_CLAIM)["rows"]
    assert row["status"] == "Uncertain"
    assert row["quotes"][0].endswith(LOCAL)


def test_27_full_text_source_scope_label_is_distinguished_from_abstract(tmp_path):
    quote = "The full-text appendix reports 12 ms."
    sources = [{
        "id": "source-1", "source_ref": "P1F", "paper_idx": 1, "kind": "paper_fulltext",
        "path": "synthetic", "provenance": "published_source", "text": quote, "sha256": digest(quote),
    }]
    check = {"claim_ref": f"D0:{len(CORRECT_UNIT_CLAIM)}", "quote_refs": [f"P1F:0:{len(quote)}"], "verdict": "supported"}
    claim, = evidence.normalize_checks([check], sources, CORRECT_UNIT_CLAIM)
    _save(tmp_path, CORRECT_UNIT_CLAIM, claim, sources)
    row, = claim_review(tmp_path, "original", CORRECT_UNIT_CLAIM)["rows"]
    assert row["status"] == "Supported"
    assert "paper abstract" not in row["quotes"][0]


def test_28_pending_unresolved_claim_remains_visible_in_summary(tmp_path):
    claim, sources = _bind(REPEATED_CLAIM, LOCAL, verdict="uncertain")
    _save(tmp_path, REPEATED_CLAIM, claim, sources, pending=True)
    review = claim_review(tmp_path, "original", REPEATED_CLAIM)
    assert len(review["rows"]) == 1
    assert "0/1" in review["summary"] or "1" in review["summary"]


def test_29_contradicted_claim_with_matching_measurement_stays_contradicted(tmp_path):
    opposite = "Latency was 12 ms only when caching failed, contradicting the baseline claim."
    _save(tmp_path, CORRECT_UNIT_CLAIM, *_bind(CORRECT_UNIT_CLAIM, opposite, verdict="contradicted"))
    row, = claim_review(tmp_path, "original", CORRECT_UNIT_CLAIM)["rows"]
    assert row["status"] == "Contradicted"


def test_30_local_reviewer_detects_unit_error_and_out_of_range_citation_with_zero_model_calls():
    from core.manuscript_reviewer import ReviewSource, check_locally
    src = ReviewSource(
        source_id="S1",
        title="table",
        text="Trial 1 measured 12 ms.",
        sha256=digest("Trial 1 measured 12 ms."),
        scope="observation",
        citation_index=1,
    )
    draft = (
        "# Results\n\n"
        "Trial 1 measured 12 s under load [1].\n"
        "An unsupported sentence cites a nonexistent source [5].\n"
    )
    report = check_locally(draft, (src,))
    cats = {f["category"] for f in report["findings"]}
    assert "unit_mismatch" in cats
    assert "citation_out_of_range" in cats

