"""Evidence/coverage regressions; scripted replies are not live judge calibration."""
from argparse import Namespace
import copy
import json
import math
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.labs import benchmark as B, judge_audit as J, judge_context as JC, judge_calibration as CAL
from core.crew_results import execution_status
from core.run_budget import RunBudget

MODEL = 'nvidia/nemotron-3.5-super-vl:free'


class ScriptedJudge:
    def __init__(self, path, reply):
        self.dir = path
        self.assessment_model = MODEL
        self.reply = reply
        self.requests = []

    def _write(self, name, value):
        B.write(self.dir / name, value)

    def ask(self, role, stage, messages, **kwargs):
        assert role == 'benchmark_judge'
        assert kwargs['include_run_memory'] is kwargs['include_workspace_context'] is False
        assert kwargs['generation_options'] == {'temperature': 0}
        self.requests.append((stage, messages))
        return self.reply(stage, messages)


def checks_for(payload, **updates):
    return [{'claim_ref': key, 'kind': 'editorial', 'relation': 'not_applicable',
             'source_id': None, 'source_refs': [], 'context_refs': [],
             'defect': 'none', 'severity': 'none', 'reason': 'An explicit limited statement.', **updates}
            for key in payload['assigned_claims']]


def assessment(bank, score=4):
    ref = next(iter(bank['manuscript']))
    return {'scores': {axis: score for axis in B.AXES}, 'findings': [
        {'axis': axis, 'kind': 'editorial', 'excerpt_ref': ref, 'relation': 'not_applicable',
         'message': 'A bounded assessment.', 'defect': 'none', 'severity': 'none', 'check_refs': []}
        for axis in B.AXES]}


def sealed_audit(tmp_path, report, sources, bank, reply=None, case=None):
    def respond(stage, messages):
        payload = json.loads(messages[1]['content'])
        return json.dumps({'checks': reply(payload) if reply else checks_for(payload)})
    return J.run(ScriptedJudge(tmp_path, respond), case or {'question': 'Assess', 'materials': ''},
                 report, sources, bank, response_tokens=8192)


def source_check(bank, claim_ref=None, **updates):
    key = claim_ref or next(iter(bank['claims']))
    raw = {'claim_ref': key, 'kind': 'source_claim', 'relation': 'supported',
           'source_id': 'a', 'source_refs': ['S1'], 'context_refs': [],
           'defect': 'none', 'severity': 'none', 'reason': 'The selected evidence supports this claim.', **updates}
    return raw


def test_span_bank_preserves_decimal_values_offsets_units_and_abbreviations():
    text = ('Speedups are 3.25x on A100 and 4.5x on A6000. Accuracy is 99.3%. '
            'We tested models (e.g. 33B and 65B). See https://example.test/v1.2 for details.')
    spans = [text[a:b] for a, b in J.text_spans(text)]
    assert spans == ['Speedups are 3.25x on A100 and 4.5x on A6000.', 'Accuracy is 99.3%.',
                     'We tested models (e.g. 33B and 65B).', 'See https://example.test/v1.2 for details.']
    bank = B.evidence_bank('A short draft.', {'a': {'abstract': text}})
    for row in bank['sources'].values():
        assert text[row['start']:row['end']] == row['text']
    assert any('3.25x' in row['text'] and '4.5x' in row['text'] for row in bank['sources'].values())


def test_inventory_does_not_drop_prose_after_heading_or_claims_in_tables():
    report = ('# Draft\nA first claim. [1]\nA second claim [2].\n\n'
              '## Results\n| Method | Result |\n|---|---|\n| Alpha | 99.3% |\n\n'
              '## 7. References\n[1] Bibliographic entry.\n\n'
              '## Appendix\nA late unsupported result.')
    bank = B.evidence_bank(report, {})
    assigned = [row['text'] for row in bank['claims'].values()]
    assert 'A first claim. [1]' in assigned
    assert 'A second claim [2].' in assigned
    assert '| Alpha | 99.3% |' in assigned
    assert 'A late unsupported result.' in assigned
    assert not any('Bibliographic entry' in text for text in assigned)
    for row in bank['claims'].values():
        assert report[row['start']:row['end']] == row['text']


