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


@pytest.fixture(autouse=True)
def isolated_provider_identity(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core import providers, storage
    # Materials authorization checks the recipient identity, not a provider
    # connection. Keep these offline tests off the user's real account/keyring.
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "test-settings.json")
    monkeypatch.setattr(providers, "current_config", lambda: SimpleNamespace(recipient="openrouter"))
    monkeypatch.setattr(storage, "get_openrouter_api_key",
                        lambda: pytest.fail("Offline material tests must not read credentials"))


def test_empty_workspace_has_no_implicit_sharing(qapp,tmp_path):
    from core.research_materials_ui import ResearchMaterialsPanel
    panel=ResearchMaterialsPanel(None)
    assert panel.project_state['sharing']['grants']==[] and panel.start_options()=={}
    with pytest.raises(ValueError):panel.load_project('research_project.json')
    panel.set_busy(True)
    assert not panel.validate_btn.isEnabled() and not panel.mode.isEnabled() and not panel.grant_btn.isEnabled()


def test_project_change_signal_observes_saved_selection_and_verified_review(qapp, tmp_path):
    from core.research_materials_ui import ResearchMaterialsPanel

    project_fixture(tmp_path)
    panel = ResearchMaterialsPanel(tmp_path)
    seen = []
    panel.projectChanged.connect(
        lambda record: seen.append((record["project_file"], panel.use_project.isChecked(), panel.preview)))
    panel.load_project("research_project.json")
    panel.validate_inputs()
    validated_preview = panel.preview
    panel.reviewer.setText("Previous reviewer")
    panel.derivations.setChecked(True)
    panel.project_path.setText("another.json")
    with pytest.raises(ValueError, match="Save"):
        panel.start_options()
    panel.load_project("research_project.json")
    assert seen == [("research_project.json", True, None),
                    ("research_project.json", True, validated_preview)]
    assert panel.observations.topLevelItem(0).checkState(0) == Qt.Unchecked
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


def test_explicit_validation_restores_read_only_with_no_new_consent(qapp,tmp_path,monkeypatch):
    from core.research_materials_ui import ResearchMaterialsPanel
    from core import crew_research, material_review
    project_fixture(tmp_path)
    panel=ResearchMaterialsPanel(tmp_path);panel.load_project("research_project.json")
    assert panel.registry is None and "Validate" in panel.feedback.text()
    receipt=material_review.receipt_path(tmp_path,panel.relative,panel.project)
    assert not receipt.exists()
    panel.validate_btn.click()
    assert panel.registry and len(panel.registry["observations"])==1
    baseline=(panel.preview,panel.inventory,panel.registry)
    stored=receipt.read_bytes()
    before=set(tmp_path.rglob("*"))
    monkeypatch.setattr(crew_research,"prepare_bundle",lambda *a:pytest.fail("No refreeze on reopen"))
    restarted=ResearchMaterialsPanel(tmp_path);restarted.load_project("research_project.json")
    assert (restarted.preview,restarted.inventory,restarted.registry)==baseline
    assert "Restored verified local validation" in restarted.feedback.text()
    assert restarted.observations.topLevelItem(0).checkState(0)==Qt.Unchecked
    assert not restarted.reviewer.text() and not restarted.derivations.isChecked()
    assert restarted.project_state["approval"] is None and restarted.project_state["sharing"]["grants"] == []
    with pytest.raises((ValueError,PermissionError)):restarted.start_options()
    assert set(tmp_path.rglob("*")) == before and receipt.read_bytes() == stored


@pytest.mark.parametrize("damage",["changed-source","missing-source","changed-frozen","missing-frozen",
                                   "tampered-receipt","rehashed-wrong-registry","legacy","different-project"])
def test_changed_or_unbound_saved_validation_requires_explicit_validate(qapp,tmp_path,monkeypatch,damage):
    from core.research_materials_ui import ResearchMaterialsPanel
    from core import crew_research, material_review, research_project
    project_fixture(tmp_path)
    panel=ResearchMaterialsPanel(tmp_path);panel.load_project("research_project.json")
    panel.validate_btn.click()
    assert panel.registry
    receipt=material_review.receipt_path(tmp_path,panel.relative,panel.project)
    source=tmp_path/"data/trials.jsonl"
    frozen=panel.preview/"research/materials/measurements.jsonl"
    selected="research_project.json"
    if damage=="changed-source":
        source.write_bytes(source.read_bytes().replace(b"0.125",b"0.500"))
    elif damage=="missing-source":
        source.unlink()
    elif damage=="changed-frozen":
        frozen.write_bytes(frozen.read_bytes().replace(b"0.125",b"0.700"))
    elif damage=="missing-frozen":
        frozen.unlink()
    elif damage in ("tampered-receipt","rehashed-wrong-registry"):
        record=json.loads(receipt.read_text(encoding="utf-8"))
        record["registry_sha256"]="0"*64
        if damage=="rehashed-wrong-registry":
            record["receipt_sha256"]=research_project.sha({k:v for k,v in record.items() if k!="receipt_sha256"})
        receipt.write_text(json.dumps(record),encoding="utf-8")
    elif damage=="legacy":
        receipt.unlink()  # old snapshots did not record completed validation
    else:
        selected="another.json"
        (tmp_path/selected).write_bytes((tmp_path/"research_project.json").read_bytes())
    before=set(tmp_path.rglob("*"))
    monkeypatch.setattr(crew_research,"prepare_bundle",lambda *a:pytest.fail("No refreeze on reopen"))
    restarted=ResearchMaterialsPanel(tmp_path);restarted.load_project(selected)
    assert restarted.preview is None and restarted.registry is None and restarted.inventory is None
    assert "Validate" in restarted.feedback.text()
    assert restarted.observations.topLevelItemCount()==0
    assert set(tmp_path.rglob("*")) == before


