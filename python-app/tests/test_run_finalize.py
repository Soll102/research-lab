"""RUN-02: a real worker with a deterministic, offline graph and injected IO faults."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import atomic_io, crew_bench, crew_graph, crew_lessons, run_finalize, services, storage
from core.crew import Crew, CrewError
from core.workers import CrewWorker


@pytest.fixture
def run(tmp_path, monkeypatch):
    folder = tmp_path / 'runs' / 'explicit-output'
    events = []
    monkeypatch.setattr(storage, '_db_path', lambda: tmp_path / 'store.json')

    def offline(*args, **kwargs):
        pytest.fail('Finalization and repair must not call a model or transport')

    monkeypatch.setattr(services.requests, 'post', offline)
    monkeypatch.setattr(services.requests, 'get', offline)
    monkeypatch.setattr(Crew, 'ask', offline)
    monkeypatch.setattr(crew_lessons, 'record_run', lambda *_: events.append('lessons'))

    def graph(crew):
        events.append('graph')
        crew.report = '# Stored draft\n'
        crew._write('08_report.md', crew.report)
        crew.warnings.append('scientific warning')
        crew.production_budget.reserve('observed', 200, 80)
        crew.production_budget.settle('observed', {'usage_complete': True, 'prompt': 83, 'total': 40})
        crew.calls = crew.requests = 1
        crew.tokens_in, crew.tokens_out, crew.tokens = 83, 40, 123
        crew.models_used = {'offline': 1}
        if crew.question == 'failed review':
            raise CrewError('review failed')
        return {}

    monkeypatch.setattr(crew_graph, 'run_graph', graph)
    write = Crew._write

    def observe(crew, name, text):
        events.append(name)
        return write(crew, name, text)

    monkeypatch.setattr(Crew, '_write', observe)

    def start(question='test question', **options):
        worker = CrewWorker(question, 'offline', {}, workspace_base=tmp_path, out_dir=folder,
                            gates_enabled=False, max_requests=4, max_tokens=1000, **options)
        results = []
        worker.done.connect(results.append)
        worker.run()
        result, = results  # exactly one completion, including on failed persistence
        return result

    return start, folder, events


def fail(*args, **kwargs):
    raise OSError('disk full')


def repair(folder, result):
    return run_finalize.repair_index(folder, expected_run_id=result['id'],
                                     expected_commit_id=result['commit_id'])


def assert_observations(result, folder):
    assert result['dir'] == str(folder) and result['has_report']
    assert (folder / '08_report.md').read_bytes() == b'# Stored draft\n'
    assert (result['calls'], result['tokens'], result['models']) == (1, 123, {'offline': 1})
    assert (result['production_usage']['requests'], result['production_usage']['actual_tokens']) == (1, 123)


@pytest.mark.parametrize('question, execution', [('normal', 'complete'), ('failed review', 'error')])
def test_primary_replace_failure_keeps_previous_commit_and_observations(run, monkeypatch, question, execution):
    start, folder, events = run
    prior = start()
    before = (folder / 'run.json').read_bytes()
    store = storage._db_path().read_bytes()
    events.clear()
    replace = atomic_io.os.replace

    def interrupt(src, dst):
        if Path(dst) == folder / 'run.json':
            fail()
        return replace(src, dst)

    monkeypatch.setattr(atomic_io.os, 'replace', interrupt)
    monkeypatch.setattr(storage, 'save_crew_run', lambda *a, **kw: pytest.fail('unexpected index mutation'))
    monkeypatch.setattr(crew_bench, 'measure_run', lambda *a, **kw: pytest.fail('premature diagnostics'))
    result = start(question)
    assert result['status'] == result['persistence_status'] == 'save_failed'
    assert result['save_failed'] and 'disk full' in result['save_error']
    assert result['execution_status'] == execution and not result.get('commit_id')
    if execution == 'error':
        assert result['error'] == 'review failed'
    assert_observations(result, folder)
    assert events.count('graph') == events.count('run.json') == 1
    assert not {'readiness.json', 'run_diagnostics.json', '10_usage.json', 'REPRODUCE.md', 'lessons'} & set(events)
    assert (folder / 'run.json').read_bytes() == before
    assert storage._db_path().read_bytes() == store
    assert storage.get_crew_run(prior['id'])['commit_id'] == prior['commit_id']


@pytest.mark.parametrize('fault, pending', [
    ('run_header.json', 'header'),
    ('readiness.json', 'readiness'), ('measure', 'diagnostics'), ('run_diagnostics.json', 'diagnostics'),
    ('10_usage.json', 'usage_report'), ('REPRODUCE.md', 'reproduce'), ('index', 'index'),
])
def test_secondary_failures_are_independent_and_never_recommit(run, monkeypatch, fault, pending):
    start, folder, events = run
    write = Crew._write

    def interrupt(crew, name, text):
        if name == fault:
            fail()
        return write(crew, name, text)

    monkeypatch.setattr(Crew, '_write', interrupt)
    if fault == 'measure':
        monkeypatch.setattr(crew_bench, 'measure_run', fail)
    if fault == 'index':
        monkeypatch.setattr(storage, 'save_crew_run', fail)
    result = start()
    assert (result['status'], result['execution_status'], result['error']) == ('needs_review', 'complete', '')
    assert result['persistence_status'] == 'committed' and not result['save_failed']
    assert result[pending + '_pending'] and 'disk full' in result[pending + '_error']
    assert result['warnings'] == ['scientific warning', pending + '_pending']
    assert result['index_pending'] is (fault == 'index')
    assert_observations(result, folder)
    assert events.count('run.json') == events.count('graph') == events.count('lessons') == 1
    manifest = json.loads((folder / 'run.json').read_bytes())
    assert manifest['warnings'] == ['scientific warning'] and not manifest['error']
    assert not any(key.endswith('_pending') for key in manifest)
    assert manifest['commit_id'] == result['commit_id'] == run_finalize.commit_id_for(manifest)
    for filename in ('readiness.json', 'run_diagnostics.json', '10_usage.json', 'REPRODUCE.md'):
        if filename == fault or (filename == 'run_diagnostics.json' and fault == 'measure'):
            continue
        assert events.index('run.json') < events.index(filename)
        if filename.endswith('.json'):
            data = json.loads((folder / filename).read_bytes())
            identity = data.get('run', data)
            for key in ('run_id', 'attempt_id', 'commit_id'):
                assert identity[key] == manifest[key]
    row = storage.get_crew_run(result['id'])
    if fault == 'index':
        assert row is None
    else:
        assert row['commit_id'] == manifest['commit_id']
        assert not {'production_usage', 'steps', 'workspace_inputs'} & row.keys()


def test_restart_and_repeat_index_repair_are_metadata_only(run, monkeypatch):
    start, folder, events = run
    with monkeypatch.context() as issue:
        issue.setattr(storage, 'save_crew_run', fail)
        result = start()
    marker = folder / 'run.json'
    original = marker.read_bytes()
    before = list(events)
    monkeypatch.setattr(storage, '_READ_CACHE_PATH', None)
    repair(folder, result)
    assert storage.get_crew_run(result['id'])['commit_id'] == result['commit_id']
    storage.save_crew_run({'id': 'unrelated'})
    store = storage._db_path().read_bytes()
    monkeypatch.setattr(atomic_io.os, 'replace', lambda *_: pytest.fail('Redundant write during repeat repair'))
    assert not repair(folder, result)['index_pending']
    assert storage._db_path().read_bytes() == store
    assert [r['id'] for r in json.loads(store)['crew_runs']] == ['unrelated', result['id']]
    assert marker.read_bytes() == original and events == before


def test_repair_checks_both_ids_and_bound_directory_before_any_mutation(run, tmp_path):
    start, folder, _ = run
    result = start()
    marker = folder / 'run.json'
    before = marker.read_bytes()
    store = storage._db_path().read_bytes()
    copied = tmp_path / 'copy'
    copied.mkdir()
    (copied / 'run.json').write_bytes(before)
    for path, request in [(folder, dict(result, id='other')), (folder, dict(result, commit_id='other')),
                          (copied, result), (folder, dict(result, id='')), (folder, dict(result, commit_id=''))]:
        with pytest.raises(ValueError):
            repair(path, request)
    assert marker.read_bytes() == (copied / 'run.json').read_bytes() == before
    assert storage._db_path().read_bytes() == store


@pytest.mark.parametrize('field, changed', [('warnings', []), ('error', 'changed'), ('message', 'changed')])
def test_commit_binds_all_manifest_fields(run, field, changed):
    start, folder, _ = run
    result = start()
    marker = folder / 'run.json'
    manifest = json.loads(marker.read_bytes())
    manifest[field] = changed
    marker.write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ValueError):
        repair(folder, result)


def test_newer_attempt_supersedes_history_and_rejects_late_old_repair(run, monkeypatch):
    start, folder, events = run
    old = start()
    marker = folder / 'run.json'
    previous = marker.read_bytes()
    # A resume uses the original run ID. Its index may lag behind run.json.
    monkeypatch.setattr(Crew, '__init__', force_run_id(Crew.__init__, old['id']))
    with monkeypatch.context() as issue:
        issue.setattr(storage, 'save_crew_run', fail)
        new = start('second attempt')
    current = marker.read_bytes()
    assert new['index_pending'] and storage.get_crew_run(old['id'])['commit_id'] == old['commit_id']
    assert new['attempt_id'] != old['attempt_id'] and new['commit_id'] != old['commit_id']
    with pytest.raises(ValueError):
        repair(folder, old)
    repair(folder, new)
    store = storage._db_path().read_bytes()
    assert [r['commit_id'] for r in json.loads(store)['crew_runs']] == [new['commit_id']]
    with pytest.raises(ValueError):
        repair(folder, old)
    assert marker.read_bytes() == current
    # Even restoring the older file must not roll a newer history row back.
    marker.write_bytes(previous)
    with pytest.raises(ValueError):
        repair(folder, old)
    assert storage._db_path().read_bytes() == store and marker.read_bytes() == previous
    assert events.count('graph') == 2


def force_run_id(constructor, run_id):
    def restore(crew, *args, **kwargs):
        constructor(crew, *args, **kwargs)
        crew.run_id = run_id
    return restore


def test_usage_checkpoint_failure_is_not_a_best_effort_report(run, monkeypatch):
    start, folder, events = run
    write = Crew._write

    def interrupt(crew, name, text):
        if name == 'context/usage_checkpoint.json':
            fail()
        return write(crew, name, text)

    monkeypatch.setattr(Crew, '_write', interrupt)
    result = start(max_run_seconds=60)
    assert result['status'] == result['execution_status'] == 'error' and 'disk full' in result['error']
    assert_observations(result, folder)
    assert 'run.json' not in events and not (folder / 'run.json').exists()


def test_worker_setup_failure_has_unknown_counts_and_one_completion(tmp_path):
    worker = CrewWorker("resume", "offline", {}, resume_from=tmp_path)
    results = []
    worker.done.connect(results.append)
    worker.run()
    worker.run()
    result, = results
    assert result["status"] == result["execution_status"] == "error"
    assert result["calls"] is None and result["tokens"] is None
    assert result["dir"] == str(tmp_path)
    assert "checkpoint.json" in result["error"]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("replacement", [None, "# Changed by an editor"])
def test_finalization_refuses_a_missing_or_changed_report(run, monkeypatch, replacement):
    start, folder, events = run
    write = Crew._write

    def interrupt(crew, name, text):
        if name == "08_report.md":
            if replacement is None:
                return folder / name
            text = replacement
        return write(crew, name, text)

    monkeypatch.setattr(Crew, "_write", interrupt)
    result = start()
    assert result["save_failed"] and result["execution_status"] == "complete"
    assert "08_report.md" in result["save_error"]
    assert result["production_usage"]["actual_tokens"] == 123
    assert "run.json" not in events and not storage.get_crew_run(result["id"])
    if replacement is not None:
        assert (folder / "08_report.md").read_text() == replacement


def test_changed_report_blocks_repair_and_marks_quality_stale(run, monkeypatch):
    from core.research_quality_data import read_quality

    start, folder, _ = run
    with monkeypatch.context() as issue:
        issue.setattr(storage, "save_crew_run", fail)
        result = start()
    original = (folder / "run.json").read_bytes()
    assert read_quality(folder)["document"]["binding"] == "verified"
    (folder / "08_report.md").write_text("# Local changes")
    with pytest.raises(ValueError, match="08_report.md"):
        repair(folder, result)
    assert read_quality(folder)["quality"]["manuscript"] == "stale"
    assert storage.get_crew_run(result["id"]) is None
    assert (folder / "run.json").read_bytes() == original


def test_changed_committed_metadata_cannot_certify_review_or_usage(run):
    from core.research_quality_data import read_quality

    start, folder, _ = run
    start()
    path = folder / "run.json"
    record = json.loads(path.read_bytes())
    record["question"] = "A completely different study"
    path.write_text(json.dumps(record), encoding="utf-8")
    result = read_quality(folder)
    assert result["execution_status"] == "unknown"
    assert result["quality"]["manuscript"] != "reviewed_draft"
    assert result["usage"]["actual_tokens"] is None
    assert any("commit" in message for message in result["errors"])