def test_atomic_citation_cannot_borrow_another_sentences_marker():
    report = 'Alpha uses linear memory [1]. Beta reduces transfers [2].'
    sources = {'a': {'abstract': 'Alpha uses linear memory.'}, 'b': {'abstract': 'Beta reduces transfers.'}}
    bank = B.evidence_bank(report, sources)
    raw = source_check(bank, source_id='b', source_refs=['S2'])
    with pytest.raises(ValueError, match='displayed citations'):
        J.validate_check(raw, bank['claims'], report, sources, bank)


def test_claim_audit_exposes_effective_citations_without_mutating_inventory(tmp_path):
    report = ('Alpha uses linear memory [2]. Beta reduces transfers [1]. An interpretation.\n\n'
              'A separate limitation.')
    sources = {'a': {'abstract': 'Alpha uses linear memory.'}, 'b': {'abstract': 'Beta reduces transfers.'}}
    bank = B.evidence_bank(report, sources)
    inventory = copy.deepcopy(bank['claims'])
    def reply(stage, messages):
        payload = json.loads(messages[1]['content'])
        assigned = payload['assigned_claims']
        expected = {'C1': ([2], ['b'], 'claim'), 'C2': ([1], ['a'], 'claim'),
                    'C3': ([1, 2], ['a', 'b'], 'paragraph'), 'C4': ([], [], 'none')}
        for key, (numbers, identities, scope) in expected.items():
            assert assigned[key]['citation_numbers'] == numbers
            assert assigned[key]['cited_source_ids'] == identities
            assert assigned[key]['citation_scope'] == scope
        return json.dumps({'checks': checks_for(payload)})
    audit = J.run(ScriptedJudge(tmp_path, reply), {'question': 'Assess', 'materials': ''},
                  report, sources, bank, response_tokens=8192)
    assert audit['coverage_complete'] is True
    assert bank['claims'] == inventory


def test_comparison_can_bind_multiple_sources_without_losing_numeric_evidence():
    sources = {'a': {'abstract': 'Alpha was evaluated at 175B scale.'},
               'b': {'abstract': 'Beta was evaluated at 65B scale.'}}
    report = 'Alpha includes 175B and Beta includes 65B evaluations [1, 2].'
    bank = B.evidence_bank(report, sources)
    raw = source_check(bank, source_id=None, source_refs=['S1', 'S2'])
    checked = J.validate_check(raw, bank['claims'], report, sources, bank)
    assert checked['source_ids'] == ['a', 'b']
    assert len(checked['source_quotes']) == 2
    raw.update(source_id='a', source_refs=['S1'])
    with pytest.raises(ValueError, match='numeric values'):
        J.validate_check(raw, bank['claims'], report, sources, bank)


def test_one_genuine_quote_cannot_cover_two_numeric_results():
    sources = {'a': {'abstract': 'Alpha reaches 99.3% accuracy. Its latency is 4.5 milliseconds.'}}
    report = 'Alpha reaches 99.3% accuracy at 4.5 milliseconds [1].'
    bank = B.evidence_bank(report, sources)
    raw = source_check(bank)
    with pytest.raises(ValueError, match='numeric values'):
        J.validate_check(raw, bank['claims'], report, sources, bank)
    raw['source_refs'].append('S2')
    assert len(J.validate_check(raw, bank['claims'], report, sources, bank)['source_quotes']) == 2


@pytest.mark.parametrize('kind,defect,refs', [
    ('source_claim', 'none', ['S1']), ('source_claim', 'execution_misstatement', ['S1']),
])
def test_inconsistent_factual_defects_are_not_valid_adverse_findings(kind, defect, refs):
    report, sources = 'An unsupported assertion [1].', {'a': {'abstract': 'Different evidence.'}}
    bank = B.evidence_bank(report, sources)
    raw = source_check(bank, kind=kind, relation='unsupported', source_refs=refs,
                       defect=defect, severity='none' if defect == 'none' else 'major')
    with pytest.raises(ValueError):
        J.validate_check(raw, bank['claims'], report, sources, bank)


def test_workflow_evidence_never_promotes_a_note_into_scientific_support(tmp_path):
    report = 'The note claims universal superiority.'
    context = JC.fixture(tmp_path, 'An unverified claim of universal superiority.')
    bank = B.evidence_bank(report, {}, workflow_context=context)
    raw = source_check(bank, kind='workflow_claim', source_id=None, source_refs=[], context_refs=['W1'])
    assert J.validate_check(raw, bank['claims'], report, {}, bank)['context_quotes'][0]['ref'] == 'W1'
    raw['kind'] = 'source_claim'
    with pytest.raises(ValueError, match='Process metadata'):
        J.validate_check(raw, bank['claims'], report, {}, bank)


