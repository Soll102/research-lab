"""Source-selection and manuscript invariants, using isolated offline transport."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_literature as L, crew_deep as D, crew_rerank as RR
from core import crew_state as CS, storage, budget as B, services
from core.crew import Crew, CrewStopped


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    c = Crew("Compare exact and approximate attention", "test-key", out_dir=tmp_path / "run",
             workspace_base=tmp_path, task_kind="survey", article_quality=True,
             run_experiments=False, long_run=True, article_words=3000)
    c._prepare_workspace_inputs()
    c.papers = [{"id": "a", "title": "Exact attention", "url": "https://arxiv.org/abs/2205.14135",
                 "authors": ["A. Researcher"], "published": "2022-05-27", "source": "arXiv",
                 "abstract": "Exact attention avoids approximation errors and reduces memory transfers."}]
    return c


@pytest.mark.parametrize("published,reason", [("2024-01-01", "after_cutoff"),
    ("2023", "year_only_at_or_after_cutoff"), ("", "unknown_publication_date")])
def test_cutoff_cannot_assume_missing_date_precision(published, reason):
    ok, actual = L.eligible({"abstract": "Source text", "published": published}, "2023-12-31")
    assert not ok and actual == reason


def test_exact_cutoff_and_foundational_sources_are_eligible():
    assert L.eligible({"abstract": "Text", "published": "2023-12-31"}, "2023-12-31")[0]
    assert L.eligible({"abstract": "Text", "published": "1998"}, "2023-12-31")[0]
    assert not L.eligible({"title": "No content"})[0]


def test_invalid_relevance_and_unknown_identity_cannot_fill_slots():
    papers = [{"id": "a"}, {"id": "b"}]
    kept, _ = L.select([{"id": "a"}, {"id": "b", "score": True},
                        {"id": "missing", "score": 5}], papers, 4)
    assert kept == []


def test_provider_diversity_does_not_exclude_relevant_foundations():
    papers = [{"id": str(i), "source": "arXiv", "discovery_themes": [str(i)]} for i in range(4)]
    kept, _ = L.select([{"id": str(i), "score": 5} for i in range(4)], papers, 4)
    assert len(kept) == 4


def test_map_rebinds_after_a_source_edit(crew):
    crew._write(L.MAP_FILE, json.dumps(L.citation_map(crew.papers, {"focus": "old"})))
    old = L.current_map(crew)["entries"][0]["text_sha256"]
    crew.papers[0]["abstract"] = "Changed source text"
    assert L.current_map(crew)["entries"][0]["text_sha256"] != old
    assert L.current_map(crew)["plan"]["focus"] == "old"


def test_discovery_preserves_failures_and_never_uses_metadata_as_evidence(crew, monkeypatch):
    def search(query, **kwargs):
        return crew.papers + [{"id": "bad", "title": "Title only", "source": "arXiv",
                              "url": "https://arxiv.org/abs/1706.03762", "abstract": ""}], []
    crew.paper_search = search
    crew.paper_fulltext = lambda aid: ""
    crew.ask = lambda *a, **kw: '{"themes":[{"name":"Attention","queries":["exact attention"]}]}'
    monkeypatch.setattr(RR, "judge_with_roles", lambda *a: [{"id": "a", "score": 5}])
    crew.stage2_literature = lambda **kw: ""
    L.run(crew, {})
    pool = json.loads((crew.dir / "01b_pool.json").read_text(encoding="utf8"))
    assert any(p["id"] == "bad" and p["reason"] == "metadata_only" for p in pool["excluded"])
    assert [p["id"] for p in crew.papers] == ["a"]
    assert crew.papers[0]["identity_status"] == "retrieved_api_metadata"


def test_planner_stop_propagates_without_a_fallback(crew):
    crew.ask = lambda *a, **kw: (_ for _ in ()).throw(CrewStopped("Stop"))
    with pytest.raises(CrewStopped):
        L.plan(crew, {})


def test_relevance_judge_stop_propagates(crew):
    crew.ask = lambda *a, **kw: (_ for _ in ()).throw(CrewStopped("Stop"))
    with pytest.raises(CrewStopped):
        RR.judge_with_roles([{"idx": 1}], "Q", 3, crew)


def test_abstract_is_written_after_body_and_assembled_first(crew, monkeypatch):
    order, abstract_context = [], []
    def section(c, outline, sec, continuity, rules):
        order.append(sec["title"])
        if sec["title"] == "Abstract":
            abstract_context.append(sec.get("_completed_body"))
        return f"## {sec['title']}\n\nUnique prose for {sec['title']}."
    monkeypatch.setattr(D, "_section", section)
    monkeypatch.setattr(D, "_outline", lambda c: D._normalize({"title": "Attention comparison", "thesis": "Conditional tradeoffs"}, c))
    report = D.write(crew)
    assert order[-1] == "Abstract" and "Introduction" in abstract_context[0]
    assert report.index("## Abstract") < report.index("## 1. Introduction")
    assert report.count("## Abstract") == 1


def test_cutoff_survives_resume(crew):
    crew.research_cutoff = "2023-12-31"
    CS.checkpoint(crew, {"question": crew.question}, phase="writing")
    resumed = CS.resume(crew.dir, "new-key")
    assert resumed.research_cutoff == "2023-12-31"


def test_section_prompt_contains_citation_scope_and_editorial_brief(crew):
    D._research_context(crew)
    calls = []
    def ask(role, stage, messages, **kwargs):
        calls.append(messages)
        return "## 1. Introduction\n\n" + " ".join(f"Distinct sentence {i} explains the comparison." for i in range(25))
    crew.ask = ask
    sec = {"id": "gioi_thieu", "title": "1. Introduction", "words": 200,
           "goal": "Compare mechanisms", "cites": [1]}
    D._section(crew, {"thesis": "Conditional tradeoffs"}, sec)
    assert "MANUSCRIPT AND COMPARISON BRIEF" in calls[0][1]["content"]
    assert "Preserve honest limitations" in calls[0][0]["content"]


def test_abstract_gets_body_once_without_full_sibling_contracts(crew):
    from core.run_budget import RunBudget, prompt_upper_bound
    D._research_context(crew)
    body = "A unique completed-body sentence about source-supported mechanisms. " * 160
    outline = D._normalize({"title": "A comparison", "thesis": "A limited conclusion"}, crew)
    for item in outline['sections'][1:]:
        item['counterargument'] = 'A long provisional interpretation. ' * 80
    captured = []
    def ask(role, stage, messages, **kwargs):
        captured.append(messages)
        RunBudget(35000, 1).reserve('abstract', prompt_upper_bound(messages), kwargs['want_tokens'])
        return '## Abstract\n\n' + ' '.join(f'Observation{i} explains the limited comparison.' for i in range(35))
    crew.ask = ask
    section = {**outline['sections'][0], '_completed_body': body}
    D._section(crew, outline, section, continuity=body)
    prompt = captured[0][-1]['content']
    assert prompt.count(body) == 1
    assert 'A long provisional interpretation.' not in prompt
    assert crew.papers[0]['abstract'] in prompt


def test_malformed_outline_is_repaired_before_becoming_article_title(crew, monkeypatch):
    monkeypatch.setattr(B, 'BUDGET', B.Budget())
    model = 'nvidia/nemotron-3.5-super-vl:free'
    crew.role_models['writer'] = [model]
    valid = {'title': 'Grounded comparison', 'thesis': 'The answer is conditional',
             'sections': [{'title': '1. Introduction', 'goal': 'Explain the question', 'cites': [1]}]}
    replies = iter(['{"title":"Broken", "sections":[', json.dumps(valid)])
    seen = []
    def transport(messages, *args, **kwargs):
        seen.append(messages)
        return next(replies)
    monkeypatch.setattr(services, 'chat_complete', transport)
    result = D._outline(crew)
    assert result['title'] == valid['title'] and crew.calls == 2
    assert list((crew.dir / 'context').glob('invalid-response-*.md'))
    assert 'complete original outline JSON' in seen[1][-1]['content']


def test_single_pass_receives_source_text_when_no_literature_notes_exist(crew):
    from core.crew import REPORT_STRUCTURES
    crew.deep_report = False
    crew.literature = ''
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append(messages)
        return '# A bounded synthesis\n\n' + '\n\n'.join(
            '## ' + item['title'] + '\n\nThe source describes exact attention [1].'
            for item in REPORT_STRUCTURES['survey'])
    crew.ask = ask
    crew.stage8_report()
    assert crew.papers[0]['abstract'] in seen[0][-1]['content']
    assert crew.evidence_ledger['claims'] == []


def test_outline_receives_source_text_before_generated_claims_exist(crew):
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append(messages)
        return json.dumps({'title': 'A comparison', 'sections': [{'title': '1. Introduction'}]})
    crew.ask = ask
    D._outline(crew)
    assert crew.papers[0]['abstract'] in seen[0][-1]['content']
    assert crew.evidence_ledger['claims'] == []


def test_empty_survey_uses_one_concise_assessment_and_code_owned_references(crew):
    from core.crew import REPORT_STRUCTURES
    crew.papers = []
    calls = []
    raw = "# Evidence gap\n\n" + "\n\n".join(
        "## " + s["title"] + "\n\nEvidence is insufficient to establish the requested comparison."
        for s in REPORT_STRUCTURES["survey"] if s["key"] != "tham_khao")
    def ask(*args, **kwargs):
        calls.append(args)
        kwargs["response_validator"](raw)
        return raw
    crew.ask = ask
    result = D.write(crew)
    assert len(calls) == 1 and result.count("## References") == 1
    check = json.loads((crew.dir / "08c_length_check.json").read_text())
    assert check["below_target"] and "No published source text" in check["reason"]


def test_deep_discovery_expands_provider_and_screening_budgets(crew, monkeypatch):
    crew.deep = True
    provider_counts, prefilter_counts = [], []
    papers = list(crew.papers)
    crew.paper_search = lambda q, **kw: (provider_counts.append(kw["per_source"]) or papers, [])
    crew.paper_fulltext = lambda aid: ""
    crew.ask = lambda *a, **k: '{"themes":[{"name":"Attention","queries":["exact attention methods"]}]}'
    monkeypatch.setattr(RR, "coverage_prefilter", lambda p, q, **kw: prefilter_counts.append(kw["top_n"]) or p)
    monkeypatch.setattr(RR, "judge_with_roles", lambda *a: [{"id": "a", "score": 5}])
    crew.stage2_literature = lambda **kw: ""
    L.run(crew, {})
    assert provider_counts and min(provider_counts) == 18 and prefilter_counts == [60]
