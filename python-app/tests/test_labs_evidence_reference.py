"""EVID-01, cases 01–10. Synthetic expected answers pending human review.

The supplied model votes are inputs. These checks exercise address resolution,
numeric guards and the read-only review view, not model accuracy.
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