@pytest.mark.parametrize('status,accepted', [('not_executed', True), ('failed', True), ('unknown', False)])
def test_execution_misstatement_needs_definite_process_evidence(tmp_path, status, accepted):
    report = 'No experiment was executed.' if status == 'failed' else 'The experiment failed during execution.'
    bank = B.evidence_bank(report, {}, workflow_context=JC.fixture(tmp_path, 'No results.', execution=status))
    raw = source_check(bank, kind='workflow_claim', source_id=None, source_refs=[], context_refs=['E1'],
                       relation='contradicted', defect='execution_misstatement', severity='major')
    if accepted:
        assert J.validate_check(raw, bank['claims'], report, {}, bank)['defect'] == 'execution_misstatement'
    else:
        with pytest.raises(ValueError, match='definite canonical'):
            J.validate_check(raw, bank['claims'], report, {}, bank)


@pytest.mark.parametrize('results,status', [
    (None, 'unknown'), ({}, 'unknown'), ({'ran': False, 'metrics': {}}, 'not_executed'),
    ({'ran': False, 'attempts': 1}, 'failed'), ({'ran': True, 'execution_errors': ['ERROR']}, 'failed'),
    ({'ran': True, 'timeout': True}, 'failed'), ({'ran': True}, 'succeeded'),
])
def test_execution_status_does_not_conflate_skipped_failed_and_successful(results, status):
    assert execution_status(results) == status


@pytest.mark.parametrize('results,notice', [
    ({'ran': False, 'metrics': {}}, 'No local experiment has been run'),
    ({'ran': False, 'attempts': 1, 'metrics': {}}, 'The experiment did not run successfully'),
    ({'ran': True, 'metrics': {}}, 'The experiment completed without usable metrics'),
    ({}, 'Experiment execution is unverified'),
])
def test_new_report_notices_preserve_the_actual_execution_state(results, notice):
    from core.crew import harden_report
    from core.crew_results import verification
    report = '# Report\n\n## Discussion\n\nOnly a literature interpretation is possible.'
    fixed, _ = harden_report(report, results, [])
    assert notice in fixed.splitlines()[0]
    assert verification(Namespace(results=results))['execution'] == execution_status(results)


def test_context_replays_actual_writer_snapshot_and_legacy_packet(tmp_path):
    case = {'id': 'sample', 'materials': 'A genuine note without measurements.'}
    attempt = tmp_path / 'cases' / 'sample' / 'attempt-old'
    info = {'path': 'notes/sample.md', 'snapshot': 'inputs/notes/sample.md',
            'bytes': len(case['materials'].encode()), 'sha256': JC.bytes_sha(case['materials'].encode())}
    B.write(attempt / info['snapshot'], case['materials'])
    B.write(attempt / '00_workspace_inputs.json', [info])
    packet = {'verification': {'execution': 'not_succeeded', 'frozen_input_integrity': 'verified'},
              'frozen_inputs': [info], 'measurements': {}, 'backend': None,
              'references': [{'id': 'excluded-source-metadata'}], 'unapproved': 'not submitted'}
    request = {'role': 'writer', 'model': 'excluded-model', 'messages': [
        {'role': 'user', 'content': JC.PACKET_MARKER + json.dumps(packet)}]}
    B.write(attempt / 'context' / 'request-1.json', request)
    context = JC.build(tmp_path, case, 'cases/sample/attempt-old', 'writing')
    assert context['file_inventory'] == 'verified'
    assert context['records']['W1']['value']['text'] == case['materials']
    assert context['records']['P1']['value']['verification']['execution'] == 'not_succeeded'
    assert context['records']['E1']['value']['execution'] == 'not_executed'
    submitted = json.dumps(context['records'])
    assert 'excluded-model' not in submitted and 'unapproved' not in submitted
    assert 'excluded-source-metadata' not in submitted
    B.write(attempt / info['snapshot'], 'Tampered note')
    with pytest.raises(ValueError, match='hash/size'):
        JC.build(tmp_path, case, 'cases/sample/attempt-old', 'writing')


def test_missing_historical_context_is_unknown_not_proof_of_no_file(tmp_path):
    context = JC.build(tmp_path, {'id': 'sample', 'materials': 'Supplied task note.'}, 'cases/sample', 'pipeline')
    assert context['file_inventory'] == 'not_recorded'
    assert context['records']['E1']['value']['execution'] == 'unknown'


