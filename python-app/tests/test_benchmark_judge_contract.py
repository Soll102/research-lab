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
    assert result['total'] == 60 and B.RUBRIC_VERSION == 3


def test_wrong_in_range_source_reference_is_rejected():
    sources = {'a': {'abstract': 'First source.'}, 'b': {'abstract': 'Other source.'}}
    bank = B.evidence_bank('Draft', sources)
    raw = valid()
    raw['findings'][0].update(kind='source_claim', relation='supported', source_id='b', source_ref='S1')
    with pytest.raises(ValueError, match='different source'):
        B.judge_result(json.dumps(raw), 'Draft', sources, bank)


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
