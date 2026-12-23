import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.research import quality
from core.research_project import canonical, sha


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical(value))


def _attempt(parent, *, content=b'# Draft\n', attempt_id='attempt-1'):
    root = parent / 'case-1' / 'repeat-1' / attempt_id
    engine_root = root / 'engine-run'
    engine_root.mkdir(parents=True)
    document = {'format': 'markdown', 'path': '08_report.md', 'sha256': sha(content)}
    (engine_root / '08_report.md').write_bytes(content)
    engine = {'schema': 1, 'engine': 'labs', 'execution_status': 'complete',
              'document': document, 'source_map': [{'id': 'source-1'}], 'quality': {'manuscript': 'needs_review'}}
    _write_json(engine_root / 'engine_result.json', engine)
    manifest = {'schema': 1, 'case_id': 'case-1', 'family': 'accuracy',
                'repeat_id': 1, 'attempt_id': attempt_id, 'engine': 'labs',
                'variant': 'labs', 'track': 'writing'}
    manifest['sha256'] = sha(manifest)
    _write_json(root / 'manifest.json', manifest)
    row = {**manifest,
           'manifest_sha256': manifest['sha256'],
           'attempt_path': f'case-1/repeat-1/{attempt_id}',
           'execution_status': 'complete', 'completed': True,
           'engine_result': 'engine-run/engine_result.json',
           'independent_quality': None, 'software_fidelity': None}
    _save_row(root, row)
    return root


def _load(path):
    return json.loads(path.read_bytes())


def _save_row(root, row):
    row['sha256'] = sha({k: v for k, v in row.items() if k != 'sha256'})
    _write_json(root / 'row.json', row)


def test_resolve_run_native_and_benchmark_integration(tmp_path, monkeypatch):
    from core.research_documents import compare_source_runs
    from core.research_reviews import append_partial_note

    native_root = tmp_path / 'native-run'
    native_root.mkdir()
    monkeypatch.chdir(tmp_path)
    assert quality.resolve_run('native-run') == native_root

    results = tmp_path / 'results'
    left = _attempt(results, content=b'# Left draft\n', attempt_id='attempt-1')
    right = _attempt(results, content=b'# Right draft\n', attempt_id='attempt-2')
    # A loose draft at the attempt root must never be selected instead.
    (left / '08_report.md').write_bytes(b'Not the generated draft')
    left_run = quality.resolve_run(left.relative_to(tmp_path))
    right_run = quality.resolve_run(right)
    assert left_run == (left / 'engine-run').absolute()
    assert right_run == (right / 'engine-run').absolute()
    assert quality.read_quality(left)['document']['sha256'] == sha(b'# Left draft\n')

    output = tmp_path / 'comparison'
    comparison = compare_source_runs(left_run, right_run, output)
    assert comparison['profile'] == 'descriptive'
    packet = _load(output / 'packet.json')
    mapping = _load(output / 'private/mapping.json')
    assert set(mapping.values()) == {str(left_run), str(right_run)}
    for label, run in mapping.items():
        expected = (Path(run) / '08_report.md').read_bytes()
        assert (output / 'review' / (label + '.review.txt')).read_bytes() == expected
        assert packet['pairs'][0]['documents'][label] == sha(expected)

    event = append_partial_note(tmp_path / 'journal', quality.resolve_run(left), 'case-1',
                                reviewer='Test operator', notes='Needs a source check',
                                decided_at='2026-12-23T00:00:00Z')
    assert event['document_sha256'] == sha(b'# Left draft\n') and event['decision'] is None
    assert _load(tmp_path / 'journal/partial-notes/case-1-000001.json') == event


def _assert_rejected(root):
    with pytest.raises((ValueError, PermissionError)):
        quality.resolve_run(root)
    with pytest.raises((ValueError, PermissionError)):
        quality.finding_target(root, {'source_id': 'source-1'})