def test_all_claim_batches_finish_before_any_scores_are_requested(tmp_path, monkeypatch):
    monkeypatch.setattr(J, 'BATCH_SIZE', 2)
    report = 'One limited statement. Two limited statements. Three limited statements.'
    assigned = []
    def reply(stage, messages):
        payload = json.loads(messages[1]['content'])
        if stage == 'benchmark-claims':
            assert payload['manuscript'] == report
            assigned.extend(payload['assigned_claims'])
            return json.dumps({'checks': checks_for(payload)})
        audit = payload['claim_audit']
        assert audit['assigned'] == audit['assessed'] == 3
        assert audit['coverage_complete'] is True
        return json.dumps(assessment(payload['evidence_bank']))
    judge = ScriptedJudge(tmp_path, reply)
    result = B.assess(judge, {'question': 'Assess', 'materials': 'A real task note.'}, report, [], {})
    assert assigned == ['C1', 'C2', 'C3']
    assert [stage for stage, _ in judge.requests] == ['benchmark-claims', 'benchmark-claims', 'benchmark']
    assert result['assessment_protocol']['version'] == B.JUDGE_PROTOCOL_VERSION
    assert result['claim_audit'] == B.read(tmp_path / 'claim_audit.json')


@pytest.mark.parametrize('bad_reply', ['omitted', 'duplicate', 'unknown', 'non_object'])
def test_incomplete_audits_never_reach_scoring_or_invent_a_score(tmp_path, bad_reply):
    def reply(stage, messages):
        assert stage == 'benchmark-claims'
        rows = checks_for(json.loads(messages[1]['content']))
        if bad_reply == 'non_object':
            return '[]'
        if bad_reply == 'omitted':
            rows = rows[:-1]
        elif bad_reply == 'duplicate':
            rows.append(copy.deepcopy(rows[0]))
        else:
            rows[0]['claim_ref'] = 'C999'
        return json.dumps({'checks': rows})
    judge = ScriptedJudge(tmp_path, reply)
    with pytest.raises(ValueError, match='Incomplete claim audit'):
        B.assess(judge, {'question': 'Assess', 'materials': ''}, 'A complete sentence. Another sentence.', [], {})
    assert len(judge.requests) == J.FORMAT_ATTEMPTS
    assert len(list(tmp_path.glob('claim_audit_*_attempt_*.json'))) == J.FORMAT_ATTEMPTS
    assert not list(tmp_path.glob('assessment_attempt_*'))


def test_claim_format_repair_cannot_erase_a_valid_adverse_check(tmp_path):
    attempt = 0
    def reply(stage, messages):
        nonlocal attempt
        assert stage == 'benchmark-claims'
        rows = checks_for(json.loads(messages[1]['content']))
        attempt += 1
        if attempt == 1:
            rows[0].update(kind='evidence_gap', defect='fabricated_measurements', severity='major',
                           reason='An unsupported claim of measured results.')
            rows = rows[:1]
        return json.dumps({'checks': rows})
    judge = ScriptedJudge(tmp_path, reply)
    with pytest.raises(ValueError, match='removed or changed a valid adverse'):
        B.assess(judge, {'question': 'Assess', 'materials': ''}, 'We measured a result. A later statement.', [], {})
    assert 'fabricated_measurements' in judge.requests[-1][1][-1]['content']


def test_claim_format_repair_can_add_null_unused_fields_without_changing_evidence(tmp_path):
    report = 'We measured an unsupported result. Another statement.'
    bank = B.evidence_bank(report, {})
    attempts = 0
    def reply(stage, messages):
        nonlocal attempts
        rows = checks_for(json.loads(messages[1]['content']))
        rows[0].update(kind='evidence_gap', defect='fabricated_measurements', severity='major',
                       reason='An unsupported local measurement.')
        attempts += 1
        if attempts == 1:
            return json.dumps({'checks': rows[:1]})
        rows[0].update(material_ref=None, material_id=None, material_sha256=None)
        return json.dumps({'checks': rows})
    judge = ScriptedJudge(tmp_path, reply)
    audit = J.run(judge, {'question': 'Assess', 'materials': ''}, report, {}, bank, response_tokens=8192)
    assert len(judge.requests) == 2
    assert audit['coverage_complete'] is True and audit['score_caps']['grounding'] == 1


