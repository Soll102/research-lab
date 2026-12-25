import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from research_fixtures import project_fixture


def approved_crew(base, *, continuation=True, task_kind="research", pair=False, **options):
    from core.crew import Crew
    from core import research_results as R, research_sharing as S, crew_research as CR
    project=project_fixture(base)
    if pair:
        from research_fixtures import observation
        other = observation(id="latency-2", run_id="run-2", method="Synthetic candidate", value="0.100")
        other.pop("binding")
        with (base / "data/trials.jsonl").open("a", encoding="utf8") as handle:
            handle.write(json.dumps(other) + "\n")
    (base/'idea.md').write_text('PRIVATE_CANARY_WITH_UNSHARED_FILENAME',encoding='utf8')
    crew=Crew(project['question'],'offline',workspace_base=base,out_dir=base/'run',
              project_file='research_project.json',research_mode='paper_from_existing_results',
              run_experiments=False,allow_run=False,task_kind=task_kind,long_run=True, **options)
    crew._prepare_research_project()
    selected = [r["id"] for r in crew.results_registry["observations"]]
    approval=R.approve_registry(crew.results_registry,selected,reviewer='Researcher',
                 approved_at='2026-11-21T00:00:00Z',inventory_sha256=crew.material_inventory['sha256'])
    store=S.empty_store()
    for value,kind in [(crew.research_project,'project')]+[(r,'observation') for r in crew.results_registry['observations']]+[(c,'trial_context') for c in approval['trial_context']]:
        store=S.grant(store,S.artifact(kind,kind,value),'provider','openrouter',reviewer='Researcher',
                  granted_at='2026-11-21T00:00:00Z',allow_run_derivations=continuation)
    for name,value in [('research_approval',approval),('research_sharing',store)]:
        (base/(name+'.json')).write_text(json.dumps(value),encoding='utf8')
    crew._prepare_research_project()
    CR.refresh(crew)
    return crew


@pytest.fixture
def offline_transport(tmp_path,monkeypatch):
    from core import services,storage,budget as B
    monkeypatch.setattr(storage,'_db_path',lambda:tmp_path/'store.json')
    monkeypatch.setattr(B,'BUDGET',B.Budget())
    monkeypatch.setattr(B,'ROLE_MODELS',{'reporter':['nvidia/nemotron-3.5-super-vl:free'],
                                      'writer':['nvidia/nemotron-3.5-super-vl:free']})
    def response(*args,**kwargs):
        r=services.requests.Response(); r.status_code=200
        r._content=json.dumps({'choices':[{'message':{'content':'# Imported latency analysis\n\n## Abstract\nA bounded analysis of supplied observations.\n\n## 5. Results\nPLACEHOLDER\n\n## References\n'} ,'finish_reason':'stop'}],
                              'usage':{'prompt_tokens':100,'completion_tokens':80}}).encode()
        r._content_consumed=True
        return r
    post=Mock(side_effect=response); monkeypatch.setattr(services.requests,'post',post)
    return post


def test_preparation_keeps_imports_without_execution(tmp_path):
    from core import crew_graph as G
    crew=approved_crew(tmp_path)
    assert not crew.results.get('ran',False)
    assert crew.results_registry['observations'][0]['value']=='0.125'
    nodes=G.nodes_for_kind('research',allow_code=True,research_mode=crew.research_mode)
    assert not {'experiment','analysis'} & {n.name for n in nodes}
    assert 'imported_analysis' in next(n.deps for n in nodes if n.name=='writer')


def test_existing_results_do_not_expand_sources_or_read_unshared_notes(tmp_path, monkeypatch):
    from core import crew_graph as G, crew_tools as T

    crew = approved_crew(tmp_path)
    monkeypatch.setattr(T, "tool_search_papers", lambda *_a, **_kw: pytest.fail("Unexpected source discovery"))
    monkeypatch.setattr(T, "tool_fulltext", lambda *_a, **_kw: pytest.fail("Unexpected full-text fetch"))
    crew.ask = lambda *_a, **_kw: pytest.fail("Supplied references require no discovery model call")
    result = G.node_literature(crew, {})
    assert result["source_policy"] == "approved_existing_materials"
    assert "PRIVATE_CANARY" not in crew.literature
    assert crew.papers == []


