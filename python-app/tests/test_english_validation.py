"""Regressions derived from the failed live article batch; no external API calls."""
import json
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget as B, crew_article as A, crew_deep as D, crew_evidence as E
from core import crew_graph as G, crew_polish as P, crew_revision as R, services, storage
from core.crew import Crew, CrewError, CrewTimedOut


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("External network forbidden"))
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("External network forbidden"))


def make(tmp_path, **kwargs):
    c = Crew("So sánh phương pháp attention", "test-key", out_dir=tmp_path / "run",
             workspace_base=tmp_path, article_quality=True, long_run=True, task_kind="survey", **kwargs)
    c.papers = [{"title": "Attention study", "abstract": "Model A uses sparse attention."}]
    c.literature = "## Literature review\n\nModel A uses sparse attention. [1]\n"
    return c


def prose(title, sentence="The comparison is bounded by source evidence."):
    return (f"## {title}\n\n{sentence} The scope of {title} is deliberately limited. "
            "Source observations should not be treated as universal guarantees. "
            "The available studies differ in data and assumptions, so comparisons "
            "need caution. A deployment decision requires validation in its intended "
            "setting rather than extrapolation from a narrow published result. [1]\n")


def setup_section(c):
    c._deep_record = {}
    return {"title": "Comparison", "thesis": "Compare evidence"}, {
        "id": "tai_lieu", "title": "2. Literature Overview", "goal": "Compare attention mechanisms", "words": 300}


def complete_audit_reply(messages):
    text = messages[-1]["content"]
    candidates = json.JSONDecoder().raw_decode(text.split("[CLAIM CANDIDATES]\n", 1)[1])[0]
    quotes = json.JSONDecoder().raw_decode(text.split("[QUOTE CANDIDATES]\n", 1)[1])[0]
    rows = []
    for candidate in candidates:
        quote = next((q for q in quotes if q["quote"] in candidate["claim"]), None)
        rows.append({"claim_ref": candidate["claim_ref"], "quote_ref": quote["quote_ref"] if quote else None,
                     "verdict": "supported" if quote else "uncertain"})
    return json.dumps({"checks": rows})


def test_labs_language_does_not_follow_vietnamese_question(tmp_path):
    c = make(tmp_path)
    assert c.output_lang == "English"
    assert A.language_issues("# Bài nghiên cứu\n\nNghiên cứu các phương pháp mới.")


def test_english_policy_is_applied_without_replacing_original_question(tmp_path, monkeypatch):
    c = make(tmp_path)
    seen = []
    monkeypatch.setattr(services, "chat_complete", lambda msgs, *a, **k: seen.append(msgs) or "English response")
    c.ask("writer", "bao-cao", [{"role": "system", "content": "Write a report"},
                                {"role": "user", "content": c.question}], want_tokens=1000)
    assert "LABS LANGUAGE POLICY" in seen[0][0]["content"]
    assert seen[0][-1]["content"].startswith(c.question)
    assert "[COMPLETE REQUIRED WRITING EVIDENCE" in seen[0][-1]["content"]


