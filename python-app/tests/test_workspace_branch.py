"""DATA-03: read-only open, workspace identity and restore-as-new-run branching."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["NEWSREPORTS_NO_AUTO_MODEL_REFRESH"] = "1"
_TEMP = tempfile.TemporaryDirectory(prefix="workspace-branch-tests-")
_ROOT = Path(_TEMP.name)
for _name, _sub in (("LOCALAPPDATA", "local"), ("APPDATA", "roaming"),
                    ("USERPROFILE", "home"), ("HOME", "home"), ("TEMP", "temp"), ("TMP", "temp")):
    os.environ[_name] = str(_ROOT / _sub)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_existing_results_pipeline import approved_crew  # noqa: E402


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob("*") if p.is_file()}


def _no_http(monkeypatch):
    from core import services
    monkeypatch.setattr(services.requests, "post",
                        lambda *a, **kw: pytest.fail("Restore must not send HTTP requests"))


def _make_source(base: Path) -> Path:
    from core import crew_state as CS, run_record as RR, run_history as RH
    from core.run_budget import RunBudget
    crew = approved_crew(base)
    budget = RunBudget(200000, 80, None)
    budget.reserve("req-settled", 1000, 500)
    budget.settle("req-settled", {"usage_complete": True, "prompt": 900, "total": 400})
    budget.reserve("req-pending", 2000, 1000)
    crew.production_budget = budget
    crew.max_run_seconds = 600
    crew._resume_remaining_seconds = 420
    CS.checkpoint(crew, {}, phase="layers")
    check = base / "run" / "context/checkpoint.json"
    record = json.loads(check.read_text(encoding="utf-8"))
    record["production_budget"] = budget.snapshot()
    record["remaining_run_seconds"] = 420
    check.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    frozen = base / "run/inputs/idea.md"
    frozen.parent.mkdir(parents=True, exist_ok=True)
    frozen.write_bytes((base / "idea.md").read_bytes())
    (base / "run/00_workspace_inputs.json").write_text(json.dumps([{
        "path": "idea.md", "snapshot": "inputs/idea.md", "bytes": frozen.stat().st_size,
        "sha256": RR.sha(frozen.read_bytes()),
    }]), encoding="utf-8")
    manifest = {
        "id": crew.dir.name, "run_id": crew.dir.name, "attempt_id": "attempt-1",
        "summary_version": RH.SUMMARY_VERSION, "status": "paused",
        "question": crew.question, "dir": str(crew.dir),
        "workspace_root": str(base), "has_report": False,
    }
    manifest["commit_id"] = RR.commit_id_for(manifest)
    (crew.dir / "run.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (crew.dir / "run_header.json").write_text(RH.build_header(crew.dir, manifest), encoding="utf-8")
    return crew.dir


def test_checkpoint_and_resume_json_carry_explicit_workspace_id(tmp_path):
    from core import run_spec as RS, workspace_branch as WB
    base = tmp_path / "A"
    base.mkdir()
    run = _make_source(base)
    check = json.loads((run / "context/checkpoint.json").read_text(encoding="utf-8"))
    resume = json.loads((run / "context/resume.json").read_text(encoding="utf-8"))
    expected = RS.workspace_identity(base)
    assert check["workspace_id"] == expected
    assert resume["workspace_id"] == expected
    assert WB.checkpoint_workspace_id(check) == expected
    assert WB.checkpoint_workspace_id({"workspace_root": str(base)}) == ""


def test_inspect_run_blocks_foreign_and_legacy_workspaces_without_writes(tmp_path):
    from core import workspace_branch as WB
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir(); b.mkdir()
    run = _make_source(a)
    before = _snapshot(a)
    same = WB.inspect_run(run, active_workspace=a)
    assert same["read_only"] is False and same["can_resume"]
    foreign = WB.inspect_run(run, active_workspace=b)
    assert foreign["read_only"] is True and foreign["can_resume"] is False
    assert foreign["can_restore"] is True
    assert any("another workspace" in reason for reason in foreign["reasons"])
    check = run / "context/checkpoint.json"
    record_text = check.read_text(encoding="utf-8")
    record = json.loads(record_text)
    del record["workspace_id"]
    check.write_text(json.dumps(record), encoding="utf-8")
    legacy = WB.inspect_run(run, active_workspace=a)
    check.write_text(record_text, encoding="utf-8")
    assert legacy["read_only"] is True
    assert any("no workspace_id" in reason for reason in legacy["reasons"])
    assert _snapshot(a) == before


def test_recreating_workspace_at_same_path_does_not_authorize_old_runs(tmp_path, monkeypatch):
    import shutil
    from core import run_spec as RS, workspace as WS, workspace_branch as WB

    root = tmp_path / "workspace"
    root.mkdir()
    source = _make_source(root)
    old_id = RS.workspace_identity(root)
    archive = tmp_path / "archive"
    root.rename(archive)
    assert RS.workspace_identity(archive) == old_id
    run = root / "runs" / source.name
    shutil.copytree(archive / source.name, run)
    monkeypatch.setattr(WS, "active_base", lambda: root)
    before = _snapshot(root)
    assert not WB.inspect_run(run, active_workspace=root)["can_resume"]
    with pytest.raises(PermissionError):
        WB.writable_checkpoint(run)
    assert _snapshot(root) == before
    replacement = RS.initialize_workspace_identity(root)
    assert replacement and replacement != old_id
    assert RS.workspace_identity(root) == replacement
    with pytest.raises(PermissionError):
        WB.writable_checkpoint(run)


def test_running_crew_cannot_rebind_after_identity_changes(tmp_path):
    from core import crew_state as CS, run_spec as RS
    from core.crew import Crew

    crew = Crew("Study", "offline", workspace_base=tmp_path, out_dir=tmp_path / "run",
                long_run=True, task_kind="survey", run_experiments=False, allow_run=False)
    CS.checkpoint(crew, {}, phase="layers")
    (tmp_path / RS.IDENTITY_FILE).write_bytes(RS.identity_bytes(RS.new_workspace_identity()))
    before = _snapshot(tmp_path)
    with pytest.raises(PermissionError, match="identity changed"):
        CS.checkpoint(crew, {}, phase="write")
    with pytest.raises(PermissionError, match="another workspace"):
        CS.resume(crew.dir, "offline")
    assert _snapshot(tmp_path) == before


def test_legacy_path_digest_can_only_restore_a_verified_project(tmp_path, monkeypatch):
    import hashlib
    from core import run_spec as RS, workspace as WS, workspace_branch as WB

    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir()
    b.mkdir()
    run = _make_source(a)
    source = a / "runs" / "run"
    source.parent.mkdir()
    run.rename(source)
    (a / RS.IDENTITY_FILE).unlink()
    check = source / WB.CHECKPOINT_FILE
    record = json.loads(check.read_bytes())
    record["workspace_id"] = "ws-" + hashlib.sha256(str(a).encode()).hexdigest()[:24]
    check.write_text(json.dumps(record), encoding="utf8")
    monkeypatch.setattr(WS, "active_base", lambda: a)
    before = _snapshot(a)
    assert WB.inspect_run(source, active_workspace=a)["read_only"]
    with pytest.raises(PermissionError):
        WB.writable_checkpoint(source)
    branch = WB.restore_as_new_run(source, b)
    assert branch["ok"], branch["assessment"]["reasons"]
    assert _snapshot(a) == before
    assert RS.workspace_identity(b).startswith("ws-v2-")
    marker = json.loads((Path(branch["branch_dir"]) / WB.RESUME_FILE).read_bytes())
    assert marker["workspace_root"] == str(b) and marker["workspace_id"] == RS.workspace_identity(b)


def test_restored_topic_uses_a_new_history_identity_on_first_save(tmp_path):
    from core import crew_state as CS, workspace_branch as WB
    from core.crew import Crew
    base = tmp_path / "workspace"
    base.mkdir()
    branch = base / "runs/branch-test"
    crew = Crew("Review a topic", "offline", workspace_base=base, out_dir=branch,
                long_run=True, task_kind="survey", run_experiments=False, allow_run=False)
    CS.checkpoint(crew, {}, phase="layers")
    path = branch / WB.CHECKPOINT_FILE
    record = json.loads(path.read_text(encoding="utf8"))
    record.update(branch_id=branch.name, source_run="run-source")
    path.write_text(json.dumps(record), encoding="utf8")
    restored = CS.resume(branch, "offline", expected_workspace_id=WB.workspace_id_for(base))
    assert restored.run_id == branch.name != crew.run_id
    CS.checkpoint(restored, {}, phase="layers")
    assert json.loads(path.read_text(encoding="utf8"))["state"]["run_id"] == branch.name


def test_restore_as_new_run_preserves_budget_receipts_and_keeps_A_immutable(tmp_path, monkeypatch):
    from core import run_spec as RS, workspace as WS, workspace_branch as WB
    from core import research_sharing as S, sharing_store as SS
    _no_http(monkeypatch)
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir(); b.mkdir()
    run = _make_source(a)
    a_before, b_before = _snapshot(a), _snapshot(b)
    original_root = WS.root()

    result = WB.restore_as_new_run(run, b)
    assert result["ok"], result["assessment"]["reasons"]
    branch = Path(result["branch_dir"])
    assert branch.parent == b / "runs"
    assert branch.name.startswith("branch-") and branch.name != run.name
    assert WS.root() == original_root
    assert _snapshot(a) == a_before
    assert b_before.keys() <= _snapshot(b).keys()

    meta = json.loads((branch / WB.BRANCH_FILE).read_text(encoding="utf-8"))
    assert meta["source_run_id"] == run.name
    assert meta["source_workspace_id"] == RS.workspace_identity(a)
    assert meta["destination_workspace_id"] == RS.workspace_identity(b)
    assert meta["inherited_permissions"] == [] and meta["requires_reapproval"]
    assert (branch / "run.json").read_bytes() == (run / "run.json").read_bytes()
    assert (branch / "run_header.json").read_bytes() == (run / "run_header.json").read_bytes()
    check = json.loads((branch / "context/checkpoint.json").read_text(encoding="utf-8"))
    assert check["workspace_id"] == RS.workspace_identity(b)
    assert check["workspace_root"] == str(b)
    assert check["production_budget"] == json.loads(
        (run / "context/checkpoint.json").read_text(encoding="utf-8"))["production_budget"]
    assert check["remaining_run_seconds"] == 420
    pending = [r for r in check["production_budget"]["receipts"] if not r["settled"]]
    assert len(pending) == 1
    grants = json.loads((b / SS.SHARING_FILE).read_text(encoding="utf-8"))
    assert grants["grants"] == [] and grants["revocations"] == []
    assert (branch / "inputs/idea.md").read_bytes() == (run / "inputs/idea.md").read_bytes()


@pytest.mark.parametrize("source_available", [True, False])
def test_backup_branch_requires_new_grants_and_resumes_after_reapproval(tmp_path, monkeypatch, source_available):
    from core import backup, crew_state as CS, workspace_branch as WB
    from core import research_sharing as S, sharing_store as SS

    _no_http(monkeypatch)
    a, b, package = tmp_path / "A", tmp_path / "B", tmp_path / "package"
    a.mkdir()
    run = _make_source(a)
    before = _snapshot(a)
    backup.create_backup(package, profile_dir=tmp_path / "profile-a", workspace_dir=a,
                         legacy_runs_dir=tmp_path / "legacy-a")
    backup.restore_backup(package, profile_dir=tmp_path / "profile-b", workspace_dir=b,
                          legacy_runs_dir=tmp_path / "legacy-b")
    copy = b / run.name
    original = SS.read_store(a)[0]
    # A pre-existing grant store can contain the very same records as A.
    # It must not make this new branch sendable without fresh consent.
    SS.update_store(b, lambda _: original)
    archive = tmp_path / "moved"
    if not source_available:
        a.rename(archive)
    assert WB.inspect_run(copy, active_workspace=b)["read_only"]
    result = WB.restore_as_new_run(copy, b)
    assert result["ok"], result["assessment"]["reasons"]
    branch = Path(result["branch_dir"])
    identity = WB.workspace_id_for(b)
    with pytest.raises(PermissionError):
        CS.resume(branch, "offline", expected_workspace_id=identity)
    fresh = S.empty_store()
    for grant in original["grants"]:
        fresh = S.grant(fresh, grant["artifact"], grant["scope"], grant["recipient"],
                        reviewer="Destination reviewer", granted_at="2026-12-24T12:00:00Z")
    def add_destination_grants(store):
        store["grants"].extend(fresh["grants"])
        return store
    SS.update_store(b, add_destination_grants)
    resumed = CS.resume(branch, "offline", expected_workspace_id=identity)
    assert resumed.run_id == branch.name and not resumed.allow_run
    assert {item["id"] for item in resumed.research_grants["grants"]} == {item["id"] for item in fresh["grants"]}
    CS.checkpoint(resumed, resumed._resume_checkpoint["context"], phase="layers")
    reloaded = CS.resume(branch, "offline", expected_workspace_id=identity)
    assert {item["id"] for item in reloaded.research_grants["grants"]} == {item["id"] for item in fresh["grants"]}
    assert _snapshot(a if source_available else archive) == before
    material = b / "data/trials.jsonl"
    original_bytes = material.read_bytes()
    material.write_bytes(original_bytes + b" ")
    with pytest.raises(ValueError, match="material changed"):
        CS.resume(branch, "offline", expected_workspace_id=identity)
    material.write_bytes(original_bytes)
    SS.update_store(b, lambda store: S.revoke(store, fresh["grants"][0]["id"],
                                               revoked_at="2026-12-24T12:01:00Z"))
    with pytest.raises(PermissionError):
        CS.resume(branch, "offline", expected_workspace_id=identity)


def test_restore_refusals_change_nothing_and_send_nothing(tmp_path, monkeypatch):
    from core import workspace_branch as WB, research_sharing as S
    _no_http(monkeypatch)
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir(); b.mkdir()
    run = _make_source(a)
    # Same-workspace refusal.
    same = WB.restore_as_new_run(run, a)
    assert not same["ok"] and any("same workspace" in r for r in same["assessment"]["reasons"])

    # Duplicate name is not a blocker: a fresh branch ID is allocated.
    first = WB.restore_as_new_run(run, b)
    assert first["ok"]
    second = WB.restore_as_new_run(run, b)
    assert second["ok"] and second["branch_dir"] != first["branch_dir"]
    assert second["assessment"]["duplicate_name"]

    def assert_refused(mutate, expect):
        before_a, before_b = _snapshot(a), _snapshot(b)
        mutate()
        mid_a, mid_b = _snapshot(a), _snapshot(b)
        result = WB.restore_as_new_run(run, b)
        assert not result["ok"], result
        assert any(expect in reason for reason in result["assessment"]["reasons"]), result["assessment"]["reasons"]
        assert _snapshot(a) == mid_a
        assert _snapshot(b) == mid_b
        assert (b / "runs").is_dir()  # no new branch directory

    def revoke_grants():
        path = a / "research_sharing.json"
        store = json.loads(path.read_text(encoding="utf-8"))
        for grant in list(store["grants"]):
            store = S.revoke(store, grant["id"], revoked_at="2026-11-21T01:00:00Z")
        path.write_text(json.dumps(store), encoding="utf-8")
    assert_refused(revoke_grants, "project, approval or grants")

    def break_receipt():
        (run / "run.json").unlink()
    assert_refused(break_receipt, "receipt")

    def change_byte():
        (a / "research_inventory.json").write_text("{}", encoding="utf-8")
    assert_refused(change_byte, "project, approval or grants")


def test_restore_preview_uses_latest_usage_and_shortest_time(tmp_path, monkeypatch):
    from core import workspace_branch as WB, run_budget
    _no_http(monkeypatch)
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir()
    b.mkdir()
    run = _make_source(a)
    record = json.loads((run / WB.CHECKPOINT_FILE).read_bytes())
    budget = run_budget.RunBudget.restore(record["production_budget"], deadline=None)
    budget.reserve("new-pending", 1500, 750)
    usage = {"production_budget": budget.snapshot(), "remaining_run_seconds": 275}
    path = run / WB.USAGE_FILE
    path.write_text(json.dumps(usage), encoding="utf-8")
    preview = WB.assess_restore(run, b)
    assert preview["ok"]
    assert preview["budget"]["used_requests"] == 3
    assert preview["budget"]["pending_receipts"] == 2
    assert preview["budget"]["remaining_run_seconds"] == 275
    assert "3/80" in preview["impact"] and "275" in preview["impact"]
    usage["remaining_run_seconds"] = 595
    path.write_text(json.dumps(usage), encoding="utf-8")
    assert WB.assess_restore(run, b)["budget"]["remaining_run_seconds"] == 420
    for invalid in ["{", "{}", json.dumps({"production_budget": run_budget.RunBudget(200000, 80).snapshot()})]:
        path.write_text(invalid, encoding="utf-8")
        before = _snapshot(tmp_path)
        result = WB.restore_as_new_run(run, b)
        assert not result["ok"] and result["assessment"]["checks"]["budget"] == "failed"
        assert before == _snapshot(tmp_path)


def test_destination_project_conflict_after_preview_refuses_without_writes(tmp_path, monkeypatch):
    from core import workspace_branch as WB
    _no_http(monkeypatch)
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir()
    b.mkdir()
    run = _make_source(a)
    assert WB.assess_restore(run, b)["ok"]
    (b / "research_project.json").write_text('{"local": true}', encoding="utf-8")
    before = _snapshot(tmp_path)
    result = WB.restore_as_new_run(run, b)
    assert not result["ok"]
    assert "destination_project" in result["assessment"]["checks"]
    assert _snapshot(tmp_path) == before
    assert not (b / "runs").exists()


@pytest.mark.parametrize("failure", ["stage", "project", "publish"])
def test_restore_write_failure_leaves_no_partial_branch(tmp_path, monkeypatch, failure):
    from core import workspace_branch as WB, atomic_io
    _no_http(monkeypatch)
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir()
    b.mkdir()
    run = _make_source(a)
    before = _snapshot(tmp_path)
    write = atomic_io.atomic_write
    rename = Path.rename

    def fault(path, data):
        if ((failure == "stage" and path.name == "run.json")
                or (failure == "project" and path.name == "research_sharing.json")):
            raise OSError("Disk full")
        return write(path, data)

    def publish(path, target):
        if failure == "publish" and target.parent == b / "runs":
            raise OSError("Disk full")
        return rename(path, target)

    monkeypatch.setattr(atomic_io, "atomic_write", fault)
    monkeypatch.setattr(Path, "rename", publish)
    with pytest.raises(OSError, match="Disk full"):
        WB.restore_as_new_run(run, b)
    assert _snapshot(tmp_path) == before
    assert not list(b.glob(".ws-restore-*"))
    assert not list(b.glob("runs/branch-*"))


def test_restore_when_A_is_missing_uses_frozen_snapshots(tmp_path, monkeypatch):
    import shutil
    from core import workspace_branch as WB
    _no_http(monkeypatch)
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir(); b.mkdir()
    run = _make_source(a)
    frozen = tmp_path / "frozen-run"
    shutil.copytree(run, frozen)
    shutil.rmtree(a)
    b_before = _snapshot(b)
    result = WB.restore_as_new_run(frozen, b)
    assert result["ok"], result["assessment"]["reasons"]
    assert result["assessment"]["source_workspace_available"] is False
    assert b_before.keys() <= _snapshot(b).keys()
    (frozen / "inputs/idea.md").write_text("tampered", encoding="utf-8")
    refused = WB.restore_as_new_run(frozen, b)
    assert not refused["ok"] and any("snapshot" in r for r in refused["assessment"]["reasons"])


def test_resume_guard_rejects_foreign_workspace_id_without_writes(tmp_path):
    from core import crew_state as CS, run_spec as RS
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir(); b.mkdir()
    run = _make_source(a)
    before = _snapshot(a)
    with pytest.raises(PermissionError, match="another workspace"):
        CS.resume(run, "offline", expected_workspace_id=RS.initialize_workspace_identity(b))
    assert _snapshot(a) == before
    check = run / "context/checkpoint.json"
    original = check.read_text(encoding="utf-8")
    record = json.loads(original)
    del record["workspace_id"]
    check.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(PermissionError, match="no workspace_id"):
        CS.resume(run, "offline", expected_workspace_id=RS.workspace_identity(a))
    check.write_text(original, encoding="utf-8")


def test_authoring_read_only_blocks_grants_without_writes(tmp_path):
    from PySide6.QtWidgets import QApplication
    from core import research_authoring_ui as AU
    assert QApplication.instance() or QApplication([])
    a = tmp_path / "A"
    a.mkdir()
    run = _make_source(a)
    before = _snapshot(a)
    window = SimpleNamespace(_crew_run_dir=str(run), _crew_run_read_only=True)
    from core.research_authoring_ui import ConferenceAuthoringPanel
    panel = ConferenceAuthoringPanel(lambda: None, lambda: None)
    controller = AU.AuthoringController(window, panel)
    controller._action(controller.grant_assets)
    assert "Open read-only" in panel.status.toPlainText()
    assert _snapshot(a) == before
