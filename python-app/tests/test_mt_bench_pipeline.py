"""Regression tests for the offline MT-Bench article contract."""
import json
from pathlib import Path
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from core import budget as B, crew_graph as G, crew_task_validation as TASK, crew_tools as T, services, storage
from core.crew import Crew
from benchmarks.replication import mt_bench as MT


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(B, "BUDGET", B.Budget())
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected HTTP"))
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected HTTP"))
    return Crew("What is the triangle area?", "test", out_dir=tmp_path / "run", workspace_base=tmp_path,
                task_kind="paper", run_experiments=False)


def test_ordinary_writer_receives_synthesizer_correction(crew, monkeypatch):
    crew.proposal = "Provisional assumption: area 6"
    crew._graph_context = {"synthesis": "Correction: the determinant's absolute value is 6; the area is 3."}
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.extend(messages)
        return "# Triangle\n\n## Abstract\n\nThe area is 3."
    monkeypatch.setattr(crew, "ask", ask)
    crew.stage8_report()
    assert "Correction: the determinant's absolute value is 6; the area is 3." in seen[-1]["content"]
    assert "generated interpretation, not an independent source" in seen[-1]["content"]
    assert TASK.REASONING_POLICY in seen[0]["content"]


def test_metadata_only_literature_and_evidence_do_not_call_models(crew, monkeypatch):
    crew.papers = [{"id": "paper", "title": "Triangle Areas", "abstract": "", "extended": ""}]
    monkeypatch.setattr(crew, "ask", lambda *a, **k: pytest.fail("Cannot synthesize unread source text"))
    assert "metadata only" in crew.stage2_literature()
    result = G.node_evidence(crew, {})
    assert result["evidence"]["status"] == "no_source_text"
    assert result["evidence"]["supported"] == 0
    assert "no claims were verified" in crew.evidence


def test_absent_evidence_does_not_generate_novelty_claims(crew, monkeypatch):
    monkeypatch.setattr(crew, "ask", lambda *a, **k: pytest.fail("Cannot infer novelty without sources"))
    result = G.node_idea(crew, {})
    assert "no novelty claims" in result["ideas"]
    assert (crew.dir / "ideas.md").exists()


def test_paper_sources_preserve_order_and_isolate_failure(monkeypatch):
    providers = ["fetch_arxiv", "fetch_semantic_scholar_hot", "fetch_openalex_hot", "fetch_hf_search",
                 "fetch_crossref", "fetch_pubmed", "fetch_europepmc", "fetch_doaj"]
    for index, name in enumerate(providers):
        def fetch(*args, index=index, **kwargs):
            if index == 2:
                raise RuntimeError("offline provider")
            return [{"id": str(index), "title": f"Paper {index}", "url": f"https://example.test/{index}"}]
        monkeypatch.setattr(services, name, fetch)
    papers, errors = T.tool_search_papers("triangle area")
    assert [p["id"] for p in papers] == ["0", "1", "3", "4", "5", "6", "7"]
    assert errors == ["openalex: offline provider"]


def test_task_constraints_do_not_accept_article_instead_of_json():
    prompt = "Return the answer as a JSON array of integers."
    assert TASK.check(prompt, "[5, 1, 3]")["passed"]
    assert not TASK.check(prompt, "# Findings\n\nThe answer is [5, 1, 3].")["passed"]
    assert not TASK.check(prompt, '[5, true, 3]')["passed"]
    assert not TASK.check(prompt, '```json\n[5,1,3]\n```')["passed"]


def test_word_limit_and_code_syntax_are_checked():
    assert not TASK.check("Please answer in fewer than 200 words.", "word " * 200)["passed"]
    assert TASK.check("Please answer in fewer than 200 words.", "word " * 199)["passed"]
    result = TASK.check("Develop a Python program to count words.", "```python\ndef broken(:\n  pass\n```")
    assert any("syntax error" in s for s in result["issues"])
    assert not TASK.check("Implement a function to count words.", "A future study could implement it.")["passed"]


def test_reviewer_sees_original_question_and_cannot_accept_format_conflict(crew, monkeypatch):
    crew.question = "Return the answer as a JSON array of integers."
    crew.report = "# Ratings\n\nThe result is [5,1,3]."
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.extend(messages)
        return json.dumps({"scores": dict(novelty=20, method=20, clarity=20, honesty=20),
                           "total": 80, "verdict": "Accept", "must_fix": [], "note": "Good prose"})
    monkeypatch.setattr(crew, "ask", ask)
    result = G.node_reviewer(crew, {})
    assert crew.question in seen[-1]["content"]
    assert result["verdict"] == "Revise"
    assert any("non-JSON" in s for s in result["review"]["must_fix"])
    saved = json.loads((crew.dir / "08h_task_validation.json").read_text(encoding="utf-8"))
    assert saved["passed"] is False