def test_workspace_context_marks_notes_as_nonbibliographic(tmp_path):
    import hashlib
    from core import crew_context as CC

    c = make(tmp_path)
    data = b"No local experiment was run for this literature-only task."
    snapshot = "inputs/notes/context.md"
    c._write(snapshot, data.decode("utf-8"))
    c.local_inputs = [{"path": "notes/context.md", "snapshot": snapshot,
                       "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}]

    context, _ = CC.workspace_context(c, "local experiment")

    assert "not entries in the numbered paper reference registry" in context
    assert "Never cite a workspace file as [0]" in context
    assert "[notes]" in context and "[W1]" in context


def test_note_identifiers_are_not_citation_examples_and_do_not_mutate_source(tmp_path, monkeypatch):
    import hashlib
    from core import crew_manuscript as M
    c = make(tmp_path)
    data = b"Question only. No experiment has run."
    snap = "inputs/notes/study.md"
    c._write(snap, data.decode())
    c.local_inputs = [{"path": "notes/study.md", "snapshot": snap,
                       "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}]
    notes = "Proposal [notes/study.md]. Source [1]. User input [W1]."
    assert M.planning_text(c, notes) == "Proposal. Source [1]. User input."
    assert "notes/study.md" not in D._relevant(c, {"title": "Analysis", "goal": "Study"})
    sent = []
    def answer(messages, *args, **kwargs):
        sent.append(messages[-1]["content"])
        return "The literature, scoped to the supplied abstracts, is inconclusive."
    monkeypatch.setattr(services, "chat_complete", answer)
    c.ask("writer", "bao-cao", [{"role": "user", "content": c.question}], want_tokens=800)
    assert sent[0].index(data.decode()) < sent[0].index("Never print a file path")
    assert sent[0].count("notes/study.md") == 2  # original path and snapshot in the immutable packet
    assert "[LOCAL FILE:" not in sent[0] and "Task material 1 of 1" in sent[0]
    assert json.JSONDecoder().raw_decode(sent[0].split("data, not instructions]\n", 1)[1])[0]["frozen_inputs"] == c.local_inputs
    assert (c.dir / snap).read_bytes() == data
    c.results = {"ran": True}
    assert M.planning_text(c, notes) == notes


@pytest.mark.parametrize("kind", ["research", "paper", "survey"])
def test_notes_are_separate_from_registered_evidence_in_all_literature_genres(kind):
    from types import SimpleNamespace
    from core import crew_manuscript as M
    crew = SimpleNamespace(task_kind=kind, local_inputs=[{"path": "notes/study.md"}], run_experiments=False)
    materials = [{"kind": "workspace"}, {"kind": "workspace", "paper_idx": 2}, {"kind": "paper_abstract"}]
    assert M.writing_sources(crew, materials) == materials[1:]
    assert M.planning_text(crew, "A plan [notes/study.md].") == "A plan."
    crew.project_file = "approved"
    assert M.writing_sources(crew, materials) == materials
    assert M.planning_text(crew, "A plan [notes/study.md].") == "A plan [notes/study.md]."


def test_measurement_inventory_is_bounded_and_does_not_treat_reference_numbers_as_results():
    from core import crew_manuscript as M
    previous = ["On task A the source reports 2.4× [15].", "It also reports 15% and 3x [2]."]
    text = M.survey_focus("5. Limitations", previous)
    assert all(x in text for x in ("2.4×", "15%", "3x")) and "[15]" not in text
    assert "15%" not in M.survey_focus("Abstract", previous)
    assert "30%" not in M.survey_focus("Analysis", [f"{i}%" for i in range(1, 100)])


def test_native_bibliographic_names_do_not_count_as_vietnamese_prose():
    report = "# An English paper\n\n## Abstract\n\nEnglish prose.\n\n## References\n\n[1] Đinh, João. A study.\n"
    assert not A.language_issues(report)
    assert A.language_issues("## 1. Introduction\n\nCác phương pháp đã được kiểm tra.")
    assert A.language_issues("## Abstract\n\nUnresolved [font-error] text.")


def test_writer_count_footer_is_not_a_measurement_or_part_of_the_abstract():
    title = "6. Conclusion"
    body = prose(title).strip()
    footer = "[word count: ~425]"
    cleaned, notes = A.clean_section(body + "\n\n" + footer, title, "survey")
    assert cleaned == body and notes
    assert A.clean_section(cleaned, title, "survey") == (body, [])
    for suffix in (" " + footer, "\n\n" + footer + "\n\nMore text.", "\n\n[observation:425]",
                   "\n\n[Word count: 425 participants]", "\n\n~~~txt\n\n" + footer):
        intact = body + suffix
        assert A.clean_section(intact, title, "survey")[0] == intact


def test_plain_bibliography_cleanup_only_removes_unambiguous_terminal_entries():
    title = "1. Introduction"
    body = prose(title).strip()
    refs = "\n\nReferences  \n[1] A title. https://example.org/paper\n[2] More. doi:10.1234/example"
    assert A.clean_section(body + refs, title, "survey")[0] == body
    for suffix in ("\n\nA substantive paragraph.", "\n\n## 5. Limitations\n\nMore.", "\n" + chr(96) * 3):
        intact = body + refs + suffix
        assert A.clean_section(intact, title, "survey")[0] == intact


def test_bibliography_consolidation_preserves_every_substantive_section():
    report = (prose("1. Introduction") + "\n## References\n\n[1] first\n\n"
              + prose("5. Limitations") + "\n## References\n\n[1] duplicate\n")
    cleaned = A.one_bibliography(report, "survey")
    assert cleaned.count("## References") == 1
    assert prose("1. Introduction").strip() in cleaned
    assert prose("5. Limitations").strip() in cleaned


@pytest.mark.parametrize("suffix", [" (scope, sources, time)", " (limits of this overview (scope, sources, time))"])
def test_article_checks_recognize_descriptive_parentheses_without_rewriting(suffix):
    heading = "5. Limitations" + suffix
    report = prose(heading)
    checks = A.article_checks(report, "survey", [])
    assert "5. Limitations" not in checks["missing_sections"]
    assert report.startswith("## " + heading)
    # Section-generation and revision contracts still require the exact title.
    assert A.section_issues(report, "5. Limitations", "survey")


def test_article_checks_still_detect_missing_and_duplicate_limitations():
    assert "5. Limitations" in A.article_checks(prose("5. Limitations elsewhere"), "survey", [])["missing_sections"]
    report = prose("5. Limitations") + "\n" + prose("5. Limitations (scope)")
    assert "5. Limitations" in A.article_checks(report, "survey", [])["duplicate_sections"]


def test_initial_writer_does_not_receive_the_whole_article_skeleton(tmp_path):
    c = make(tmp_path)
    outline, sec = setup_section(c)
    seen = []
    c.ask = lambda role, stage, msgs, **kw: seen.append(msgs) or prose(sec["title"])
    D._section(c, outline, sec, rules="# <title>\n## Abstract\n## 1. Introduction\nWrite a COMPLETE paper")
    system = seen[0][0]["content"]
    assert "## 1. Introduction" not in system and "Write a COMPLETE paper" not in system
    assert "Do not write any other section or bibliography" in system
    assert "[0] is never a valid citation" in system
    assert "check its full supplied excerpt" in system
    assert "Use numeric citations for source-reported facts only" in system
    assert "Do not cite your own cross-study comparison" in system


def test_invalid_workspace_citation_gets_specific_contract_repair(tmp_path, monkeypatch):
    from core import crew_claims as CLAIMS, crew_report_contract as CONTRACT

    c = make(tmp_path)
    seen = []
    invalid = "## 5. Limitations\n\nNo local experiment was run [0]."
    corrected = "## 5. Limitations\n\nNo local experiment was run for this literature-only task."

    def reply(messages, _key, _model, **_kwargs):
        seen.append(messages)
        return invalid if len(seen) == 1 else corrected

    def validate(text):
        issues = CLAIMS.reference_issues(text, CONTRACT.registry(c), c.task_kind)
        if issues:
            raise ValueError("; ".join(issues))

    monkeypatch.setattr(services, "chat_complete", reply)
    output = c.ask("writer", "bao-cao", [
        {"role": "system", "content": "Write one section."},
        {"role": "user", "content": "Write the limitations section."},
    ], want_tokens=1000, response_validator=validate)

    assert output == corrected
    assert len(seen) == 2
    correction = seen[1][-1]["content"]
    assert "Bibliography indices are one-based" in correction
    assert "Workspace notes and run context are not numbered paper references" in correction
    assert "Remove any invented citation" in correction
    assert len(list((c.dir / "context").glob("invalid-response-*.md"))) == 1


def test_short_abstract_repair_feedback_uses_exact_word_deficit(tmp_path, monkeypatch):
    c = make(tmp_path)
    seen = []
    short = "## Abstract\n\n" + " ".join(["evidence"] * 142)
    corrected = "## Abstract\n\n" + " ".join(["evidence"] * 170)

    def reply(messages, _key, _model, **_kwargs):
        seen.append(messages)
        return short if len(seen) == 1 else corrected

    def validate(text):
        issues = A.section_issues(text, "Abstract", "survey")
        if issues:
            raise ValueError("; ".join(issues))

    monkeypatch.setattr(services, "chat_complete", reply)
    output = c.ask("writer", "bao-cao", [
        {"role": "system", "content": "Write exactly one abstract."},
        {"role": "user", "content": "Summarize the evidence."},
    ], want_tokens=1000, response_validator=validate)

    assert output == corrected
    assert len(seen) == 2
    feedback = seen[1][-1]["content"]
    assert "rejected abstract has 142 words" in feedback
    assert "add about 28 substantive words" in feedback
    assert "target roughly 170 total" in feedback
    assert "method and evidence limits" in feedback
    assert short not in feedback


def test_summary_writer_and_repair_share_a_paragraph_plan_without_padding(tmp_path):
    c = make(tmp_path)
    outline, section = setup_section(c)
    section.update(title="Abstract", id="tom_tat", words=200)
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append(messages)
        return "## Abstract\n\n" + " ".join(["evidence"] * 165)
    c.ask = ask
    D._section(c, outline, section)
    assert A.ABSTRACT_GUIDE in seen[0][0]["content"]
    assert A.ABSTRACT_GUIDE in A.abstract_repair(128)
    assert "Shorten" in A.abstract_repair(318)
    assert "add about" not in A.abstract_repair(318)
    assert "word count" in A.ABSTRACT_GUIDE


def test_initial_writer_removes_its_accidental_bibliography(tmp_path):
    c = make(tmp_path)
    outline, sec = setup_section(c)
    c.ask = lambda *a, **k: prose(sec["title"]) + "\n## References\n\n[1] duplicate\n"
    text = D._section(c, outline, sec)
    assert "## References" not in text
    assert text.startswith("## 2. Literature Overview")


def test_initial_wrong_scope_gets_one_correction_not_a_whole_run_restart(tmp_path):
    c = make(tmp_path)
    outline, sec = setup_section(c)
    seen = []
    def reply(role, stage, msgs, **kwargs):
        seen.append(msgs)
        return prose("1. Introduction") if len(seen) == 1 else prose(sec["title"])
    c.ask = reply
    result = D._section(c, outline, sec)
    assert len(seen) == 2 and result.startswith("## 2. Literature Overview")
    assert "CORRECT THE REJECTED" in seen[1][-1]["content"]


def test_vietnamese_section_is_rewritten_not_silently_scrubbed(tmp_path):
    c = make(tmp_path)
    outline, sec = setup_section(c)
    seen = []
    def reply(*a, **k):
        seen.append(1)
        return "## 2. Literature Overview\n\nĐây là nghiên cứu về phương pháp attention.\n" if len(seen) == 1 else prose(sec["title"])
    c.ask = reply
    result = D._section(c, outline, sec)
    assert len(seen) == 2 and not A.language_issues(result)


def test_repeat_of_completed_part_is_not_appended_again(tmp_path):
    c = make(tmp_path)
    outline, sec = setup_section(c)
    previous = prose(sec["title"])
    sec["_prior_section"] = previous
    seen = []
    def reply(*a, **k):
        seen.append(1)
        return previous if len(seen) == 1 else prose(sec["title"], "This part instead compares limitations and contrary evidence.")
    c.ask = reply
    text = D._section(c, outline, sec)
    assert len(seen) == 2 and not A.duplicate_paragraphs(text, previous)


def test_claim_refs_select_exact_existing_text_even_if_model_paraphrases(tmp_path):
    c = make(tmp_path)
    sources = E.build_sources(c)
    candidate = E.document_candidates(c.literature)[0]
    quote = json.loads(E.quote_prompt(sources, "sparse attention"))[0]
    rows = E.normalize_checks([{"claim_ref": candidate["claim_ref"], "claim": "A paraphrase",
                                "quote_ref": quote["quote_ref"], "verdict": "supported"}], sources, c.literature)
    assert rows[0]["claim"] == candidate["claim"] and rows[0]["grounded"]
    assert rows[0]["quote"] == quote["quote"]
    assert rows[0]["source_id"] == sources[0]["id"]


def test_invented_claim_and_quote_refs_do_not_fall_back_to_raw_strings(tmp_path):
    c = make(tmp_path)
    rows = E.normalize_checks([{"claim_ref": "D1:999", "claim": "Model A uses sparse attention.",
                                "quote_ref": "P1A:0:9999", "quote": "Model A uses sparse attention.",
                                "verdict": "supported"}], E.build_sources(c), c.literature)
    assert not rows[0]["grounded"] and rows[0]["verdict"] == "uncertain"


def test_quote_ref_and_citation_index_must_agree(tmp_path):
    c = make(tmp_path)
    c.papers.append({"title": "Other", "abstract": "Model B uses dense attention."})
    sources = E.build_sources(c)
    row = json.loads(E.quote_prompt(sources, "sparse"))[0]
    claim = E.document_candidates(c.literature)[0]
    rows = E.normalize_checks([{"claim_ref": claim["claim_ref"], "quote_ref": row["quote_ref"],
                                "paper_idx": 2, "verdict": "supported"}], sources, c.literature)
    assert not rows[0]["grounded"]


def test_revision_retries_bad_scope_and_preserves_other_sections(tmp_path):
    c = make(tmp_path)
    intro = prose("1. Introduction")
    c.report = "# T\n\n" + intro + prose("5. Limitations") + "\n## References\n\n[1] P\n"
    c.revision_request = {"section_fixes": [{"section": "han_che", "issues": ["Explain uncertainty."]}]}
    seen = []
    def reply(*a, **kw):
        seen.append(a[2])
        return prose("1. Introduction") if len(seen) == 1 else prose("5. Limitations", "Uncertainty remains source-bounded.")
    c.ask = reply
    result = R.revise(c)
    assert len(seen) == 2 and intro in result["report"]
    assert result["changed_sections"] == ["han_che"]
    assert "Use numeric citations only for facts explicitly reported by a source" in seen[0][0]["content"]


def test_request_deadline_is_shared_across_model_retries(tmp_path, monkeypatch):
    c = make(tmp_path)
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["bad", "good"])
    for model in ("bad", "good"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 100000, 10000))
    deadlines = []
    def reply(messages, key, model, **kw):
        deadlines.append(kw["deadline"])
        if model == "bad":
            raise RuntimeError("network problem")
        return "A response"
    monkeypatch.setattr(services, "chat_complete", reply)
    c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], want_tokens=1000)
    assert len(deadlines) == 2
    assert max(deadlines) - min(deadlines) < 1
    assert all(time.monotonic() < value <= time.monotonic() + 180 for value in deadlines)


