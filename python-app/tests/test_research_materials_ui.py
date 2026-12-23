import json
import os
from pathlib import Path
import sys

import pytest

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from research_fixtures import project_fixture


@pytest.fixture
def qapp():return QApplication.instance() or QApplication([])


def test_empty_workspace_has_no_implicit_sharing(qapp,tmp_path):
    from core.research_materials_ui import ResearchMaterialsPanel
    panel=ResearchMaterialsPanel(None)
    assert panel.project_state['sharing']['grants']==[] and panel.start_options()=={}
    with pytest.raises(ValueError):panel.load_project('research_project.json')
    panel.set_busy(True)
    assert not panel.validate_btn.isEnabled() and not panel.mode.isEnabled() and not panel.grant_btn.isEnabled()


def test_project_change_signal_observes_saved_selection_and_discarded_prior_review(qapp, tmp_path):
    from core.research_materials_ui import ResearchMaterialsPanel

    project_fixture(tmp_path)
    panel = ResearchMaterialsPanel(tmp_path)
    seen = []
    panel.projectChanged.connect(
        lambda record: seen.append((record["project_file"], panel.use_project.isChecked(), panel.preview)))
    panel.load_project("research_project.json")
    panel.validate_inputs()
    panel.reviewer.setText("Previous reviewer")
    panel.derivations.setChecked(True)
    panel.project_path.setText("another.json")
    with pytest.raises(ValueError, match="Save"):
        panel.start_options()
    panel.load_project("research_project.json")
    assert seen == [("research_project.json", True, None)] * 2
    assert not panel.derivations.isChecked()
    assert not panel.reviewer.text()
    panel.set_base(tmp_path / "other")
    assert panel.project is None and panel.preview is None
    assert not panel.use_project.isChecked() and not panel.relative


def test_missing_preview_is_never_recreated_by_start(qapp, tmp_path):
    from core.research_materials_ui import ResearchMaterialsPanel

    project_fixture(tmp_path)
    panel = ResearchMaterialsPanel(tmp_path)
    panel.load_project("research_project.json")
    panel.validate_inputs()
    preview = panel.preview
    preview.rename(tmp_path / "archived")
    with pytest.raises(ValueError, match="Validate"):
        panel.start_options()
    assert not preview.exists()


def test_import_approval_derived_consent_and_revoke_flow(qapp,tmp_path,monkeypatch):
    from core.research_materials_ui import ResearchMaterialsPanel
    from core import services
    monkeypatch.setattr(services.requests,'post',lambda *a,**kw:pytest.fail('UI setup must stay offline'))
    project_fixture(tmp_path)
    (tmp_path/'idea.md').write_text('PRIVATE_LOCAL_CANARY',encoding='utf8')
    panel=ResearchMaterialsPanel(tmp_path); panel.load_project('research_project.json'); result=panel.validate_inputs()
    assert not any(i['severity']=='error' for i in result['registry']['issues'])
    with pytest.raises((ValueError,PermissionError)):panel.start_options()
    panel.reviewer.setText('Researcher'); panel.observations.topLevelItem(0).setCheckState(0,Qt.Checked)
    panel.approve_selected()
    assert panel.project_state['sharing']['grants']==[]
    # Explicitly share derivatives and required trial context; both raw files stay local.
    for i in range(panel.artifacts.topLevelItemCount()):
        item=panel.artifacts.topLevelItem(i)
        if item.data(0,Qt.UserRole)['kind']!='raw':item.setSelected(True)
    panel.derivations.setChecked(True); panel.grant_selected()
    assert panel.start_options()['research_mode']=='paper_from_existing_results'
    assert all(g['artifact']['kind']!='raw' for g in panel.project_state['sharing']['grants'])
    panel.grants.setCurrentItem(panel.grants.topLevelItem(0)); panel.revoke_selected()
    with pytest.raises(PermissionError):panel.start_options()
    panel.set_busy(True); assert not panel.save_btn.isEnabled()


def test_mapping_mode_edits_require_save_and_no_free_model_message(qapp,tmp_path,monkeypatch):
    from core.research_materials_ui import ResearchMaterialsPanel
    from core import budget
    monkeypatch.setattr(budget,'FREE_MODELS',{})
    project_fixture(tmp_path); panel=ResearchMaterialsPanel(tmp_path); panel.load_project('research_project.json')
    assert 'No validated free model' in panel.capability.text()
    panel.mode.setCurrentIndex(panel.mode.findData('literature_synthesis'))
    with pytest.raises(ValueError,match='Save'):panel.validate_inputs()
    panel.save_project(); assert json.loads((tmp_path/'research_project.json').read_text())['mode']=='literature_synthesis'
    assert panel.project_state['sharing']['grants']==[]


def test_materials_layout_uses_clear_steps_and_keeps_mapping_editable(qapp,tmp_path):
    from PySide6.QtWidgets import QScrollArea
    from core.research_materials_ui import ResearchMaterialsPanel

    project=project_fixture(tmp_path)
    (tmp_path/'data/trials.csv').write_text('Metric,Value\nlatency,0.125\n',encoding='utf8')
    project['materials'][1]['path']='data/trials.csv'
    project['materials'][1]['format']='csv'
    project_path=tmp_path/'research_project.json'
    project_path.write_text(json.dumps(project),encoding='utf8')

    panel=ResearchMaterialsPanel(tmp_path)
    panel.load_project('research_project.json')
    assert [panel.steps.tabText(i) for i in range(panel.steps.count())] == [
        'Project','Materials','Review','Sharing']
    assert isinstance(panel.steps.widget(0),QScrollArea)
    assert panel.materials.isColumnHidden(4)
    assert panel.materials.horizontalScrollBarPolicy()==Qt.ScrollBarAlwaysOff
    assert panel.materials.currentRow()==0

    mapping='{"value":{"column":"Value"}}'
    panel.materials.setCurrentCell(1,0)
    panel.mapping_editor.setText(mapping)
    panel._store_mapping_editor(mapping)
    assert panel._editor_project()['materials'][1]['mapping']=={'value':{'column':'Value'}}
    panel.deleteLater()

def test_fixed_regression_packet_shows_full_csv_local_only(qapp,tmp_path):
    from core.fixed_regression_handoff import KIND
    from core.research_materials_ui import ResearchMaterialsPanel
    project=project_fixture(tmp_path)
    source=tmp_path/project['materials'][1]['path']
    source.write_text(json.dumps({'kind':KIND,'snapshots':{'dataset':'INERT_QA_CSV_MARKER'}}),encoding='utf8')
    panel=ResearchMaterialsPanel(tmp_path)
    panel.load_project('research_project.json')
    panel.validate_inputs()
    raw=next(panel.artifacts.topLevelItem(i) for i in range(panel.artifacts.topLevelItemCount())
             if 'full source CSV' in panel.artifacts.topLevelItem(i).text(0))
    assert raw.data(0,Qt.UserRole+1) is True
    assert not (raw.flags() & Qt.ItemIsSelectable)
    assert 'INERT_QA_CSV_MARKER' not in raw.toolTip(0)