def test_mt_bench_fixture_is_bound_and_preserves_followups():
    raw = MT.FIXTURE.read_bytes()
    assert b"\r" not in raw and raw.endswith(b"\n")
    questions = MT.load_fixture_questions()
    assert len(questions) == 3
    assert {q["question_id"] for q in questions} == {9001, 9002, 9003}
    assert all(len(q["turns"]) == 2 for q in questions)
    assert questions[0]["turns"] == ["What is 2 + 2?", "Explain the arithmetic in one sentence."]
    assert all(q["source"] == {
        "id": "qa01-mt-synthetic-v1", "license": "CC0-1.0",
        "usage_rights": "Repository-authored synthetic content for offline tests.",
    } for q in questions)
    questions[0]["source"].pop("license")
    with pytest.raises(ValueError, match="usage rights"):
        MT.validate_questions(questions, canonical=False)


@pytest.mark.parametrize("before,after", [(b"2 + 2", b"2 + 3"), (b"one sentence", b"two sentences")])
def test_mt_bench_fixture_rejects_edited_turns_with_same_ids(tmp_path, before, after):
    raw = MT.FIXTURE.read_bytes()
    assert raw.count(before) == 1
    changed = tmp_path / "edited.jsonl"
    changed.write_bytes(raw.replace(before, after))
    with pytest.raises(ValueError, match="SHA-256"):
        MT.load_fixture_questions(changed)


def test_canonical_mt_bench_is_explicit_and_missing_data_is_an_error(tmp_path, capsys):
    assert MT.CANONICAL_SOURCE_SHA256 == "119565adbab82227089cefdb44c8d7e2cf04dc0a0ec233634c82e7d4e2a944f7"
    assert MT.CANONICAL_SOURCE_REVISION == "587d5cfa1609a43d192cedb8441cac3c17db105d"
    missing = tmp_path / "missing-questions.jsonl"
    with pytest.raises(FileNotFoundError, match="required for integration checks"):
        MT.load_canonical_questions(missing)
    for argv, message in [([], "--canonical"), (["--canonical", str(missing)], "blocked"),
                          (["--canonical", str(MT.FIXTURE)], "SHA-256")]:
        with pytest.raises(SystemExit) as caught:
            MT.main(argv)
        assert caught.value.code == 2
        captured = capsys.readouterr()
        assert not captured.out and message in captured.err


def test_unperformed_qc_stays_unknown_without_a_quality_score():
    from core import crew_bench as BENCH
    assert "score" not in BENCH.measure_run({})
    assert BENCH.measure_run({}, qc=None)["qc_findings"] is None
    assert BENCH.measure_run({}, qc=[])["qc_findings"] == 0


def test_concurrent_output_directories_have_distinct_history_ids(crew):
    other = Crew(crew.question, "test", out_dir=crew.workspace_base / "other/run",
                 workspace_base=crew.workspace_base)
    assert crew.run_id != other.run_id


def test_task_failure_is_visible_in_readiness_and_artifacts(crew):
    from core import crew_protocol as P
    ctx = {"verdict": "Accept", "review": {"total": 90, "must_fix": []},
           "task_validation": {"issues": ["Requested JSON output"]}}
    readiness = P.readiness(crew, ctx, {"passed": True})
    assert readiness["state"] == "needs_review"
    assert any("Original task requirement unmet" in s for s in readiness["reasons"])
    assert ("Task Output Validation", "08h_task_validation.json") in G.artifacts_for_kind("paper")


def test_independent_review_rejects_fabricated_quotes_and_nonfinite_scores():
    data = {"score": 7, "answers_question": True, "findings": [
        {"kind": "factual_error", "quote": "Invented sentence", "reason": "Wrong", "expected": "Correct"}]}
    with pytest.raises(ValueError, match="quotation"):
        MT.validate_review(json.dumps(data), "Actual article")
    data["findings"][0]["quote"] = "Actual article"
    assert MT.validate_review(f"```json\n{json.dumps(data)}\n```", "Actual article") == data
    data["findings"] = []
    for score in (True, float("nan"), float("inf"), 0, 11):
        data["score"] = score
        with pytest.raises(ValueError, match="finite score"):
            MT.validate_review(json.dumps(data), "Actual article")


def test_implementation_gate_requires_code_without_executing_it():
    question = "Write a function to find the highest common ancestor."
    with pytest.raises(ValueError, match="Implementation requirement"):
        TASK.validate_implementation(question, "The article provides an implementation returning the root.")
    TASK.validate_implementation(question, "```python\ndef highest_common_ancestor(root, p, q):\n    return root\n```")


def test_ordinary_code_writer_installs_implementation_validator(crew, monkeypatch):
    crew.question = "Develop a Python program to count words."
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append(kwargs)
        reply = "# Counting\n\n```python\nprint('unexecuted')\n```"
        kwargs["response_validator"](reply)
        return reply
    monkeypatch.setattr(crew, "ask", ask)
    crew.stage8_report()
    assert seen[0]["response_validator"]


def test_question_content_cannot_change_while_retaining_canonical_ids(tmp_path):
    # All IDs and turns are structurally valid. Only the canonical byte pin can reject this.
    questions = [{"question_id": i, "category": "synthetic", "turns": [f"Marker {i}", "Repeat it."]}
                 for i in range(81, 161)]
    MT.validate_questions(questions, canonical=True)
    changed = tmp_path / "canonical-questions.jsonl"
    changed.write_bytes(b"".join(json.dumps(q).encode() + b"\n" for q in questions))
    with pytest.raises(ValueError, match="SHA-256"):
        MT.load_canonical_questions(changed)

    for invalid in (questions[:-1], questions + [questions[0]], [questions[1]] + questions[1:],
                    [{**questions[0], "question_id": 80}] + questions[1:]):
        with pytest.raises(ValueError, match="80 MT-Bench question IDs"):
            MT.validate_questions(invalid, canonical=True)
    for turns in (["Only one"], ["First", ""], ["First", None], "ab"):
        questions[0]["turns"] = turns
        with pytest.raises(ValueError, match="both original turns"):
            MT.validate_questions(questions, canonical=True)


def test_generated_summary_labels_cannot_be_used_as_evidence():
    from core import crew_claims as CLAIMS
    assert CLAIMS.generated_citation_issues("The result is zero [KNOWLEDGE SYNTHESIS].", "paper")
    assert not TASK.check("Find f(2).", "f(2) = 0 [KNOWLEDGE SYNTHESIS].")["passed"]
    assert not CLAIMS.generated_citation_issues("The label is `[KNOWLEDGE SYNTHESIS]`.\n\n```text\n[PLAN]\n```", "paper")
    assert not CLAIMS.generated_citation_issues("The area follows from the problem statement.", "paper")
    assert not CLAIMS.generated_citation_issues("The [KNOWLEDGE SYNTHESIS] tag marks internal material.", "paper")


def test_csv_and_per_book_lines_do_not_accept_article_prose():
    assert TASK.check("Return the results as a CSV string.", "Month,High,Low\nJanuary,156.25,153.80")["passed"]
    assert not TASK.check("Return the results as a CSV string.", "# Stock prices\n\nThe highest was 156.25.")["passed"]
    assert not TASK.check('Output one book per line.', '# Books\n\nA book analysis.')["passed"]


def test_malformed_judge_serialization_preserves_individual_adverse_findings():
    raw = '{"reviews":[{"question_id":81,"verdict":"fails","answer_ref":null,"findings":[]},, {"question_id":82,"verdict":"fails",\\t"answer_ref":null,"findings":[{"kind":"error","excerpt_ref":null,"reason":"Missing email","expected":"Email"}]}]}'
    rows = MT.recover(raw)
    assert [r["question_id"] for r in rows] == [81, 82]
    assert rows[1]["verdict"] == "fails" and rows[1]["findings"][0]["reason"] == "Missing email"


def test_truncated_review_preserves_complete_finding_and_marks_recovery():
    raw = ('{"question_id":83,"verdict":"fails","findings":['
           '{"kind":"error","reason":"Missing comma, and a tab\\t"},{"kind":"unfinished"')
    assert MT.recover(raw) == [{"question_id": 83, "verdict": "fails", "serialization_recovered": True,
                                 "findings": [{"kind": "error", "reason": "Missing comma, and a tab\t"}]}]


def test_quoted_actual_question_survives_long_role_preface():
    from core.crew import search_queries, primary_request
    question = ('Now you are a machine learning engineer. Explain complex concepts to nontechnical customers. '
                'Let\'s start with the question: "What is a language model? Is it trained using labeled or unlabelled data?"')
    queries = " ".join(search_queries(question)).lower()
    assert "language" in queries and "model" in queries and "labeled" in queries
    assert "engineer" not in queries and "customer" not in queries
    assert primary_request("My first request is 'What's a language model?'") == "What's a language model?"
    original = 'Survey "Attention Is All You Need" and its limitations.'
    assert primary_request(original) == original


def test_markdown_wrappers_are_not_implementations():
    question = "Write a function to count words."
    with pytest.raises(ValueError, match="Implementation requirement"):
        TASK.validate_implementation(question, '```markdown\n# Article\nThis article describes a function.\n```')
    TASK.validate_implementation(question, '```markdown\n# Article\n\n```python\ndef f():\n    return 1\n```\n```')


def test_cleanup_cannot_silently_drop_requested_code(crew):
    from core.crew import CrewError
    crew.question = "Write a function to count words."
    raw = '# Code\n\n## 3. Methodology\n\nA function is supplied.\n\n## References\n\n```python\ndef f():\n    return 1\n```\n'
    TASK.validate_implementation(crew.question, raw)
    with pytest.raises(CrewError, match="after cleanup"):
        crew._finalize_report(raw)
    assert (crew.dir / "08_raw_report.md").read_text(encoding="utf-8") == raw