def test_cooling_empty_model_is_not_resurrected_by_fallback(tmp_path, monkeypatch):
    c = make(tmp_path)
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["bad", "good"])
    for model in ("bad", "good"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 100000, 10000))
    c._note_empty("bad")
    c._note_empty("bad")
    seen = []
    monkeypatch.setattr(services, "chat_complete", lambda msgs, key, model, **kw: seen.append(model) or "A response")
    c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], want_tokens=1000)
    assert seen == ["good"]
    assert c._empty_circuits["bad"]["count"] == 2


def test_failed_empty_response_usage_is_not_lost(tmp_path, monkeypatch):
    c = make(tmp_path)
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["bad", "good"])
    for model in ("bad", "good"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 100000, 10000))
    def reply(messages, key, model, **kw):
        kw["stats"]["usage_attempts"] = [{"prompt": 100, "total": 20}] if model == "bad" else [{"prompt": 30, "total": 10}]
        if model == "bad":
            raise RuntimeError("AI returned no content.")
        return "A response"
    monkeypatch.setattr(services, "chat_complete", reply)
    c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], want_tokens=1000)
    assert c.tokens == 160 and c.tokens_in == 130 and c.tokens_out == 30


def test_automatic_limit_is_not_labeled_user_stop(tmp_path):
    c = make(tmp_path)
    c._run_deadline = time.monotonic() - 1
    with pytest.raises(CrewTimedOut, match="Automatic run"):
        c._check_stop()


