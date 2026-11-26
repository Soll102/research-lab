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
