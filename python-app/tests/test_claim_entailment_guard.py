"""Offline regressions: citations, semantic abstentions, reviewer grounding and coverage."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_article_review as review, crew_evidence as E, crew_verifier as V
from core.crew_entailment import support_issue


def paper(idx, text, kind="paper_abstract"):
    return {"id": f"src-{idx}", "source_ref": f"P{idx}A", "paper_idx": idx,
            "kind": kind, "text": text, "sha256": E._hash(text),
            "path": f"01_papers.json#/{idx-1}/abstract", "provenance": "published_source"}


def audit(monkeypatch, claim, passages, *, verdict="supported", pick=None):
    report = "# Evidence\n\n## 1. Introduction\n\n" + claim
    sources = [paper(i, text) for i, text in enumerate(passages, 1)]
    monkeypatch.setattr(E, "ensure", lambda _: {"sources": sources})
    crew = SimpleNamespace(task_kind="survey", article_audit="previous",
                           _write=lambda *a: pytest.fail("a batch must not publish a partial audit"))
    assigned = E.document_candidates(report, crew.task_kind)
    assert len(assigned) == 1
    refs = [q["quote_ref"] for q in json.loads(E.quote_prompt(sources, claim))
            if pick is None or q["paper_idx"] in pick]
    checks = [{"claim_ref": assigned[0]["claim_ref"], "verdict": verdict, "quote_refs": refs}]
    result = E.audit(crew, checks, report, assigned=assigned, persist=False)
    assert crew.article_audit == "previous"
    assert result["coverage_complete"] and result["assessed"] == result["assigned"] == 1
    return result, result["claims"][0]


@pytest.mark.parametrize(("claim", "quote"), [
    ("The design supports provenance and permits world-knowledge updates [1].",
     "Providing provenance and updating world knowledge remain open research problems."),
    ("The treatment improves patient recovery [1].",
     "Whether the treatment improves recovery remains an open question."),
    ("The optimizer reduces reconstruction error [1].",
     "Error reduction remains an open question."),
])
def test_open_problem_is_not_a_demonstrated_result(monkeypatch, claim, quote):
    result, row = audit(monkeypatch, claim, [quote])
    assert row["grounded"] and row["quote_found"] and row["citation_matches"]
    assert row["model_verdict"] == "supported" and row["verdict"] == "uncertain"
    assert "open problem" in row["entailment_issue"]
    assert result["issues"] == 1 and result["status"] == "needs_attention"


def test_real_finding_or_actual_open_question_survives(monkeypatch):
    quote = "The best method of improving recovery remains an open question."
    _, row = audit(monkeypatch, "Improving recovery remains an open question [1].", [quote])
    assert row["verdict"] == "supported"
    result, row = audit(monkeypatch, "The treatment improves recovery [1].",
                        [quote + " Our study shows that the treatment improves recovery."])
    assert row["verdict"] == "supported" and not row.get("entailment_issue")
    assert result["issues"] == 0


def test_citations_are_not_proof_of_corpus_wide_absence(monkeypatch):
    claim = "No supplied source compares two pipelines on matched datasets [1, 2]."
    sources = ["We learn embeddings with a dual encoder.",
               "The model outperforms baselines on three tasks."]
    _, row = audit(monkeypatch, claim, sources, pick={1})
    assert not row["citation_matches"] and row["verdict"] == "uncertain"
    _, row = audit(monkeypatch, claim, sources)
    assert row["grounded"] and row["verdict"] == "uncertain"
    assert "absence" in row["entailment_issue"]
    assert row["model_verdict"] == "supported"


def test_explicit_limitations_must_match_every_source(monkeypatch):
    claim = "Neither paper reports latency under load [1, 2]."
    limitation = "We did not measure latency under load."
    _, row = audit(monkeypatch, claim, [limitation, "The study measured no staffing costs."])
    assert row["verdict"] == "uncertain"
    _, row = audit(monkeypatch, claim, [limitation, "No latency metrics were recorded."])
    assert row["verdict"] == "supported"
    assert support_issue("No supplied source reports latency.", [(1, limitation)], {1, 2})


@pytest.mark.parametrize("verdict", ["uncertain", "contradicted"])
def test_guard_never_upgrades_or_erases_an_adverse_verdict(monkeypatch, verdict):
    _, row = audit(monkeypatch, "The treatment improves patient recovery [1].",
                   ["Whether recovery improves is an open question."], verdict=verdict)
    assert row["verdict"] == row["model_verdict"] == verdict


PROSE = "On three open-domain QA tasks, this method sets new records [2]."
PUBLISHED = "We set new records on three open domain QA tasks, outperforming baselines."
DENIAL = ("Claims results on three open-domain QA tasks citing [2]; the specific count "
          "'three' is not verifiable from the supplied abstract excerpt alone.")


def validator(excerpts):
    report = "# Summary\n\n## 1. Introduction\n\n" + PROSE
    option = review.draft_excerpt_options(report, "survey")[0]
    check = review.grounded_validator(report, "survey", source_passages=E.passages(excerpts, PROSE))
    result = {"verdict": "Revise", "must_fix": [], "section_fixes": [
        {"section": option["section"], "excerpt_ref": option["excerpt_ref"], "issues": [DENIAL]}]}
    return check, result


def test_explicit_count_needs_same_paper_and_object_preserve_other_issues(monkeypatch):
    _, row = audit(monkeypatch, PROSE, ["A different experimental result was found.", PUBLISHED], pick={2})
    assert row["verdict"] == "supported"
    check, result = validator([paper(2, PUBLISHED)])
    result["section_fixes"][0]["issues"].append("Specify the baseline.")
    with pytest.raises(ValueError, match="disputed count"):
        check(result)
    recovered = check({"verdict": "Accept", "must_fix": [], "section_fixes": []})
    assert recovered["verdict"] == "Revise" and recovered["must_fix"] == ["Specify the baseline."]


@pytest.mark.parametrize("excerpts", [
    [paper(1, PUBLISHED)], [paper(2, "We tested three unrelated image models.")],
    [paper(2, "Our team did not test on three open domain QA tasks.")],
    [paper(2, "We set new records on three open domain")],
    [paper(2, PUBLISHED, "paper_fulltext")], []
])
def test_wrong_or_partial_sources_do_not_silence_reviewer(excerpts):
    check, result = validator(excerpts)
    assert DENIAL in check(result)["must_fix"]


def verifier():
    def reply(_, __, messages, **kw):
        items = json.loads(messages[-1]["content"].split("Claims to verify:\n", 1)[1])
        return json.dumps({"verifications": [
            {"claim_index": i, "verdict": "SUPPORTS", "confidence": .9, "reason": "Model says yes"}
            for i in range(len(items))]})
    return SimpleNamespace(ask=reply, _check_stop=lambda: None)


def test_assignment_coverage_is_not_discovery_coverage():
    claims = "\n".join(f"Finding {i} on system efficiency [1]." for i in range(29))
    result = V.verify_all_claims(claims, [{"abstract": "We studied system efficiency."}],
                                 verifier(), max_claims=12)
    assert result["total_claims"] == result["assessed"] == 12
    assert result["assignment_complete"] and not result["coverage_complete"]
    assert result["unselected_count"] == 17 and result["discovered_claims"] == 29
    assert "12/29" in V.format_verification_report(result)
    all_rows = V.verify_all_claims(claims, [{"abstract": "We studied system efficiency."}], verifier())
    assert all_rows["coverage_complete"] and all_rows["unselected_count"] == 0


def test_preliminary_verifier_does_not_approve_unsupported_or_missing_citations():
    result = V.verify_all_claims("The method improves recovery [1].\nAnother claim [2].",
                                 [{"abstract": "Recovery remains an open question."}], verifier())
    assert not result["verified"] and not result["coverage_complete"]
    assert len(result["not_verified"]) == len(result["not_mentioned"]) == 1
    assert result["not_mentioned"][0]["model_verdict"] == "SUPPORTS"