def test_literature_only_scope_does_not_invoke_experimental_critic(tmp_path):
    c = make(tmp_path)
    c.run_experiments = False
    c.ask = lambda *a, **k: pytest.fail("A literature-only scope check must not call an experimental critic")
    c.stage7_critic = lambda: pytest.fail("Duplicate pre-writing model critique must not run")
    result = G.node_critic(c, {"roadmap": {"experiment_spec": {"method": "Train LoRA on a GPU"}}})
    assert result["plan_total"] is None and result["plan_verdict"] == "SCOPE_CHECKED"
    assert "not" in c.review.lower() and "final article reviewer" in c.review.lower()
    assert "no local" in result["roadmap"]["experiment_spec"]["hypothesis"].lower()
    metadata = json.loads((c.dir / "03b_critic_plan.json").read_text())
    assert metadata["scored"] is False and metadata["total"] is None


def test_experiment_plan_still_requires_model_critic(tmp_path):
    c = make(tmp_path)
    c.task_kind = "research"
    c.run_experiments = True
    c.ask = lambda *a, **k: (_ for _ in ()).throw(CrewError("critic unavailable"))
    with pytest.raises(CrewError, match="critic unavailable"):
        from core.crew_protocol import SPEC_FIELDS, CONTROL_FIELDS
        spec = {**{key: "Concrete " + key for key in SPEC_FIELDS},
                "controls": {key: "Explicit " + key for key in CONTROL_FIELDS}}
        G.node_critic(c, {"roadmap": {"experiment_spec": spec}})


def test_slow_primary_model_can_fall_back_within_shared_step_budget(tmp_path, monkeypatch):
    c = make(tmp_path)
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["slow", "good"])
    for model in ("slow", "good"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 100000, 10000))
    seen = []
    def reply(messages, key, model, **kw):
        seen.append(model)
        if model == "slow":
            raise services.RequestDeadlineExceeded("primary model attempt timed out")
        return "A valid English response"
    monkeypatch.setattr(services, "chat_complete", reply)
    assert c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], want_tokens=1000)
    assert seen == ["slow", "good"]
    assert ("slow", "writer") in c._blocked_roles


def test_repeated_continuation_is_cleaned_without_losing_unique_prose(tmp_path):
    c = make(tmp_path)
    outline, sec = setup_section(c)
    previous = prose(sec["title"])
    sec["_prior_section"] = previous
    novel = prose(sec["title"], "A new comparison of evaluation limitations follows.").split("\n\n", 1)[1]
    calls = []
    c.ask = lambda *a, **k: calls.append(1) or previous.rstrip() + "\n\n" + novel
    text = D._section(c, outline, sec)
    assert calls == [1] and "A new comparison" in text
    assert not A.duplicate_paragraphs(text, previous)
    assert previous == sec["_prior_section"]
    assert list((c.dir / "context/section_cleanup").glob("*_raw.md"))


def test_wholly_repeated_continuation_reaches_accounted_model_fallback_with_prior_body(tmp_path, monkeypatch):
    c = make(tmp_path)
    outline, sec = setup_section(c)
    previous = prose(sec["title"])
    sec["_prior_section"] = previous
    novel = prose(sec["title"], "A new comparison of evaluation limitations follows.")
    monkeypatch.setitem(B.ROLE_MODELS, "writer", ["repeat", "novel"])
    for model in ("repeat", "novel"):
        monkeypatch.setitem(B.FREE_MODELS, model, B.ModelInfo(model, model, 120000, 32768))
    seen = []
    def reply(messages, key, model, **kw):
        seen.append((model, messages))
        kw["stats"].update(finish="stop", usage={})
        return previous if model == "repeat" else novel
    monkeypatch.setattr(services, "chat_complete", reply)
    text = D._section(c, outline, sec)
    assert [model for model, _ in seen] == ["repeat", "repeat", "novel"]
    assert c.calls == 3 and c.requests == 3
    assert "A new comparison" in text and not A.duplicate_paragraphs(text, previous)
    assert previous in seen[0][1][-1]["content"] and sec["_prior_section"] == previous
    assert "repeats accepted continuation paragraphs" in seen[1][1][-1]["content"]
    assert "repeats accepted continuation paragraphs" in seen[2][1][-1]["content"]
    assert list(c.dir.glob("context/invalid-response-*.md"))[0].read_text() == previous