def test_saved_review_cannot_cross_workspace_even_with_identical_project(qapp,tmp_path):
    from shutil import copyfile, copytree
    from core.research_materials_ui import ResearchMaterialsPanel
    from core import material_review
    first=tmp_path/"first";first.mkdir();project_fixture(first)
    panel=ResearchMaterialsPanel(first);panel.load_project("research_project.json");panel.validate_inputs()
    second=tmp_path/"second";second.mkdir();project_fixture(second)
    receipt=material_review.receipt_path(first,panel.relative,panel.project)
    destination=material_review.receipt_path(second,panel.relative,panel.project)
    destination.parent.mkdir();copyfile(receipt,destination)
    copytree(panel.preview,second/"runs"/panel.preview.name)
    restarted=ResearchMaterialsPanel(second);restarted.load_project("research_project.json")
    assert restarted.registry is None and "Validate" in restarted.feedback.text()


def test_local_doi_import_is_idempotent_and_distinguishes_bibliography_from_evidence(qapp, tmp_path):
    from core.research_materials_ui import ResearchMaterialsPanel
    from core import crew_imported_citations as citations
    panel = ResearchMaterialsPanel(tmp_path)
    panel.import_doi("https://doi.org/10.1234/Example", "Methods in context")
    panel.import_doi("doi:10.1234/example", "Methods in context")
    assert panel.materials.rowCount() == 1
    path = tmp_path / panel.materials.item(0, 2).text()
    assert panel.materials.item(0, 1).text() == "reference"
    records, _, _ = citations.collect({"materials": [{"id": "example", "role": "reference",
                                                       "content": path.read_text("utf-8")}]})
    assert records[0]["doi"] == "10.1234/example"
    assert records[0]["citation_status"] == "bibliography_only"
    with pytest.raises(ValueError):
        panel.import_doi("not a DOI")
    assert panel.materials.rowCount() == 1
    assert not (tmp_path / "research_sharing.json").exists()
    panel.close()


def test_text_pdf_import_preserves_pages_and_does_not_attach_a_second_copy(qapp, tmp_path):
    import fitz
    from core.research_materials_ui import ResearchMaterialsPanel
    from core.manuscript_reviewer import load_manuscript_and_sources, check_locally
    panel = ResearchMaterialsPanel(tmp_path)
    with fitz.open() as doc:
        doc.new_page().insert_text((70, 70), "Study design")
        doc.new_page().insert_text((70, 70), "Latency was 27 ms.")
        doc.save(tmp_path / "paper.pdf")
    panel.import_file(tmp_path / "paper.pdf", "reference")
    panel.import_file(tmp_path / "paper.pdf", "reference")
    rel = panel.materials.item(0, 2).text()
    assert panel.materials.rowCount() == 1 and rel.endswith(".txt")
    (tmp_path / "draft.md").write_bytes(b"The study reports a latency of 27 ms [1].")
    text, _, sources = load_manuscript_and_sources(tmp_path, "draft.md", [rel, "paper.pdf"])
    for src in sources:
        assert src.page_starts[0] == 0 and src.text[src.page_starts[1]:].startswith("Latency")
        assert src.scope == "pdf_text"
    quote = check_locally(text, sources)["findings"][0]["source_quotes"][0]
    assert quote["page"] == 2
    with fitz.open() as blank:
        blank.new_page()
        blank.save(tmp_path / "scan.pdf")
    with pytest.raises(ValueError, match="OCR"):
        panel.import_file(tmp_path / "scan.pdf", "reference")
    with pytest.raises(ValueError, match="Reference"):
        panel.import_file(tmp_path / "paper.pdf", "measurements")
    assert panel.materials.rowCount() == 1
    panel.close()


def test_sibling_projects_in_one_workspace_reopen_distinct_approved_observations(qapp, tmp_path):
    from core.research_materials_ui import ResearchMaterialsPanel
    from core import research_results as results
    p = project_fixture(tmp_path)
    (tmp_path / "research").mkdir()
    (tmp_path / "research_project.json").unlink()
    panel = ResearchMaterialsPanel(tmp_path)
    for name in ("alpha", "beta"):
        rel = f"research/{name}.json"
        (tmp_path / rel).write_text(json.dumps({**p, "project_id": name}))
        panel.load_project(rel)
        panel.validate_inputs()
        assert panel.project_state["approval"] is None
        panel.observations.topLevelItem(0).setCheckState(0, Qt.Checked)
        panel.reviewer.setText(name)
        panel.approve_selected()
    for name in ("alpha", "beta", "alpha"):
        other = ResearchMaterialsPanel(tmp_path)
        other.load_project(f"research/{name}.json")
        approval = other.project_state["approval"]
        results.verify_approval(other.registry, approval, other.inventory["sha256"])
        assert approval["reviewer"] == name and not other.project_state["sharing"]["grants"]
        other.close()
    panel.close()
