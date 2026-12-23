"""Bounded reviewer recovery, without treating invalid bindings as evidence."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_article_review as R, crew_protocol as P

REPORT = ("# Study\n\n## Abstract\n\n" + " ".join(["evidence"] * 180)
          + "\n\n## 3. Methodology\n\n"
          + "Point estimates are calculated from bootstrap samples instead of observed counts.")


def option(section):
    return next(r for r in R.draft_excerpt_options(REPORT, "research") if r["section"] == section)


def finding(section="phuong_phap", ref=None, issues=None):
    return {"section": section, "excerpt_ref": ref or option("phuong_phap")["excerpt_ref"],
            "issues": ["Calculate estimates from observed counts."] if issues is None else issues}


def review(*fixes, verdict="Revise"):
    return {"verdict": verdict, "must_fix": [], "section_fixes": list(fixes)}


@pytest.mark.parametrize("bad", [
    finding(section="unknown-section"),
    finding(section="tom_tat"),
    finding(ref="D999"),
    finding(ref=["D2"]),
    finding(issues="Issues must be a list, not an unvalidated string."),
    {"section": "phuong_phap", "excerpt": "A passage from an older draft, not this manuscript.",
     "issues": ["Check this old draft."]},
    {**finding(), "retained_excerpts": ["An excerpt from an unrelated previous manuscript."]},
    "malformed finding",
])
def test_one_binding_repair_then_incomplete_without_wrong_scope(bad):
    validate = R.grounded_validator(REPORT, "research")
    with pytest.raises(ValueError, match="One binding repair is allowed"):
        validate(review(bad))
    result = validate(review(bad, verdict="Accept"))
    assert result["verdict"] == "Revise"
    assert result["review_complete"] is False and result["review_status"] == "incomplete"
    assert result["revision_scope_unresolved"] is True
    assert result["review_binding"]["unresolved_findings"]
    assert result["section_fixes"] == [] and result["must_fix"] == []
    assert validate(result)["review_complete"] is False
    # A fresh validator/cached round-trip must retain the fail-closed state.
    assert R.grounded_validator(REPORT, "research")(result)["verdict"] == "Revise"


@pytest.mark.parametrize("bad_first", [False, True])
def test_valid_findings_survive_bad_sibling_in_either_order(bad_first):
    good = finding()
    bad = finding(section="missing", issues=["An unbound assertion about a different section."])
    fixes = (bad, good) if bad_first else (good, bad)
    validate = R.grounded_validator(REPORT, "research")
    with pytest.raises(ValueError):
        validate(review(*fixes))
    result = validate(review(verdict="Accept"))
    assert result["must_fix"] == good["issues"]
    assert result["section_fixes"][0]["section"] == "phuong_phap"
    assert result["section_fixes"][0]["excerpt"] == option("phuong_phap")["excerpt"]
    assert result["verdict"] == "Revise" and not result["review_complete"]


def test_exact_repaired_issue_clears_binding_error_but_keeps_adverse_verdict():
    validate = R.grounded_validator(REPORT, "research")
    with pytest.raises(ValueError):
        validate(review(finding(section="tom_tat")))
    result = validate(review(finding()))
    assert result["review_complete"] is True
    assert result["review_binding"]["unresolved_findings"] == []
    assert result["must_fix"] and result["verdict"] == "Revise"


def test_invalid_must_fix_is_quarantined_not_promoted_to_a_revision():
    bad = finding(section="unknown", issues=["Unbound claim."])
    response = review(bad)
    response["must_fix"] = bad["issues"]
    validate = R.grounded_validator(REPORT, "research")
    with pytest.raises(ValueError):
        validate(response)
    result = validate(response)
    assert not result["must_fix"] and not result["section_fixes"]
    assert result["verdict"] == "Revise" and not result["review_complete"]


def test_incomplete_cannot_be_ready_even_if_other_checks_pass():
    validate = R.grounded_validator(REPORT, "research")
    with pytest.raises(ValueError):
        validate(review(finding(section="unknown")))
    result = validate(review(verdict="Accept"))
    crew = SimpleNamespace(task_kind="survey", report=REPORT, run_experiments=False,
                           article_audit={"coverage_complete": True})
    ready = P.readiness(crew, {"review": result, "verdict": result["verdict"]}, {"passed": True})
    assert ready["state"] == "needs_review" and not ready["publication_ready"]


def test_clean_accept_has_no_binding_warning():
    result = R.grounded_validator(REPORT, "research")(review(verdict="Accept"))
    assert result["verdict"] == "Accept" and result["review_complete"]
    assert result["review_binding"]["unresolved_findings"] == []


def test_top_level_schema_errors_are_not_silently_downgraded():
    validate = R.grounded_validator(REPORT, "research")
    for _ in range(3):
        with pytest.raises(ValueError):
            validate({"verdict": "Accept", "must_fix": [], "section_fixes": "not an array"})


def test_replay_archived_live_rag_binding_failure():
    root = Path(__file__).resolve().parents[2] / "output/live-ab-20261220-1124/arm-a/cases/retrieval-sparse"
    if not root.is_dir():
        pytest.skip("Optional local archived live-provider receipt is not in the test distribution")
    report = (root / "08_report.md").read_text(encoding="utf-8")
    response1 = (root / "context/invalid-response-0020.md").read_text(encoding="utf-8")
    response2 = (root / "context/invalid-response-0022.md").read_text(encoding="utf-8")
    validate = R.grounded_validator(report, "survey")
    with pytest.raises(ValueError, match="Scoped findings require nonempty issue strings"):
        validate(response1)
    result = validate(response2)
    assert result["review_status"] == "incomplete" and result["verdict"] == "Revise"
    assert not result["section_fixes"] and len(result["review_binding"]["unresolved_findings"]) == 4
    assert {e["section"] for e in result["review_binding"]["unresolved_findings"]} == {"phan_tich", "phan_tach"}


def test_node_reviewer_finishes_incomplete_review_and_still_runs_source_audit(tmp_path, monkeypatch):
    from core import crew_graph as G, crew_evidence as E, storage
    from core.crew import Crew
    import requests

    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("No live provider calls in this test"))
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("No live provider calls in this test"))
    c = Crew("Compare retrieval approaches", "offline-test-key", workspace_base=tmp_path,
             out_dir=tmp_path / "runs/review-binding", task_kind="survey", article_quality=True)
    c.report = "# Study\n\n## 5. Limitations\n\nOnly abstract-level evidence is available for this comparison."
    c.papers = [{"title": "Retrieval method", "abstract": "Only abstract-level evidence is supplied.",
                 "url": "https://example.test/abstract"}]
    c.literature = "Only abstract-level evidence is available. [1]"
    bad = review({"section": "nonexistent", "excerpt_ref": "D1", "issues": ["Check the evidence boundary."]})
    attempts = []

    def ask(role, stage, messages, **kwargs):
        assert role == "reviewer"
        validator = kwargs["response_validator"]
        for _ in range(2):
            attempts.append(bad)
            raw = json.dumps(bad)
            try:
                validator(raw)
            except ValueError:
                continue
            return raw  # production caller validates the returned text again
        pytest.fail("More than one binding repair was requested")

    audits = []

    def audit(crew, report, ledger):
        audits.append(report)
        result = {"report_sha256": E._hash(report), "claims": [], "assigned": 0,
                  "assessed": 0, "issues": 0, "coverage_complete": True,
                  "scope": "Orchestration fixture only, no source-support claim", "status": "assessed"}
        crew.article_audit = result
        return result

    c.ask = ask
    monkeypatch.setattr(G, "_article_claim_audit", audit)
    result = G.node_reviewer(c, {})
    assert len(attempts) == 2 and audits == [c.report]
    assert result["verdict"] == "Revise" and not result["review"]["review_complete"]
    assert (c.dir / "08g_article_review.json").is_file()
    assert (c.dir / "peer_review.json").is_file()
    ready = P.readiness(c, result, {"passed": True})
    assert ready["state"] == "needs_review" and not ready["publication_ready"]
