import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research_fixtures import observation


def material(path, fmt):
    import hashlib
    return {'id': 'trials', 'format': fmt, 'role': 'measurements',
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'bytes': path.stat().st_size}


@pytest.mark.parametrize('fmt', ['json', 'jsonl'])
def test_decimal_tokens_and_exact_bindings(tmp_path, fmt):
    from core.research_import import import_observations
    p = tmp_path / ('trials.' + fmt)
    row = observation(); row.pop('binding')
    encoded = json.dumps(row).replace('"0.125"', '0.125000000000000001')
    p.write_bytes(('\ufeff' + ('{"observations":[' + encoded + ']}' if fmt == 'json' else '\n' + encoded + '\n')).encode('utf8'))
    r = import_observations(material(p, fmt), p)
    assert r['observations'][0]['value'] == '0.125000000000000001'
    loc = r['observations'][0]['binding']['location']
    assert loc == ({'json_pointer': '/observations/0'} if fmt == 'json' else {'line': 2, 'json_pointer': ''})


def test_csv_requires_explicit_mapping_and_binds_columns(tmp_path):
    from core.research_import import import_observations
    p = tmp_path / 'trials.csv'; p.write_text('trial,latency\nfirst,0.125000000000000001\n', encoding='utf8')
    m = material(p, 'csv')
    assert import_observations(m, p)['issues'][0]['code'] == 'mapping_required'
    mapping = {k: {'literal': v} for k,v in observation().items() if k != 'binding'}
    mapping.update(id={'column':'trial'}, value={'column':'latency'})
    r = import_observations(m, p, mapping)
    assert r['observations'][0]['value'] == '0.125000000000000001'
    assert r['observations'][0]['binding']['location']['columns']['value'] == {'name':'latency', 'index':2}
    assert r['observations'][0]['binding']['location']['row'] == 2
    with pytest.raises(ValueError): import_observations(m, p, {'value': {'expression':'1+1'}})


def test_malformed_jsonl_retains_error_location_and_no_checked_rows(tmp_path):
    from core.research_import import import_observations
    p = tmp_path / 'x.jsonl'; p.write_text('{}\n{"bad":\n', encoding='utf8')
    r = import_observations(material(p, 'jsonl'), p)
    assert not r['observations']
    assert r['issues'][0]['location']['line'] == 2


def test_changed_bytes_cannot_be_imported(tmp_path):
    from core.research_import import import_observations
    p = tmp_path / 'x.json'; p.write_text('{}', encoding='utf8'); m=material(p,'json')
    p.write_text('[]',encoding='utf8')
    with pytest.raises(ValueError, match='integrity'): import_observations(m,p)


def test_infer_csv_mapping_validates_six_row_trials_csv(tmp_path):
    from core.research_import import import_observations, infer_csv_mapping
    from core.research_results import validate_registry

    csv_text = (
        "method,trial,metric,value,unit,trial_status\n"
        "baseline_freeform,1,kappa,0.842,score,succeeded\n"
        "canonical_order,2,kappa,0.855,score,succeeded\n"
        "long_context_4k,3,kappa,0.849,score,succeeded\n"
        "json_rubric_v2,4,kappa,0.871,score,succeeded\n"
        "math_ablation,5,kappa,0.859,score,succeeded\n"
        "pinned_anchor,6,kappa,0.879,score,succeeded\n"
    )
    p = tmp_path / "trials_test.csv"
    p.write_text(csv_text, encoding="utf8")
    mapping = infer_csv_mapping(p.read_bytes(), dataset=p.stem)
    m = material(p, "csv")
    imported = import_observations(m, p, mapping)
    assert not imported["issues"]
    assert len(imported["observations"]) == 6
    reg = validate_registry(imported["observations"])
    assert len(reg["observations"]) == 6
    assert not [i for i in reg["issues"] if i["severity"] == "error"]
    assert [row["value"] for row in reg["observations"]] == ["0.842", "0.855", "0.849", "0.871", "0.859", "0.879"]
