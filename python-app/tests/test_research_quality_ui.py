import os,sys
from pathlib import Path
import pytest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])

def test_unjudged_never_zero_quality_and_critical_states(qapp):
    from core.research_quality_ui import ResearchQualityPanel
    p=ResearchQualityPanel();p.set_run({'engine':'labs','quality':{'manuscript':'needs_review'},'coverage':{'independent_quality':None},'findings':[]})
    assert p.judge_label.text()=='Not independently assessed'
    for state in ('stale','interrupted','permission_denied','unavailable'):
        p.set_run({'quality':{'manuscript':state},'findings':[]});assert state in p.states.text()
    assert 'Artificial Analysis' not in p.judge_label.text()

def test_keyboard_findings_stop_and_widths(qapp):
    from core.research_quality_ui import ResearchQualityPanel
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    p=ResearchQualityPanel();selected=[];stops=[];p.findingSelected.connect(selected.append);p.cancelRequested.connect(lambda:stops.append(True))
    finding={'code':'ratio_mismatch','severity':'error','observation_id':'o-1','message':'Explicit count ratio differs'}
    p.set_run({'findings':[finding]})
    for width in (768,1024,1440):
        p.resize(width,720);p.show();qapp.processEvents()
        assert p.compare.isVisible() and p.review.isVisible() and p.findings.viewport().width()>0
    p.findings.setCurrentIndex(p.model.index(0,0));p.findings.setFocus();QTest.keyClick(p.findings,Qt.Key_Return);qapp.processEvents()
    assert selected and selected[-1]['observation_id']=='o-1'
    p.set_busy(True);p.stop.click();assert stops==[True];p.close()

def test_comparison_labels_require_verified_flags(qapp):
    from core.research_quality_ui import ResearchQualityPanel
    p=ResearchQualityPanel();p.set_comparison({'profile':'matched_engine_study','matched_engine_study_verified':False,'mismatch_codes':['models']})
    assert 'Descriptive' in p.comparison_label.text() and 'models' in p.comparison_label.text()

def test_worker_reads_off_thread_and_delivers_callback_on_gui(qapp):
    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QWidget
    from core.research_quality_ui import ResearchQualityPanel,ResearchQualityController
    import time
    class Window(QWidget):
        def _workspace_busy(self):return False
        def _set_workspace_busy(self,busy):self.busy=busy
    window=Window();panel=ResearchQualityPanel();controller=ResearchQualityController(window,panel);threads=[];done=[]
    def execute():threads.append(QThread.currentThread()==qapp.thread());return 'scoped result'
    controller.begin(execute,[],lambda result:done.append((result,QThread.currentThread()==qapp.thread())))
    deadline=time.monotonic()+5
    while controller.worker is not None and time.monotonic()<deadline:qapp.processEvents();time.sleep(.001)
    assert threads==[False] and done==[('scoped result',True)] and not window.busy