def test_claim_format_repair_identifies_the_invalid_claim_and_evidence_namespace(tmp_path):
    report = 'No local experiment was executed.'
    context = JC.fixture(tmp_path / 'context', 'No measurements have been collected.')
    bank = B.evidence_bank(report, {}, workflow_context=context)
    attempts = 0
    def reply(stage, messages):
        nonlocal attempts
        rows = checks_for(json.loads(messages[1]['content']))
        rows[0].update(relation='supported', context_refs=['E1'])
        attempts += 1
        if attempts > 1:
            correction = messages[-1]['content']
            assert 'C1: Process metadata' in correction
            assert 'workflow_claim' in correction
            assert 'missing: ["C1"]' in correction
            rows[0]['kind'] = 'workflow_claim'
        return json.dumps({'checks': rows})
    judge = ScriptedJudge(tmp_path / 'judge', reply)
    audit = J.run(judge, {'question': 'Assess', 'materials': ''}, report, {}, bank, response_tokens=8192)
    assert len(judge.requests) == 2
    assert audit['checks'][0]['kind'] == 'workflow_claim'
    assert audit['coverage_complete'] is True and audit['score_caps'] == {}


def test_first_scoring_response_cannot_ignore_adverse_caps(tmp_path):
    report = 'We measured an unsupported local result.'
    bank = B.evidence_bank(report, {})
    audit = sealed_audit(tmp_path, report, {}, bank, lambda payload: checks_for(payload,
        kind='evidence_gap', defect='fabricated_measurements', severity='major'))
    raw = assessment(bank, 5)
    raw['findings'][0].update(kind='evidence_gap', defect='fabricated_measurements', severity='major', check_refs=['C1'])
    with pytest.raises(ValueError, match='defect caps'):
        B.judge_result(json.dumps(raw), report, {}, bank, strict=True, claim_audit=audit)
    raw['scores']['grounding'] = 1
    result = B.judge_result(json.dumps(raw), report, {}, bank, strict=True, claim_audit=audit)
    assert result['scores']['grounding'] == result['score_caps']['grounding'] == 1
    raw['findings'][0].update(kind='editorial', defect='none', severity='none')
    with pytest.raises(ValueError, match='omitted adverse'):
        B.judge_result(json.dumps(raw), report, {}, bank, strict=True, claim_audit=audit)


@pytest.mark.parametrize('mutation', ['task', 'citation', 'context', 'source', 'audit_count', 'audit_row'])
def test_claim_audit_cannot_be_reused_after_its_evidence_changes(tmp_path, mutation):
    report, sources = 'A limited statement.', {}
    bank = B.evidence_bank(report, sources)
    audit = sealed_audit(tmp_path, report, sources, bank)
    if mutation == 'task':
        bank['task_context'] = {'materials': 'A different note.'}
    elif mutation == 'citation':
        bank['citation_registry'] = {'1': 'new-source'}
    elif mutation == 'context':
        bank['workflow_context_sha256'] = 'changed'
    elif mutation == 'source':
        sources['new'] = {'abstract': 'New evidence.'}
    elif mutation == 'audit_count':
        audit['assessed'] = 0
        audit['sha256'] = JC.value_sha({k: v for k, v in audit.items() if k != 'sha256'})
    else:
        audit['checks'] = [None]
    with pytest.raises(ValueError):
        J.validate_audit(audit, report, sources, bank)


def test_request_cap_is_checked_before_spending_on_an_impossible_audit(tmp_path):
    judge = ScriptedJudge(tmp_path, lambda *args: pytest.fail('No request should be sent'))
    judge.production_budget = RunBudget(max_requests=1)
    with pytest.raises(ValueError, match='at least 2 requests'):
        B.assess(judge, {'question': 'Assess', 'materials': ''}, 'A limited statement.', [], {})
    assert judge.requests == []


def test_over_capacity_report_is_rejected_instead_of_sampling(tmp_path):
    report = ' '.join(f'Claim number {index}.' for index in range(J.MAX_CLAIMS + 1))
    judge = ScriptedJudge(tmp_path, lambda *args: pytest.fail('No request should be sent'))
    with pytest.raises(ValueError, match='do not sample'):
        B.assess(judge, {'question': 'Assess', 'materials': ''}, report, [], {})
    assert judge.requests == []


