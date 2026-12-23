"""Offline regression coverage for budget-aware writing and partial audit resume."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_article as A, crew_deep as D, crew_evidence as E
from core import crew_graph as G, crew_protocol as P, crew_state as CS, crew_task_validation as TASK, storage
from core import crew_tools as TOOLS
from core.crew import Crew, CrewError


def _candidate_rows(messages):
    content = messages[-1]["content"].split("[CLAIM CANDIDATES]\n", 1)[1]
    return json.JSONDecoder().raw_decode(content)[0]


def _judgment(claim, verdict="supported"):
    return {"claim_ref": claim["claim_ref"], "quote_refs": claim["allowed_quote_refs"][:1], "verdict": verdict}


def _test_crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    crew = Crew("Compare indexing techniques", "offline-test-key", workspace_base=tmp_path,
                out_dir=tmp_path / "runs" / "writer-audit", task_kind="survey", article_quality=True,
                editorial_profile="explainer", semi_autonomous=True)
    crew.papers = [TOOLS.normalize_paper(row) for row in [
        {"title": "Sparse indexes", "abstract": "Inverted indexes match terms efficiently.",
         "url": "https://example.test/sparse"},
        {"title": "Dense indexes", "abstract": "Dense indexes represent text with embeddings.",
         "url": "https://example.test/dense"},
    ]]
    crew.report = ("# Match the indexing method\n\n## What the evidence supports\n\n"
                   "Inverted indexes match terms efficiently [1].\n\n"
                   "Dense indexes represent text with embeddings [2].\n")
    return crew


@pytest.mark.parametrize("error", [B.BudgetExhausted, CrewError])
@pytest.mark.parametrize("alter", ["none", "report", "sources", "authors", "wrong_quote", "legacy_shape"])
def test_partial_batch_survives_failure_and_only_requests_missing_with_exact_binding(tmp_path, monkeypatch, error, alter):
    crew = _test_crew(tmp_path, monkeypatch)
    if alter == "legacy_shape":
        # A raw historical producer may lack normalization. Resume must not
        # infer that the metadata whose fingerprint changed is equivalent.
        for paper in crew.papers:
            paper.pop("authors")
    calls = []
    wrong_quote_aliases = []
    def interrupted(role, stage, messages, response_validator, **kwargs):
        rows = _candidate_rows(messages)
        calls.append([r["claim_ref"] for r in rows])
        assert role == "evidence" and calls == [["C1", "C2"]]
        wrong_quote_aliases.extend(rows[1]["allowed_quote_refs"])
        assert not set(rows[0]["allowed_quote_refs"]) & set(wrong_quote_aliases)
        bad = {"checks": [_judgment(rows[0], "contradicted"), {"claim_ref": "C2", "verdict": "maybe"}]}
        with pytest.raises(ValueError, match="own explicit verdict"):
            response_validator(json.dumps(bad))
        raise error("Synthetic quota/transport pause")
    crew.ask = interrupted
    with pytest.raises(error, match="Synthetic quota/transport pause"):
        G._article_claim_audit(crew, crew.report, E.ensure(crew))
    received = json.loads((crew.dir / "08d_article_audit.json").read_text(encoding="utf-8"))
    assert received["status"] == "incomplete" and not received["coverage_complete"]
    assert (received["assigned"], received["assessed"], received["remaining"]) == (2, 1, 1)
    assert received["claims"][0]["verdict"] == "contradicted"
    assert P.readiness(crew, {}, {"passed": True})["publication_ready"] is False
    path, = crew.dir.glob("context/article_audits/*/batch_001_partial.json")
    cache = json.loads(path.read_text(encoding="utf-8"))
    assert len(cache["checks"]) == 1 and cache["checks"][0]["verdict"] == "contradicted"
    if alter == "report":
        crew.report = crew.report.replace("Match the indexing method", "Choose the indexing method")
    elif alter == "sources":
        crew.papers[1]["abstract"] += " The supplied text was updated."
    elif alter == "authors":
        crew.papers[0]["authors"] = ["Other Test Author"]
    elif alter == "wrong_quote":
        addresses = json.loads(next(crew.dir.glob("context/article_audits/*/batch_001_addresses.json")).read_text(encoding="utf-8"))
        cache["checks"][0]["quote_refs"] = [addresses["quotes"][wrong_quote_aliases[0]]]
        assert cache["checks"][0]["quote_refs"]
        path.write_text(json.dumps(cache), encoding="utf-8")
    else:
        # A distinct Crew instance reconstructs the run from its on-disk
        # checkpoint, rather than keeping accepted decisions in a closure.
        CS.checkpoint(crew, {"question": crew.question}, phase="layers")
        previous = crew
        crew = CS.resume(previous.dir, "offline-test-key")
        assert crew is not previous and crew.report == previous.report

    def resumed(role, stage, messages, response_validator, **kwargs):
        rows = _candidate_rows(messages)
        calls.append([r["claim_ref"] for r in rows])
        good = json.dumps({"checks": [_judgment(claim) for claim in rows]})
        response_validator(good)
        return good
    crew.ask = resumed
    final = G._article_claim_audit(crew, crew.report, E.ensure(crew))
    assert calls[1] == (["C2"] if alter == "none" else ["C1", "C2"])
    assert (final["assigned"], final["assessed"]) == (2, 2)
    assert final["coverage_complete"]
    if alter == "none":
        assert final["status"] == "needs_attention"
        assert [c["verdict"] for c in final["claims"]] == ["contradicted", "supported"]
    assert P.readiness(crew, {}, {"passed": True})["publication_ready"] is False
    stable = len(calls)
    assert G._article_claim_audit(crew, crew.report, E.ensure(crew))["coverage_complete"]
    assert len(calls) == stable  # completed current receipts do not spend a request


@pytest.mark.parametrize("use_local", [True, False])
def test_graph_mixed_citation_needs_exact_approved_local_proof(tmp_path, monkeypatch, use_local):
    crew = _test_crew(tmp_path, monkeypatch)
    crew.report = ("# Use independent records\n\n## What the evidence supports\n\n"
                   "Inverted indexes match terms efficiently [1] and this approved run completed "
                   "all five synthetic indexing tests [observation:test-run].\n")
    source = {"id": "local-test", "source_ref": "M:test-run", "kind": "imported_observation",
              "text": "This approved run completed all five synthetic indexing tests.",
              "paper_idx": None, "path": None, "provenance": "user_reported"}
    source["sha256"] = E._hash(source["text"])
    ledger = E.ensure(crew)
    ledger["sources"].append(source)
    monkeypatch.setattr(E, "ensure", lambda _: ledger)
    seen = []

    def ask(role, stage, messages, response_validator, **kwargs):
        observed, = _candidate_rows(messages)
        seen.append(observed)
        assert {"M:test-run"} == set(observed["quote_options_by_local_source"])
        local_quotes = observed["quote_options_by_local_source"]["M:test-run"]
        assert local_quotes
        quoted = observed["quote_options_by_citation"]["1"][:1] + (local_quotes[:1] if use_local else [])
        raw = json.dumps({"checks": [{"claim_ref": observed["claim_ref"], "quote_refs": quoted,
                                      "verdict": "supported"}]})
        if not use_local:
            try:
                response_validator(raw)
            except ValueError as exc:
                assert "explicit local observation/trial anchor" in str(exc)
                response_validator(raw)
        else:
            response_validator(raw)
        return raw
    crew.ask = ask
    audit = G._article_claim_audit(crew, crew.report, ledger)
    assert len(seen) == 1 and audit["assigned"] == 1
    assert audit["coverage_complete"]  # there is a structured verdict in either case
    assert audit["claims"][0]["grounded"] is use_local
    assert audit["claims"][0]["verdict"] == ("supported" if use_local else "uncertain")
    if not use_local:
        assert audit["issues"] and audit["status"] == "needs_attention"
        assert not list(crew.dir.glob("context/article_audits/*/batch_001.json"))


def test_max_and_range_share_the_final_counter_and_ignore_descriptive_examples():
    prompt = "Write an 800–860 word explainer. No more than 850 words."
    assert TASK.word_limits(prompt) == [(800, 860), (None, 850)]
    report = "audited-evidence " * 850
    assert A.word_count(report) == 850 and TASK.check(prompt, report)["passed"]
    assert not TASK.check(prompt, report + " extra")["passed"]
    assert D._explainer_bounds(prompt, 830)["max"] == 850
    assert not TASK.word_limits("Describe studies on manuscripts under 850 words.")
    assert not TASK.word_limits("Consider this example:\n\n> No more than 850 words.")
    assert TASK.word_limits("Keep the article under 850 words.") == [(None, 849)]


def test_length_receipt_is_rebound_to_finalized_bytes(tmp_path, monkeypatch):
    crew = _test_crew(tmp_path, monkeypatch)
    draft = crew.report
    prior = D._measure_explainer_receipt(crew, draft, {
        "editorial_profile": "explainer", "writing_attempts": 1})
    crew._write("08c_length_check.json", json.dumps(prior))
    crew.report = draft + "\n## References\n\n[1] Registered reference A.\n"
    D.refresh_explainer_receipt(crew)
    new = json.loads((crew.dir / "08c_length_check.json").read_text(encoding="utf-8"))
    assert new["written_draft_sha256"] == P.digest(draft)
    assert new["report_sha256"] == P.digest(crew.report)
    assert new["words"] == A.word_count(crew.report)
    assert new["words_without_references"] + new["reference_words"] == new["words"]
    assert new["status"] == "needs_review_length"
