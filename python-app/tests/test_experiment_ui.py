"""Defensive GUI checks using fixed benign source and a mocked container runner only."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import pytest

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['NEWSREPORTS_NO_AUTO_MODEL_REFRESH'] = '1'
_TEMP = tempfile.TemporaryDirectory(prefix='experiment-ui-')
os.environ['LOCALAPPDATA'] = str(Path(_TEMP.name) / 'local')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_read = Path.read_text

def _no_secret(path, *a, **kw):
    if path.name == '.env':
        raise PermissionError('GUI tests do not read credentials')
    return _read(path, *a, **kw)

with patch.object(Path, 'read_text', _no_secret):
    from core import experiment_ui as U, experiment_settings as S

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
APP = QApplication.instance() or QApplication([])

@pytest.fixture
def dialog(tmp_path, monkeypatch):
    monkeypatch.setattr(S.storage, '_db_path', lambda: tmp_path / 'store.json')
    monkeypatch.setattr(U.E, 'run_prepared', lambda *a, **kw: pytest.fail('No real container execution'))
    source = tmp_path / 'toy.py'
    source.write_text("print(3 + 4)\n", encoding='utf8')
    data = tmp_path / 'numbers.csv'
    data.write_text('value\n3\n4\n', encoding='utf8')
    d = U.ExperimentDialog(tmp_path / 'jobs')
    d.source_path = source
    d.inputs = {'numbers.csv': data}
    yield d
    assert d._worker is None
    d.deleteLater()
    APP.processEvents()


def prepare(d):
    QTest.mouseClick(d.prepare_button, Qt.LeftButton)
    assert d.request is not None
    assert not d.run_button.isEnabled()
    return copy.deepcopy(d.request)


def authorize(d):
    d.confirm.setChecked(True)
    QTest.keyClicks(d.fingerprint, d.request['approval_sha256'])
    assert d.run_button.isEnabled()


def test_preview_does_not_execute_and_shows_exact_data(dialog):
    req = prepare(dialog)
    assert dialog.source_preview.toPlainText() == 'print(3 + 4)\n'
    meta = json.loads(dialog.review_meta.toPlainText())
    assert meta['source_selected'] == str(dialog.source_path)
    assert meta['data_selected']['numbers.csv'] == str(dialog.inputs['numbers.csv'])
    assert meta['approval_sha256'] == req['approval_sha256']
    assert meta['image_digest'] == S.PROFILES['stdlib'].image_digest
    assert meta['limits']['memory_mb'] == 512
    assert meta['network'] == 'none' and meta['writable_host_mounts'] == []
    assert not (Path(req['job_root']) / 'job_result.json').exists()


@pytest.mark.parametrize('value', ['', 'yes', '0' * 64])
def test_nonexact_approval_is_disabled(dialog, value):
    prepare(dialog)
    dialog.confirm.setChecked(True)
    dialog.fingerprint.setText(value)
    dialog._approve_run()
    assert dialog._worker is None and not dialog.run_button.isEnabled()


def test_fingerprint_without_checkbox_is_not_approval(dialog):
    req = prepare(dialog)
    dialog.fingerprint.setText(req['approval_sha256'])
    dialog._approve_run()
    assert not dialog.run_button.isEnabled() and dialog._worker is None


def test_edit_limit_invalidates_approval(dialog):
    prepare(dialog)
    authorize(dialog)
    dialog.timeout.setValue(30)
    assert dialog.request is None and not dialog.run_button.isEnabled()
    assert dialog.fingerprint.text() == '' and not dialog.confirm.isChecked()


@pytest.mark.parametrize('kind', ['source', 'data', 'image', 'limits'])
def test_snapshot_mismatch_blocks_before_worker(dialog, kind):
    req = prepare(dialog)
    authorize(dialog)
    root = Path(req['job_root'])
    if kind == 'source':
        (root / 'inputs/experiment.py').write_text('print(8)')
    elif kind == 'data':
        (root / 'inputs/data/numbers.csv').write_text('value\n8\n')
    else:
        spec = json.loads((root / 'spec.json').read_text())
        if kind == 'image': spec['image_digest'] = 'sha256:' + '2' * 64
        else: spec['timeout_seconds'] += 1
        (root / 'spec.json').write_text(json.dumps(spec))
    dialog._approve_run()
    assert dialog._worker is None and dialog.request is None
    assert 'refused' in dialog.status.text()


class FakeWorker(QObject):
    outcome = Signal(object)
    finished = Signal()
    last = None
    def __init__(self, request, approval, parent=None, *, preferences=None):
        super().__init__(parent)
        import threading
        self.stop_event = threading.Event()
        self.request = request
        self.approval = approval
        FakeWorker.last = self
    def start(self):
        self.outcome.emit({'status': 'completed', 'host_fallback': False,
                           'text': '<a href="https://invalid.test">not a link</a>'})
        self.finished.emit()


def test_exact_gui_approval_only_launches_once_mocked(dialog, monkeypatch):
    req = prepare(dialog)
    monkeypatch.setattr(U, 'ExperimentWorker', FakeWorker)
    authorize(dialog)
    QTest.mouseClick(dialog.run_button, Qt.LeftButton)
    assert FakeWorker.last.approval == req['approval_sha256']
    assert FakeWorker.last.request['job_root'] == req['job_root']
    assert dialog._worker is None and dialog._consumed
    assert dialog.fingerprint.text() == '' and not dialog.confirm.isChecked()
    assert not dialog.run_button.isEnabled()
    assert '<a href=' in dialog.result_preview.toPlainText()
    assert 'completed' in dialog.status.text()


def test_worker_calls_only_isolated_api_with_cancellation(dialog, monkeypatch):
    req = prepare(dialog)
    observed = []
    def fake_run(root, **kwargs):
        observed.append((root, kwargs))
        return {'status': 'completed', 'host_fallback': False}
    monkeypatch.setattr(U.E, 'run_prepared', fake_run)
    worker = U.ExperimentWorker(req, req['approval_sha256'], preferences=dialog.preferences)
    worker.run()
    assert len(observed) == 1
    assert observed[0][1]['approval_sha256'] == req['approval_sha256']
    assert callable(observed[0][1]['should_stop'])
    assert worker.approval is None


def test_worker_cancelled_before_start_never_runs(dialog):
    req = prepare(dialog)
    worker = U.ExperimentWorker(req, req['approval_sha256'], preferences=dialog.preferences)
    results = []
    worker.outcome.connect(results.append)
    worker.stop_event.set()
    worker.run()
    assert results[0]['status'] == 'cancelled' and worker.approval is None


def test_close_requests_cancel_without_destroying_live_worker(dialog):
    req = prepare(dialog)
    worker = FakeWorker(req, req['approval_sha256'])
    dialog._worker = worker
    assert not dialog.can_close()
    assert worker.stop_event.is_set()
    dialog.reject()
    assert dialog._worker is worker
    dialog._worker = None


def test_selected_inputs_do_not_follow_later_original_edits(dialog):
    req = prepare(dialog)
    dialog.inputs['numbers.csv'].write_text('value\n999\n')
    U.read_review(req)
    assert (Path(req['job_root']) / 'inputs/data/numbers.csv').read_text() == 'value\n3\n4\n'


def test_main_window_explicit_action_is_wired(dialog, monkeypatch):
    from core import workspace, ui_main
    monkeypatch.setattr(workspace, 'active_base', lambda: dialog.jobs_root.parent)
    class MockDialog:
        used = False
        def __init__(self, path, parent):
            assert path == dialog.jobs_root.parent / 'experiments' / 'approved-jobs'
        def exec(self): MockDialog.used = True
        def deleteLater(self): pass
    monkeypatch.setattr(U, 'ExperimentDialog', MockDialog)
    shell = type('Shell', (), {'_workspace_busy': lambda self: False,
                               '_labs_open_experiment_dialog': ui_main.MainWindow._labs_open_experiment_dialog})()
    ui_main.MainWindow._labs_open_isolated_experiment(shell)
    assert MockDialog.used and shell._isolated_experiment_dialog is None


def test_existing_document_workflows_remain_execution_off():
    from core.labs_ui import WORKFLOWS, run_options
    for workflow in WORKFLOWS:
        opts = run_options(workflow, 3000, 80)
        assert opts['allow_run'] is False and opts['run_experiments'] is False


def test_real_qthread_lifecycle_with_mocked_runtime(dialog, monkeypatch):
    import time
    prepare(dialog)
    monkeypatch.setattr(U.E, 'run_prepared', lambda *a, **kw: {'status': 'unavailable', 'host_fallback': False})
    authorize(dialog)
    QTest.mouseClick(dialog.run_button, Qt.LeftButton)
    deadline = time.monotonic() + 3
    while dialog._worker is not None and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(0.01)  # release the GIL so the Python QThread can run
    assert dialog._worker is None
    assert dialog._result['status'] == 'unavailable'
    assert not dialog.run_button.isEnabled()
    assert 'unavailable' in dialog.status.text()


@pytest.mark.parametrize('change', ['profile', 'runtime', 'disabled', 'off_then_on'])
def test_durable_change_invalidates_existing_approval(dialog, change):
    prepare(dialog)
    authorize(dialog)
    if change == 'profile':
        S.save(True, 'ml-cpu', dialog.preferences.runtime)
    elif change == 'runtime':
        if sys.platform != 'win32':
            pytest.skip('WSL Docker is Windows-specific')
        S.save(True, 'stdlib', 'docker')
    elif change == 'disabled':
        S.save(False, 'stdlib', dialog.preferences.runtime)
    else:
        S.save(False, 'stdlib', dialog.preferences.runtime)
        S.save(True, 'stdlib', dialog.preferences.runtime)
    dialog._approve_run()
    assert dialog.request is None and not dialog.run_button.isEnabled()
    assert not dialog.confirm.isChecked() and dialog.fingerprint.text() == ''
    assert dialog._worker is None and 'refused' in dialog.status.text()


def test_saved_ml_profile_and_runtime_pin_job_without_execution(dialog):
    from core.experiment_profiles import ML_CPU_IMAGE
    S.save(True, 'ml-cpu', 'docker')
    reopened = U.ExperimentDialog(dialog.jobs_root)
    reopened.source_path = dialog.source_path
    req = prepare(reopened)
    assert req['image_digest'] == ML_CPU_IMAGE and req['runtime_backend'] == 'docker'
    meta = json.loads(reopened.review_meta.toPlainText())
    assert meta['profile']['key'] == 'ml-cpu'
    assert meta['profile']['packages']['scikit-learn'] == '1.6.1'
    assert reopened._worker is None and not hasattr(reopened, 'profile')
    reopened.reject()


def test_worker_rechecks_current_settings_before_dispatch(dialog):
    req = prepare(dialog)
    worker = U.ExperimentWorker(req, req['approval_sha256'], preferences=dialog.preferences)
    S.save(False, 'stdlib', dialog.preferences.runtime)
    results = []
    worker.outcome.connect(results.append)
    worker.run()
    assert results[0]['status'] == 'blocked' and 'off' in results[0]['error']


@pytest.mark.parametrize('bad', [None, {'enabled': 'false', 'profile': 'stdlib', 'runtime': 'docker'},
                                {'enabled': True, 'profile': 'other', 'runtime': 'docker'},
                                {'enabled': True, 'profile': 'stdlib', 'runtime': 'wsl'}])
def test_invalid_settings_prevent_new_dialog(dialog, bad):
    S.storage.set_setting(S.SETTING, bad)
    with pytest.raises(ValueError, match='Invalid sandbox settings'):
        U.ExperimentDialog(dialog.jobs_root)


def test_corrupt_store_is_not_treated_as_default_on(dialog):
    S.storage._db_path().write_text('{', encoding='utf8')
    with pytest.raises(OSError, match='unreadable'):
        U.ExperimentDialog(dialog.jobs_root)


def test_review_preview_uses_verified_source_metadata_not_request_labels(dialog, monkeypatch):
    prepare_real = U.E.prepare_experiment
    def mislabeled(*args, **kwargs):
        request = prepare_real(*args, **kwargs)
        record = Path(request['job_root']) / 'approval_request.json'
        saved = json.loads(record.read_text(encoding='utf8'))
        saved['limits']['memory_mb'] = 999
        saved['image_digest'] = 'sha256:' + 'f'*64
        saved['input_files'] = []
        record.write_text(json.dumps(saved), encoding='utf8')
        return saved
    monkeypatch.setattr(U.E, 'prepare_experiment', mislabeled)
    req = prepare(dialog)
    meta = json.loads(dialog.review_meta.toPlainText())
    assert req['limits']['memory_mb'] == meta['limits']['memory_mb'] == 512
    assert meta['image_digest'] == dialog.preferences.dependency_profile.image_digest
    assert {row['path'] for row in meta['input_files']} == {'job.json','experiment.py','data/numbers.csv'}
    assert meta['input_tmpfs_mb'] == 18 and meta['work_tmpfs_mb'] == 46
    assert dialog.source_preview.toPlainText() == 'print(3 + 4)\n'


def test_unverified_cleanup_is_prominent_in_manual_result(dialog):
    dialog._show_result({'status': 'cancelled', 'cleanup_verified': False})
    assert 'cleanup could not be verified' in dialog.status.text().lower()