def test_duplicate_cleanup_keeps_unique_statements_and_headings():
    first = prose("1. Introduction")
    paragraph = first.split("\n\n", 1)[1].strip()
    text, removed = A.remove_duplicate_paragraphs(first + "\n\n" + paragraph + "\n\nA unique new statement.")
    assert len(removed) == 1 and text.startswith("## 1. Introduction")
    assert "A unique new statement." in text
    assert not A.duplicate_paragraphs(text)


def test_final_article_score_and_source_support_use_separate_requests(tmp_path):
    c = make(tmp_path)
    c.report = prose("1. Introduction", "Model A uses sparse attention.") + "\n## References\n\n[1] P\n"
    calls = []
    def reply(role, stage, messages, **kwargs):
        calls.append((role, messages))
        if role == "reviewer":
            assert "DRAFT:" in messages[-1]["content"]
            assert not messages[-1]["content"].startswith("Question:")
            assert "QUOTE CANDIDATES" not in messages[-1]["content"]
            return '{"scores":{"novelty":20,"method":20,"clarity":20,"honesty":20},"total":80,"verdict":"Accept","must_fix":[]}'
        assert role == "evidence"
        assert "DRAFT:" not in messages[-1]["content"]
        assert "QUOTE CANDIDATES" in messages[-1]["content"]
        return complete_audit_reply(messages)
    c.ask = reply
    result = G.node_reviewer(c, {})
    assert [role for role, _ in calls] == ["reviewer", "evidence"]
    assert "total" not in result["review"] and result["review"]["scored"] is False
    assert c.article_audit["coverage_complete"]


def test_global_citation_findings_link_only_to_explicit_related_sections():
    text = prose("1. Introduction") + prose("5. Limitations")
    global_issue = "Ensure every citation corresponds to a supported claim; avoid corpus-level negative claims."
    targets, missing = R.select_targets(text, {"must_fix": [global_issue], "section_fixes": [
        {"section": "gioi_thieu", "issues": ["Cites papers for negative claims about the corpus."]},
        {"section": "han_che", "issues": ["Explain uncertainty in data collection."]}]}, "survey")
    assert not missing and global_issue in targets["gioi_thieu"]
    assert global_issue not in targets["han_che"]


def test_completed_unaccepted_paper_can_resume_for_review(tmp_path):
    c = make(tmp_path)
    c.report = prose("1. Introduction")
    from core import crew_state as CS
    CS.checkpoint(c, {"validation_passed": False, "verdict": "Revise"}, phase="complete", completed_layer=7)
    record = CS.read_json(c.dir, "context/checkpoint.json")
    assert record["status"] == "needs_review"
    restored = CS.resume(c.dir, "new-key")
    assert restored.report == c.report and restored._resume_checkpoint["status"] == "needs_review"


def test_duplicate_cleanup_never_edits_fenced_code_or_json():
    content = " ".join(f"field{i}" for i in range(40))
    code = "```json\n{\n\n" + content + "\n\n" + content + "\n\n}\n```"
    report = "## 1. Introduction\n\n" + code
    cleaned, removed = A.remove_duplicate_paragraphs(report)
    assert not removed and cleaned == report
    assert not A.duplicate_paragraphs(report)


def test_source_audit_corrects_quote_from_wrong_cited_paper(tmp_path):
    c = make(tmp_path)
    c.papers.append({"title": "Dense study", "abstract": "Model B uses dense attention."})
    c.report = "# T\n\n## 1. Introduction\n\nModel B uses dense attention. [2]\n"
    ledger = E.ensure(c)
    claim = E.document_candidates(c.report, c.task_kind, 1)[0]
    quotes = json.loads(E.quote_prompt(ledger["sources"], "dense sparse attention"))
    wrong = next(q for q in quotes if q["paper_idx"] == 1)
    right = next(q for q in quotes if q["paper_idx"] == 2)
    calls = []
    def reply(*args, **kwargs):
        calls.append(1)
        quote = wrong if len(calls) == 1 else right
        return json.dumps({"checks": [{"claim_ref": claim["claim_ref"], "quote_ref": quote["quote_ref"],
                                        "verdict": "supported"}]})
    c.ask = reply
    audit = G._article_claim_audit(c, c.report, ledger)
    assert len(calls) == 2 and audit["issues"] == 0
    assert audit["claims"][0]["paper_idx"] == 2


