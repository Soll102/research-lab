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
