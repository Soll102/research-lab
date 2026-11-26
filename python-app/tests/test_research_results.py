from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research_fixtures import observation


@pytest.mark.parametrize('value', [True, 'NaN', 'Infinity', '', float('inf'), None])
def test_invalid_numeric_values_are_blocked(value):
    from core.research_results import validate_registry
    result = validate_registry([observation(value=value)])
    assert any(i['severity'] == 'error' for i in result['issues'])


@pytest.mark.parametrize('numerator,denominator,value,code', [
    (0, 0, '0', 'undefined_ratio'), (2, 1, '200', 'invalid_counts'),
    (True, 2, '50', 'invalid_counts'), (1, 3, '33.35', 'ratio_mismatch')])
def test_count_ratios(numerator, denominator, value, code):
    from core.research_results import validate_registry
    r = validate_registry([observation(aggregation='count_ratio', numerator=numerator,
                                      denominator=denominator, value=value, unit='percent')])
    assert any(i['code'] == code and i['severity'] == 'error' for i in r['issues'])


def test_precision_adverse_trials_and_duplicate_seeds():
    from core.research_results import validate_registry, render_observations
    r = validate_registry([observation(value='-0.125000000000000001'),
                           observation(id='failed', value=None, trial_status='failed', reason='timeout')])
    assert not any(i['severity'] == 'error' for i in r['issues'])
    assert any(i['code'] == 'duplicate_trial' for i in r['issues'])
    text = render_observations(r, ['latency-1', 'failed'])
    assert '-0.125000000000000001' in text and 'timeout' in text and 'failed' in text
    assert 'user_reported' in text and 'independence' in text


def test_unknown_conditions_and_units_stay_unknown():
    from core.research_results import validate_registry
    r = validate_registry([observation(unit=None, conditions={})])
    assert {'missing_units', 'missing_conditions'} <= {i['code'] for i in r['issues']}
    assert r['observations'][0]['conditions']['hardware'] is None


def test_duplicate_ids_and_limit_are_blocking():
    from core.research_results import validate_registry
    for rows in ([observation(), observation()], [observation(id=f'x-{i}') for i in range(1001)]):
        assert any(i['severity'] == 'error' for i in validate_registry(rows)['issues'])