@pytest.mark.parametrize("assertion", [
    "No repetition, randomization, blinding, or inferential statistics were applied.",
    "The experiment used no randomization or blinding.",
    "The trials were not randomized.",
    "The trials were randomised and blinded.",
    "Randomization was not performed.",
])
def test_observation_only_reports_cannot_assume_collection_procedures(tmp_path, assertion):
    from core import crew_report_contract
    crew = approved_crew(tmp_path)
    assert any("undocumented" in issue for issue in crew_report_contract.issues(crew, assertion))
    crew.provider_view["materials"] = [{"role": "experiment_log", "content": assertion}]
    assert not crew_report_contract.issues(crew, assertion)


def test_procedure_check_allows_uncertainty_and_recommendations(tmp_path):
    from core import crew_report_contract
    crew = approved_crew(tmp_path)
    for text in (
        "No randomization or blinding was documented.",
        "The records do not establish whether trials were randomized.",
        "Randomization and blinding were not reported.",
        "The supplied trial order is unknown. Future trials should use blinding.",
        "No inferential tests were performed in this report.",
        "Without evidence of randomization the result remains descriptive.",
    ):
        assert not crew_report_contract.issues(crew, text)
    crew.research_mode = "literature_synthesis"
    assert not crew_report_contract.issues(crew, "The trials were randomized.")


def test_imported_results_keep_undocumented_procedures_unknown_at_every_role(tmp_path, offline_transport):
    crew = approved_crew(tmp_path)
    for role in ("manager", "synthesizer", "writer", "reviewer"):
        crew.role_models[role] = ["nvidia/nemotron-3.5-super-vl:free"]
        crew.ask(role, "test", [{"role": "user", "content": "Compare observed latency."}])
        messages = offline_transport.call_args.kwargs["json"]["messages"]
        assert messages[0]["role"] == "system"
        assert "unreported" in messages[0]["content"]
        assert "randomization" in messages[0]["content"]
        assert "PRIVATE_CANARY" not in json.dumps(messages)


def test_existing_results_prompts_do_not_require_recurring_patterns_or_novelty(tmp_path):
    from core import crew_graph as graph
    crew = approved_crew(tmp_path)
    crew.ask = Mock(return_value="Only two reported observations.")
    graph.node_synthesizer(crew, {})
    synthesis = crew.ask.call_args.args[2][0]["content"]
    assert "Recurring Patterns" not in synthesis
    assert "trial" in synthesis
    graph.node_idea(crew, {})
    directions = crew.ask.call_args.args[2][0]["content"]
    assert "why it is new" not in directions
    assert "limitations" in directions


def test_real_writer_prompt_retains_approved_values_without_private_raw(tmp_path,offline_transport):
    from core import crew_graph as G,crew_evidence as E,crew_context as CC,crew_results as M
    crew=approved_crew(tmp_path)
    G.node_imported_analysis(crew,{})
    crew.deep_report=False
    report=crew.stage8_report()
    captured=json.dumps(offline_transport.call_args.kwargs['json'])
    assert '0.125' in captured and 'user_reported' in captured
    assert '[observation:latency-1]' in captured
    assert 'Imported numbers use material IDs' not in captured
    assert 'PRIVATE_CANARY' not in captured and 'idea.md' not in captured
    assert '0.125' in report and not crew.results['ran']
    assert '0.125' in json.dumps(M.packet(crew))
    assert 'PRIVATE_CANARY' not in json.dumps(E.build_sources(crew))
    assert 'PRIVATE_CANARY' not in json.dumps(CC.research_record(crew))