def test_moved_attempt_uses_local_engine_not_historical_location(tmp_path):
    results = tmp_path / 'results'
    original = _attempt(results)
    moved = tmp_path / 'renamed-copy'
    original.rename(moved)
    _attempt(results, content=b'Another draft at the original location')
    assert quality.resolve_run(moved) == moved / 'engine-run'
    assert quality.read_quality(moved)['document']['sha256'] == sha(b'# Draft\n')

    # A safe historical relative path need not mirror the current tree layout.
    row = _load(moved / 'row.json')
    _save_row(moved, dict(row, attempt_path='archived/old-copy'))
    assert quality.resolve_run(moved) == moved / 'engine-run'
    _save_row(moved, dict(row, attempt_path='../another-attempt'))
    _assert_rejected(moved)


@pytest.mark.parametrize('completed,has_input', [(False, False), (False, True), (True, True)])
def test_committed_engine_survives_unfinished_grading(tmp_path, completed, has_input):
    root = _attempt(tmp_path)
    row = _load(root / 'row.json')
    row.update(completed=completed, judge_error='InterruptedError', independent_quality=None)
    if has_input:
        digest = sha(b'# Draft\n')
        row['grading_input'] = {'representation': 'markdown', 'document_sha256': digest, 'text_sha256': digest}
    _save_row(root, row)
    assert quality.resolve_run(root) == root / 'engine-run'
    state = quality.read_quality(root)
    assert state['execution_status'] == 'complete' and state['benchmark']['completed'] is completed
    assert state['coverage']['independent_quality'] is None and state['coverage']['judged'] == 0
    assert state['document']['binding'] == 'verified'


def test_unfinished_row_cannot_supply_a_score(tmp_path):
    root = _attempt(tmp_path)
    row = _load(root / 'row.json')
    _save_row(root, dict(row, completed=False, independent_quality={'total': 100}))
    state = quality.read_quality(root)
    assert state['coverage']['independent_quality'] is None and state['coverage']['judged'] == 0
    assert any('Unfinished benchmark row' in error for error in state['errors'])


def test_ungraded_operations_parse_engine_once_each(tmp_path, monkeypatch):
    root = _attempt(tmp_path)
    run = root / 'engine-run'
    reads = []
    read_json = quality.native.read_json

    def count_engine(directory, name):
        if name == 'engine_result.json':
            reads.append(directory)
        return read_json(directory, name)

    monkeypatch.setattr(quality.native, 'read_json', count_engine)
    assert quality.resolve_run(root) == run
    assert reads == [run]
    assert quality.read_quality(root)['document']['binding'] == 'verified'
    assert reads == [run, run]
    target = quality.finding_target(root, {'source_id': 'source-1'})
    assert target['path'] == str(run / 'engine_result.json')
    assert target['location'] == {'json_pointer': '/source_map/0'}
    assert reads == [run, run, run]


@pytest.mark.parametrize('name', ['row.json', 'manifest.json', 'engine-run/engine_result.json'])
@pytest.mark.parametrize('schema', [pytest.param(None, id='missing'), True, '1', 2])
def test_explicit_v1_schema_required_even_with_valid_hashes(tmp_path, name, schema):
    root = _attempt(tmp_path)
    record = _load(root / name)
    if schema is None:
        record.pop('schema')
    else:
        record['schema'] = schema
    # Keep the other bindings correct so a stale envelope can't mask a schema bug.
    if 'sha256' in record:
        record.pop('sha256')
        record['sha256'] = sha(record)
    _write_json(root / name, record)
    if name == 'manifest.json':
        _save_row(root, dict(_load(root / 'row.json'), manifest_sha256=record['sha256']))
    _assert_rejected(root)


@pytest.mark.parametrize('name,key', [('row.json', 'sha256'), ('manifest.json', 'sha256'),
                                      ('row.json', 'manifest_sha256')])
@pytest.mark.parametrize('digest', [pytest.param(None, id='missing'), 'invalid', '0' * 64])
def test_required_hashes(tmp_path, name, key, digest):
    root = _attempt(tmp_path)
    record = _load(root / name)
    if digest is None:
        record.pop(key)
    else:
        record[key] = digest
    if key == 'manifest_sha256':
        _save_row(root, record)
    else:
        _write_json(root / name, record)
    _assert_rejected(root)


