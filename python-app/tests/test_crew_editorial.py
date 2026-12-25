"""Offline editorial contracts. All manuscripts, claims and ratings here are synthetic."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_article as ARTICLE, crew_deep as DEEP, crew_editorial as EDIT
from core import services, storage
from core.crew import Crew


@pytest.fixture
def survey(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("External network forbidden"))
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("External network forbidden"))
    crew = Crew("Survey dense passage retrieval and retrieval-augmented generation for question answering. "
                "Explain what each mechanism contributes and how outcomes compare.",
                "offline", task_kind="survey", article_quality=True, run_experiments=False,
                article_words=3000, workspace_base=tmp_path, out_dir=tmp_path / "run")
    crew._prepare_workspace_inputs()
    crew.papers = [{"id": "a", "title": "DPR", "abstract": "DPR measures passage retrieval."},
                   {"id": "b", "title": "RAG", "abstract": "RAG reports end-to-end outcomes."}]
    return crew


def test_malformed_outline_uses_whole_subject_and_complete_scaffold(survey):
    outline = DEEP._normalize({"title": survey.question[:120], "sections": [
        {"title": "2. Literature Overview", "cites": "12"},
        {"title": "3. Analysis and Comparison", "cites": [True, "claim-a", "1", 2, 3]}]}, survey)
    assert outline["title"] == "Dense passage retrieval and retrieval-augmented generation for question answering"
    assert outline["sections"][2]["cites"] == []
    assert outline["sections"][3]["cites"] == [1, 2]
    assert outline["research_story"]["comparison_axes"]
    assert outline["research_story"]["limitations"]
    assert len(outline["sections"]) == 8
    assert DEEP._fallback_title("https://" + "a" * 140) == "Research synthesis"
    title = DEEP._fallback_title("A comparison of " + "important findings " * 20)
    assert len(title) <= 120 and title.split()[-1] in {"important", "findings"}


def test_section_prompt_separates_abstract_only_from_extended_evidence(survey):
    seen = []
    def reply(role, stage, messages, **kwargs):
        seen.append(messages)
        return ("## 3. Analysis and Comparison\n\n"
                "The retrieval measure asks whether a useful passage was found. The end outcome asks "
                "whether the answer was correct. A controlled follow-up would hold the questions and "
                "reader fixed while changing retrieval, then compare paired outcomes. This is a test "
                "proposal rather than a reported performance ranking.")
    survey.ask = reply
    for extended in ("", "An additional evaluation excerpt."):
        survey.papers[1]["extended"] = extended
        outline = DEEP._normalize(None, survey)
        DEEP._section(survey, outline, outline["sections"][3], continuity="Earlier text.")
    policy, context = (message["content"] for message in seen[0])
    assert EDIT.EVIDENCE_RULE in policy and "Earlier text." in context
    assert '{"reference": 2, "scope": "abstract only"}' in context
    assert '{"reference": 2, "scope": "excerpt"}' in seen[1][1]["content"]
    assert "150-220" in EDIT.reviewer_rule(survey)


def brief():
    return ("# Choosing a laptop for local inference\n\n"
            "## What can be concluded\n\nNo comparable measurements are available to rank these laptops.\n\n"
            "## What to measure\n\nUse the same model, power mode and prompts. Repeat the runs and record "
            "latency, sustained throughput and peak memory for each device.\n\n"
            "## How to decide\n\nChoose the lower-latency device only if it fits the memory budget and "
            "the repeated measurements clearly separate the two devices. Otherwise defer the choice.")


def test_gap_revision_keeps_short_scope_and_rejects_unregistered_citations(survey):
    from core import crew_revision
    survey.papers = []
    survey.report = brief()
    survey.revision_request = {"section_fixes": [{"section": "section-1", "issue": "Clarify scope."}]}
    section = ("## What can be concluded\n\nThe supplied material does not establish which device "
               "runs the same workload faster under comparable conditions.")

    def reply(role, stage, messages, **kwargs):
        policy = messages[0]["content"]
        assert EDIT.gap_rule(survey) in policy
        assert "Keep about 200 words" not in policy
        assert "Use numeric citations" not in policy
        with pytest.raises(ValueError):
            kwargs["response_validator"](section + " See [1].")
        kwargs["response_validator"](section)
        return section

    survey.ask = reply
    updated = crew_revision.revise(survey)
    assert updated["changed_sections"] == ["section-1"]
    assert updated["report"].split("## What to measure")[1] == brief().split("## What to measure")[1]


def test_gap_writer_and_reviewer_share_short_format_and_source_ownership(survey):
    survey.papers = [{"title": "Metadata is not a measurement", "abstract": " "}]
    seen = []
    def reply(role, stage, messages, **kwargs):
        seen.append(messages[0]["content"])
        kwargs["response_validator"](brief())
        return brief()
    survey.ask = reply
    report = DEEP.write(survey)
    assert len(seen) == 1 and EDIT.reviewer_rule(survey) in seen[0]
    assert "150-220" not in seen[0] and "## Abstract" not in report
    assert "## References" not in report and "Metadata is not" not in report
    final = survey._finalize_report(report)
    assert "## References" not in final and "cited in this draft" not in final
    assert not survey.validation["missing_sections"]
    assert json.loads((survey.dir / "source_use.json").read_text())["cited"] == []
    assert not ARTICLE.article_checks(report, "survey", survey.papers)["missing_sections"]
    assert ARTICLE.article_checks(report, "survey", [{"extended": "Evidence."}])["missing_sections"]
    assert json.loads((survey.dir / "08c_length_check.json").read_text())["genre"] == "evidence_gap"


@pytest.mark.parametrize("extra", [
    " We measured lower latency.", " See [1].", " " + "padding " * 380,
    " [notes/internal.md]", "\n\n## References\n\nA fake source.", "\n\n## Extra heading\n\nA claim."])
def test_gap_rejects_noise_and_invented_evidence(survey, extra):
    survey.papers = []
    survey.ask = lambda *a, **k: brief() + extra
    with pytest.raises(ValueError):
        DEEP.write(survey)


def test_exact_prompt_echo_and_blank_heading_are_not_titles(survey):
    for raw in (survey.question, "# " + survey.question.upper(), " # "):
        normalized = DEEP._normalize({"title": raw}, survey)
        assert normalized["title"] == "Dense passage retrieval and retrieval-augmented generation for question answering"
    assert DEEP._normalize({"title": "Retrieval is not generation"}, survey)["title"] == "Retrieval is not generation"


def test_timing_advice_is_specific_to_the_decision_and_shared(survey):
    survey.papers = []
    survey.question = "Which query plan is fastest for my database?"
    seen = []
    survey.ask = lambda *args, **kwargs: seen.append(args[2][0]["content"]) or brief()
    DEEP.write(survey)
    assert EDIT.reviewer_rule(survey) in seen[0]
    for term in ("correct outputs", "AB/BA", "pilot size", "median paired difference", "order-dependent"):
        assert term in seen[0]
    survey.question = "Does pollinator diversity predict fruit yield?"
    assert "AB/BA" not in EDIT.reviewer_rule(survey)


def test_abstract_pair_genre_and_unqualified_absence_are_bound_to_sources(survey):
    bad = "No head-to-head comparison between the two approaches exists under matched conditions."
    good = "No direct comparison exists in the supplied abstracts."
    assert ARTICLE.survey_scope_issues(bad, "survey", survey.papers)
    assert not ARTICLE.survey_scope_issues(good, "survey", survey.papers)
    assert not ARTICLE.survey_scope_issues(bad, "research", survey.papers)
    assert "technical explainer" in EDIT.reviewer_rule(survey)
    rule = EDIT.survey_rule(survey, "3. Analysis and Comparison")
    assert "parallel bullet rows" in rule and "reader or generator" in rule
    assert "parallel bullet rows" not in EDIT.survey_rule(survey, "3. Analysis and Comparison", 2)
    survey.papers[0]["extended"] = "A registered passage."
    assert "technical explainer" not in EDIT.reviewer_rule(survey)
    assert "verified passage" in EDIT.reviewer_rule(survey)


def test_compact_guidance_hides_internal_labels(survey):
    survey.papers = []
    survey.ask = lambda *a, **k: brief().replace(
        "Choosing a laptop for local inference", "Device performance comparison missing evidence")
    with pytest.raises(ValueError, match="decision or action"):
        DEEP.write(survey)


def test_report_tab_headings_and_auditable_comparison_rows(survey):
    from core import chat, crew_claims as claims, md
    headings = [block for block in chat.blocks_of(brief()) if block.kind == "head"]
    assert [block.text for block in headings[1:]] == list(EDIT.GAP_HEADINGS)
    assert all(block.text in md.block_html(block) for block in headings)
    survey.papers[0]["url"] = "https://example.test/retrieval"
    survey.papers[1]["url"] = "https://example.test/generation"
    report = ("# A comparison\n\n## 3. Analysis and Comparison\n\n"
              "- **DPR** measures passage retrieval [1].\n\n"
              "- **RAG** reports end-to-end outcomes [2].\n\n" + DEEP._references(survey))
    final = survey._finalize_report(report)
    assert final.count("## References") == 1
    assert "https://example.test/retrieval" in final and "https://example.test/generation" in final
    assert json.loads((survey.dir / "source_use.json").read_text())["cited"] == [1, 2]
    rows = [block for block in chat.blocks_of(final) if block.kind == "bullet"]
    assert len(rows) == 2 and "[1]" in md.block_html(rows[0]) and "[2]" in md.block_html(rows[1])
    candidates = claims.required_candidates(final, "survey")
    assert len(candidates) == 2 and "[1]" in candidates[0]["claim"] and "[2]" in candidates[1]["claim"]


@pytest.mark.parametrize("claim", [
    "Neither paper reports a head-to-head comparison under matched retrieval conditions.",
    "Paper [2] did not compare against a sparse baseline.",
    "It does not report a BM25 comparison inside the method [2].",
    "Paper [2] does not evaluate the effect of swapping the index.",
    "No index experiment was conducted.",
    "The system delivers denser candidate contexts.",
])
def test_abstract_omissions_not_recast_as_negative_experiments(survey, claim):
    assert ARTICLE.survey_scope_issues(claim, "survey", survey.papers)
    assert not ARTICLE.survey_scope_issues("The abstract does not report timing.", "survey", survey.papers)


@pytest.mark.parametrize("requested,effective", [(600, 800), (1000, 1000), (3000, 1200)])
def test_explainer_targets_are_explicit_and_checkpointed(tmp_path, survey, requested, effective):
    from core import crew_state as state
    c = Crew("Compare two systems", "offline", task_kind="survey", run_experiments=False,
             article_quality=True, editorial_profile="explainer", article_words=requested, long_run=True,
             workspace_base=tmp_path, out_dir=tmp_path / "explainer")
    c._prepare_workspace_inputs()
    c.papers = survey.papers
    assert c.article_words == effective and c.requested_article_words == requested
    assert sum(w for _, w in DEEP._sections(c)) == effective
    assert dict(DEEP._sections(c))["Abstract"] == 180
    state.checkpoint(c, {}, phase="layers")
    resumed = state.resume(c.dir, "offline")
    assert resumed.editorial_profile == "explainer"
    assert resumed.requested_article_words == requested and resumed.article_words == effective


def test_paraphrase_is_not_described_as_reading_a_full_paper(survey):
    survey.editorial_profile = "explainer"
    survey.papers[1].update(snapshot_scope="verified_paraphrase", extended="An editorial summary of a table.")
    assert "source-linked paraphrases" in EDIT.reviewer_rule(survey)
    assert "not verbatim" in EDIT.survey_rule(survey, "Abstract")


def test_default_profile_and_pre_profile_checkpoint_are_preserved(tmp_path, survey):
    from core import crew_state as state
    survey.long_run = True
    state.checkpoint(survey, {}, phase="layers")
    legacy = state.read_json(survey.dir, "context/checkpoint.json")
    legacy.pop("editorial_profile")
    legacy.pop("requested_article_words")
    survey._write("context/checkpoint.json", json.dumps(legacy))
    restored = state.resume(survey.dir, "offline")
    assert restored.editorial_profile == "default" and restored.article_words == 3000
    assert sum(w for _, w in DEEP._sections(restored)) == 3000
    with pytest.raises(ValueError, match="requires"):
        Crew("Test", "offline", workspace_base=tmp_path, editorial_profile="explainer")


def test_empty_and_repeated_sections_block_gaps():
    repeated = "\n\n".join(f"## {title}\n\nUnknown." for title in EDIT.GAP_HEADINGS)
    assert ARTICLE.article_checks(repeated, "survey", [])["editorial_issues"]
    assert ARTICLE.article_checks("## 5. Limitations\n\n## References\n", "survey", [])["empty_sections"] == ["5. Limitations"]


@pytest.mark.parametrize("value", ["[notes/retrieval-sparse.md]", "C:\\Users\\someone\\notes.txt",
                                   "context/research.json", "[workspace]", "src-0123456789abcdef"])
def test_private_markers_are_not_manuscript_citations(value):
    assert ARTICLE.editorial_issues("## 1. Introduction\n\nSee " + value)
    assert not ARTICLE.editorial_issues("## 1. Introduction\n\nSee [1] for source measurements.")


REPORT = "# Evidence\n\n## 1. Introduction\n\nDPR measures passage retrieval. [1]"
DIGEST = hashlib.sha256(REPORT.encode()).hexdigest()


def receipt():
    checks = {"passed": True, "claim_review_completed": True, "reviewer_accepted": True, "english_only": True,
              "task_validation": {"passed": True, "report_sha256": DIGEST}}
    audit = {"report_sha256": DIGEST, "claims": [{"claim": "DPR measures passage retrieval.",
             "quote": "DPR measures passage retrieval.", "quote_found": True, "claim_found": True,
             "citation_matches": True, "verdict": "supported", "grounded": True}],
             "coverage_complete": True, "assigned": 1, "assessed": 1, "issues": 0}
    ratings = {"report_sha256": DIGEST, "criteria": {key: {"score": 8, "reason": "Synthetic rating"}
                                                     for key in EDIT.RUBRIC}}
    return checks, audit, ratings


def test_no_implicit_score_no_publish_even_when_threshold_met():
    checks, audit, ratings = receipt()
    checks.update(total=100, scores=ratings, human_approved=True, publication_ready=True)
    pending = EDIT.assess(REPORT, checks, audit=audit)
    assert pending["status"] == "unscored" and pending["total"] is None
    result = EDIT.assess(REPORT, checks, audit=audit, scores=ratings)
    assert result["total"] == 80 and result["ready_for_editor"] and result["human_author_required"]
    assert not result["publication_ready"]
    ratings["criteria"]["prose"]["score"] = 7
    result = EDIT.assess(REPORT, checks, audit=audit, scores=ratings)
    assert result["total"] == 79 and result["status"] == "needs_revision"


@pytest.mark.parametrize("mark", [True, -1, 11, float("nan"), float("inf"), "8"])
def test_malformed_or_stale_scorecard_is_never_a_pass(mark):
    checks, audit, ratings = receipt()
    ratings["criteria"]["prose"]["score"] = mark
    assert EDIT.assess(REPORT, checks, audit=audit, scores=ratings)["total"] is None
    ratings["criteria"].pop("prose")
    assert EDIT.assess(REPORT, checks, audit=audit, scores=ratings)["total"] is None
    ratings = dict(receipt()[2], report_sha256="stale")
    assert EDIT.assess(REPORT, checks, audit=audit, scores=ratings)["total"] is None


@pytest.mark.parametrize("bad", [{"assigned": 5, "assessed": 5, "claims": []}, {"assigned": True},
                                 {"issues": False}, {"report_sha256": "old"}, {"issues": 1}])
def test_incomplete_or_malformed_audit_cannot_be_outvoted(bad):
    checks, audit, ratings = receipt()
    audit.update(bad)
    gate = EDIT.assess(REPORT, checks, audit=audit, scores=ratings)
    assert gate["hard_stops"] and not gate["ready_for_editor"]


@pytest.mark.parametrize("bad", [{"quote_found": None}, {"verdict": "uncertain"}, {"citation_matches": False},
                                 {"claim": "A different sentence."}, {"entailment_issue": "Unsupported."}])
def test_unsupported_core_claim_cannot_be_approved_by_review_json(bad):
    checks, audit, ratings = receipt()
    audit["claims"][0].update(bad)
    checks.update(reviewer_accepted=True, human_approved=True)
    gate = EDIT.assess(REPORT, checks, audit=audit, scores=ratings)
    assert "unresolved_or_unsupported_claims" in gate["hard_stops"]
    assert not gate["ready_for_editor"] and not gate["publication_ready"]


def compact_report(extra=""):
    via = (
        "An offline experiment might compare fixed reader performance before adding retrieval. "
        "Use a disjoint test set and a fixed success measure. "
        "A prespecified test can separate which part contributes to the observed change."
    )
    return ("# When retrieval helps\n\n"
            "## Decision in brief\n\nDifferent tests answer different questions. Change one component at a time.\n\n"
            "## What the evidence supports\n\nDPR measures passage retrieval [1]. RAG reports end-to-end outcomes [2].\n\n"
            "## How to verify it\n\n" + via + extra + "\n\n"
            "## Limits and next step\n\nThe supplied metrics do not compare changes in the same component. "
            "Collect paired outcomes for the test set before choosing an architecture.\n")


def setup_compact(survey, responses, max_requests=0):
    survey.editorial_profile = "explainer"
    survey.article_words = survey.requested_article_words = 1000
    survey.max_requests = max_requests
    seen = []
    def ask(role, stage, messages, **kwargs):
        survey._charge()
        seen.append((role, messages, kwargs))
        return responses[len(seen) - 1]
    survey.ask = ask
    return seen


def test_explainer_writes_one_coherent_draft_and_removes_exact_repeats(survey):
    repeat = ("\n\nAn offline experiment might compare fixed reader performance before adding retrieval. "
              "Use a disjoint test set and a fixed success measure. "
              "A prespecified test can separate which part contributes to the observed change.")
    seen = setup_compact(survey, [compact_report(repeat)])
    report = DEEP.write(survey)
    assert len(seen) == survey.requests == 1
    assert report.count("An offline experiment might compare") == 1
    assert "## Abstract" not in report and report.count("## References") == 1
    final = survey._finalize_report(report)
    assert not survey.validation["explainer_length"]["passed"]  # short fixture preserved, not approved
    assert any("Explainer under length:" in issue for issue in survey.validation["editorial_issues"])
    assert not survey.validation["missing_sections"]
    assert len([s for s in EDIT.EXPLAINER_HEADINGS if f"## {s}" in final]) == 4
    receipt = json.loads((survey.dir / "08c_length_check.json").read_text())
    assert receipt["writing_attempts"] == receipt["writer_requests"] == 1
    assert receipt["target"] == 1000 and receipt["max_words"] == 1200
    assert (survey.dir / "context/explainer/duplicates_1.json").exists()


def test_complete_contextual_opening_is_preserved_for_review(survey):
    authored = "# How to evaluate two approaches\n\n## What DPR and RAG do\n\n"
    authored += ("DPR measures passage retrieval, while RAG reports end-to-end outcomes. "
                 "These two lenses are distinct and solve different engineering questions [1][2].\n\n")
    remainder = compact_report().split("## What the evidence supports", 1)[1]
    raw = authored + "## What the evidence supports" + remainder
    raw += " " + "context " * (777 - ARTICLE.word_count(raw))
    seen = setup_compact(survey, [raw], max_requests=8)
    report = DEEP.write(survey)
    assert ARTICLE.word_count(raw) == 777 and len(seen) == 1
    assert "## What DPR and RAG do" in report and "## Decision in brief" not in report
    assert all("## " + title in seen[0][1][0]["content"] for title in EDIT.EXPLAINER_HEADINGS)
    assert "# Short reader-facing title" in seen[0][1][0]["content"]
    survey._finalize_report(report)
    assert not survey.validation["missing_sections"]
    assert any("Explainer heading review:" in issue for issue in survey.validation["editorial_issues"])
    assert not EDIT.assess(report, survey.validation)["publication_ready"]


@pytest.mark.parametrize("head,replacement", [
    ("Decision in brief", ""),
    ("Decision in brief", "## What unrelated topics do"),
    ("Decision in brief", "## What the evidence supports"),
    ("Decision in brief", "## C:\\Users\\someone\\secret.txt"),
])
def test_missing_or_ambiguous_role_is_not_invented(survey, head, replacement):
    from core.crew import CrewError
    bad = compact_report().replace("## " + head, replacement, 1)
    bad += " " + "details " * (533 - ARTICLE.word_count(bad))
    seen = setup_compact(survey, [bad, bad], max_requests=8)
    with pytest.raises(CrewError, match="Missing roles: Decision in brief"):
        DEEP.write(survey)
    assert ARTICLE.word_count(bad) == 533 and len(seen) == 2
    correction = seen[1][1][-1]["content"]
    assert "Actual headings:" in correction and "Missing roles: Decision in brief" in correction
    assert "C:\\Users" not in correction and "secret.txt" not in correction
    assert not (survey.dir / "08_draft.md").exists()


def test_fixed_aliases_are_retained_but_role_order_and_bodies_are_required(survey):
    from core import crew_revision as revision
    text = compact_report().replace("Decision in brief", "Short answer").replace("How to verify it", "How to test it")
    sections = revision.split_sections(text, "survey")[1]
    roles, errors, notes = ARTICLE.explainer_layout(sections)
    assert roles == list(EDIT.EXPLAINER_HEADINGS) and not errors and not notes
    assert ARTICLE.explainer_layout(list(reversed(sections)))[1]
    sections[0]["text"] = "## Short answer\n\n"
    assert ARTICLE.explainer_layout(sections)[1]


def test_overlength_is_corrected_once_when_review_budget_exists(survey):
    long = compact_report(" filler" * 1200 + " This closing sentence must be intact.")
    seen = setup_compact(survey, [long, compact_report()], max_requests=8)
    final = DEEP.write(survey)
    assert len(seen) == 2 and "CORRECTION" in seen[1][1][-1]["content"]
    assert "closing sentence" not in final
    assert (survey.dir / "context/explainer/attempt_1.md").read_text().endswith(long)


@pytest.mark.parametrize("budget,attempts", [(3, 1), (8, 2)])
def test_unresolved_length_remains_visible_and_is_not_truncated(survey, budget, attempts):
    long = compact_report(" filler" * 1200 + " This closing sentence must be intact.")
    seen = setup_compact(survey, [long, long], max_requests=budget)
    report = DEEP.write(survey)
    assert len(seen) == attempts
    assert "This closing sentence must be intact." in report
    survey._finalize_report(report)
    assert not survey.validation["explainer_length"]["passed"]
    assert any("Explainer over length:" in issue for issue in survey.validation["editorial_issues"])
    receipt = json.loads((survey.dir / "08c_length_check.json").read_text())
    assert receipt["status"] == "needs_review_length" and receipt["words"] > receipt["max_words"]
    assert receipt["writer_requests"] == attempts


def test_explicit_overlength_retains_safe_draft_but_fails_final_task_check(survey, monkeypatch):
    from core import crew_graph as graph
    survey.question = "Compare the two approaches. Write an 800\u20131200 word explainer."
    long = compact_report(" filler" * 1200 + " Preserve this final sentence.")
    seen = setup_compact(survey, [long], max_requests=3)
    monkeypatch.setattr(graph, "nodes_for_kind", lambda *a, **k: [
        graph.Node("writer", "bao-cao", "Writer", [], graph.node_writer)])
    result = survey.run()
    assert len(seen) == 1 and result["has_report"]
    assert "Preserve this final sentence." in survey.report and result["status"] == "needs_review"
    length = json.loads((survey.dir / "08c_length_check.json").read_text(encoding="utf-8"))
    task = json.loads((survey.dir / "08h_task_validation.json").read_text(encoding="utf-8"))
    assert length["status"] == "needs_review_length"
    assert task["issues"] == length["task_word_range_issues"] and task["issues"]
    assert not task["passed"] and not result["validation_passed"]
    assert not result["readiness"]["publication_ready"]


@pytest.mark.parametrize("extra_requirement,padding", [
    (" Return a JSON object.", " filler" * 1200),
    ("", ""),
])
def test_non_upper_range_issues_still_reject_candidate(survey, extra_requirement, padding):
    from core.crew import CrewError
    survey.question = "Compare the two approaches. Write an 800\u20131200 word explainer." + extra_requirement
    raw = compact_report(padding)
    setup_compact(survey, [raw, raw], max_requests=8)
    with pytest.raises(CrewError, match="Requested JSON" if extra_requirement else "Requested 800"):
        DEEP.write(survey)
    assert not (survey.dir / "08_draft.md").exists()


def test_budget_pause_records_all_unchecked_claims_with_exact_count(survey):
    from core import budget, crew_evidence as evidence, crew_graph as graph
    survey.editorial_profile = "explainer"
    def budget_exhausted(*args, **kwargs):
        raise budget.BudgetExhausted("Synthetic request cap")
    survey.ask = budget_exhausted
    report = compact_report()
    with pytest.raises(budget.BudgetExhausted, match="0/2"):
        graph._article_claim_audit(survey, report, evidence.ensure(survey))
    receipt = json.loads((survey.dir / "08d_article_audit.json").read_text())
    assert receipt["assigned"] == receipt["remaining"] == 2 and receipt["assessed"] == 0
    assert receipt["status"] == "incomplete" and not receipt["coverage_complete"]


PROPOSED_QA = "How should an engineer tell whether retrieval is helping a question-answering system?"


def _method_codes(text, question=PROPOSED_QA):
    return {row["code"] for row in EDIT.method_review_issues(text, question)}


def test_exact_explainer_method_pattern_is_flagged_not_rewritten(survey):
    bad = (
        "Compare two conditions: (A) retrieved passages, and (B) either no retrieval or a fixed "
        "random-passage baseline. If condition A does not exceed condition B by a statistically "
        "significant margin on the metric that matches your deployment goal, retrieval is not helping your system. "
        "To test index sensitivity, repeat condition A with an older or newer index snapshot on "
        "time-dependent questions and check whether answers change. Require a statistically significant "
        "improvement in exact match before deploying retrieval."
    )
    codes = {"non_significance_is_not_no_benefit", "separate_retrieval_controls",
             "year_specific_correctness", "material_effect_and_uncertainty"}
    assert _method_codes(bad) == codes
    survey.question = PROPOSED_QA
    seen = setup_compact(survey, [compact_report("\n\n" + bad)], max_requests=8)
    generated = DEEP.write(survey)
    assert bad in generated and len(seen) == 1
    receipt = json.loads((survey.dir / "08c_length_check.json").read_text())
    assert {item["code"] for item in receipt["method_findings"]} == codes
    prompt = seen[0][1][0]["content"]
    review = EDIT.reviewer_rule(survey)
    for target in ("smallest practically useful improvement", "paired effect", "lower confidence bound",
                   "no context, and random context as separate arms", "as-of year"):
        assert target in prompt and target in review


@pytest.mark.parametrize("sentence", [
    "A non-significant result is inconclusive and does not imply no benefit.",
    "If no statistically significant improvement is seen, retrieval is not yet justified for deployment.",
    "On this frozen dataset, the estimate fell within prespecified equivalence bounds.",
    "A non-significant result shows no evidence of benefit.",
    "Check whether answers change when switching to an older index only to measure sensitivity.",
    "The flip rate measures sensitivity, not correctness, on the dated index.",
    "Run three distinct arms: retrieved context, no retrieval, and random passages matched by token budget.",
    "For this investigation choose no retrieval or random passages depending on the question.",
])
def test_method_patterns_do_not_flag_scoped_or_negated_claims(sentence):
    assert not _method_codes(sentence)


def test_year_correctness_has_distinct_ground_truth_and_settings():
    valid = ("Repeat with a newer index, holding the generator and scoring settings fixed. "
             "First score correctness against year-specific reference answers; report the flip rate separately.")
    assert not _method_codes(valid)
    assert _method_codes("On dated index versions, the flip rate proves answer correctness.") == {
        "year_specific_correctness"}
    assert not _method_codes("A dated index changes answers.", question="Measure index switching sensitivity.")


def test_scored_compact_draft_with_invalid_method_stays_blocked():
    text = REPORT + "\n\nA non-significant difference means no benefit."
    digest = hashlib.sha256(text.encode()).hexdigest()
    checks, audit, ratings = receipt()
    checks["task_validation"]["report_sha256"] = digest
    audit["report_sha256"] = ratings["report_sha256"] = digest
    assert EDIT.assess(text, checks, audit=audit, scores=ratings)["ready_for_editor"]
    checks["explainer_length"] = {"passed": True}
    gate = EDIT.assess(text, checks, audit=audit, scores=ratings, question=PROPOSED_QA)
    assert gate["total"] == 80 and not gate["ready_for_editor"]
    assert "method_review_required" in gate["hard_stops"] and not gate["publication_ready"]
    assert [row["code"] for row in gate["method_findings"]] == ["non_significance_is_not_no_benefit"]


def test_method_diagnostic_skips_quotes_code_and_references():
    historical = (
        "# Study design\n\n> A non-significant result means no benefit.\n\n"
        "~~~text\nA non-significant result means no benefit.\n~~~\n\n"
        "## References\n\n[1] A non-significant result means no benefit."
    )
    assert not _method_codes(historical)


def test_evidence_gap_and_critical_flaws_block_even_a_high_score():
    checks, audit, ratings = receipt()
    assert not EDIT.assess(REPORT, checks, audit=audit, scores=ratings, gap=True)["ready_for_editor"]
    for row in ratings["criteria"].values():
        row["score"] = 10
    ratings["criteria"]["accuracy"]["score"] = 7
    gate = EDIT.assess(REPORT, checks, audit=audit, scores=ratings)
    assert gate["total"] == 97 and "critical_rubric_below_eight" in gate["hard_stops"]
    assert not gate["ready_for_editor"] and not gate["publication_ready"]
