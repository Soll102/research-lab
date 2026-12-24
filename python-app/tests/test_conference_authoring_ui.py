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


def test_conference_actions_require_original_and_do_not_switch_to_public_export(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core import research_authoring_ui as UI, workspace_branch, workspace, research_export

    run = tmp_path / "runs" / "run-original"
    run.mkdir(parents=True)
    original = "# Example\n\n## Abstract\n\nDraft."
    draft = run / "08_report.md"
    draft.write_bytes(original.encode())
    monkeypatch.setattr(workspace, "active_base", lambda: tmp_path)
    from core import run_spec
    checkpoint = {"workspace_id": run_spec.initialize_workspace_identity(tmp_path), "workspace_root": str(tmp_path)}
    import json
    (run / "context").mkdir()
    (run / "context/checkpoint.json").write_text(json.dumps(checkpoint), encoding="utf8")
    window = SimpleNamespace(_crew_run_dir=str(run), _crew_run_read_only=False,
                             _crew_report="Changed", _report_version_key="revised")
    panel = UI.ConferenceAuthoringPanel(lambda: None, lambda: None)
    panel.venue.setCurrentText("cvpr-2027-review")
    controller = UI.AuthoringController(window, panel)
    assert not panel.export_btn.isEnabled() and not panel.compile_btn.isEnabled()
    controller.export()
    assert "Original draft" in panel.status.toPlainText() and not (run / "conference").exists()
    window._crew_report = original
    window._report_version_key = "original"
    controller.refresh_draft()
    assert panel.export_btn.isEnabled() and not panel.public_btn.isEnabled()
    panel.export_btn.click()
    assert panel.record["status"] == "sources_exported", panel.record
    project = controller.project
    controller.validation = {"status": "compiled"}
    controller.refresh_draft()
    assert panel.public_btn.isEnabled()
    requests = []

    def choose_path(*args):
        requests.append(True)
        draft.write_text("Changed during file selection", encoding="utf8")
        return str(tmp_path / "out.zip"), ""

    monkeypatch.setattr(UI.QFileDialog, "getSaveFileName", choose_path)
    monkeypatch.setattr(research_export, "write_public_package", lambda *a, **k: pytest.fail("Stale export"))
    panel.export_btn.click()
    assert not requests and controller.project == project
    panel.public_btn.click()
    assert requests == [True] and not (tmp_path / "out.zip").exists()
    assert "draft changed" in panel.record["error"] and not panel.public_btn.isEnabled()
    assert controller.validation is None and not panel.assets.topLevelItemCount()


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


def test_compile_uses_explicit_runtime_and_disables_switches_while_busy(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core import research_authoring_ui as UI, isolated_jobs
    from core.crew_latex import export_project
    from core.venue_profiles import resolve_profile

    panel = UI.ConferenceAuthoringPanel(lambda: None, lambda: None)
    controller = UI.AuthoringController(SimpleNamespace(), panel)
    assert panel.runtime_backend.currentData() == "docker"
    panel.runtime_backend.setCurrentIndex(panel.runtime_backend.findData("wsl-docker"))
    panel.image.setText("sha256:" + "1" * 64)
    panel.set_busy(True)
    assert not panel.runtime_backend.isEnabled()
    panel.set_busy(False)
    root = tmp_path / "project"
    export_project("# Draft\n\nText", [], root)
    monkeypatch.setattr(controller, "_source_project", lambda: (root, resolve_profile("cvpr-2027-review")))
    requests = []

    def unavailable(spec, *, should_stop):
        requests.append((spec["runtime_backend"], spec["kind"], should_stop()))
        return {"status": "unavailable"}

    monkeypatch.setattr(isolated_jobs, "run_isolated", unavailable)
    monkeypatch.setattr(controller, "_start", lambda worker, complete: worker.run())
    controller._compile()
    assert requests == [("wsl-docker", "compile", False)]


def test_venue_change_preserves_measurement_inventory_identity(tmp_path):
    from research_fixtures import project_fixture
    from core.research_project import validate_project,freeze_materials
    p=validate_project(project_fixture(tmp_path))
    first=freeze_materials(p,tmp_path,tmp_path/'first')
    p['venue_profile']='cvpr-2027-review'
    second=freeze_materials(p,tmp_path,tmp_path/'second')
    assert first['sha256']==second['sha256']
