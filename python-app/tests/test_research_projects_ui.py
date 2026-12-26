"""R1: Qt tests for ResearchProjectsPanel — workspace switching A -> B -> A, filters, rebuild, signals."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import research_sharing as SHARING
from core.research_project import freeze_materials, sha
from core.research_projects_ui import ResearchProjectsPanel
from core.research_workspace import INDEX_FILE
from core.run_spec import initialize_workspace_identity


def _app():
    return QApplication.instance() or QApplication([])


def _seed_workspace(base: Path, *, project_id: str, question: str, note_text: str, grant_openrouter: bool, run_id: str, pending_gate: str = "") -> str:
    base.mkdir(parents=True, exist_ok=True)
    ws_id = initialize_workspace_identity(base)
    note = base / "notes.md"
    note.write_text(note_text, encoding="utf-8")
    proj = {
        "schema": 1,
        "project_id": project_id,
        "question": question,
        "mode": "paper_from_existing_results",
        "materials": [{"id": "notes", "role": "reference", "path": "notes.md", "format": "text"}],
    }
    (base / "research_project.json").write_text(json.dumps(proj, indent=2), encoding="utf-8")
    run_dir = base / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    freeze_materials(proj, base, run_dir)
    manifest = {
        "id": run_id,
        "run_id": run_id,
        "question": question,
        "ts": "2026-12-25T12:00:00Z",
        "status": "awaiting_approval" if pending_gate else "needs_review",
        "execution_status": "awaiting_approval" if pending_gate else "complete",
        "task_kind": "paper",
        "project_id": project_id,
        "workspace_id": ws_id,
        "pending_gates": [pending_gate] if pending_gate else [],
        "has_report": not pending_gate,
        "dir": str(run_dir.resolve()),
        "readiness": {"state": "needs_review", "publication_ready": False},
        "calls": 1,
        "tokens": 250,
    }
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if pending_gate:
        ctx = run_dir / "context"
        ctx.mkdir(exist_ok=True)
        (ctx / "resume.json").write_text(
            json.dumps({"schema": 1, "run_id": run_id, "workspace_id": ws_id, "progress": {"pending_gates": [pending_gate]}}),
            encoding="utf-8",
        )
    if grant_openrouter:
        store = SHARING.grant(
            SHARING.empty_store(),
            {"id": "notes", "kind": "material", "sha256": sha(note.read_bytes())},
            "provider",
            "openrouter",
            reviewer="researcher",
            granted_at="2026-12-25T12:00:00Z",
        )
        (base / "research_sharing.json").write_text(json.dumps(store), encoding="utf-8")
    return ws_id


def test_empty_library_and_filter_offer_distinct_actions(tmp_path):
    _app()
    panel = ResearchProjectsPanel()
    opened = []
    panel.openMaterialsRequested.connect(opened.append)
    panel.set_workspace(tmp_path / "missing")
    assert panel.project_split.isHidden()
    panel.btn_create.click()
    assert opened == [""]
    _seed_workspace(tmp_path, project_id="example", question="How long was the trial?",
                    note_text="12 ms", grant_openrouter=False, run_id="first")
    panel.set_workspace(tmp_path)
    assert panel.empty.isHidden()
    panel.txt_filter.setText("no matching record")
    assert not panel.empty.isHidden()
    panel.btn_clear_filter.click()
    assert panel.project_list.count() == 1
    assert panel.empty.isHidden()
    panel.close()


def test_projects_panel_switches_a_b_a_clears_filter_and_rebuilds_index(tmp_path):
    _app()
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    _seed_workspace(ws_a, project_id="proj-alpha", question="Alpha millisecond question", note_text="12 ms", grant_openrouter=True, run_id="run-a1")
    _seed_workspace(ws_b, project_id="proj-beta", question="Beta second question", note_text="0.012 s", grant_openrouter=False, run_id="run-b1", pending_gate="quality")

    panel = ResearchProjectsPanel(recipient_fn=lambda: "openrouter")
    opened_materials, opened_runs, resumed_runs = [], [], []
    panel.openMaterialsRequested.connect(opened_materials.append)
    panel.openRunRequested.connect(opened_runs.append)
    panel.resumeRunRequested.connect(resumed_runs.append)

    # Load A
    panel.set_workspace(ws_a)
    assert panel.project_list.count() == 1
    assert "Alpha millisecond question" in panel.lbl_overview.text()
    assert "granted" in panel.library_list.item(0).text()
    panel.txt_filter.setText("alpha")
    assert panel.project_list.count() == 1

    # Switch to B: filter clears, B's project, pending gate, and local-only grant appear (no A leakage).
    panel.set_workspace(ws_b)
    assert panel.txt_filter.text() == ""
    assert panel.project_list.count() == 1
    assert "Beta second question" in panel.lbl_overview.text()
    assert "Alpha" not in panel.lbl_overview.text()
    assert "local-only" in panel.library_list.item(0).text()
    assert panel.btn_next_action.text() == "Review pending gate"

    # Trigger next action on B -> resumes run-b1
    panel.btn_next_action.click()
    assert len(resumed_runs) == 1 and resumed_runs[0].endswith("run-b1")

    # Delete index in A, switch back to A, rebuild and verify materials/open-run actions.
    (ws_a / INDEX_FILE).unlink()
    panel.set_workspace(ws_a)
    assert (ws_a / INDEX_FILE).is_file()
    assert "Alpha millisecond question" in panel.lbl_overview.text()
    assert "granted" in panel.library_list.item(0).text()

    panel.btn_open_materials.click()
    assert opened_materials == ["research_project.json"]
    panel.btn_open_run.click()
    assert len(opened_runs) == 1 and opened_runs[0].endswith("run-a1")
    panel.close()


def test_materials_default_folder_refresh_and_source_handoff(tmp_path):
    _app()
    _seed_workspace(tmp_path, project_id="project-a", question="How long?",
                    note_text="12 ms", grant_openrouter=True, run_id="run1")
    (tmp_path / "research").mkdir()
    (tmp_path / "research_project.json").rename(tmp_path / "research/project-a.json")
    recipient = ["openrouter"]
    panel = ResearchProjectsPanel(recipient_fn=lambda: recipient[0])
    panel.set_workspace(tmp_path)
    selected = []
    panel.reviewSourceRequested.connect(lambda name, digest: selected.append((name, digest)))
    assert panel.project_list.count() == 1
    panel.btn_review_source.click()
    assert selected == [("notes.md", sha(b"12 ms"))]
    recipient[0] = "different"
    panel.btn_refresh.click()
    assert "local-only" in panel.library_list.currentItem().text()
    (tmp_path / "notes.md").write_text("13 ms")
    panel.btn_review_source.click()
    assert len(selected) == 1
    panel.btn_refresh.click()
    panel.btn_review_source.click()
    assert selected[-1] == ("notes.md", sha(b"13 ms"))
    panel.close()


def test_inspector_notes_follow_selected_version_and_keep_older_notes(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog, QLineEdit, QPlainTextEdit, QPushButton
    from core.research_workspace import load_project_notes

    _app()
    _seed_workspace(tmp_path, project_id="project-a", question="How long?",
                    note_text="12 ms", grant_openrouter=False, run_id="run1")
    panel = ResearchProjectsPanel()
    panel.set_workspace(tmp_path)
    previews = []

    def inspect(dialog):
        preview = dialog.findChild(QPlainTextEdit)
        previews.append(preview.toPlainText())
        dialog.findChild(QLineEdit).setText("Verify observation")
        dialog.findChild(QPushButton).click()
        previews.append(preview.toPlainText())

    monkeypatch.setattr(QDialog, "exec", inspect)
    panel.btn_inspect.click()
    assert "12 ms" in previews[0] and "Verify observation" in previews[1]
    (tmp_path / "notes.md").write_text("13 ms")
    panel.btn_refresh.click()
    panel.btn_inspect.click()
    assert "Historical" in previews[2] and "13 ms" in previews[2]
    for value in (b"12 ms", b"13 ms"):
        notes = load_project_notes(tmp_path, project_id="project-a", version_sha256=sha(value))
        assert len(notes) == 1 and notes[0]["target_id"] == "notes"
    panel.close()


def test_select_historical_source_and_block_changes_before_saving(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QComboBox, QDialog, QLineEdit, QPlainTextEdit, QPushButton
    from core.research_workspace import load_project_notes

    _app()
    _seed_workspace(tmp_path, project_id="project-a", question="How long?",
                    note_text="12 ms", grant_openrouter=False, run_id="run1")
    (tmp_path / "notes.md").write_bytes(b"13 ms")
    panel = ResearchProjectsPanel()
    panel.set_workspace(tmp_path)
    events = []

    def inspect(dialog):
        preview = dialog.findChild(QPlainTextEdit)
        selector = dialog.findChild(QComboBox)
        events.append((selector.count(), preview.toPlainText()))
        selector.setCurrentIndex(1)
        events.append(preview.toPlainText())
        note = dialog.findChild(QLineEdit)
        save = dialog.findChild(QPushButton)
        note.setText("Archive note")
        save.click()
        events.append(preview.toPlainText())
        (tmp_path / "runs/run1/research/materials/notes.md").write_bytes(b"Changed")
        note.setText("Do not save")
        save.click()
        events.append(preview.toPlainText())

    monkeypatch.setattr(QDialog, "exec", inspect)
    panel.btn_inspect.click()
    assert events[0][0] == 2 and "13 ms" in events[0][1]
    assert "12 ms" in events[1] and "13 ms" not in events[1] and "Archive note" in events[2]
    assert "cannot be verified" in events[3]
    notes = load_project_notes(tmp_path)
    assert len(notes) == 1 and notes[0]["version_sha256"] == sha(b"12 ms")
    panel.close()