def test_writing_resume_reuses_approved_outline_only_for_its_own_contract(tmp_path, monkeypatch):
    from core import crew_deep as deep, crew_state
    from core.crew import CrewStopped
    crew = approved_crew(tmp_path, task_kind="paper", article_quality=True, section_words=800,
                         article_words=3000, deep_report=True)
    outline = deep._normalize({"title": "A test", "sections": []}, crew)
    calls = []

    def section(crew, outline, piece, *args):
        calls.append(piece["id"])
        if piece["id"] != "gioi_thieu":
            raise CrewStopped("pause")
        return "## 1. Introduction\n\nSaved introduction."

    monkeypatch.setattr(deep, "_section", section)
    monkeypatch.setattr(deep, "_outline", lambda crew: outline)
    with pytest.raises(CrewStopped):
        deep.write(crew)
    prior = crew_state.read_json(crew.dir, "context/writing_checkpoint.json")
    assert prior["parts"]["08b_03_part_01.md"]["scope_only"]
    assert calls == ["gioi_thieu", "phuong_phap"]
    crew_state.checkpoint(crew, {}, phase="layers", pending_gates=[])
    crew = crew_state.resume(crew.dir, "offline")
    calls.clear()
    monkeypatch.setattr(deep, "_outline", lambda crew: pytest.fail("outline was already approved"))
    with pytest.raises(CrewStopped):
        deep.write(crew)
    assert calls == ["phuong_phap"]
    assert prior["fingerprint"] == crew_state.read_json(crew.dir, "context/writing_checkpoint.json")["fingerprint"]
    crew.manuscript_contract = {**crew.manuscript_contract, "figures": {"new": {}}}

    def new_outline(crew):
        raise CrewStopped("new outline")

    monkeypatch.setattr(deep, "_outline", new_outline)
    with pytest.raises(CrewStopped, match="new outline"):
        deep.write(crew)


def test_empty_literature_scope_only_applies_to_approved_paper_without_publications(tmp_path):
    from core import crew_deep, crew_article, crew_claims
    crew = approved_crew(tmp_path)
    crew.task_kind = "paper"
    section = {"id": "tai_lieu", "title": "2. Literature Overview"}
    scope = crew_deep._literature_scope(crew, section)
    assert "No published studies" in scope
    assert not crew_article.section_issues(scope, section["title"], "paper")
    assert not crew_claims.required_candidates(scope, "paper")
    assert not crew_deep._literature_scope(crew, {"id": "phuong_phap"})
    crew.papers = [{"title": "A registered study"}]
    assert not crew_deep._literature_scope(crew, section)
    crew.papers = []
    crew.task_kind = "survey"
    assert not crew_deep._literature_scope(crew, section)


def test_observation_only_outline_constrains_support_and_retains_validation(tmp_path, monkeypatch):
    from core import crew_deep, crew_manuscript
    crew = approved_crew(tmp_path)
    crew.task_kind = "paper"
    crew.article_quality = True
    titles = [title for title, _ in crew_deep._sections(crew)]
    entry = {"id": "c1", "type": "empirical", "statement": "Reported latency.",
             "observation_ids": ["latency-1"], "source_ids": [], "limitations": ["Single trial."]}
    plan = {"title": "Reported latency", "thesis": "A bounded measurement.",
            "sections": [{"title": title, "goal": "Describe the scope."} for title in titles],
            "contributions": [entry]}

    def ask(role, stage, messages, **options):
        system = messages[0]["content"]
        assert options["effort_override"] == "none" and "published_synthesis" not in system
        assert "latency-1" in system and '"limitations": [' in system
        assert "PRIVATE_CANARY" not in json.dumps(messages)
        validate = options["response_validator"]
        for bad in ([], [{**entry, "limitations": []}], [{**entry, "observation_ids": ["unknown"]}],
                    [{**entry, "type": "published_synthesis"}]):
            with pytest.raises(ValueError):
                validate(json.dumps({**plan, "contributions": bad}))
        with pytest.raises(ValueError, match="no papers"):
            validate(json.dumps({**plan, "sections": [{"title": titles[0], "cites": [1]}]}))
        validate(json.dumps(plan))
        return json.dumps(plan)

    monkeypatch.setattr(crew, "ask", ask)
    outline = crew_deep._outline(crew)
    assert crew_manuscript.bind_project_outline(crew, outline)["selected_ids"] == ["latency-1"]


