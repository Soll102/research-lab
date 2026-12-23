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

def test_missing_token_match_is_unknown_not_false(qapp):
    from core.research_quality_ui import ResearchQualityPanel
    p=ResearchQualityPanel()
    p.set_comparison({'profile':'descriptive','mismatch_codes':['generation']})
    assert 'Actual-token matched: unknown' in p.comparison_label.text()
    p.close()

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

def test_failed_load_invalidates_previous_run_and_findings(qapp, tmp_path):
    from PySide6.QtWidgets import QWidget
    from core.research_quality_ui import ResearchQualityPanel,ResearchQualityController
    import time

    class Window(QWidget):
        def _workspace_busy(self):return False
        def _set_workspace_busy(self,busy):self.busy=busy

    class Reader:
        def read_quality(self, path, *, should_stop=None):
            if Path(path).name == 'broken':
                raise ValueError('broken bounded manifest')
            return {'quality':{'manuscript':'needs_review'},'findings':[{'code':'old-finding','severity':'warning','message':'old'}]}
        def finding_target(self, path, finding):
            return {'status':'unresolved','reason':'not used'}

    def wait(controller):
        deadline=time.monotonic()+5
        while controller.worker is not None and time.monotonic()<deadline:
            qapp.processEvents();time.sleep(.001)
        assert controller.worker is None

    window=Window();panel=ResearchQualityPanel();controller=ResearchQualityController(window,panel)
    controller.quality_reader=Reader()
    good=tmp_path/'good';broken=tmp_path/'broken';good.mkdir();broken.mkdir()
    controller.load_run(str(good));wait(controller)
    assert controller.run==good and panel.model.rowCount()==1
    controller.load_run(str(broken))
    assert controller.run is None and panel.model.rowCount()==0 and panel.record=={}
    wait(controller)
    assert controller.run is None and panel.model.rowCount()==0
    assert 'broken bounded manifest' in panel.status.text()
    panel.close();window.close()

@pytest.mark.parametrize('case, http, reserved, tokens, warning', [
    ('settled', '1', '1', '123', ''), ('pending', '0', '1', 'unknown', 'partial'),
    ('missing_usage', '1', '1', 'unknown', 'partial'), ('legacy', 'unknown', 'unknown', 'unknown', 'missing'),
    ('conflict', '1', '1', 'unknown', 'conflict'), ('zero', '1', '1', '0', ''),
])
def test_panel_displays_confirmed_http_and_only_complete_tokens(qapp, tmp_path, case, http, reserved, tokens, warning):
    import json
    from core.crew_usage import build_usage
    from core.research_quality_data import read_quality
    from core.research_quality_ui import ResearchQualityPanel
    from core.run_budget import RunBudget

    run = {'id': case, 'status': 'needs_review', 'readiness': {'state': 'needs_review'}, 'tokens': 0}
    if case != 'legacy':
        budget = RunBudget()
        budget.reserve('req', 200, 80)
        if case != 'pending':
            budget.settle('req', {'prompt': 0 if case == 'zero' else 83, 'total': 0 if case == 'zero' else 40,
                                  'reasoning': 5, 'usage_complete': case != 'missing_usage'})
        run.update(execution_status='complete', production_usage=budget.snapshot(),
                   tokens=budget.snapshot()['actual_tokens'] or 0)
        report = build_usage(run)
        if case == 'conflict':
            report['totals']['tokens'] += 1
        (tmp_path / '10_usage.json').write_text(json.dumps(report))
    (tmp_path / 'run.json').write_text(json.dumps(run))
    panel = ResearchQualityPanel()
    panel.set_run(read_quality(tmp_path))
    assert ('Execution: unknown' if case == 'legacy' else 'Đã chạy xong · Bản thảo cần duyệt') in panel.states.text()
    assert f'Confirmed HTTP attempts: {http} ·' in panel.coverage.text()
    assert f'Reserved requests: {reserved} ·' in panel.coverage.text()
    assert f'Actual production tokens: {tokens} ·' in panel.coverage.text()
    if warning:
        assert warning in panel.status.text()
    assert 'publication readiness is not inferred' in panel.status.text()
    panel.close()
