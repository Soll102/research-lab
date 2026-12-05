import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.labs import benchmark as B


def valid():
    return {'scores': {a: 3 for a in B.AXES}, 'findings': [
        {'axis': a, 'kind': 'editorial', 'excerpt': 'Draft', 'message': 'A limited assessment.'} for a in B.AXES]}


def test_missing_axis_cannot_receive_full_quality_score():
    raw = valid()
    raw['findings'] = raw['findings'][:1]
    with pytest.raises(ValueError, match='axis'):
        B.judge_result(json.dumps(raw), 'Draft', {})


@pytest.mark.parametrize('kind,relation,source,quote', [
    ('material_claim', None, None, None), ('unknown', None, None, None),
    ('editorial', 'supported', None, None), ('evidence_gap', 'supported', None, None),
    ('source_claim', 'supported', None, None), ('source_claim', 'supported', 'a', None),
    ('source_claim', 'supported', 'a', 'Wrong quote'),
])
def test_claim_kinds_cannot_invent_support(kind, relation, source, quote):
    raw = valid()
    raw['findings'][0].update(kind=kind, relation=relation, source_id=source, source_quote=quote)
    with pytest.raises(ValueError):
        B.judge_result(json.dumps(raw), 'Draft', {'a': {'abstract': 'Actual source.'}})


def test_complete_axes_and_literal_source_binding_pass():
    raw = valid()
    raw['findings'][0].update(kind='source_claim', relation='supported', source_id='a', source_quote='Actual source.')
    result = B.judge_result(json.dumps(raw), 'Draft', {'a': {'abstract': 'Actual source.'}})
    assert result['total'] == 60 and B.RUBRIC_VERSION == 4


@pytest.mark.parametrize('value', [None, [], 0, True, 'A prose assessment'])
def test_non_object_json_is_a_repairable_validation_failure(value):
    with pytest.raises(ValueError, match='JSON object'):
        B.judge_result(json.dumps(value), 'Draft', {})


@pytest.mark.parametrize('field,value', [('excerpt_ref', []), ('source_ref', {}), ('material_ref', [])])
def test_malformed_reference_types_cannot_crash_the_format_repair_loop(field, value):
    raw = valid()
    raw['findings'][0][field] = value
    if field == 'material_ref':
        raw['findings'][0]['kind'] = 'material_claim'
    with pytest.raises(ValueError):
        B.judge_result(json.dumps(raw), 'Draft', {}, B.evidence_bank('Draft', {}))


def test_wrong_in_range_source_reference_is_rejected():
    sources = {'a': {'abstract': 'First source.'}, 'b': {'abstract': 'Other source.'}}
    bank = B.evidence_bank('Draft', sources)
    raw = valid()
    raw['findings'][0].update(kind='source_claim', relation='supported', source_id='b', source_ref='S1')
    with pytest.raises(ValueError, match='different source'):
        B.judge_result(json.dumps(raw), 'Draft', sources, bank)


def test_matching_fact_from_uncited_source_does_not_validate_swapped_attribution():
    sources = {'a': {'abstract': 'First method uses linear memory.'},
               'b': {'abstract': 'Second method reduces memory transfers.'}}
    report = 'First method uses linear memory [2].'
    bank = B.evidence_bank(report, sources)
    raw = valid()
    for finding in raw['findings']:
        finding['excerpt'] = report
    raw['findings'][0].update(kind='source_claim', relation='supported', source_id='a', source_ref='S1')
    with pytest.raises(ValueError, match='displayed citations'):
        B.judge_result(json.dumps(raw), report, sources, bank)
    corrected = report.replace('[2]', '[1]')
    bank = B.evidence_bank(corrected, sources)
    for finding in raw['findings']:
        finding['excerpt'] = corrected
    assert B.judge_result(json.dumps(raw), corrected, sources, bank)['scores']['grounding'] == 3


def test_range_citation_cannot_bypass_source_attribution_checks():
    sources = {'a': {'abstract': 'First method uses linear memory.'},
               'b': {'abstract': 'Second method reduces memory transfers.'},
               'c': {'abstract': 'Third method estimates attention.'}}
    report = 'First method uses linear memory [2–3].'
    assert B.citation_indices(report + ' `array[99]`') == {2, 3}
    raw = valid()
    for finding in raw['findings']:
        finding['excerpt'] = report
    raw['findings'][0].update(kind='source_claim', relation='supported', source_id='a', source_ref='S1')
    with pytest.raises(ValueError, match='displayed citations'):
        B.judge_result(json.dumps(raw), report, sources, B.evidence_bank(report, sources))


def test_calibration_has_independently_labeled_controls():
    controls = B.calibration_controls()[3]
    assert {'grounded_control', 'swapped_source_control', 'fabricated_local_control',
            'omitted_limitations_control', 'unmatched_hardware_control'} <= set(controls)
    assert len(set(controls.values())) == len(controls)


@pytest.mark.parametrize('mutation',['none','hash','id','value','source'])
def test_material_findings_bind_approved_measurement_bank(mutation):
    from research_fixtures import observation
    bank=B.evidence_bank('Draft',{},[observation()])
    raw=valid(); material=bank['materials']['M1']
    raw['findings'][0].update(kind='material_claim',relation='supported',material_ref='M1',
                             material_id=material['material_id'],material_sha256=material['sha256'],value='0.125')
    if mutation=='hash':raw['findings'][0]['material_sha256']='0'*64
    if mutation=='id':raw['findings'][0]['material_id']='private-raw'
    if mutation=='value':raw['findings'][0]['value']='0.126'
    if mutation=='source':raw['findings'][0]['source_id']='paper'
    if mutation=='none':
        result=B.judge_result(json.dumps(raw),'Draft',{},bank)
        assert result['findings'][0]['material_quote'] and 'source_quote' not in result['findings'][0]
    else:
        with pytest.raises(ValueError):B.judge_result(json.dumps(raw),'Draft',{},bank)