def test_excerpts_use_only_approved_observation_markers(tmp_path):
    from core import crew_results, manuscript_contract

    crew = approved_crew(tmp_path)
    packet = crew_results.packet(crew)
    assert packet["observation_markers"] == {"latency-1": "[observation:latency-1]"}
    assert packet["trial_markers"] == ["[trial:0]"]
    marker = packet["observation_markers"]["latency-1"]
    contract = {"selected_ids": ["latency-1"], "tables": {}, "figures": {}}
    findings = manuscript_contract.check_numeric_bindings(
        f"The reported latency was 0.125 s {marker}.", crew.results_registry, contract)
    assert findings["checked"] == 1 and not findings["unresolved"]
    changed = manuscript_contract.check_numeric_bindings(
        f"The reported latency was 0.124 s {marker}.", crew.results_registry, contract)
    assert not changed["passed"]


def test_paper_retains_discussion_across_table_binding_and_revision(tmp_path):
    from core import crew_graph, manuscript_contract as contract

    crew = approved_crew(tmp_path)
    crew.task_kind = "paper"
    crew_graph.node_imported_analysis(crew, {})
    discussion = "The supplied latency was 0.125 s [observation:latency-1]."
    caveat = "A single trial cannot establish a distribution."
    draft = ("# Latency\n\n## 4. Results and Discussion\n\n" + discussion
             + "\n\n| Bad | Table |\n|---|---|\n| latency | 999 |\n\n"
             + caveat + "\n\n## References\n")
    first = crew._finalize_report(draft)
    second = crew._finalize_report(first)
    for report in (first, second):
        assert report.count(discussion) == 1 and report.count(caveat) == 1
        assert "999" not in contract.TABLE_BLOCK.sub("", report)
        assert report.count("<!-- labs-table:results:start") == 1
        assert report.count("> Imported results:") == 1
        assert contract.check_numeric_bindings(report, crew.results_registry, crew.manuscript_contract)["passed"]


def test_declined_revision_preserves_numeric_findings_for_the_retained_report(tmp_path):
    from core import crew_graph, crew_protocol, crew_refinement, crew_state
    from core.crew import CrewError
    crew = approved_crew(tmp_path)
    crew.task_kind = "paper"
    crew_graph.node_imported_analysis(crew, {})
    source = "# Latency\n\n## 4. Results and Discussion\n\nThe trial took 0.125 s [observation:latency-1].\n\n## References\n"
    original = crew._finalize_report(source)
    findings = "research/numeric_findings.json"
    initial = crew_state.read_json(crew.dir, findings)
    assert initial["report_sha256"] == crew_protocol.digest(original)
    with pytest.raises(CrewError, match="unbound numeric"):
        crew._finalize_report(source.replace("0.125", "0.999"))
    assert crew_state.read_json(crew.dir, findings) == initial
    assert crew.report == original

    context = {"verdict": "Revise", "review": {"must_fix": ["Clarify scope"]}}
    crew_refinement.capture(crew, context)
    candidate = crew._finalize_report(source.replace("The trial", "The recorded trial"))
    context["review"]["must_fix"].append("More unresolved issues")
    assert crew_refinement.select(crew, context)
    assert crew.report == original and crew_state.read_json(crew.dir, findings) == initial
    archived = f"context/refinement/rejected/{crew_protocol.digest(candidate)}/{findings}"
    assert crew_state.read_json(crew.dir, archived)["report_sha256"] == crew_protocol.digest(candidate)


@pytest.mark.parametrize("failure", ["missing", "wrong_report", "wrong_registry"])
def test_imported_readiness_rejects_missing_or_stale_numeric_findings(tmp_path, failure):
    from core import crew_graph, crew_protocol, crew_state
    crew = approved_crew(tmp_path)
    crew.task_kind = "paper"
    crew_graph.node_imported_analysis(crew, {})
    crew._finalize_report("# Latency\n\n## 4. Results and Discussion\n\nOnly supplied values.\n\n## References\n")
    name = "research/numeric_findings.json"
    data = crew_state.read_json(crew.dir, name)
    if failure == "missing":
        (crew.dir / name).unlink()
    else:
        key = "report_sha256" if failure == "wrong_report" else "registry_sha256"
        data.update(passed=True, unresolved=0)
        data[key] = "0" * 64
        crew._write(name, json.dumps(data))
    result = crew_protocol.readiness(crew, {"verdict": "Accept"}, {"passed": True})
    assert result["state"] == "needs_review"
    assert any("Numeric" in reason for reason in result["reasons"])


