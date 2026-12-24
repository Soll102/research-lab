"""Offline evidence-first article regressions. No provider requests or code execution."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import pytest

_ROOT = tempfile.TemporaryDirectory(prefix="article-quality-tests-")
os.environ["LOCALAPPDATA"] = str(Path(_ROOT.name) / "local")
os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_deep as D, crew_evidence as E
from core import crew_graph as G, crew_revision as R, crew_state as CS, storage
from core.crew import Crew, CrewError, CrewStopped


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(B, "BUDGET", B.Budget())


def make(tmp_path, **kwargs):
    c = Crew("Compare attention approaches", "test-key", workspace_base=tmp_path,
             out_dir=tmp_path / "runs/run-quality", task_kind="survey", article_quality=True, **kwargs)
    c.papers = [
        {"title": "Sparse attention", "abstract": "Model A uses sparse attention.",
         "extended": "Methods\nSparse blocks are used.\nResults\nMemory use depends on block size.",
         "authors": ["Author A"], "url": "https://example.test/a"},
        {"title": "Dense attention", "abstract": "Model B uses dense attention.",
         "authors": ["Author B"], "url": "https://example.test/b"},
    ]
    c.literature = "Model A uses sparse attention. [1]"
    return c


def check(claim="Model A uses sparse attention.", quote="Model A uses sparse attention.", **extra):
    return {"claim": claim, "quote": quote, "paper_idx": 1, "verdict": "supported", **extra}


def section(title, sentence):
    text = (f"## {title}\n\n{sentence} "
            f"The scope of {title} is restricted to the available source evidence. "
            "The comparison separates reported findings from assumptions and does not "
            "claim a new experiment. Differences in data and evaluation limit generalization. "
            "A practitioner should validate the method in the intended setting before "
            "treating a narrow result as a universal recommendation.\n")
    if title == "Abstract":
        addition = (" The evidence is restricted to retrieved studies and their reported assumptions. "
                    "Comparisons require source-specific interpretation and cannot establish results for an "
                    "unmeasured deployment or a different evaluation population.")
        while len(re.findall(r"\w+", text)) < 170:
            text = text.rstrip() + addition + "\n"
    return text


def article():
    return ("# Comparison\n\n"
            "## 1. Introduction\n\nAccepted introduction [1].\n\n"
            "## 5. Limitations\n\nWeak limitations [1].\n\n"
            "## 6. Conclusion\n\nAccepted conclusion [1].\n\n"
            "## References\n\n[1] Sparse attention.\n")


def test_quotes_bind_to_the_cited_paper_not_the_pool(tmp_path):
    c = make(tmp_path)
    sources = E.build_sources(c)
    ledger = E.build_ledger(sources, [check(quote="Model B uses dense attention.")], c.literature)
    row = ledger["claims"][0]
    assert not row["quote_found"] and row["verdict"] == "uncertain"
    assert ledger["supported"] == 0


def test_exact_quote_and_claim_have_source_and_document_spans(tmp_path):
    c = make(tmp_path)
    ledger = E.build_ledger(E.build_sources(c), [check()], c.literature)
    row = ledger["claims"][0]
    source = next(s for s in ledger["sources"] if s["id"] == row["source_id"])
    assert row["grounded"] and ledger["supported"] == 1
    assert source["text"][row["quote_span"]["start"]:row["quote_span"]["end"]] == row["quote"]
    assert c.literature[row["claim_span"]["start"]:row["claim_span"]["end"]] == row["claim"]
    assert row["source_path"] == "01_papers.json#/0/abstract"
    assert row["provenance"] == "published_source" and row["source_sha256"]


def test_made_up_document_claim_is_not_supported(tmp_path):
    c = make(tmp_path)
    rows = E.normalize_checks([check(claim="An invented sentence.")], E.build_sources(c), c.literature)
    assert rows[0]["quote_found"] and not rows[0]["claim_found"]
    assert rows[0]["verdict"] == "uncertain"


@pytest.mark.parametrize("idx", [True, False, 0, -1, "not-a-number"])
def test_invalid_citation_index_cannot_use_a_valid_source_id(tmp_path, idx):
    c = make(tmp_path)
    sources = E.build_sources(c)
    sid = sources[0]["id"]
    rows = E.normalize_checks([check(source_id=sid, paper_idx=idx)], sources, c.literature)
    assert not rows[0]["grounded"]


@pytest.mark.parametrize("marker", ["[notes]", "[workspace]", "[W1]"])
def test_unregistered_workspace_markers_are_rejected_as_pseudocitations(tmp_path, marker):
    from core import crew_claims as CLAIMS

    c = make(tmp_path)
    issues = CLAIMS.reference_issues(
        f"## 1. Introduction\n\nThe source text is incomplete {marker}.", c.papers, "survey")

    assert any("is not a registered reference" in issue for issue in issues)


def test_invalid_source_id_does_not_fall_back_to_matching_text(tmp_path):
    c = make(tmp_path)
    rows = E.normalize_checks([check(source_id="src-invented")], E.build_sources(c), c.literature)
    assert not rows[0]["grounded"]


def test_duplicate_claims_do_not_inflate_support(tmp_path):
    c = make(tmp_path)
    ledger = E.build_ledger(E.build_sources(c), [check()] * 5, c.literature)
    assert ledger["supported"] == len(ledger["claims"]) == 1


def test_full_text_and_user_data_have_distinct_provenance(tmp_path):
    c = make(tmp_path)
    c._write("inputs/data.csv", "item,value\na,7")
    c.local_inputs = [{"snapshot": "inputs/data.csv", "path": "data.csv"}]
    sources = E.build_sources(c)
    full = next(s for s in sources if s["kind"] == "paper_fulltext")
    local = next(s for s in sources if s["kind"] == "workspace")
    assert full["paper_idx"] == 1 and full["provenance"] == "published_source"
    assert local["paper_idx"] is None and local["provenance"] == "user_supplied"
    text = E.passages(sources, "memory block size", 12000)
    assert "Memory use depends on block size." in text and full["id"] in text


def test_simulated_metrics_are_not_labeled_real_world_evidence(tmp_path):
    c = make(tmp_path)
    c.results = {"ran": True, "metrics": {"accuracy": .7}, "data_kind": "synthetic", "is_real": False}
    source = next(s for s in E.build_sources(c) if s["kind"] == "experiment")
    assert source["provenance"] == "simulated"
    c.results = {"ran": False, "metrics": {"accuracy": .7}}
    assert not any(s["kind"] == "experiment" for s in E.build_sources(c))
    c.results = {"ran": True, "metrics": {"ERROR": "failed"}}
    assert not any(s["kind"] == "experiment" for s in E.build_sources(c))


def test_saved_ledger_booleans_are_revalidated(tmp_path):
    c = make(tmp_path)
    ledger = E.build_ledger(E.build_sources(c), [check(quote="Invented quote")], c.literature)
    ledger["claims"][0].update(verdict="supported", grounded=True, quote_found=True)
    E.save(c, ledger)
    rebuilt = E.ensure(c)
    assert not rebuilt["claims"][0]["grounded"] and rebuilt["supported"] == 0


def test_outline_keeps_argument_contracts_and_does_not_force_unused_citations(tmp_path):
    c = make(tmp_path)
    ledger = E.build_ledger(E.build_sources(c), [check()], c.literature)
    E.save(c, ledger)
    cid = ledger["claims"][0]["id"]
    data = {"title": "Attention comparison", "thesis": "Compare approaches within evidence",
            "sections": [{"title": "2. Literature Overview", "goal": "Compare sparsity choices",
                          "argument": "Different designs make different tradeoffs",
                          "counterargument": "The studies use different settings",
                          "transition": "Define the comparison criteria next",
                          "claim_ids": [cid, "claim-invented"], "cites": [1, 99]}]}
    outline = D._normalize(data, c)
    sec = next(s for s in outline["sections"] if s["id"] == "tai_lieu")
    assert sec["claim_ids"] == [cid] and sec["cites"] == [1]
    assert sec["argument"] == data["sections"][0]["argument"]
    assert not any(2 in s["cites"] for s in outline["sections"])
    assert all(s["id"] for s in outline["sections"])


def test_outline_prompt_is_evidence_first(tmp_path):
    c = make(tmp_path)
    seen = []
    c.ask = lambda role, stage, msgs, **kw: seen.append(msgs) or '{"title":"T","thesis":"Limited comparison"}'
    D._outline(c)
    assert "counterargument" in seen[0][0]["content"]
    assert "do not force every retrieved paper" in seen[0][0]["content"]
    assert "EVIDENCE LEDGER" in seen[0][1]["content"]


def test_uncited_sources_remain_in_corpus_but_not_references(tmp_path):
    c = make(tmp_path)
    c.report = article()
    output = c._finalize_report(c.report)
    log = CS.read_json(c.dir, "source_use.json")
    assert log["cited"] == [1] and log["excluded"][0]["paper_idx"] == 2
    assert "[2] Dense attention." not in output
    assert len(c.papers) == 2


def test_section_parser_ignores_headings_inside_code_fences():
    report = "# T\n\n## 1. Introduction\n\n```markdown\n## Not a section\n```\n\n## 5. Limitations\n\ntext\n"
    prefix, sections = R.split_sections(report, "survey")
    assert len(sections) == 2 and prefix == "# T\n\n"
    assert sections[0]["id"] == "gioi_thieu" and sections[1]["id"] == "han_che"


def test_targets_can_use_section_ids_titles_or_named_legacy_requests():
    report = article()
    targets, missing = R.select_targets(report, {"section_fixes": [
        {"section": "han_che", "issues": ["Improve limitations"]}]}, "survey")
    assert targets == {"han_che": ["Improve limitations"]} and not missing
    targets, missing = R.select_targets(report, {"must_fix": ["Improve the Limitations section."]}, "survey")
    assert set(targets) == {"han_che"} and not missing


def test_targeted_revision_preserves_other_sections_exactly(tmp_path):
    c = make(tmp_path)
    c.report = article()
    c.revision_request = {"section_fixes": [{"section": "han_che", "issues": ["Explain sample limits."]}],
                          "must_fix": ["Explain sample limits."]}
    seen = []
    def revise(role, stage, msgs, **kw):
        seen.append(msgs)
        assert "## 5. Limitations" in msgs[0]["content"]
        return section("5. Limitations", "Sample size limits comparison [1].")
    c.ask = revise
    result = R.revise(c)
    assert len(seen) == 1 and result["changed_sections"] == ["han_che"] and not result["blocked"]
    _, before = R.split_sections(c.report, c.task_kind)
    _, after = R.split_sections(result["report"], c.task_kind)
    for old, new in zip(before, after):
        if old["id"] != "han_che":
            assert old["text"] == new["text"]
    assert "Weak limitations" not in result["report"]


def test_unknown_revision_scope_never_triggers_whole_article_rewrite(tmp_path):
    c = make(tmp_path)
    c.report = article()
    c.revision_request = {"must_fix": ["Make everything better."]}
    c.ask = lambda *a, **k: pytest.fail("An unknown scope must not trigger generation")
    result = R.revise(c)
    assert result["blocked"] and result["report"] == c.report
    assert result["unmapped"] == ["Make everything better."]


def test_model_cannot_replace_article_during_single_section_revision(tmp_path):
    c = make(tmp_path)
    c.report = article()
    c.revision_request = {"section_fixes": [{"section": "han_che", "issues": ["Fix it"]}]}
    c.ask = lambda *a, **k: "# A different article\n\n## 1. Introduction\n\nchanged\n"
    with pytest.raises(CrewError, match="scope"):
        R.revise(c)
    assert c.report == article()
    assert list((c.dir / "context/revisions").glob("*/*_rejected_*.md"))


def test_revision_resume_reuses_finished_sections(tmp_path):
    c = make(tmp_path, long_run=True)
    c.report = article()
    c.revision_request = {"section_fixes": [
        {"section": "gioi_thieu", "issues": ["Clarify scope."]},
        {"section": "han_che", "issues": ["Clarify limitations."]}]}
    CS.checkpoint(c, {"verdict": "Revise"}, completed_layer=7, phase="revise", revision_pending="writer")
    seen = []
    def first_pass(role, stage, msgs, **kw):
        seen.append(msgs)
        if len(seen) == 2:
            raise CrewStopped("interrupted revision")
        return section("1. Introduction", "A scoped comparison [1].")
    c.ask = first_pass
    with pytest.raises(CrewStopped):
        R.revise(c)
    assert len(CS.read_json(c.dir, "context/revision_checkpoint.json")["completed"]) == 1
    restored = CS.resume(c.dir, "new-key")
    assert restored.article_quality and restored.revision_request == c.revision_request
    remaining = []
    restored.ask = lambda role, stage, msgs, **kw: remaining.append(msgs) or section("5. Limitations", "Limits [1].")
    result = R.revise(restored)
    assert len(remaining) == 1 and set(result["changed_sections"]) == {"gioi_thieu", "han_che"}
    assert "Accepted conclusion [1]." in result["report"]


def test_changed_saved_revision_is_not_overwritten(tmp_path):
    c = make(tmp_path)
    c.report = article()
    c.revision_request = {"section_fixes": [{"section": "han_che", "issues": ["Fix it"]}]}
    c.ask = lambda *a, **k: section("5. Limitations", "New limits [1].")
    R.revise(c)
    manifest = CS.read_json(c.dir, "context/revision_checkpoint.json")
    c._write(manifest["completed"]["han_che"]["path"], "user edit")
    with pytest.raises(CrewError, match="section changed"):
        R.revise(c)


def test_audit_uses_declared_section_for_repeated_claims(tmp_path):
    c = make(tmp_path)
    c.report = ("# T\n\n## 1. Introduction\n\nModel A uses sparse attention. [1]\n\n"
                "## 5. Limitations\n\nModel A uses sparse attention. [1]\n")
    result = E.audit(c, [check(section="han_che")], c.report)
    row = result["claims"][0]
    _, sections = R.split_sections(c.report, "survey")
    assert row["claim_span"]["start"] >= sections[1]["start"]


def test_bad_claim_provenance_cannot_get_an_accept_verdict(tmp_path):
    c = make(tmp_path)
    c.report = "# T\n\n## 5. Limitations\n\nModel A uses sparse attention. [1]\n"
    c.ask = lambda *a, **k: json.dumps({"scores":dict(novelty=20,method=25,clarity=20,honesty=25),"total": 90, "verdict": "Accept", "must_fix": [],
        "claim_checks": [check(quote="Invented passage", section="han_che")]})
    result = G.node_reviewer(c, {})
    assert result["verdict"] == "Revise"
    assert result["review"]["section_fixes"][0]["section"] == "han_che"
    assert c.article_audit["issues"] >= 1 and not c.article_audit["coverage_complete"]


@pytest.mark.parametrize("failure", ["invalid JSON", CrewError("reviewer unavailable")])
def test_evidence_first_review_failure_cannot_default_to_accept(tmp_path, failure):
    c = make(tmp_path)
    c.report = article()
    assert not c.long_run
    def reply(role, stage, messages, **kwargs):
        assert role == "reviewer", "A failed mandatory review must stop before the claim audit"
        if isinstance(failure, Exception):
            raise failure
        return failure
    c.ask = reply
    with pytest.raises(CrewError, match="review incomplete"):
        G.node_reviewer(c, {})
    assert not (c.dir / "peer_review.json").exists()


@pytest.mark.parametrize("use_ref", [True, False])
def test_article_citations_must_match_the_quote_source(tmp_path, use_ref):
    c = make(tmp_path)
    c.report = "## 1. Introduction\n\nModel A uses sparse attention. [2]\n"
    quote = next(row for row in json.loads(E.quote_prompt(E.build_sources(c), "sparse"))
                 if row["source_ref"] == "P1A")
    raw = {"quote_ref": quote["quote_ref"], "verdict": "supported"}
    if use_ref:
        raw["claim_ref"] = E.document_candidates(c.report, c.task_kind)[0]["claim_ref"]
    else:
        # Legacy raw claims often leave the immediately following [n] outside
        # their text; that must not bypass the article citation check either.
        raw.update(claim="Model A uses sparse attention.", section="gioi_thieu")
    audit = E.audit(c, [raw], c.report)
    row = audit["claims"][0]
    assert row["quote_found"] and row["claim_found"]
    assert not row["citation_matches"] and not row["grounded"]
    assert row["verdict"] == "uncertain" and audit["issues"] == 1
    matching = c.report.replace("[2]", "[1]")
    row = E.audit(c, [raw], matching)["claims"][0]
    assert row["citation_matches"] and row["grounded"]


def test_scoped_repeated_claim_checks_its_own_citation(tmp_path):
    c = make(tmp_path)
    report = ("## 1. Introduction\n\nModel A uses sparse attention. [1]\n\n"
              "## 5. Limitations\n\nModel A uses sparse attention. [2]\n")
    row = E.audit(c, [check(section="han_che")], report)["claims"][0]
    assert row["quote_found"] and row["claim_found"]
    assert not row["citation_matches"] and not row["grounded"]


def test_claim_sample_excludes_only_code_owned_process_notices(tmp_path):
    from core.crew import harden_report
    c = make(tmp_path)
    report = ("# T\n\n## Abstract\n\nThis article compares attention mechanisms [1].\n\n"
              "## 6. Discussion\n\nModel A uses sparse attention. [1]\n\n"
              "## 5. Results\n\nNo measurements are available.\n\n"
              "## 8. Conclusion and Future Work\n\nThe available evidence remains limited [1].\n\n"
              "## References\n\n[1] P\n")
    report, _ = harden_report(report, {}, c.papers, preserve_prose=True)
    report += "\n> Model B uses dense attention. [2]\n"
    candidates = E.document_candidates(report)
    assert candidates
    assert not any("No experiment" in row["claim"] or "NO EXPERIMENTAL METRICS" in row["claim"]
                   or "remaining parts are a synthesis" in row["claim"] for row in candidates)
    assert any("Model A uses sparse attention" in row["claim"] for row in candidates)
    for row in candidates:
        assert report[row["start"]:row["end"]] == row["claim"]
    # A genuine source blockquote remains auditable, unlike pipeline notices.
    quote_doc = "## 1. Introduction\n\n> Model B uses dense attention. [2]\n"
    assert any("Model B uses dense attention" in row["claim"]
               for row in E.document_candidates(quote_doc))


def test_missing_claim_audit_is_explicitly_not_assessed(tmp_path):
    c = make(tmp_path)
    c.report = article()
    c.ask = lambda *a, **k: '{"scores":{"novelty":20,"method":20,"clarity":20,"honesty":20},"verdict":"Accept","total":80,"must_fix":[]}'
    result = G.node_reviewer(c, {})
    assert result["review"]["claim_audit"]["status"] == "incomplete"
    assert c.article_audit["assessed"] == 0


def test_evidence_node_writes_ledger_using_original_source_text(tmp_path):
    c = make(tmp_path)
    c.ask = lambda *a, **k: json.dumps({"checks": [check()]})
    result = G.node_evidence(c, {})
    assert result["evidence"]["supported"] == 1
    assert (c.dir / "evidence_ledger.md").exists()
    assert CS.read_json(c.dir, "evidence_ledger.json")["claims"][0]["quote_found"]


def test_safety_checks_do_not_duplicate_notices_during_revision():
    from core.crew import harden_report
    report = ("# T\n\n## Abstract\n\nThis article compares evidence [1].\n\n"
              "## 6. Discussion\n\nThe literature suggests tradeoffs [1].\n\n"
              "## 8. Conclusion and Future Work\n\nFurther validation is needed [1].\n\n"
              "## References\n\n[1] P\n")
    first, _ = harden_report(report, {"ran": False}, [{"title": "P"}], "q", preserve_prose=True)
    second, _ = harden_report(first, {"ran": False}, [{"title": "P"}], "q", preserve_prose=True)
    assert second == first
    assert "This article compares evidence" in second


def test_graph_performs_targeted_revision_without_redrafting_accepted_sections(tmp_path, monkeypatch):
    c = make(tmp_path, long_run=True)
    # This test isolates revision orchestration. Exact source audit/assignment
    # behavior is exercised independently in test_research_pipeline.py.
    def complete_source_audit(crew, report, ledger):
        assigned = E.document_candidates(report, crew.task_kind, 12)
        # Keep the isolated mock internally consistent: an empty claim list
        # cannot certify nonzero assignments under the editorial gate.
        rows = [{"claim": row["claim"], "quote": row["claim"], "verdict": "supported",
                 "grounded": True, "quote_found": True, "claim_found": True,
                 "citation_matches": True} for row in assigned]
        audit = {"report_sha256": E._hash(report), "policy_version": G.ARTICLE_AUDIT_POLICY,
                 "claims": rows, "assessed": len(assigned),
                 "assigned": len(assigned), "issues": 0, "coverage_complete": True,
                 "scope": "Test-assigned claims", "status": "assessed"}
        crew.article_audit = audit
        return audit
    monkeypatch.setattr(G, "_article_claim_audit", complete_source_audit)
    phases, before = [], []
    def draft(role, stage, msgs, **kw):
        system = msgs[0]["content"]
        if "Plan a LONG research report" in system:
            phases.append("outline")
            return '{"title":"Comparison","thesis":"Compare designs within the evidence"}'
        if system.startswith("Write ONE section"):
            title = re.search(r"Start with '## ([^']+)'", system).group(1)
            phases.append("draft:" + title)
            goal = re.search(r"\[SECTION GOAL\]\n([^\n]+)", msgs[1]["content"]).group(1)
            return section(title, "Model A uses sparse attention. [1] " + goal)
        if system.startswith("Revise ONE article section"):
            phases.append("revision")
            return section("5. Limitations", "The retrieved evidence does not establish generalization [1].")
        if role == "evidence":
            return json.dumps({"checks": [check(section="gioi_thieu")]})
        if role == "reviewer":
            phases.append("review")
            if phases.count("review") == 1:
                before.append(c.report)
                return json.dumps({"scores":dict(novelty=15,method=15,clarity=15,honesty=20),"verdict": "Revise", "total": 65,
                    "must_fix": ["Clarify the limits of generalization."],
                    "claim_checks": [check(section="gioi_thieu")],
                    "section_fixes": [{"section": "han_che", "issues": ["Clarify the limits of generalization."],
                        "excerpt": next(s for s in R.split_sections(c.report, c.task_kind)[1]
                                        if s["id"] == "han_che")["text"].split("\n\n",1)[1][:150]}]})
            return json.dumps({"scores":dict(novelty=20,method=20,clarity=20,honesty=20),"verdict": "Accept", "total": 80, "must_fix": [],
                               "claim_checks": [check(section="gioi_thieu")]})
        raise AssertionError(system)
    c.ask = draft
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: [
        G.Node("writer", "write", "write", [], G.node_writer),
        G.Node("reviewer", "review", "review", ["writer"], G.node_reviewer)])
    summary = c.run()
    assert summary["status"] == "ok" and summary["verdict"] == "Accept"
    assert summary["revise_rounds"] == 1 and phases.count("outline") == phases.count("revision") == 1
    _, original = R.split_sections(before[0], c.task_kind)
    _, final = R.split_sections(c.report, c.task_kind)
    for old, new in zip(original, final):
        if old["id"] != "han_che":
            assert old["text"] == new["text"]
    assert summary["article_audit"]["assessed"] == len(E.document_candidates(c.report, c.task_kind, 12))


def test_graph_rejects_unanchored_review_findings_instead_of_fake_accept(tmp_path, monkeypatch):
    c = make(tmp_path, long_run=True)
    c.report = article()
    c._write("08_report.md", c.report)
    c.ask = lambda *a, **k: '{"scores":{"novelty":10,"method":15,"clarity":10,"honesty":15},"verdict":"Revise","total":50,"must_fix":["Improve everything."]}'
    # Isolate unmapped revision handling; complete source-audit assignment is
    # exercised separately and must not inject new scoped fixes into this test.
    def source_audit(crew, report, ledger):
        audit = {"report_sha256": E._hash(report), "claims": [], "assigned": 0, "assessed": 0,
                 "issues": 0, "coverage_complete": True, "scope": "Orchestration fixture", "status": "assessed"}
        crew.article_audit = audit
        return audit
    monkeypatch.setattr(G, "_article_claim_audit", source_audit)
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: [
        G.Node("reviewer", "review", "review", [], G.node_reviewer)])
    summary = c.run()
    assert summary["status"] == "needs_review" and summary["verdict"] != "Accept"
    assert "exact draft excerpt" in summary["error"]
    assert summary["revise_rounds"] == 0
    assert c.report == article()


def test_fresh_review_cannot_accept_a_draft_with_unresolved_revision_scope(tmp_path, monkeypatch):
    c = make(tmp_path)
    c.report = article()
    c.ask = lambda *a, **k: '{"scores":{"novelty":20,"method":25,"clarity":20,"honesty":25},"verdict":"Accept","total":90,"must_fix":[]}'
    monkeypatch.setattr(G, "_article_claim_audit", lambda *a: {
        "claims": [], "assigned": 0, "assessed": 0, "issues": 0, "coverage_complete": True,
        "scope": "Orchestration fixture", "status": "assessed"})
    result = G.node_reviewer(c, {"revision_blocked": True, "unmapped_revision_findings": ["Resolve scope explicitly."]})
    assert result["verdict"] == "Revise"
    assert result["review"]["revision_scope_unresolved"]
    assert "Resolve scope explicitly." in result["review"]["must_fix"]


@pytest.mark.parametrize("interrupted", [False, True])
def test_optional_rewrite_defers_when_new_claim_review_will_not_fit(tmp_path, monkeypatch, interrupted):
    from core.run_budget import RunBudget
    c = make(tmp_path, long_run=True)
    c.production_budget = RunBudget(max_requests=5)
    c.report = article()
    c._write("08_report.md", c.report)
    digest = G.PROTOCOL.digest(c.report)
    c.article_audit = {"report_sha256": digest, "assigned": 9, "assessed": 9, "issues": 1,
                       "coverage_complete": True, "policy_version": G.ARTICLE_AUDIT_POLICY}
    review = {"verdict": "Revise", "report_sha256": digest, "must_fix": ["Expand Limitations"]}
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: [
        G.Node("reviewer", "review", "review", [], lambda *_: {"verdict": "Revise", "review": review})])
    attempts = []
    def writer(*_):
        attempts.append("writer")
        raise CrewStopped("Interrupted during writing")
    monkeypatch.setattr(G, "node_writer", writer)
    if interrupted:
        with pytest.raises(CrewStopped):
            G.run_graph(c, max_revise=1)  # 1 section + 1 reviewer + 3 batches fit exactly.
        assert attempts == ["writer"]
        c._resume_checkpoint = CS.read_json(c.dir, "context/checkpoint.json")
        c.production_budget.reserve("writer", 10, 20)
    c.production_budget.reserve("attempt", 10, 20)
    before = c.production_budget.snapshot()
    monkeypatch.setattr(G, "node_writer", lambda *_: pytest.fail("No budget for another full review"))
    result = G.run_graph(c, max_revise=1)
    assert result["verdict"] == "Revise" and result["review"] == review
    assert result["readiness"]["state"] == "needs_review"
    assert any("request budget" in reason for reason in result["readiness"]["reasons"])
    assert result["revision_budget"]["audit_batches"] == 3
    assert c.production_budget.snapshot() == before
    assert c.report == article() and CS.read_json(c.dir, "context/checkpoint.json")["progress"]["phase"] == "complete"


def test_measured_revision_cost_survives_resume_and_defers_a_second_round(tmp_path, monkeypatch):
    from core.run_budget import RunBudget
    c = make(tmp_path, long_run=True)
    c.production_budget = RunBudget(max_requests=80)
    c.report = article()
    c._write("08_report.md", c.report)
    digest = G.PROTOCOL.digest(c.report)
    c.article_audit = {"report_sha256": digest, "assigned": 23, "policy_version": G.ARTICLE_AUDIT_POLICY}
    ctx = {"review": {"verdict": "Revise", "report_sha256": digest}}
    for i in range(47):
        c.production_budget.reserve(str(i), 1, 1)
    # paper3 used calls 38-47 to write and 48-59 for review and repairs.
    ctx["revision_start_requests"] = 37
    CS.checkpoint(c, ctx, phase="revise", revision_pending="reviewer")
    ctx = CS.read_json(c.dir, "context/checkpoint.json")["context"]
    def review(crew, context):
        for i in range(47, 59):
            crew.production_budget.reserve(str(i), 1, 1)
        return {}
    monkeypatch.setattr(G, "node_reviewer", review)
    G._revision_node(c, ctx, "reviewer")
    assert "revision_start_requests" not in ctx
    assert ctx["last_revision_usage"] == {"requests": 22, "report_sha256": digest}
    assert G._defer_revision(c, ctx, {"must_fix": ["Expand Limitations"]})
    assert ctx["revision_budget"]["estimated_requests"] == 22
    assert ctx["revision_budget"]["remaining"] == 21
    assert c.production_budget.snapshot()["requests"] == 59
    assert not G._defer_revision(c, ctx, {}, pending=True)
    ctx["last_revision_usage"]["report_sha256"] = "previous"
    assert not G._defer_revision(c, ctx, {})


def test_revision_estimate_never_uses_a_stale_audit_or_review(tmp_path):
    from core.run_budget import RunBudget
    c = make(tmp_path)
    c.production_budget = RunBudget(max_requests=1)
    c.report = article()
    current = G.PROTOCOL.digest(c.report)
    c.article_audit = {"report_sha256": "prior", "assigned": 77, "policy_version": G.ARTICLE_AUDIT_POLICY}
    ctx = {"review": {"verdict": "Revise", "report_sha256": current}}
    assert not G._defer_revision(c, ctx, {}, pending=True)
    c.article_audit["report_sha256"] = current
    ctx["review"]["report_sha256"] = "prior"
    assert not G._defer_revision(c, ctx, {}, pending=True)
    assert "revision_budget" not in ctx


def test_changed_partial_revision_is_audited_even_when_scope_remains_open(tmp_path, monkeypatch):
    c = make(tmp_path, long_run=True)
    c.report = article()
    audited = []
    monkeypatch.setattr(G, "nodes_for_kind", lambda *a, **k: [
        G.Node("reviewer", "review", "review", [], lambda crew, ctx: {
            "verdict": "Revise", "review": {"total": 50, "must_fix": ["Improve everything."]}})])
    def revise(crew, context):
        crew.report = article().replace("Weak limitations", "Revised limitations")
        return {"revision_blocked": True, "unmapped_revision_findings": ["Improve everything."]}
    monkeypatch.setattr(G, "node_writer", revise)
    def audit_current(crew, context):
        audited.append(crew.report)
        assert context["revision_blocked"]
        return {"verdict": "Revise", "review": {"total": 80, "must_fix": ["Improve everything."]}}
    monkeypatch.setattr(G, "node_reviewer", audit_current)
    summary = G.run_graph(c, max_revise=1)
    assert audited == [c.report] and "Revised limitations" in audited[0]
    assert summary["verdict"] == "Revise" and summary["revision_blocked"]


def test_quality_profile_enables_argument_based_section_writer(tmp_path):
    c = make(tmp_path)
    seen = []
    def write(role, stage, msgs, **kw):
        seen.append(msgs)
        if "Plan a LONG research report" in msgs[0]["content"]:
            return '{"title":"Comparison","thesis":"Evidence-bounded comparison"}'
        title = re.search(r"Start with '## ([^']+)'", msgs[0]["content"]).group(1)
        goal = re.search(r"\[SECTION GOAL\]\n([^\n]+)", msgs[1]["content"]).group(1)
        return section(title, "A restrained comparison [1]. " + goal)
    c.ask = write
    output = c.stage8_report()
    assert c.deep_report and len(seen) > 7
    assert "Comparison" in output and (c.dir / "08a_outline.json").exists()
    assert any("SECTION CONTRACT" in m[1]["content"] for m in seen)
    assert CS.read_json(c.dir, "source_use.json")["excluded"][0]["paper_idx"] == 2
