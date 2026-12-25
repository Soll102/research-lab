"""R1: AI Research Workspace tests — verified linking, source versions, sharing, notes and rebuildable index."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import research_sharing as SHARING
from core.research_project import freeze_materials, sha
from core.research_workspace import (
    INDEX_FILE,
    discover_projects,
    link_workspace_runs,
    load_project_notes,
    load_workspace_index,
    rebuild_workspace_index,
    save_project_note,
)
from core.run_spec import initialize_workspace_identity


def _write_project(base: Path, rel: str, *, project_id: str, question: str, materials: list[dict], mode: str = "paper_from_existing_results") -> dict:
    record = {
        "schema": 1,
        "project_id": project_id,
        "question": question,
        "mode": mode,
        "materials": materials,
    }
    target = base / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def _write_run(
    base: Path,
    run_id: str,
    *,
    workspace_id: str,
    project: dict | None,
    question: str,
    ts: str = "2026-12-25T10:00:00Z",
    execution_status: str = "complete",
    pending_gates: list[str] | None = None,
    open_issues: int = 0,
    freeze: bool = True,
    with_resume: bool = False,
) -> Path:
    run_dir = base / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    if project is not None and freeze:
        freeze_materials(project, base, run_dir)
    manifest = {
        "id": run_id,
        "run_id": run_id,
        "question": question,
        "ts": ts,
        "status": "needs_review" if execution_status == "complete" else execution_status,
        "execution_status": execution_status,
        "task_kind": "paper",
        "project_id": project["project_id"] if project else None,
        "workspace_id": workspace_id,
        "pending_gates": list(pending_gates or []),
        "has_report": execution_status == "complete",
        "dir": str(run_dir.resolve()),
        "readiness": {"state": "needs_review", "publication_ready": False},
        "calls": 2,
        "tokens": 400,
    }
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if with_resume:
        ctx = run_dir / "context"
        ctx.mkdir(exist_ok=True)
        (ctx / "resume.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "run_id": run_id,
                    "workspace_id": workspace_id,
                    "progress": {"pending_gates": list(pending_gates or [])},
                }
            ),
            encoding="utf-8",
        )
    if open_issues:
        (run_dir / "08d_article_audit.json").write_text(
            json.dumps({"issues": open_issues, "assessed": 10}),
            encoding="utf-8",
        )
    return run_dir


def test_two_workspaces_with_same_filename_stay_isolated_and_rebuild_index(tmp_path):
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()
    ws_a_id = initialize_workspace_identity(ws_a)
    ws_b_id = initialize_workspace_identity(ws_b)

    # Identical relative filename "notes.md" in both workspaces with different content & DOIs.
    (ws_a / "notes.md").write_text("Latency 12.4 ms. DOI: 10.1000/alpha-1\n", encoding="utf-8")
    (ws_b / "notes.md").write_text("Latency 0.0124 s. DOI: 10.1000/beta-2\n", encoding="utf-8")

    proj_a = _write_project(
        ws_a,
        "research_project.json",
        project_id="proj-shared-name",
        question="Question A about millisecond latency",
        materials=[{"id": "notes", "role": "reference", "path": "notes.md", "format": "text"}],
    )
    proj_b = _write_project(
        ws_b,
        "research_project.json",
        project_id="proj-shared-name",
        question="Question B about second latency",
        materials=[{"id": "notes", "role": "reference", "path": "notes.md", "format": "text"}],
    )

    _write_run(ws_a, "run-a1", workspace_id=ws_a_id, project=proj_a, question=proj_a["question"], open_issues=3)
    # Also place a foreign run (with ws_a's workspace_id) inside ws_b: must stay unlinked read-only!
    _write_run(ws_b, "run-foreign", workspace_id=ws_a_id, project=proj_b, question=proj_b["question"], freeze=False)
    _write_run(
        ws_b,
        "run-b1",
        workspace_id=ws_b_id,
        project=proj_b,
        question=proj_b["question"],
        execution_status="awaiting_approval",
        pending_gates=["quality"],
        with_resume=True,
    )

    # Grant sharing ONLY in ws_a for openrouter.
    v_a_sha = sha((ws_a / "notes.md").read_bytes())
    store_a = SHARING.grant(
        SHARING.empty_store(),
        {"id": "notes", "kind": "material", "sha256": v_a_sha},
        "provider",
        "openrouter",
        reviewer="researcher",
        granted_at="2026-12-25T10:00:00Z",
    )
    (ws_a / "research_sharing.json").write_text(json.dumps(store_a), encoding="utf-8")

    # Save a version-bound note in ws_a.
    save_project_note(
        ws_a,
        project_id="proj-shared-name",
        target_kind="source",
        target_id="notes",
        version_sha256=v_a_sha,
        text="Check millisecond unit conversion.",
    )

    idx_a = rebuild_workspace_index(ws_a, recipient="openrouter")
    idx_b = rebuild_workspace_index(ws_b, recipient="openrouter")

    # A has 1 verified run, review_issues next action, openrouter grant active, and 1 note.
    ov_a = idx_a["projects"]["proj-shared-name"]
    assert ov_a["next_action"] == "review_issues"
    assert ov_a["open_issues_count"] == 3
    assert len(ov_a["linked_runs"]) == 1
    assert ov_a["library"][0]["doi"] == "10.1000/alpha-1"
    assert ov_a["library"][0]["versions"][0]["stored_locally"] is True
    assert ov_a["library"][0]["versions"][0]["granted_for_recipient"] is True

    # B has 1 verified run (approve_gate), 1 foreign run quarantined as read-only, 0 grants, 0 notes.
    ov_b = idx_b["projects"]["proj-shared-name"]
    assert ov_b["next_action"] == "approve_gate"
    assert ov_b["next_action_run_id"] == "run-b1"
    assert len(ov_b["linked_runs"]) == 1
    assert len(idx_b["unlinked_read_only"]) == 1
    assert idx_b["unlinked_read_only"][0]["read_only_reason"] == "workspace_id_mismatch"
    assert ov_b["library"][0]["doi"] == "10.1000/beta-2"
    assert ov_b["library"][0]["versions"][0]["stored_locally"] is True
    assert ov_b["library"][0]["versions"][0]["granted_for_recipient"] is False
    assert load_project_notes(ws_b, project_id="proj-shared-name") == []
    assert len(load_project_notes(ws_a, project_id="proj-shared-name", version_sha256=v_a_sha)) == 1

    # Deleting the derived index and rebuilding yields the exact same canonical hash.
    index_path = ws_a / INDEX_FILE
    assert index_path.is_file()
    index_path.unlink()
    rebuilt_a = load_workspace_index(ws_a, recipient="openrouter")
    assert rebuilt_a["sha256"] == idx_a["sha256"]


def test_modified_source_keeps_frozen_version_pinned_and_flags_recheck(tmp_path):
    ws_id = initialize_workspace_identity(tmp_path)
    src = tmp_path / "data.md"
    src.write_text("Original v1 text", encoding="utf-8")
    v1_sha = sha(src.read_bytes())

    proj = _write_project(
        tmp_path,
        "research_project.json",
        project_id="proj-ver",
        question="Track source revisions accurately",
        materials=[{"id": "src-doc", "role": "reference", "path": "data.md", "format": "text"}],
    )
    _write_run(tmp_path, "run-1", workspace_id=ws_id, project=proj, question=proj["question"])

    # Grant sharing only for v1.
    store = SHARING.grant(
        SHARING.empty_store(),
        {"id": "src-doc", "kind": "material", "sha256": v1_sha},
        "provider",
        "openrouter",
        reviewer="researcher",
        granted_at="2026-12-25T10:00:00Z",
    )
    (tmp_path / "research_sharing.json").write_text(json.dumps(store), encoding="utf-8")

    # Now edit data.md on disk to v2.
    src.write_text("Edited v2 text", encoding="utf-8")
    v2_sha = sha(src.read_bytes())
    assert v1_sha != v2_sha

    idx = rebuild_workspace_index(tmp_path, recipient="openrouter", write_cache=False)
    entry = idx["projects"]["proj-ver"]["library"][0]
    assert entry["status"] == "modified"
    assert entry["needs_recheck"] is True
    assert entry["current_sha256"] == v2_sha

    by_hash = {v["sha256"]: v for v in entry["versions"]}
    assert set(by_hash) == {v1_sha, v2_sha}
    # Historical v1 stays pinned to run-1 and keeps its grant; v2 has no runs and NO inherited grant!
    assert by_hash[v1_sha]["seen_in_runs"] == ["run-1"]
    assert by_hash[v1_sha]["is_current"] is False
    assert by_hash[v1_sha]["granted_for_recipient"] is True
    assert by_hash[v2_sha]["seen_in_runs"] == []
    assert by_hash[v2_sha]["is_current"] is True
    assert by_hash[v2_sha]["granted_for_recipient"] is False


def test_duplicate_project_ids_block_auto_linking(tmp_path):
    ws_id = initialize_workspace_identity(tmp_path)
    (tmp_path / "a.md").write_text("A", encoding="utf-8")
    mats = [{"id": "doc-a", "role": "reference", "path": "a.md", "format": "text"}]
    proj = _write_project(tmp_path, "research_project.json", project_id="dup-proj", question="First copy", materials=mats)
    _write_project(tmp_path, "projects/second.json", project_id="dup-proj", question="Second copy", materials=mats)
    _write_run(tmp_path, "run-dup", workspace_id=ws_id, project=proj, question="First copy")

    disc = discover_projects(tmp_path)
    assert disc.duplicate_project_ids == ("dup-proj",)
    linked, unlinked = link_workspace_runs(tmp_path, disc)
    assert "dup-proj" not in linked
    assert len(unlinked) == 1
    assert unlinked[0].read_only_reason == "duplicate_project_id"


def test_research_workspace_has_no_qt_http_or_benchmark_imports():
    path = ROOT / "core" / "research_workspace.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = {"PySide6", "PyQt5", "PyQt6", "qtpy", "httpx", "requests", "urllib", "benchmarks", "providers", "services"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden
