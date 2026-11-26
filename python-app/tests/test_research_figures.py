from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from research_fixtures import observation


def fixture():
    from core.research_results import validate_registry,approve_registry
    r=validate_registry([observation(),observation(id='latency-2',run_id='run-2',value='0.2',
       conditions={**observation()['conditions'],'seed':8})])
    a=approve_registry(r,['latency-1','latency-2'],reviewer='Researcher',approved_at='2026-11-21T00:00:00Z',inventory_sha256='f'*64)
    return r,a


def recipe(**kwargs):
    return {'kind':'bar','observation_ids':['latency-1','latency-2'],
            'x_label':'Supplied trial','x_unit':'category','y_label':'Latency','y_unit':'s',**kwargs}


def test_plot_lineage_and_changed_output(tmp_path):
    from core.research_figures import render_plot,validate_figure
    r,a=fixture(); record=render_plot(r,a,recipe(),tmp_path/'plot.png')
    assert record['lineage_status']=='verified_render' and record['collection_validity']=='not_independently_established'
    assert validate_figure(record,r,tmp_path)['valid']
    (tmp_path/'plot.png').write_bytes(b'changed')
    with pytest.raises(ValueError):validate_figure(record,r,tmp_path)


@pytest.mark.parametrize('change',[{'y_unit':'ms'},{'observation_ids':['unapproved']},
    {'error_bars':[0.1,0.2]},{'filter':'value > 0'},{'python':'print(1)'},{'kind':'pie'}])
def test_unsupported_units_ids_and_recipes_fail_without_outputs(tmp_path,change):
    from core.research_figures import render_plot
    r,a=fixture()
    with pytest.raises(ValueError):render_plot(r,a,recipe(**change),tmp_path/'plot.png')
    assert not list(tmp_path.iterdir())


def test_mixed_units_conditions_failed_values_and_changed_registry_are_rejected(tmp_path):
    from core.research_figures import render_plot,validate_figure
    from core.research_results import validate_registry,approve_registry
    r,a=fixture(); record=render_plot(r,a,recipe(),tmp_path/'valid.png')
    changed=validate_registry([observation(value='0.13')])
    with pytest.raises(ValueError):validate_figure(record,changed,tmp_path)
    for row in [observation(id='latency-2',unit='ms'),
                observation(id='latency-2',conditions={**observation()['conditions'],'hardware':'Different CPU'}),
                observation(id='latency-2',value=None,trial_status='failed',reason='timeout')]:
        bad=validate_registry([observation(),row])
        approval=approve_registry(bad,['latency-1','latency-2'],reviewer='Researcher',approved_at='2026-11-21T00:00:00Z',inventory_sha256='f'*64)
        with pytest.raises(ValueError):render_plot(bad,approval,recipe(comparison=True),tmp_path/'bad.png')
    assert not (tmp_path/'bad.png').exists()


def test_supplied_illustration_is_not_data_verified():
    from core.research_figures import register_supplied_figure
    record=register_supplied_figure({'id':'figure-1','role':'figure'},
           {'materials':[{'id':'figure-1','sha256':'image-hash','snapshot':'inputs/figure.png'}]})
    assert record['lineage_status']=='unverified_supplied'


def test_line_plot_x_values_come_from_bound_conditions(tmp_path):
    from core.research_figures import render_plot
    r,a=fixture()
    record=render_plot(r,a,recipe(kind='line',x_field='seed',x_unit='seed'),tmp_path/'line.png')
    assert record['x_values']==['7','8'] and record['y_values']==['0.125','0.2']
    with pytest.raises(ValueError):render_plot(r,a,recipe(),tmp_path/'line.png')