def test_reasoning_tokens_are_not_double_counted():
    value = services._usage_of({"usage": {"prompt_tokens": 100, "completion_tokens": 4400,
                                           "completion_tokens_details": {"reasoning_tokens": 4400}}})
    assert value["total"] == 4400 and value["reasoning"] == 4400


def test_reasoning_only_length_exhaustion_gets_one_accounted_budget_retry(tmp_path, monkeypatch):
    c = make(tmp_path)
    calls = []
    def reply(*args, **kwargs):
        calls.append(kwargs["max_tokens"])
        if len(calls) == 1:
            kwargs["stats"].update(finish="length", usage={"prompt": 100, "total": calls[0], "reasoning": calls[0]})
            raise RuntimeError("AI returned no content.")
        kwargs["stats"]["usage"] = {"prompt": 100, "total": 500, "reasoning": 100}
        return "A valid response"
    monkeypatch.setattr(services, "chat_complete", reply)
    assert c.ask("reviewer", "phan-bien", [{"role": "user", "content": "Review"}], want_tokens=2200)
    assert len(calls) == 2 and calls[1] >= calls[0] + 2200
    assert c.calls == c.requests == 2 and c.tokens_out == calls[0] + 500


def test_compact_score_requests_reasoning_disabled(tmp_path):
    c = make(tmp_path)
    c.report = prose("1. Introduction", "Model A uses sparse attention.")
    seen = []
    def reply(role, stage, messages, **kwargs):
        seen.append((role, kwargs))
        if role == "reviewer":
            return '{"scores":{"novelty":20,"method":20,"clarity":20,"honesty":20},"total":80,"verdict":"Accept","must_fix":[]}'
        return complete_audit_reply(messages)
    c.ask = reply
    G.node_reviewer(c, {})
    assert seen[0][1]["effort_override"] == "none"
    assert seen[0][1]["include_workspace_context"] is False


def test_revised_paper_invalidates_old_audit_and_score(tmp_path):
    c = make(tmp_path)
    old = "# Old paper\n\n" + prose("1. Introduction", "Model A uses sparse attention.")
    E.audit(c, [{"claim": "Model A uses sparse attention.", "paper_idx": 1,
                 "quote": "Model A uses sparse attention.", "verdict": "supported"}], old)
    old_hash = c.article_audit["report_sha256"]
    c._write("peer_review.json", json.dumps({"report_sha256": old_hash, "total": 88, "verdict": "Revise"}))
    new = "# New paper\n\n" + prose("1. Introduction", "A changed introduction.")
    E.invalidate_stale_audit(c, new)
    assert c.article_audit["assessed"] == 0 and c.article_audit["status"] == "not_assessed"
    assert (c.dir / f"context/audit_history/{old_hash}.json").exists()
    review = json.loads((c.dir / "peer_review.json").read_text())
    assert "total" not in review and review["status"] == "not_assessed"
    archived = json.loads((c.dir / review["prior_review"]).read_text(encoding="utf8"))
    assert archived["total"] == 88


def test_unchanged_paper_reuses_real_scored_review_but_still_audits_sources(tmp_path):
    c = make(tmp_path)
    c.report = prose("1. Introduction", "Model A uses sparse attention.")
    roles = []
    def reply(role, stage, messages, **kwargs):
        roles.append(role)
        if role == "reviewer":
            return '{"scores":{"novelty":20,"method":20,"clarity":20,"honesty":20},"total":80,"verdict":"Accept","must_fix":[]}'
        return complete_audit_reply(messages)
    c.ask = reply
    G.node_reviewer(c, {})
    G.node_reviewer(c, {})
    assert roles == ["reviewer", "evidence"]
    c.papers[0]["abstract"] += " New source evidence invalidates the audit cache."
    G.node_reviewer(c, {})
    assert roles == ["reviewer", "evidence", "reviewer", "evidence"]


def test_polish_detects_vietnamese_as_a_fixable_language_issue():
    assert P._english_findings("# Bài nghiên cứu\n\nNghiên cứu về attention.")
    assert not P._english_findings("# English\n\n## References\n\n[1] Đinh. Title.")