def test_existing_results_manager_normalizes_structured_plan_fields(tmp_path):
    from core import crew_graph as graph
    crew = approved_crew(tmp_path, task_kind="paper")
    plan = {"title": "Latency", "experiment_spec": {}, "subquestions": "Which method?",
            "data_needs": {"source": "observations"}, "constraints": {"replication": False}}
    crew.ask = Mock(return_value=json.dumps(plan))
    result = graph.node_manager(crew, {})
    assert result["roadmap"]["subquestions"] == ["Which method?"]
    assert result["roadmap"]["data_needs"] == ["source: observations"]
    assert result["roadmap"]["constraints"] == ["replication: false"]
    assert json.loads((crew.dir / "roadmap.json").read_text(encoding="utf8")) == result["roadmap"]
    assert crew.ask.call_count == 1


def test_restored_plan_gate_preserves_structured_receipt_and_approval_subject(tmp_path):
    from core import crew_graph as graph, crew_protocol
    crew = approved_crew(tmp_path, task_kind="paper")
    plan = {"title": "Latency", "subquestions": ["When?"], "experiment_spec": {},
            "constraints": {"scope": "Local only", "limits": {"runs": 1}}}
    context = {"node_receipts": {"manager": {"output": {"roadmap": plan}}}}
    before = crew_protocol.digest(context)
    subject = crew_protocol.digest(graph._gate_subject(crew, "research_plan", context))
    payload = graph._gate_payload(crew, "research_plan", context)
    assert "Constraint: scope: Local only" in payload["items"]
    assert 'Constraint: limits: {"runs": 1}' in payload["items"]
    assert payload["subject_sha256"] == subject
    assert crew_protocol.digest(context) == before


