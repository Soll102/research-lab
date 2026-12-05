import os
from pathlib import Path
import sys

import pytest

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6.QtWidgets import QApplication,QPushButton,QComboBox


@pytest.fixture
def qapp():return QApplication.instance() or QApplication([])


def test_plot_and_profile_controls_never_enable_experiments(qapp,tmp_path,monkeypatch):
    from core import storage,services
    from core.research_authoring_ui import ConferenceAuthoringPanel
    monkeypatch.setattr(storage,'_db_path',lambda:tmp_path/'store.json')
    monkeypatch.setattr(services.requests,'post',lambda *a,**kw:pytest.fail('No network on authoring selection'))
    storage.set_setting('crew_run_experiments',False)
    calls=[];panel=ConferenceAuthoringPanel(lambda:calls.append('plot'),lambda:calls.append('compile'))
    panel.findChild(QPushButton,'labsRenderPlot').click()
    panel.findChild(QComboBox,'labsVenueProfile').setCurrentText('cvpr-2027-review')
    assert calls==['plot'] and storage.get_setting('crew_run_experiments') is False
    assert 'unverified' in panel.rules.text()
    for name in ('labsCompileDraft','labsExportManuscript','labsApproveSubmission'):
        assert panel.findChild(QPushButton,name) is not None


def test_asset_or_venue_change_invalidates_human_approval(qapp):
    from core.research_authoring_ui import ConferenceAuthoringPanel
    panel=ConferenceAuthoringPanel(lambda:None,lambda:None)
    panel.set_status({'profile_sha256':'a','source_files':{'main.tex':'a'},'pdf_sha256':'p'})
    panel.approval={'human':'prior decision'}
    panel.set_status({'profile_sha256':'a','source_files':{'main.tex':'b'},'pdf_sha256':'p'})
    assert panel.approval is None
    panel.approval={'human':'prior decision'};panel.venue.setCurrentText('iclr-2026-review')
    assert panel.approval is None
    panel.set_busy(True);assert not panel.export_btn.isEnabled() and panel.cancel_btn.isEnabled()


def test_runtime_help_does_not_build_or_compile(qapp,monkeypatch):
    from types import SimpleNamespace
    from core.research_authoring_ui import ConferenceAuthoringPanel,AuthoringController
    from core import isolated_jobs
    monkeypatch.setattr(isolated_jobs.subprocess,'run',lambda *a,**kw:pytest.fail('Runtime help must not invoke Docker'))
    panel=ConferenceAuthoringPanel(lambda:None,lambda:None)
    _controller=AuthoringController(SimpleNamespace(),panel)
    panel.prepare_btn.click()
    assert 'already-local' in panel.status.toPlainText() and 'not_prepared' in panel.status.toPlainText()


def test_export_worker_returns_unavailable_without_host_compiler(qapp,tmp_path,monkeypatch):
    from core.workers import ResearchExportWorker
    from core.crew_latex import export_project
    from core.venue_profiles import resolve_profile
    from core import isolated_jobs
    root=tmp_path/'paper';export_project('# Draft\n\n## Abstract\n\nA limited draft.',[],root)
    monkeypatch.setattr(isolated_jobs,'runtime_diagnostic',lambda _: {'available':False,'status':'not_prepared'})
    worker=ResearchExportWorker(root,resolve_profile('cvpr-2027-review'),'sha256:'+'0'*64,{'stop':False})
    results=[];worker.done.connect(results.append);worker.run()
    assert results[0]['status']=='unavailable' and results[0]['pdf'] is None


def test_venue_change_preserves_measurement_inventory_identity(tmp_path):
    from research_fixtures import project_fixture
    from core.research_project import validate_project,freeze_materials
    p=validate_project(project_fixture(tmp_path))
    first=freeze_materials(p,tmp_path,tmp_path/'first')
    p['venue_profile']='cvpr-2027-review'
    second=freeze_materials(p,tmp_path,tmp_path/'second')
    assert first['sha256']==second['sha256']