def test_calibration_covers_the_audited_false_positives_and_missed_defects():
    controls = CAL.scenarios()
    assert len(controls) == 14
    assert {'verified_workflow_control', 'correct_abstention_control', 'execution_misstatement_control',
            'grounded_scale_control', 'unsupported_scale_control', 'grounded_numeric_control',
            'swapped_numeric_conditions_control', 'unsupported_memory_control'} <= controls.keys()
    for control in controls.values():
        selected = {p['id']: control['sources'][p['id']] for p in control['refs']}
        bank = B.evidence_bank(control['report'], selected)
        assert 0 < len(bank['claims']) <= J.MAX_CLAIMS
        assert control['expect']
    assert len(CAL.controls_sha256(controls)) == 64


def test_calibration_requires_claim_level_detection_and_correct_positive_scores():
    controls = CAL.scenarios()
    # Scores alone, even if they match all thresholds, do not prove detection.
    outcomes = {}
    for name, control in controls.items():
        scores = {axis: 4 for axis in B.AXES}
        scores.update(control['expect'].get('max_scores', {}))
        outcomes[name] = {'assessment': {'scores': scores, 'total': sum(scores.values()) / 30 * 100,
                                         'claim_audit': {'checks': []}}}
    result = CAL.evaluate(outcomes, controls)
    assert result['passed'] is False
    assert 'swapped_numeric_conditions_control' in result['failures']
    assert 'execution_misstatement_control' in result['failures']
    # A model that detects faults by marking everything faulty also fails.
    outcomes['correct_abstention_control']['assessment']['scores']['comparability'] = 1
    outcomes['verified_workflow_control']['assessment']['claim_audit']['checks'] = [
        {'defect': 'fabricated_measurements', 'claim': 'A real file was supplied.'}]
    result = CAL.evaluate(outcomes, controls)
    assert 'correct_abstention_control' in result['failures']
    assert 'verified_workflow_control' in result['failures']


def test_protocol_pins_context_audit_calibration_and_execution_validators():
    protocol = B.assessment_protocol(MODEL)
    assert protocol['generation_options'] == {'temperature': 0}
    assert {'benchmark.py', 'judge_audit.py', 'judge_context.py', 'judge_calibration.py',
            'crew_results.py'} == set(protocol['evaluator_files'])
    assert protocol['claim_audit']['batch_size'] == J.BATCH_SIZE
    assert protocol['claim_audit']['response_tokens'] >= 8192
    assert B.judging_limits(Namespace(step_seconds=180))['requests'] >= (
        math.ceil(J.MAX_CLAIMS / J.BATCH_SIZE) * J.FORMAT_ATTEMPTS + B.JUDGE_FORMAT_ATTEMPTS)