def test_single_duration_abstract_is_validated_as_the_final_paragraph(tmp_path):
    from core import crew_context, crew_deep, crew_graph, crew_results
    crew = approved_crew(tmp_path, task_kind="paper")
    crew_graph.node_imported_analysis(crew, {})
    crew._deep_record = crew_context.research_record(crew)
    token = "{{measurement:latency-1}}"
    draft = """## Abstract
The question is whether a reported latency can inform a choice between implementations. A decision about response time requires evidence about the workload for which the choice is being made.

This analysis examines the supplied record as a description of the reported trial. It distinguishes what the record shows about that trial from what a controlled comparison would need to establish.

The user reported a latency of {{measurement:latency-1}}. This duration describes the particular observation and provides a reference point for interpreting future measurements under the same conditions.

An isolated observation cannot show how much latency varies across repeated trials, even for the same implementation and workload. Comparing implementations would also require observations for an alternative measured under comparable conditions.

A follow-up could repeat the workload for each implementation while keeping the operating conditions fixed. Reporting the distribution of the measured durations would help readers assess whether any observed difference persists across repetitions."""
    slots = crew_results.duration_slots(crew_results.packet(crew), "Abstract")
    expected = draft.replace("\n\n", " ").replace("## Abstract\n", "## Abstract\n\n").replace(token, slots[token])

    def answer(role, stage, messages, response_validator, **kwargs):
        assert "six keys" in messages[-1]["content"]
        assert "array of two or three strings" in kwargs["validation_feedback"]
        with pytest.raises(ValueError, match=r"Abstract has 230 words.*Keep .* together"):
            response_validator("## Abstract\n" + "duration " * 230)
        for invalid in (draft.replace("An isolated", "Limits: An isolated"), draft + "\n## Extra",
                        draft.replace(token, "unknown"), draft + " [observation:latency-1]",
                        draft.replace(token, token + " and " + token),
                        expected.replace(slots[token], "9" + slots[token])):
            with pytest.raises(ValueError):
                response_validator(invalid)
        with pytest.raises(ValueError, match="150"):
            response_validator("## Abstract\n" + draft.splitlines()[5])
        response_validator(expected)
        response_validator(draft)
        response_validator(json.dumps(fields))
        with pytest.raises(ValueError, match="editorial instructions"):
            response_validator(json.dumps(dict(fields, approach="The citation is inserted below.")))
        with pytest.raises(ValueError, match="editorial instructions"):
            response_validator(expected + " Append the measurement citation here.")
        with pytest.raises(ValueError, match="repeat abstract sentences"):
            response_validator(json.dumps(dict(fields, approach=["An observation.", "An observation."])))
        with pytest.raises(ValueError, match="Add about .* across approach and limitations"):
            response_validator(json.dumps(dict(fields, limitations="Comparisons remain uncertain.")))
        with pytest.raises(ValueError, match="Cut about"):
            response_validator(json.dumps(dict(fields, approach="Additional detail. " * 80)))
        for bad in (dict(fields, approach="The latency was 8 s."), dict(fields, extra="Extra."),
                    dict(fields, approach=["Incomplete."]), dict(fields, question=["Claim.", "8 ms."]),
                    dict(fields, question=fields["approach"]), dict(fields, limitations=None)):
            with pytest.raises(ValueError):
                response_validator(json.dumps(bad))
        with pytest.raises(ValueError):
            response_validator('{"question":"Extra.",' + json.dumps(fields)[1:])
        first, second = fields["approach"].split(". ", 1)
        response_validator(json.dumps(dict(fields, approach=[first + ".", second, "Its scope is descriptive."])))
        return json.dumps(dict(fields, approach=[first + ".", second]))

    question, approach, finding, limits, proposal = draft.split("\n", 1)[1].split("\n\n")
    question, motivation = question.split(". ", 1)
    fields = {"limitations": limits, "follow_up": proposal, "approach": approach,
              "question": question + ".", "motivation": motivation,
              "interpretation": finding.split(". ", 1)[1]}
    crew.ask = answer
    section = {"title": "Abstract", "goal": "Describe the trial", "words": 180, "id": "abstract"}
    result = crew_deep._section(crew, {"thesis": "Latency"}, section)
    assert result.strip() == expected.replace("a latency of", "a duration of")


def test_revision_renders_approved_measurements_and_preserves_table(tmp_path):
    from core import crew_graph, crew_revision, manuscript_contract, crew_results
    crew = approved_crew(tmp_path, task_kind="paper", pair=True)
    crew_graph.node_imported_analysis(crew, {})
    original = crew._finalize_report(
        "# Latency\n\n## 4. Results and Discussion\n\nInterpret the values.\n\n## References\n")
    block = manuscript_contract.TABLE_BLOCK.search(original).group()
    crew.revision_request = {"section_fixes": [{"section": "ket_qua", "issues": ["Explain the gap."]}]}
    response = ("## 4. Results and Discussion\n\nThe reported latency was {{measurement:latency-1}} "
                "[observation:latency-1] for the baseline and {{measurement:latency-2}} for the candidate. "
                "These observations describe individual trials. With no independent repetitions supplied, "
                "the magnitude of the gap cannot establish reproducibility or general performance across "
                "different operating conditions.\n\n{{difference}}")

    def answer(role, stage, messages, **kwargs):
        assert "{{difference}}" in messages[1]["content"]
        validate = kwargs["response_validator"]
        with pytest.raises(ValueError):
            validate(response.replace("{{difference}}", "{{measurement:unapproved}}"))
        validate(response)
        return response

    crew.ask = answer
    result = crew_revision.revise(crew)["report"]
    assert result.count(block) == 1 and "{{" not in result
    assert result.count(crew_results.packet(crew)["difference_sentence"]) == 1
    assert not manuscript_contract.check_numeric_bindings(result, crew.results_registry,
                                                          crew.manuscript_contract)["unresolved"]


