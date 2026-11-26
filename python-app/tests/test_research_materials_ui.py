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
    panel.mode.setCurrentText('literature_synthesis')
    with pytest.raises(ValueError,match='Save'):panel.validate_inputs()
    panel.save_project(); assert json.loads((tmp_path/'research_project.json').read_text())['mode']=='literature_synthesis'
    assert panel.project_state['sharing']['grants']==[]