def test_optional_engine_hash_is_verified_when_present(tmp_path):
    root = _attempt(tmp_path)
    run = quality.resolve_run(root)  # The engine writer does not require an envelope hash.
    path = run / 'engine_result.json'
    engine = _load(path)
    engine['sha256'] = sha(engine)
    _write_json(path, engine)
    assert quality.resolve_run(root) == run
    _write_json(path, dict(engine, source_map=[]))
    _assert_rejected(root)


@pytest.mark.parametrize('key', ['run_id', 'attempt_id', 'commit_id'])
def test_changed_engine_commit_cannot_use_stale_native_metadata(tmp_path, key):
    root = _attempt(tmp_path)
    run = root / 'engine-run'
    path = run / 'engine_result.json'
    engine = _load(path)
    engine[key] = 'native-1'
    _write_json(path, engine)
    _write_json(run / 'run.json', {'id' if key == 'run_id' else key: 'native-1'})
    assert quality.resolve_run(root) == run
    engine[key] = 'native-2'
    _write_json(path, engine)
    _assert_rejected(root)


def test_replaced_draft_and_engine_still_need_current_grading_input(tmp_path):
    root = _attempt(tmp_path)
    row = _load(root / 'row.json')
    digest = sha(b'# Draft\n')
    row['grading_input'] = {'representation': 'markdown', 'document_sha256': digest, 'text_sha256': digest}
    _save_row(root, row)
    run = quality.resolve_run(root)
    engine = _load(run / 'engine_result.json')
    replacement = b'# Different draft\n'
    (run / '08_report.md').write_bytes(replacement)
    engine['document']['sha256'] = sha(replacement)
    _write_json(run / 'engine_result.json', engine)
    _assert_rejected(root)


def test_matched_pdf_inputs_and_changed_review_pdf(tmp_path):
    import fitz
    from core.research_documents import compare_engine_runs

    runs = []
    for i in (1, 2):
        root = _attempt(tmp_path, attempt_id=f'attempt-{i}')
        run = root / 'engine-run'
        engine = _load(run / 'engine_result.json')
        pdf = run / 'review.pdf'
        with fitz.open() as doc:
            doc.new_page().insert_text((72, 72), f'Synthetic review {i}.')
            doc.save(pdf)
        engine['review_pdf'] = {'path': pdf.name, 'validation': 'fresh_verified', 'sha256': sha(pdf.read_bytes())}
        _write_json(run / 'engine_result.json', engine)
        runs.append(quality.resolve_run(root))

    output = tmp_path / 'pdf-comparison'
    result = compare_engine_runs(*runs, output)
    # Two synthetic labs drafts do not establish matched production conditions.
    assert result['profile'] == 'matched_engine_study' and not result['matched_engine_study_verified']
    mapping = _load(output / 'private/mapping.json')
    assert set(mapping.values()) == set(map(str, runs))
    documents = _load(output / 'packet.json')['pairs'][0]['documents']
    for label, path in mapping.items():
        assert documents[label] == sha((Path(path) / 'review.pdf').read_bytes())
    (runs[0] / 'review.pdf').write_bytes(b'changed PDF bytes')
    _assert_rejected(runs[0].parent)


def test_score_cannot_use_a_changed_engine_between_projection_and_validation(tmp_path, monkeypatch):
    root = _attempt(tmp_path)
    row = _load(root / 'row.json')
    digest = sha(b'# Draft\n')
    row.update(independent_quality={'total': 100},
               grading_input={'representation': 'markdown', 'document_sha256': digest, 'text_sha256': digest})
    _save_row(root, row)
    read = quality.native.read_quality

    def change_after_projection(run, **kwargs):
        out = read(run, **kwargs)
        path = run / 'engine_result.json'
        engine = _load(path)
        engine['document']['path'] = 'replacement.md'
        _write_json(path, engine)
        return out

    monkeypatch.setattr(quality.native, 'read_quality', change_after_projection)
    state = quality.read_quality(root)
    assert state['coverage']['independent_quality'] is None and state['coverage']['judged'] == 0
    assert any('Stale assessed manuscript' in error for error in state['errors'])