@pytest.mark.parametrize("failure", ["broken_table", "misplaced_marker"])
def test_revision_keeps_table_out_of_editable_prose_and_recovers_broken_cache(tmp_path, failure):
    import hashlib
    from core.crew import CrewError
    from core import crew_graph, crew_revision, manuscript_contract

    crew = approved_crew(tmp_path)
    crew.task_kind = "paper"
    crew_graph.node_imported_analysis(crew, {})
    original = crew._finalize_report(
        "# Latency\n\n## 4. Results and Discussion\n\nInterpret the reported values.\n\n## References\n")
    bound = manuscript_contract.TABLE_BLOCK.search(original).group()
    crew.revision_request = {"section_fixes": [{"section": "ket_qua", "issues": ["Discuss scope."]}]}
    response = ("## 4. Results and Discussion\n\nThe supplied observation describes a single trial "
                "and only supports a statement about that trial. No information on independent "
                "repetition is available in these records. It would be inappropriate to infer a "
                "distribution, a causal effect or the behavior of other systems.")

    misplaced = "The trial used batch size 1 and seed 7 [observation:latency-1]."

    def answer(role, stage, messages, **kwargs):
        editable = messages[1]["content"].split("[REVIEWER FIXES", 1)[0]
        assert "labs-table" not in editable
        assert "Interpret the reported values." in editable
        with pytest.raises(ValueError, match="table"):
            kwargs["response_validator"](response + "\n\n" + bound.splitlines()[0])
        with pytest.raises(ValueError, match="numeric_mismatch"):
            kwargs["response_validator"](response + "\n\n" + misplaced)
        kwargs["response_validator"](response + "\n\nThe value was 0.125 s [observation:latency-1].")
        kwargs["response_validator"](response)
        return response

    crew.ask = Mock(side_effect=answer)
    first = crew_revision.revise(crew)
    assert first["report"].count(bound) == 1
    assert "single trial" in first["report"]
    folder = crew.dir / "context/revisions" / first["fingerprint"]
    checkpoint = folder / "checkpoint.json"
    manifest = json.loads(checkpoint.read_text(encoding="utf8"))
    path = folder / "ket_qua.md"
    broken = (response + "\n" + bound.splitlines()[0] if failure == "broken_table"
              else path.read_text(encoding="utf8") + "\n\n" + misplaced)
    path.write_bytes(broken.encode())
    with pytest.raises(CrewError, match="Saved revised section changed"):
        crew_revision.revise(crew)
    # A legacy run committed these bytes before validating the assembled report.
    manifest["completed"]["ket_qua"]["sha256"] = hashlib.sha256(broken.encode()).hexdigest()
    checkpoint.write_text(json.dumps(manifest), encoding="utf8")
    assert crew_revision.revise(crew)["report"] == first["report"]
    assert crew_revision.revise(crew)["report"] == first["report"]
    assert crew.ask.call_count == 2
    assert (folder / f"rejected-{hashlib.sha256(broken.encode()).hexdigest()}.md").read_bytes() == broken.encode()
    assert crew.report == original


def test_revision_round_binds_feedback_and_reassembled_draft_before_next_send(
        tmp_path, offline_transport, monkeypatch):
    from core import crew_graph as graph, crew_state, crew_research

    crew = approved_crew(tmp_path)
    crew.role_models["reviewer"] = list(crew.role_models.get("writer") or ["nvidia/nemotron-3.5-super-vl:free"])
    calls = []

    def writer(run, ctx):
        calls.append("writer")
        text = run.ask("writer", "test", [{"role": "user", "content": "Report latency."}])
        run.report = text + f"\n\nDraft revision {len(calls)}"
        run._write("08_report.md", run.report)
        return {"report_len": len(run.report)}

    def reviewer(run, ctx):
        calls.append("reviewer")
        run.ask("reviewer", "test", [{"role": "user", "content": run.report}])
        if len(calls) == 2:
            return {"verdict": "Revise", "review": {"must_fix": ["State limitations."]}}
        return {"verdict": "Accept", "review": {}}

    monkeypatch.setattr(graph, "node_writer", writer)
    monkeypatch.setattr(graph, "node_reviewer", reviewer)
    nodes = [graph.Node("writer", "test", "Writer", [], writer),
             graph.Node("reviewer", "test", "Reviewer", ["writer"], reviewer)]
    monkeypatch.setattr(graph, "nodes_for_kind", lambda *args, **kwargs: nodes)
    result = graph.run_graph(crew, max_revise=1)
    assert result["verdict"] == "Accept"
    assert calls == ["writer", "reviewer"] * 2
    assert offline_transport.call_count == 4
    restored = crew_state.resume(crew.dir, "offline", allow_completed=True)
    assert restored.report.endswith("Draft revision 3")
    assert "State limitations." in restored.reviewer_feedback
    crew_research.guard_generated_context(restored)
    restored.revision_request["must_fix"].append("unapproved feedback")
    with pytest.raises(PermissionError):
        crew_research.guard_generated_context(restored)
    restored.revision_request["must_fix"].pop()
    restored.reviewer_feedback += " unapproved edit"
    with pytest.raises(PermissionError):
        crew_research.guard_generated_context(restored)


