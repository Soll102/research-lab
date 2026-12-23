"""Fixed batch GUI: synthetic paths and fake backend only, no experiment execution."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import pytest

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['NEWSREPORTS_NO_AUTO_MODEL_REFRESH'] = '1'
_TEMP = tempfile.TemporaryDirectory(prefix='experiment-batch-ui-')
os.environ['LOCALAPPDATA'] = str(Path(_TEMP.name) / 'local')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_read = Path.read_text


def _no_secret(path, *a, **kw):
    if path.name == '.env':
        raise PermissionError('GUI tests do not read credentials')
    return _read(path, *a, **kw)


with patch.object(Path, 'read_text', _no_secret):
    import core
    from core import experiment_batch_ui as U, experiment_settings as S

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
APP = QApplication.instance() or QApplication([])
SHA = '1' * 64


def wait(d):
    end = time.monotonic() + 5
    while d._worker is not None and time.monotonic() < end:
        APP.processEvents()
        time.sleep(0.01)
    assert d._worker is None


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(S.storage, '_db_path', lambda: tmp_path / 'store.json')
    backend = ModuleType('core.experiment_batch')
    backend.prepare_csv_regression = Mock(return_value=SimpleNamespace(review_sha256=SHA,
        review_text='Fixed fixture review <b>plain text</b>', run_count=2))
    backend.run_batch = Mock(return_value={'status':'completed', 'host_fallback':False})
    monkeypatch.setitem(sys.modules, 'core.experiment_batch', backend)
    monkeypatch.setattr(core, 'experiment_batch', backend, raising=False)
    d = U.RegressionBatchDialog(tmp_path / 'batches')
    path = tmp_path / 'fixed.csv'
    path.write_text('x,y\n1,3\n2,5\n3,7\n4,9\n', encoding='utf8')
    d.source_path = path
    d.feature.setText('x')
    d.target.setText('y')
    d.seeds.setText('42, 43')
    yield d, backend
    if d._worker is not None:
        d._cancel()
        wait(d)
    d.reject()
    d.deleteLater()
    APP.processEvents()


def prep(d):
    QTest.mouseClick(d.prepare_button, Qt.LeftButton)
    wait(d)
    assert d.plan is not None and not d.run_button.isEnabled()


def arm(d):
    d.confirm.setChecked(True)
    d.fingerprint.setText(SHA)
    assert d.run_button.isEnabled()


def test_prepare_uses_saved_profile_runtime_and_has_no_execution(setup):
    d, backend = setup
    prep(d)
    call = backend.prepare_csv_regression.call_args
    assert call.args == (d.source_path, d.jobs_root)
    assert call.kwargs == {'feature': 'x', 'target': 'y', 'seeds': (42,43), 'test_percent':25,
                           'timeout_seconds':30, 'profile_key':d.preferences.profile,
                           'runtime_backend':d.preferences.runtime, 'settings_revision':d.preferences.revision}
    backend.run_batch.assert_not_called()
    assert d.review_text.toPlainText() == 'Fixed fixture review <b>plain text</b>'
    assert d.fingerprint_display.text() == SHA


@pytest.mark.parametrize('answer,checkbox', [('yes', True), ('0'*64, True), (SHA, False)])
def test_batch_denies_nonexact_or_unchecked_approval(setup, answer, checkbox):
    d, backend = setup
    prep(d)
    d.confirm.setChecked(checkbox)
    d.fingerprint.setText(answer)
    d._approve()
    assert d._worker is None and not d.run_button.isEnabled()
    backend.run_batch.assert_not_called()


def test_batch_settings_change_refused_before_dispatch(setup):
    d, backend = setup
    prep(d)
    arm(d)
    S.save(False, d.preferences.profile, d.preferences.runtime)
    d._approve()
    assert d.plan is None and 'Approval refused' in d.status.text()
    backend.run_batch.assert_not_called()


def test_parameter_change_clears_review(setup):
    d, backend = setup
    prep(d)
    arm(d)
    d.seeds.setText('44')
    assert d.plan is None and not d.run_button.isEnabled()
    assert d.fingerprint.text() == '' and not d.confirm.isChecked()
    backend.run_batch.assert_not_called()


def test_exact_approval_runs_batch_once_through_qthread(setup):
    d, backend = setup
    prep(d)
    plan = d.plan
    arm(d)
    QTest.mouseClick(d.run_button, Qt.LeftButton)
    wait(d)
    call = backend.run_batch.call_args
    assert call.args == (plan,)
    assert call.kwargs['approval_sha256'] == SHA
    assert call.kwargs['ensure_current']() == d.preferences
    assert not call.kwargs['should_stop']()
    d._approve()
    backend.run_batch.assert_called_once()
    assert d._consumed and 'completed' in d.result.toPlainText()


def test_cancel_preserves_worker_until_cleanup(setup):
    d, backend = setup
    prep(d)
    started = threading.Event()
    stopped = threading.Event()
    def fake_run(plan, *, approval_sha256, should_stop, ensure_current, on_progress):
        ensure_current()
        started.set()
        end = time.monotonic() + 3
        while not should_stop() and time.monotonic() < end:
            time.sleep(0.01)
        if should_stop():
            stopped.set()
        return {'status':'cancelled'}
    backend.run_batch.side_effect = fake_run
    arm(d)
    d._approve()
    assert started.wait(2)
    assert not d.can_close() and d._worker is not None
    wait(d)
    assert stopped.is_set() and 'cancelled' in d.result.toPlainText()


def test_actual_backend_plan_only_shows_exact_frozen_batch(tmp_path, monkeypatch):
    from core import experiment_batch as B
    monkeypatch.setattr(S.storage, '_db_path', lambda: tmp_path / 'store.json')
    monkeypatch.setattr(B, 'run_batch', Mock(side_effect=AssertionError('prepare must not run')))
    path = tmp_path / 'known_data.csv'
    path.write_text('x,y\n' + ''.join(f'{i},{2*i+1}\n' for i in range(12)), encoding='utf8')
    jobs = tmp_path / 'batches'
    d = U.RegressionBatchDialog(jobs)
    d.source_path = path
    d.feature.setText('x')
    d.target.setText('y')
    d.seeds.setText('42,43')
    prep(d)
    assert isinstance(d.plan, B.BatchPlan) and d.plan.run_count == 2
    assert d.plan.settings_revision == d.preferences.revision
    assert 'EXACT FIXED PYTHON RECIPE' in d.review_text.toPlainText()
    assert d.plan.review_sha256 == d.fingerprint_display.text()
    assert d.plan.image_digest == d.preferences.dependency_profile.image_digest
    assert not jobs.exists()
    B.run_batch.assert_not_called()
    d.reject()


def test_unverified_cleanup_is_prominent_in_batch_result(setup):
    d, _ = setup
    d._completed((True, {'status': 'cancelled', 'runs': [{'cleanup_verified': False}]}))
    assert 'cleanup could not be verified' in d.status.text().lower()
