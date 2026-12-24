"""Offline evidence integrity: exact citations, typed local sources and offsets."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew as C, crew_citation_validation as CV, crew_claims as CL
from core import crew_evidence as E, crew_entailment as EN


def source(idx, ref, text, kind='paper_abstract'):
    return {'id': 'id-' + ref, 'source_ref': ref, 'kind': kind, 'paper_idx': idx,
            'text': text, 'sha256': E._hash(text), 'path': 'offline-fixture',
            'provenance': 'user_reported' if idx is None else 'published_source'}


A = source(1, 'P1A', 'The new method achieved 4% failure rate on these benchmark samples.')
B = source(2, 'P2A', 'The new method achieved 4% failure rate on these ordinary samples.')
M = source(None, 'M:ols-mse', 'The recorded held-out OLS MSE was 0.125 cm squared in this supplied run.',
           'imported_observation')
OTHER = source(None, 'M:other-mse', 'Another run measured the exact same 0.125 cm squared.',
               'imported_observation')
TRIAL = source(None, 'TRIAL:0', 'Only one trial is present in the supplied measurement receipt.',
               'imported_trial_context')
PAPERS = [{'title': 'First primary source'}, {'title': 'Second primary source'}]


def document(claim, heading='Decision in brief'):
    return '# Readable title\n\n## ' + heading + '\n\n' + claim + '\n'


def checked(claim, quotes, sources, *, heading='Decision in brief'):
    doc = document(claim, heading)
    c, = E.document_candidates(doc, 'survey')
    refs = [json.loads(E.quote_prompt([q], claim))[0]['quote_ref'] for q in quotes]
    row, = E.normalize_checks([{'claim_ref': c['claim_ref'], 'quote_refs': refs, 'verdict': 'supported'}],
                              sources, doc, kind='survey')
    return row


@pytest.mark.parametrize('marker,expected', [
    ('[1]', {1}), ('[1, 2]', {1,2}), ('[1\u20132]', {1,2}), ('[1; 2]', {1,2}),
    ('[1, Table 1]', {1}), ('[1, Table 1; 2, Section 4.2 and Figure 2]', {1,2}),
    ('[1, Sections 2 and 4.2; 2, Section 3]', {1,2}), ('[1, \u00a7\u00a72.1-2.2]', {1}),
])
def test_all_live_citation_consumers_share_one_grammar(marker, expected):
    doc = document('The evidence supports a limited conclusion ' + marker + '.', 'Sources of error')
    doc += '\n## References\n\n[3] A bibliography entry is not a citation.\n'
    assert set(C.coverage_gaps(doc, PAPERS)['cited']) == expected
    assert set(CV.validate(doc, PAPERS, 'survey')['cited']) == expected
    assert set(CL.citation_indices(marker)) == expected
    assert not CL.reference_issues(doc, PAPERS, 'survey')


@pytest.mark.parametrize('marker', ['[1, Bogus 1]', '[3, Table 1]', '[1](https://example.org/not-registry)', '[2-1]', '[1, Table 1; 999, Appendix A]'])
def test_malformed_unregistered_or_wrongly_bound_locator_does_not_pass(marker):
    claim = 'The new method achieved a 4% failure rate ' + marker + '.'
    assert checked(claim, [A], [A,B])['verdict'] == 'uncertain'
    assert CV.validate(document(claim), PAPERS, 'survey')['issues']


def test_valid_locator_cannot_take_same_number_from_the_wrong_paper():
    claim = 'The new method achieved a 4% failure rate [1, Table 1].'
    row = checked(claim, [B], [A,B])
    assert row['quote_found'] and not row['citation_matches'] and row['verdict'] == 'uncertain'
    row = checked(claim, [A], [A,B])
    assert row['citation_locators'] == {'1': ['Table 1']} and row['verdict'] == 'supported'
    assert row['quantity_grounding']['semantic_support'] == 'not_determined'


def test_after_period_citation_keeps_correct_sentence_and_source():
    doc = document('The new method measured failure rate. [1, Table 1] The baseline used a comparison. [2].')
    claims = [c for c in E.document_candidates(doc, 'survey') if 'measured' in c['claim'] or 'baseline' in c['claim']]
    claims.sort(key=lambda c: c['start'])
    assert len(claims) == 2
    assert [E._claim_citations(doc, c['claim'], c['start']) for c in claims] == [{1},{2}]


def test_code_and_bibliography_marker_are_not_body_citations():
    report = document('The finding is narrow [1]. In code use `x[98]`.\n\n~~~python\nx = [99]\n~~~')
    report += '\n## References\n\n[7] An unrelated bibliography entry.'
    assert C.coverage_gaps(report, PAPERS)['cited'] == [1]
    assert CV.validate(report, PAPERS,'survey')['cited'] == [1]
    assert not CV.validate(report, PAPERS,'survey')['issues']


@pytest.mark.parametrize('claim,expected', [
    ('Reported on output and provenance [observation:ols-mse].', {'M:ols-mse'}),
    ('Reported on output, provenance and limitations [1] [observation:ols-mse].', {'P1A','M:ols-mse'}),
    ('Supplied adverse trial context exists [trial:0].', {'TRIAL:0'}),
    ('Unspecified evidence contains this statement.', {'P1A','P2A'}),
    ('There are no available measurements [observation:unapproved].', set()),
])
def test_quote_retrieval_scopes_local_observation_trial_and_mixed_claims(claim, expected):
    doc = document(claim)
    c, = E.document_candidates(doc,'survey')
    _, quotes, allowed = E.claim_quote_bank([A,B,M,OTHER,TRIAL], [c], doc)
    assert {q['source_ref'] for q in quotes} == expected
    assert set(allowed[c['claim_ref']]) == {q['quote_ref'] for q in quotes}


@pytest.mark.parametrize("reported", ["0.125 s", "0.125 seconds", "125 ms"])
def test_approved_json_measurement_keeps_its_unit_and_exact_source_offsets(reported):
    from research_fixtures import observation
    record = observation(origin="user_reported")
    quote = json.dumps(record, ensure_ascii=False)
    local = source(None, "M:latency-1", quote, "imported_observation")
    claim = f"The user-reported baseline latency was {reported} [observation:latency-1]."
    result = checked(claim, [local], [local])
    assert result["verdict"] == "supported" and result["provenance"] == "user_reported"
    binding, = result["quantity_grounding"]["quantities"][0]["evidence"]
    assert binding["text"] == quote[binding["start"]:binding["end"]]
    assert "0.125" in binding["text"] and "unit" in binding["text"]
    assert binding["source_sha256"] == E._hash(quote)
    assert EN.support_issue(claim, [(1, quote)])  # Arbitrary JSON in a paper has no typed authority.


@pytest.mark.parametrize("changes", [
    {"id": "another-trial"}, {"trial_status": "failed"}, {"origin": "unknown"},
    {"value": "0.500", "reason": "0.125 s"}, {"unit": "ms"}, {"metric": "duration"},
])
def test_mismatched_json_measurement_cannot_support_a_latency_claim(changes):
    from research_fixtures import observation
    record = {**observation(origin="user_reported"), **changes}
    local = source(None, "M:latency-1", json.dumps(record), "imported_observation")
    claim = "The user-reported baseline latency was 0.125 s [observation:latency-1]."
    assert checked(claim, [local], [local])["verdict"] == "uncertain"


def test_local_difference_is_calculation_only_and_cannot_borrow_a_missing_operand():
    from research_fixtures import observation
    from core.research_results import difference_sentence
    rows = [observation(origin="user_reported"),
            observation(origin="user_reported", id="latency-2", run_id="run-2", value="0.100")]
    local = [source(None, "M:" + row["id"], json.dumps(row), "imported_observation") for row in rows]
    claim = difference_sentence(rows)
    result = checked(claim, local, local)
    assert result["verdict"] == "supported"
    quantities = result["quantity_grounding"]["quantities"]
    assert len(quantities) == 3 and quantities[-1]["status"] == "calculation_only"
    assert not quantities[-1]["evidence"]
    assert result["quantity_grounding"]["semantic_support"] == "not_determined"
    assert checked(claim, local[:1], local)["verdict"] == "uncertain"
    for changed in (claim.replace("0.025", "0.125"), claim.replace("0.025", "0.026"),
                    claim.replace("0.025 s", "0.025 ms"), claim.replace("0.100 s", "0.100 ms")):
        assert checked(changed, local, local)["verdict"] == "uncertain"


def test_partial_quote_from_an_observation_note_cannot_donate_its_value():
    from research_fixtures import observation
    note = "A prior run had latency of 0.125 s in the comparison."
    quote = json.dumps(observation(origin="user_reported", value="0.500", reason=note))
    local = source(None, "M:latency-1", quote, "imported_observation")
    doc = document("The user-reported baseline latency was 0.125 s [observation:latency-1].")
    claim, = E.document_candidates(doc, "survey")
    result, = E.normalize_checks([{"claim_ref": claim["claim_ref"], "verdict": "supported",
                                   "source_ref": "M:latency-1", "quote": note}],
                                 [local], doc, kind="survey")
    assert result["grounded"] and result["quote"] == note
    assert result["verdict"] == "uncertain"


def test_local_anchor_parsing_does_not_allow_same_value_or_paper_substitution():
    claim = 'Local measured MSE was 0.125 cm squared [observation:ols-mse].'
    row = checked(claim, [M], [A,M,OTHER,TRIAL], heading='Results')
    assert row['grounded'] and row['quote_found'] and row['verdict'] == 'supported'
    for q in (A,OTHER,TRIAL):
        row = checked(claim,[q],[A,M,OTHER,TRIAL],heading='Results')
        assert not row['grounded'] and row['verdict'] == 'uncertain'
    assert checked(claim + ' [1]', [A,M], [A,M])['grounded']
    assert not checked(claim + ' [1]', [M], [A,M])['grounded']
    assert checked('Only one trial is present in the supplied measurement receipt [trial:0].',
                   [TRIAL], [TRIAL])['grounded']
    assert not checked('Only one trial is present in the supplied measurement receipt.',
                       [TRIAL], [TRIAL])['grounded']


def test_multipaper_ledger_can_round_trip_with_exact_child_scope():
    claim = 'These studies measured outcomes in their own settings [1, Table 1; 2, Section 3].'
    row = checked(claim, [A,B], [A,B])
    report = document(claim)
    assert row['verdict'] == 'supported'
    rebuilt, = E.build_ledger([A,B], [row], report)['claims']
    assert rebuilt['verdict'] == 'supported'
    assert rebuilt['evidence'] == row['evidence']
    assert rebuilt['claim_span'] == row['claim_span']
    assert rebuilt['citation_locators'] == {'1': ['Table 1'], '2': ['Section 3']}


def test_repeated_claims_notes_and_quotes_keep_assigned_offsets(monkeypatch):
    sentence = 'The new method achieved a reduction in the supplied results.'
    q = source(1, 'P1A', sentence + ' ' + sentence)
    doc = document(sentence+' [1]\n\n'+sentence+' [1]')
    candidates = E.document_candidates(doc, 'survey')
    exact = len(sentence) + 1
    quotes = f'P1A:{exact}:{len(q["text"])}'
    checks = [{'claim_ref': c['claim_ref'], 'quote_refs': [quotes], 'verdict': 'supported'} for c in candidates]
    monkeypatch.setattr(E, 'ensure', lambda _: {'sources':[q]})
    result = E.audit(SimpleNamespace(task_kind='survey'), checks, doc, assigned=candidates, persist=False)
    assert result['coverage_complete']
    assert [r['claim_span']['start'] for r in result['claims']] == [c['start'] for c in candidates]
    assert {r['quote_span']['start'] for r in result['claims']} == {exact}
    assert all(r['verdict'] == 'supported' for r in result['claims'])


@pytest.mark.parametrize('claim,quote,ok', [
    ('The new method had a 4% decrease in latency in 2026.',
     'The new method had a 4% increase in latency in 2026.', False),
    ('The new method latency decreased by 4%.',
     'The new method latency increased by 4%.', False),
    ('The new method had a 4% reduction in latency.',
     'The new method latency decreased by 4%.', True),
    ('The reported absolute error was 9-19%.',
     'The experiment has 9%-19% absolute error.', True),
    ('The accuracy improved by 9-19 percentage points.',
     'The study achieved 9%-19% absolute improvement in accuracy.', True),
])
def test_restricted_explicit_direction_and_range_unit_checks(claim, quote, ok):
    result = EN.support_assessment(claim, [(1,quote)])
    assert bool(result['issue']) is not ok
    assert result['quantity_grounding']['semantic_support'] == 'not_determined'


def test_excerpt_provenance_receipt_keeps_scope_and_invalidates_mismatched_text():
    body = 'This is a text excerpt, not a complete paper.'
    receipt = {'text_scope':'retrieved_excerpt','source_url':'https://example.org/source-v1',
               'retrieved_at':'2026-12-20T01:12:00+00:00','binding':'provider_document_url',
               'text_sha256':hashlib.sha256(body.encode()).hexdigest()}
    crew = SimpleNamespace(papers=[{'title':'Paper','extended':body,'extended_provenance':receipt}])
    snapshot, = E.build_sources(crew)
    assert snapshot['kind'] == 'paper_fulltext' and snapshot['text_scope'] == 'retrieved_excerpt'
    assert snapshot['citation_metadata']['text_provenance'] == receipt
    assert json.loads(E.quote_prompt([snapshot],'excerpt'))[0]['text_scope'] == 'retrieved_excerpt'
    crew.papers[0]['extended'] = body + ' changed'
    invalid, = E.build_sources(crew)
    assert invalid['text_scope'] == 'provided_excerpt'
    assert not invalid['citation_metadata']['text_provenance']
    assert E.source_digest([snapshot]) != E.source_digest([invalid])


def test_legacy_literal_claim_with_wrong_section_cannot_approve():
    claim = 'The new method achieved a 4% failure rate [1].'
    doc = document(claim) + '\n## Limits and next step\n\nThis paragraph does not report results.'
    row, = E.normalize_checks([{
        'claim':claim,'section':'Limits and next step','quote':A['text'],'paper_idx':1,'verdict':'supported',
    }], [A], doc, kind='survey')
    assert not row['claim_found'] and row['verdict'] == 'uncertain'


def test_saved_public_fixed_metrics_are_locally_addressable_without_new_run(tmp_path, monkeypatch):
    from core import crew_research as CR, research_project as P
    base = Path(__file__).resolve().parents[2] / 'output' / 'fixed-regression-writing-20261220'
    packet = base/'fixed-iris-measurements.json'
    if not packet.is_file():
        pytest.skip('Saved developer fixed-run fixture is not available')
    raw = packet.read_bytes()
    assert P.sha(raw) == '49ed62be206e280108b79c6b99415b48a478aabfa95bd17b5ec0130790a01d26'
    (tmp_path/'measurements.json').write_bytes(raw)
    project = {'schema':1,'project_id':'evidence-fixture','question':'Bind the recorded hold-out MSE.',
               'mode':'paper_from_existing_results','materials':[{'id':'metrics','role':'measurements',
               'path':'measurements.json'}]}
    _, registry = CR.prepare_bundle(project,tmp_path,tmp_path/'job')
    obs = next(r for r in registry['observations'] if r['metric']=='MSE' and 'ordinary' in r['method'])
    # Local QA projection only. No approval record or sending authorization.
    monkeypatch.setattr(CR,'refresh',lambda _:{'observations':[obs],'trial_context':[]})
    actual, = E.build_sources(SimpleNamespace(project_file='fixture-only'))
    claim = (f"{obs['method']} had held-out MSE {obs['value']} {obs['unit']} "
             f"[observation:{obs['id']}].")
    doc = document(claim,'Results')
    c, = E.document_candidates(doc,'survey')
    _, quotes, allowed = E.claim_quote_bank([A,actual],[c],doc)
    quote = next(q for q in quotes if obs['value'] in q['quote'])
    assert all(q['source_ref']==actual['source_ref'] for q in quotes)
    assert quote['quote_ref'] in allowed[c['claim_ref']]
    row, = E.normalize_checks([{'claim_ref':c['claim_ref'],'quote_ref':quote['quote_ref'],
                               'verdict':'supported'}],[A,actual],doc,kind='survey')
    assert row['grounded'] and row['provenance']=='user_reported'
    assert not (tmp_path/'research_approval.json').exists()


@pytest.mark.parametrize('case,sha', [('calibration','1905ab4e'), ('codetests','0939124a')])
def test_saved_locator_only_body_has_real_reference_ids_after_parser_fix(case, sha):
    base = (Path(__file__).resolve().parents[1]/'benchmarks/labs/results/step4-20261220-matched-v1'
            /'raw/labs'/case/'native')
    path = base/'context/explainer/attempt_2.md'
    if not path.is_file():
        pytest.skip('Saved matched benchmark fixture is not available')
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest().startswith(sha)
    report = raw.decode('utf8')
    assert C.coverage_gaps(report,PAPERS)['cited'] == [1,2]
    assert CV.validate(report,PAPERS,'survey')['cited'] == [1,2]


def test_legacy_excerpt_derivative_does_not_change_ledger_identity_on_resume():
    text = 'This excerpt is provided as part of the original frozen inputs.'
    paper = {'title':'Provided','extended':text}
    before = E.build_sources(SimpleNamespace(papers=[paper]))
    normalized = dict(paper, extended_provenance={
        'text_scope':'provided_excerpt','binding':'provided_record','text_sha256':E._hash(text)})
    after = E.build_sources(SimpleNamespace(papers=[normalized]))
    assert before == after