def test_revocation_before_send_and_unbound_memory_block_http(tmp_path,offline_transport):
    from core import research_sharing as S
    crew=approved_crew(tmp_path)
    crew.analysis='PRIVATE_CANARY_IN_UNBOUND_MEMORY'
    with pytest.raises(PermissionError): crew.ask('writer','test',[{'role':'user','content':'Write analysis'}])
    assert offline_transport.call_count==0
    crew.analysis=''
    path=tmp_path/'research_sharing.json'; store=json.loads(path.read_text())
    path.write_text(json.dumps(S.revoke(store,store['grants'][0]['id'],revoked_at='2026-11-21T01:00:00Z')))
    with pytest.raises(PermissionError): crew.ask('writer','test',[{'role':'user','content':'Write analysis'}])
    assert offline_transport.call_count==0


def test_saved_project_polish_rechecks_derivation_permission(tmp_path, monkeypatch):
    from core import crew_polish, crew_protocol, crew_state, research_sharing, workspace
    crew = approved_crew(tmp_path)
    crew.report = "Saved draft"
    crew._write("08_report.md", crew.report)
    crew_state.checkpoint(crew, {}, phase="complete")
    run = tmp_path / "runs/run-saved"
    run.parent.mkdir(exist_ok=True)
    crew.dir.rename(run)
    monkeypatch.setattr(workspace, "active_base", lambda: tmp_path)
    digest = crew_protocol.digest(crew.report)
    crew_polish.check_saved_draft(run, "openrouter", digest)
    path = tmp_path / "research_sharing.json"
    store = json.loads(path.read_text(encoding="utf8"))
    store = research_sharing.revoke(store, store["grants"][0]["id"], revoked_at="2026-12-24T00:00:00Z")
    path.write_text(json.dumps(store), encoding="utf8")
    with pytest.raises(PermissionError):
        crew_polish.check_saved_draft(run, "openrouter", digest)


def test_without_derivation_grant_generated_analysis_stays_local(tmp_path,offline_transport):
    from core import crew_graph as G
    crew=approved_crew(tmp_path,continuation=False)
    G.node_imported_analysis(crew,{})
    with pytest.raises(PermissionError): crew.ask('writer','test',[{'role':'user','content':'Write analysis'}])
    assert offline_transport.call_count==0


def test_revoke_during_mandatory_retry_blocks_second_dispatch(tmp_path,offline_transport,monkeypatch):
    from core import research_sharing as S,services
    crew=approved_crew(tmp_path)
    def first(*args,**kwargs):
        path=tmp_path/'research_sharing.json'; store=json.loads(path.read_text())
        path.write_text(json.dumps(S.revoke(store,store['grants'][0]['id'],revoked_at='2026-11-21T01:00:00Z')))
        r=services.requests.Response(); r.status_code=400
        r._content=json.dumps({'error':{'message':'Reasoning is mandatory'}}).encode(); r._content_consumed=True
        return r
    monkeypatch.setattr(services,'_NO_DISABLE_REASONING',set())
    offline_transport.side_effect=first
    with pytest.raises(PermissionError):
        crew.ask('writer','test',[{'role':'user','content':'Write analysis'}],max_try=1)
    assert offline_transport.call_count==1
