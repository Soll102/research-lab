"""Reviewer notes can be wrong even when an independently blocked draft must stay blocked."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_article_review as R, crew_evidence as E


OPEN = "Retrieval-Augmented Generation (RAG) uses both retrieval and generation [2]."
DECISION = "The end-to-end comparison was 44.5 versus 41.5 on Natural Questions [2]."
LABEL = "- Approach: RAG-Sequence on Natural Questions; outcome or metric: 44.5 exact match [2]."
LOCATION = "- The index was changed for 82 leadership prompts, pp. 7-8 [2]."
DRAFT = "# QA\n\n" + OPEN + "\n\n## Decision in brief\n\n" + DECISION + "\n\n## Evidence\n\n" + LABEL + "\n" + LOCATION
NOTES = "Verified paraphrase. Index hot-swapping, pp. 7-8: the NQ model was tested on 82 leadership changes."
PAGE_DOUBT = ("The index-flip paragraph cites pp. 7-8 while the supplied passage locates that material "
              "at pp. 6-8 discussion and Table 4 p. 8; exact page attribution cannot be verified "
              "from the supplied excerpts alone.")
NOTE = ("The draft opens with relevant context but never explicitly defines what RAG stands for "
        "or its full expansion, and the decision answer is buried mid-opener rather than stated first. "
        "Table 1 reports both variants, so citing 44.5 alone without naming RAG-Sequence and "
        "omitting RAG-Token misstates the comparison. " + PAGE_DOUBT)


def validate(note, draft=DRAFT, *, source=NOTES, ref=2, issues=()):
    sources = [{"source_ref": f"P{ref}F", "id": "src-notes", "kind": "paper_fulltext",
                "text": source, "paper_idx": ref, "path": "01_papers.json#/extended"}]
    validator = R.grounded_validator(draft, "survey", source_passages=E.passages(sources, draft))
    fixes = []
    if issues:
        sec = next(x for x in R.draft_excerpt_options(draft, "survey") if DECISION in x["excerpt"])
        fixes = [{"section": sec["section"], "excerpt_ref": sec["excerpt_ref"], "issues": list(issues)}]
    raw = {"verdict": "Revise", "must_fix": list(issues), "section_fixes": fixes, "note": note}
    result = validator(raw)
    assert result["verdict"] == "Revise" and result["scored"] is False
    assert validator(result) == result
    return result


def test_free_text_review_compared_with_the_actual_supplied_material():
    result = validate(NOTE)
    assert len(result["review_evidence_checks"]) == 3
    assert "expands RAG as Retrieval-Augmented Generation" in result["note"]
    assert "at first use (it is named later)" in result["note"]
    assert "supplied passage [2]" in result["note"]
    assert "not independently checked" in result["note"]
    assert "omitting RAG-Token" in result["note"] and "decision answer is buried" in result["note"]
    assert not result["must_fix"] and not result["section_fixes"]


def test_true_structured_findings_survive_global_demotion_without_losing_scope():
    retained = ["The section does not expand RAG.", "Add the missing citation for the 44.5 comparison.",
                "Give the practical answer before background."]
    changed = validate("", issues=["The draft never expands RAG.", *retained])
    assert changed["must_fix"] == retained
    assert changed["section_fixes"][0]["issues"] == retained
    assert changed["section_fixes"][0]["excerpt"] == DECISION


def test_new_abbreviation_and_variant_are_not_tied_to_one_benchmark():
    draft = DRAFT.replace(OPEN, "Sparse Coding Method (SCM) is a sparse representation method.")
    draft = draft.replace("RAG-Sequence", "SCM-Large")
    checked = validate("SCM is never expanded. SCM-Large is never named.", draft)
    assert len(checked["review_evidence_checks"]) == 2
    assert "Sparse Coding Method" in checked["note"]
    assert "SCM-Large is named" in checked["note"]


@pytest.mark.parametrize("body", [
    "The authors mention RAG but never expand it.",
    "The other term Retrieval-Only System (RAG) uses different initials.",
    "RAG appears in running text.\n\n## References\n\n[2] " + OPEN,
    "RAG appears in running text.\n\n~~~\n" + OPEN + "\n~~~",
    "> " + OPEN,
])
def test_references_notes_or_bad_initials_do_not_prove_an_expansion(body):
    note = "The draft never expands RAG."
    assert validate(note, "# Study\n\n" + body, source=OPEN)["note"] == note


@pytest.mark.parametrize("note", [
    "The abstract never expands RAG.", "RAG is not expanded at first use.",
    "The article does not explain how the retrieval mechanism works.",
    "The decision paragraph does not identify this as RAG-Sequence specifically.",
    "The table and page numbers were not independently checked against the original papers.",
    "Citation [2] appears after the wrong sentence.",
])
def test_local_and_independent_caveats_are_not_superseded_by_global_text(note):
    assert validate(note)["note"] == note


@pytest.mark.parametrize(("source", "ref"), [
    (NOTES, 1), (NOTES.replace("7-8", "6-8"), 2), ("", 2),
    ("Another topic, pp. 7-8: tested on 82 leadership changes.", 2),
    ("Index hot-swapping, pp. 7-8: note contains no nearby quantitative evidence.", 2),
])
def test_page_match_requires_exact_range_cited_source_and_nearby_topic_facts(source, ref):
    assert validate(PAGE_DOUBT, source=source, ref=ref)["note"] == PAGE_DOUBT


def test_unrelated_variant_value_not_used_to_rewrite_omission():
    note = "The draft is citing 44.5 alone without naming RAG-Sequence."
    wrong = DRAFT.replace(LABEL, "RAG-Sequence 44.1 versus RAG-Token 44.5 [2].")
    assert validate(note, wrong)["note"] == note
