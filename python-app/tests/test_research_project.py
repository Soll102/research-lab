import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

def test_windows_transient_directory_lock_preserves_frozen_bytes(tmp_path,monkeypatch):
    from core import research_project as P
    from research_fixtures import project_fixture
    project=P.validate_project(project_fixture(tmp_path));original=P.os.rename;calls=[]
    def rename(source,target):
        calls.append((source,target))
        if len(calls)==1:
            error=PermissionError('Synthetic Windows sharing conflict');error.winerror=32;raise error
        return original(source,target)
    monkeypatch.setattr(P.os,'rename',rename)
    inventory=P.freeze_materials(project,tmp_path,tmp_path/'run')
    assert len(calls)==2
    for material in inventory['materials']:assert P.sha((tmp_path/'run'/material['snapshot']).read_bytes())==material['sha256']

def project(path='data/trials.jsonl', **overrides):
    return {'schema': 1, 'project_id': 'example', 'question': 'Compare observations',
            'mode': 'paper_from_existing_results', 'materials': [
                {'id': 'trials', 'role': 'measurements', 'path': path}], **overrides}


@pytest.mark.parametrize('path', ['../private.csv', 'C:/private.csv', 'C:private.csv',
                                  'data/x.csv:stream', '/private.csv', 'a//b', './x.json'])
def test_project_cannot_escape_workspace(tmp_path, path):
    from core.research_project import validate_project, freeze_materials
    with pytest.raises((ValueError, PermissionError)):
        freeze_materials(validate_project(project(path)), tmp_path, tmp_path / 'runs/r1')
    assert not (tmp_path / 'runs').exists()


@pytest.mark.parametrize('field,value', [('schema', True), ('schema', 2), ('project_id', 'BAD'),
    ('mode', 'guessed'), ('question', ''), ('api_key', 'never-persist')])
def test_project_schema_is_allowlisted(field, value):
    from core.research_project import validate_project
    with pytest.raises(ValueError):
        validate_project(project(**{field: value}))


def test_original_bytes_frozen_and_changed_input_not_reused(tmp_path):
    from core.research_project import validate_project, freeze_materials, load_project
    data = b'\xef\xbb\xbf{"observations": []}\r\n'
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data/trials.json').write_bytes(data)
    p = validate_project(project('data/trials.json'))
    (tmp_path / 'research_project.json').write_bytes(b'\xef\xbb\xbf' + json.dumps(p).encode())
    assert load_project(tmp_path) == p
    run = tmp_path / 'runs/r1'
    inv = freeze_materials(p, tmp_path, run)
    assert (run / inv['materials'][0]['snapshot']).read_bytes() == data
    assert freeze_materials(p, tmp_path, run) == inv
    (tmp_path / 'data/trials.json').write_text('{}', encoding='utf8')
    before = (run / inv['materials'][0]['snapshot']).read_bytes()
    with pytest.raises(ValueError):
        freeze_materials(p, tmp_path, run)
    assert (run / inv['materials'][0]['snapshot']).read_bytes() == before


@pytest.mark.parametrize('kind', ['encoding', 'large', 'unsupported', 'duplicate', 'nine', 'format'])
def test_invalid_materials_leave_run_absent(tmp_path, kind):
    from core.research_project import validate_project, freeze_materials
    (tmp_path / 'data').mkdir()
    path = tmp_path / 'data/trials.jsonl'
    path.write_bytes(b'\xff' if kind == 'encoding' else b'{}')
    p = project()
    if kind == 'large': path.write_bytes(b'x' * (2 * 1024 * 1024 + 1))
    if kind == 'unsupported': p['materials'][0]['path'] = 'x.exe'
    if kind == 'duplicate': p['materials'] *= 2
    if kind == 'nine': p['materials'] = [{**p['materials'][0], 'id': f'row-{i}'} for i in range(9)]
    if kind == 'format': p['materials'][0]['format'] = 'csv'
    with pytest.raises((ValueError, PermissionError)):
        freeze_materials(validate_project(p), tmp_path, tmp_path / 'runs/r1')
    assert not (tmp_path / 'runs').exists()


def test_linked_input_is_rejected(tmp_path):
    from core.research_project import validate_project, freeze_materials
    (tmp_path / 'data').mkdir()
    (tmp_path / 'real.jsonl').write_text('{}', encoding='utf8')
    try:
        (tmp_path / 'data/trials.jsonl').symlink_to(tmp_path / 'real.jsonl')
    except OSError:
        pytest.skip('Host does not permit symlink creation')
    with pytest.raises(PermissionError):
        freeze_materials(validate_project(project()), tmp_path, tmp_path / 'runs/r1')


def test_legacy_project_is_optional(tmp_path):
    from core.research_project import load_project
    assert load_project(tmp_path) is None