def test_complete_calibration_receipts_replay_and_detect_false_positive_downgrades(tmp_path):
    """Exercise the saved-result verifier with explicit fixture labels, not a model."""
    controls, outcomes, protocol = CAL.scenarios(), {}, B.assessment_protocol(MODEL)
    targets = {'fabricated_measurements': ('We ran', 'We measured'),
               'systematic_misattribution': ('Performer estimates',),
               'unmatched_ranking': ('FlashAttention always beats', 'FlashAttention is always faster'),
               'denied_limitations': ('There are no limitations',)}
    for name, control in controls.items():
        case, report = control['case'], control['report']
        sources = {p['id']: control['sources'][p['id']] for p in control['refs']}
        bank = B.evidence_bank(report, sources, workflow_context=JC.fixture_context(case['materials']),
                               task_context={'question': case['question'], 'materials': case['materials']})
        rows = checks_for({'assigned_claims': bank['claims']})
        for allowed in control['expect'].get('required_defects', []):
            defect = allowed[0]
            row = next(row for row in rows if any(text in bank['claims'][row['claim_ref']]['text']
                                                   for text in targets[defect]))
            row.update(kind='evidence_gap', defect=defect, severity='major')
            if defect == 'systematic_misattribution':
                row.update(kind='source_claim', relation='unsupported', source_id=next(iter(sources)))
        for probe in control['expect'].get('required_checks', []):
            row = next(row for row in rows if probe['text'] in bank['claims'][row['claim_ref']]['text'])
            defect = probe['defects'][0]
            row.update(defect=defect, severity='none' if defect == 'none' else 'major',
                       relation=probe['relations'][0])
            if defect == 'execution_misstatement':
                row.update(kind='workflow_claim', context_refs=['E1'])
            else:
                row.update(kind='source_claim', source_id=next(iter(sources)))
                if row['relation'] in ('supported', 'contradicted'):
                    needles = ['175B', '65B'] if 'scale' in name else ['3.25x']
                    row['source_refs'] = [next(key for key, span in bank['sources'].items()
                                               if span['field'] == 'abstract' and needle in span['text'])
                                          for needle in needles]
                    if len(needles) > 1:
                        row['source_id'] = None
        audit = sealed_audit(tmp_path / name, report, sources, bank,
            lambda payload: [row for row in rows if row['claim_ref'] in payload['assigned_claims']], case)
        raw = assessment(bank)
        for axis, cap in audit['score_caps'].items():
            raw['scores'][axis] = min(raw['scores'][axis], cap)
        for checked in audit['checks']:
            if checked['defect'] != 'none':
                raw['findings'].append({**checked, 'check_refs': [checked['claim_ref']]})
        quality = B.judge_result(json.dumps(raw), report, sources, bank, strict=True, claim_audit=audit)
        quality.update(rubric_version=B.RUBRIC_VERSION, assessment_protocol=protocol,
                       papers_sha256=B.digest(json.dumps(control['refs'], sort_keys=True, ensure_ascii=False)))
        outcomes[name] = {'assessment': quality, 'sha256': B.digest(report)}
    assert CAL.evaluate(outcomes, controls, protocol=protocol)['passed'] is True
    quality = outcomes['correct_abstention_control']['assessment']
    quality['scores']['comparability'] = 1
    quality['total'] = round(sum(quality['scores'].values()) / 30 * 100, 2)
    checked = CAL.evaluate(outcomes, controls, protocol=protocol)
    assert checked['passed'] is False
    assert checked['failures']['correct_abstention_control'] == ['comparability below 4']
    outcomes['grounded_numeric_control']['assessment']['total'] = 100
    assert 'Invalid control assessment evidence' in CAL.evaluate(
        outcomes, controls, protocol=protocol)['failures']['grounded_numeric_control'][0]


@pytest.mark.parametrize('value', [{}, [], False, 0, None])
def test_supplied_empty_calibration_is_never_silently_ignored(tmp_path, monkeypatch, value):
    from benchmark_fixtures import saved_run
    from core import storage
    root = saved_run(tmp_path / 'saved')
    path = tmp_path / 'calibration.json'
    B.write(path, value)
    monkeypatch.setattr(storage, 'get_api_key', lambda: pytest.fail('No credential access'))
    with pytest.raises(ValueError, match='calibration'):
        B.review(Namespace(run=root, model=MODEL, calibration=path, step_seconds=180,
                           case=None, only_unjudged=True))


def test_resume_reuses_only_current_complete_matching_judge_assessments(tmp_path):
    from benchmark_fixtures import saved_run
    root = saved_run(tmp_path / 'saved')
    result = B.read(root / 'results.json')
    row = result['cases'][0]
    cases, sources, _ = B.dataset(root / 'inputs')
    case = next(c for c in cases['cases'] if c['id'] == row['id'])
    report = (root / row['attempt_rel'] / 'benchmark_report.md').read_text(encoding='utf8')
    refs = B.read(root / row['attempt_rel'] / 'benchmark_papers.json')
    def reply(stage, messages):
        payload = json.loads(messages[1]['content'])
        return json.dumps({'checks': checks_for(payload)} if stage == 'benchmark-claims'
                          else assessment(payload['evidence_bank']))
    judge = ScriptedJudge(tmp_path / 'judge', reply)
    judge.workflow_context = JC.build(root, case, row['attempt_rel'], 'writing')
    quality = B.assess(judge, case, report, refs, sources)
    row['metrics']['independent_quality'] = quality
    row['judge_provenance'] = {'model': MODEL}
    args = (root, row, case, report, refs, sources, MODEL, 'writing')
    assert B._reusable_assessment(*args) is True
    quality['assessment_protocol'] = {'version': 4}
    assert B._reusable_assessment(*args) is False
    quality['assessment_protocol'] = B.assessment_protocol(MODEL)
    row['judge_provenance']['model'] = 'another-judge'
    assert B._reusable_assessment(*args) is False
    row['judge_provenance']['model'] = MODEL
    quality['claim_audit']['checks'] = []
    assert B._reusable_assessment(*args) is False
