import os,sys
from pathlib import Path
import pytest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])

def test_only_adapted_selection_no_setup_on_select(qapp):
    from core.orchestra_ui import OrchestraControls
    panel=OrchestraControls();events=[];panel.setupRequested.connect(lambda:events.append('setup'))
    assert [panel.engine.itemData(i) for i in range(panel.engine.count())]==['labs','paper_orchestra_adapted']
    panel.engine.setCurrentIndex(1)
    assert events==[] and panel.execution.isChecked() is False
    panel.set_diagnostic({'available':False,'status':'unavailable','error':'Docker missing'})
    assert 'Docker missing' in panel.status.text()

def test_changed_job_disables_stale_artifact_and_stop(qapp):
    from core.orchestra_ui import OrchestraControls
    panel=OrchestraControls();calls=[];panel.cancelRequested.connect(lambda:calls.append('stop'))
    panel.set_job({'execution_status':'interrupted','document':None})
    assert not panel.open_artifact.isEnabled()
    panel.set_busy(True);panel.stop.click();assert calls==['stop']


def test_labs_runtime_check_does_not_require_manifest_or_start_worker(qapp, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from core.orchestra_ui import OrchestraControls, OrchestraController
    panel=OrchestraControls()
    connector=OrchestraController(QWidget(),panel)
    monkeypatch.setattr(connector,"runtime",lambda:pytest.fail("Labs must not read adapted manifest"))
    monkeypatch.setattr(connector,"launch",lambda *args:pytest.fail("Labs check must not start workers"))
    panel.check.click()
    assert "built-in research engine" in panel.status.text()
    assert "No optional runtime manifest" in panel.status.text()
    assert "No provider request" in panel.status.text()
    assert "Manuscript needs independent review" not in panel.status.text()
    assert not panel.manifest.isEnabled() and not panel.writer.isEnabled()
    assert not panel.reflection.isEnabled() and not panel.setup.isEnabled()
    assert panel.writer.placeholderText() and panel.reflection.placeholderText()

def test_adapted_runtime_missing_manifest_is_diagnostic_not_job_failure(qapp, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from core.orchestra_ui import OrchestraControls, OrchestraController
    panel=OrchestraControls()
    window=QWidget()
    connector=OrchestraController(window,panel)
    monkeypatch.setattr(connector,"launch",lambda *args:pytest.fail("Missing manifest must not start workers"))
    panel.engine.setCurrentIndex(1)
    assert panel.manifest.isEnabled() and panel.writer.isEnabled()
    assert panel.reflection.isEnabled() and panel.setup.isEnabled()
    assert not panel.execution.isChecked()
    panel.check.click()
    assert "runtime: unavailable" in panel.status.text()
    assert "prepared runtime manifest" in panel.status.text()
    assert "Manuscript needs independent review" not in panel.status.text()
    assert panel.record == {} and not panel.open_artifact.isEnabled()
    panel.execution.setChecked(True)
    panel.engine.setCurrentIndex(0)
    assert not panel.execution.isChecked()
    assert "built-in research engine" in panel.status.text()
    panel.check.click()
    assert "No provider request" in panel.status.text()