def test_interrupted_engine_with_current_draft_remains_unscored(tmp_path):
    root = _attempt(tmp_path)
    run = root / 'engine-run'
    path = run / 'engine_result.json'
    _write_json(path, dict(_load(path), execution_status='interrupted'))
    _save_row(root, dict(_load(root / 'row.json'), completed=False, execution_status='interrupted'))
    assert quality.resolve_run(root) == run
    state = quality.read_quality(root)
    assert state['execution_status'] == 'interrupted' and not state['coverage']['judged']
    _save_row(root, dict(_load(root / 'row.json'), completed=True))
    _assert_rejected(root)


def test_offline_inputs_remain_inspectable_but_not_resolvable(tmp_path):
    root = _attempt(tmp_path)
    row = _load(root / 'row.json')
    row.pop('engine_result')
    _save_row(root, dict(row, completed=False, execution_status='validated'))
    (root / 'inputs-snapshot').mkdir()
    state = quality.read_quality(root)
    assert state['execution_status'] == 'validated' and state['document'] is None
    _assert_rejected(root)  # Even a leftover engine directory is not a committed binding.


@pytest.mark.parametrize('name', ['row.json', 'manifest.json', 'engine-run/engine_result.json', 'engine-run/08_report.md'])
def test_missing_attempt_files_never_fall_back_to_loose_draft(tmp_path, name):
    root = _attempt(tmp_path)
    (root / '08_report.md').write_bytes(b'Loose draft')
    (root / name).unlink()
    _assert_rejected(root)


@pytest.mark.parametrize('change', [{'track': 'pipeline'}, {'repeat_id': True}, {'completed': 1},
                                    {'engine_result': 'engine-run/../engine-run/engine_result.json'}])
def test_rejects_misbound_row(tmp_path, change):
    root = _attempt(tmp_path)
    _save_row(root, {**_load(root / 'row.json'), **change})
    _assert_rejected(root)


@pytest.mark.parametrize('tamper', ['engine_status', 'engine_name', 'document_bytes', 'document_hash',
                                    'document_path', 'readiness'])
def test_rejects_stale_engine_or_manuscript(tmp_path, tamper):
    root = _attempt(tmp_path)
    run = root / 'engine-run'
    engine_path = run / 'engine_result.json'
    engine = _load(engine_path)
    if tamper == 'engine_status':
        engine['execution_status'] = 'failed'
    elif tamper == 'engine_name':
        engine['engine'] = 'paper_orchestra_adapted'
    elif tamper == 'document_hash':
        engine['document'].pop('sha256')
    elif tamper == 'document_path':
        (root / 'other.md').write_bytes(b'# Draft\n')
        engine['document']['path'] = '../other.md'
    elif tamper == 'readiness':
        _write_json(run / 'readiness.json',
                    {'schema': 1, 'state': 'reviewed_draft', 'report_sha256': '0' * 64})
    else:
        (run / '08_report.md').write_bytes(b'# Changed draft\n')
    _write_json(engine_path, engine)
    _assert_rejected(root)


def _link_directory(link, target):
    if sys.platform == 'win32':
        import _winapi
        # Directory symlinks require privileges; a junction exercises the same
        # check on Windows, including Python 3.11 without Path.is_junction().
        if hasattr(_winapi, 'CreateJunction'):
            _winapi.CreateJunction(str(target), str(link))
            return
    link.symlink_to(target, target_is_directory=True)


def test_resolve_run_rejects_linked_root_and_engine(tmp_path):
    root = _attempt(tmp_path / 'results')
    linked_root = tmp_path / 'linked-root'
    _link_directory(linked_root, root)
    with pytest.raises(PermissionError):
        quality.resolve_run(linked_root)

    engine = root / 'engine-run'
    moved = root / 'real-engine-run'
    engine.rename(moved)
    _link_directory(engine, moved)
    with pytest.raises(PermissionError):
        quality.resolve_run(root)
    with pytest.raises(PermissionError):
        quality.read_quality(root)
