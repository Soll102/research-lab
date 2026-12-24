"""DATA-03: read-only run inspection and restore-as-new-run branching.

Never calls workspace.set_root(), never writes to the source workspace A, and
never performs HTTP. A branch gets a fresh ID under destination B, keeps A
immutable, preserves budget/time receipts, and does not inherit code-run or
data-send permissions.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
import time
from uuid import uuid4

BRANCH_SCHEMA = 1
BRANCH_FILE = "context/workspace_branch.json"
CHECKPOINT_FILE = "context/checkpoint.json"
RESUME_FILE = "context/resume.json"
USAGE_FILE = "context/usage_checkpoint.json"
MANIFEST_FILE = "run.json"
HEADER_FILE = "run_header.json"
INPUTS_FILE = "00_workspace_inputs.json"
# Project state needed to reconcile a branch at B; sharing grants are NOT copied.
PROJECT_STATE_FILES = (
    "research_project.json", "research_inventory.json", "research_registry.json",
    "research_approval.json", "research/manuscript_contract.json",
)
MAX_BRANCH_BYTES = 64 * 1024 * 1024


class BranchError(ValueError):
    """A restore was refused before any write or provider call."""


def _read_json(path: Path, *, limit: int = MAX_BRANCH_BYTES) -> dict | None:
    try:
        if path.stat().st_size > limit:
            return None
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError:
        return None
    if len(data) > limit:
        return None
    try:
        record = json.loads(data.decode("utf-8"))
    except (UnicodeError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _safe_rel(path: Path, root: Path) -> str | None:
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        return None
    if (not rel or Path(rel).is_absolute() or ".." in Path(rel).parts or ":" in rel
            or path.resolve() != path):
        return None
    return rel


def _project_additions(source_root: Path | None, dest: Path) -> dict[str, bytes]:
    """Only install missing project files. Never merge different project states."""
    from . import research_project as RP, research_sharing as S, sharing_store as SS
    additions = {}
    for rel in PROJECT_STATE_FILES if source_root else ():
        origin = RP.unlinked(source_root, rel)
        if not origin.is_file():
            continue
        target = RP.unlinked(dest, rel)
        data = origin.read_bytes()
        if target.exists():
            if not target.is_file() or target.read_bytes() != data:
                raise BranchError(f"Destination has conflicting project data: {rel}")
        else:
            additions[rel] = data
    sharing = RP.unlinked(dest, SS.SHARING_FILE)
    if not sharing.exists():
        additions[SS.SHARING_FILE] = json.dumps(S.empty_store(), indent=2).encode("utf-8")
    return additions


def _publish_branch(staged: Path, target: Path, additions: dict[str, bytes]) -> None:
    """Publish the complete run last. Refuse files created during restore."""
    from . import atomic_io, research_project as RP
    dest = target.parent.parent
    created = []
    try:
        for rel, data in additions.items():
            pending = staged.parent / "project" / rel
            atomic_io.atomic_write(pending, data)
            path = RP.unlinked(dest, rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            # On Windows rename refuses an existing file. POSIX rename would
            # replace it, so link the staged inode exclusively there.
            if os.name == "nt":
                pending.rename(path)
            else:
                os.link(pending, path)
            created.append((path, data))
        target.parent.mkdir(exist_ok=True)
        staged.rename(target)
    except OSError:
        for path, data in reversed(created):
            if path.is_file() and path.read_bytes() == data:
                path.unlink()
        raise


def workspace_id_for(base: str | Path) -> str:
    from . import run_spec as RS
    return RS.workspace_identity(base)


def checkpoint_workspace_id(record: dict | None) -> str:
    """Return only an explicit workspace_id; never infer one from a path or name."""
    if not isinstance(record, dict):
        return ""
    value = record.get("workspace_id")
    return value if isinstance(value, str) and value.startswith("ws-") else ""


def _receipt_check(run_dir: Path) -> tuple[bool, str]:
    from . import run_record as RR
    manifest = _read_json(run_dir / MANIFEST_FILE)
    if manifest is None:
        return False, "Missing or unreadable run.json receipt"
    try:
        RR.validate_manifest(manifest)
    except (ValueError, KeyError, TypeError) as exc:
        return False, f"Invalid run.json receipt: {exc}"
    header = _read_json(run_dir / HEADER_FILE)
    if header is None:
        return False, "Missing or unreadable run_header.json receipt"
    if header.get("commit_id") != manifest.get("commit_id"):
        return False, "run_header.json disagrees with run.json commit"
    return True, "Receipts present and consistent"


def _budget_summary(record: dict, run_dir: Path) -> tuple[dict, str]:
    from . import run_budget as RB
    from . import crew_state as CS
    try:
        usage = CS.read_json(run_dir, USAGE_FILE) if (run_dir / USAGE_FILE).exists() else None
        restored, remaining = RB.restore_limits(record, usage)
    except (ValueError, KeyError, TypeError, OSError, OverflowError) as exc:
        return {}, f"Invalid production budget receipt: {exc}"
    if restored is None:
        return {}, "No production budget receipt in checkpoint"
    prior = restored.snapshot()
    receipts = prior.get("receipts") or []
    pending = sum(1 for r in receipts if isinstance(r, dict) and not r.get("settled"))
    return {
        "used_requests": prior.get("requests", 0),
        "max_requests": prior.get("max_requests", 0),
        "actual_tokens": prior.get("actual_tokens", 0),
        "remaining_tokens": prior.get("remaining_tokens", 0),
        "pending_receipts": pending,
        "remaining_run_seconds": remaining,
        "max_run_seconds": record.get("max_run_seconds", 0),
    }, "Used, pending and elapsed budget receipts preserved"


def inspect_run(run_dir: str | Path, *, active_workspace: str | Path | None = None) -> dict:
    """Pure read: describe a run's identity and whether it is read-only here."""
    run = Path(run_dir).resolve() if run_dir else Path()
    record = _read_json(run / CHECKPOINT_FILE) if run.is_dir() else None
    identity = checkpoint_workspace_id(record)
    source_root = str(record.get("workspace_root") or "") if record else ""
    try:
        current_id = workspace_id_for(active_workspace) if active_workspace else ""
    except (OSError, ValueError):
        current_id = ""
    checks = {}
    reasons = []
    if not run.is_dir():
        reasons.append("Run folder is missing")
        checks["run"] = "missing"
    elif record is None:
        reasons.append("Checkpoint is missing or unreadable")
        checks["checkpoint"] = "missing"
    else:
        checks["checkpoint"] = "present"
    if not identity:
        reasons.append("Legacy run has no workspace_id; view only until reconciled")
        checks["workspace_id"] = "missing"
    else:
        checks["workspace_id"] = identity
    if active_workspace is not None and identity and (current_id != identity or (
            source_root and Path(source_root).resolve() != Path(active_workspace).resolve())):
        reasons.append("Run belongs to another workspace; open read-only or restore as a new run")
        checks["workspace_match"] = "different"
    elif active_workspace is not None and identity:
        checks["workspace_match"] = "same"
    elif active_workspace is not None:
        checks["workspace_match"] = "unverified"
    return {
        "run_dir": str(run),
        "workspace_id": identity,
        "workspace_root": source_root,
        "active_workspace": str(Path(active_workspace).resolve()) if active_workspace else "",
        "active_workspace_id": current_id,
        "read_only": bool(reasons),
        "can_resume": not reasons,
        "can_restore": bool(identity and run.is_dir() and record is not None),
        "checks": checks,
        "reasons": reasons,
    }


def writable_checkpoint(run_dir: str | Path) -> dict:
    """Authorize writes against the currently selected workspace, never the UI cache."""
    from . import research_project as P, workspace as WS
    root = WS.active_base().resolve()
    run = Path(run_dir).absolute()
    if run != P.unlinked(root, f"runs/{run.name}") or not run.is_dir():
        raise PermissionError("Open read-only: this run is outside the active workspace.")
    record = _read_json(P.unlinked(run, CHECKPOINT_FILE))
    if (not record or not checkpoint_workspace_id(record) or checkpoint_workspace_id(record) != workspace_id_for(root)
            or Path(record.get("workspace_root") or root).resolve() != root):
        raise PermissionError("Open read-only: restore this run in the active workspace first.")
    return record


def assess_restore(source_run: str | Path, destination_base: str | Path,
                   *, expected_source_id: str = "") -> dict:
    """Pre-validate every DATA-03 condition before any file is written."""
    source = Path(source_run).resolve() if source_run else Path()
    dest = Path(destination_base).resolve() if destination_base else Path()
    checks: dict[str, str] = {}
    reasons: list[str] = []

    def reject(key: str, message: str):
        checks[key] = "failed"
        reasons.append(message)

    if not source.is_dir():
        reject("source_run", "Source run folder is missing")
    if not dest.is_dir():
        reject("destination", "Destination workspace must already exist; refusing to create a tree")
    record = _read_json(source / CHECKPOINT_FILE) if source.is_dir() else None
    if record is None:
        reject("checkpoint", "Source checkpoint is missing or unreadable")
        return _assessment(source, dest, record, checks, reasons, {}, False)
    checks["checkpoint"] = "present"

    from . import crew_protocol as PROTOCOL
    if (record.get("schema") != 1
            or record.get("workflow_version") != PROTOCOL.WORKFLOW_VERSION):
        reject("workflow_version", "Checkpoint schema or workflow version is incompatible")
    else:
        checks["workflow_version"] = "compatible"

    source_id = checkpoint_workspace_id(record)
    if not source_id:
        reject("workspace_id", "Legacy run has no workspace_id; view only until reconciled")
    elif expected_source_id and source_id != expected_source_id:
        reject("workspace_id", "Source workspace identity differs from the expected one")
    else:
        checks["workspace_id"] = source_id

    try:
        dest_id = workspace_id_for(dest) if dest.is_dir() else ""
    except (OSError, ValueError) as exc:
        reject("destination_metadata", str(exc))
        dest_id = ""
    if dest_id and dest_id == source_id:
        reject("destination_identity", "Destination is the same workspace; open in place instead")
    else:
        checks["destination_identity"] = dest_id

    source_root = Path(str(record.get("workspace_root") or "")).resolve()
    source_available = bool(record.get("workspace_root")) and source_root.is_dir()
    if not record.get("workspace_root"):
        reject("source_workspace", "Checkpoint has no source workspace path")
    if dest.is_relative_to(source) or (source_available and dest.is_relative_to(source_root)):
        reject("destination", "Destination must be outside the source workspace")
    try:
        from . import research_project as RP
        RP.unlinked(dest, "runs")
        _project_additions(source_root if source_available else None, dest)
    except (OSError, ValueError) as exc:
        reject("destination_project", str(exc))
    if source_available:
        try:
            original_id = workspace_id_for(source_root)
        except (OSError, ValueError):
            original_id = ""
        # A legacy path digest never authorizes in-place writes. Only a new
        # branch can reconcile it, after checking the original project below.
        legacy = (source_id == "ws-" + hashlib.sha256(str(source_root).encode("utf8")).hexdigest()[:24]
                  and source.parent == source_root / "runs" and bool(record.get("research_project")))
        if not source_id or (original_id != source_id and not legacy):
            reject("source_workspace", "Source workspace A no longer matches the checkpoint identity")
        else:
            checks["source_workspace"] = "legacy project, restore only" if legacy else "present and verified"
            from . import research_project as RP
            try:
                RP.validate_project_resume(source, record)
                checks["project"] = "verified against A"
                checks["approval"] = "verified against A"
                checks["grants"] = "verified against A"
            except (ValueError, PermissionError, OSError, KeyError) as exc:
                reject("project", f"Source project, approval or grants failed verification: {exc}")
    else:
        checks["source_workspace"] = "missing; frozen run data only"
        inputs = None
        try:
            raw_inputs = (source / INPUTS_FILE).read_bytes()
            if len(raw_inputs) <= MAX_BRANCH_BYTES:
                parsed = json.loads(raw_inputs.decode("utf-8"))
                inputs = parsed if isinstance(parsed, list) else None
        except (OSError, UnicodeError, ValueError):
            inputs = None
        if not isinstance(inputs, list):
            reject("inputs", "Source workspace is missing and input snapshot manifest is absent")
        else:
            bad = []
            for entry in inputs:
                if not isinstance(entry, dict):
                    bad.append("invalid-entry")
                    continue
                snap = str(entry.get("snapshot") or "")
                expected_sha = str(entry.get("sha256") or "")
                target = source / snap
                if not _safe_rel(target, source) or not target.is_file():
                    bad.append(snap or "missing")
                elif not expected_sha or hashlib.sha256(target.read_bytes()).hexdigest() != expected_sha:
                    bad.append(snap)
            if bad:
                reject("inputs", "Frozen input snapshots are incomplete or changed: " + ", ".join(bad[:3]))
            else:
                checks["inputs"] = f"{len(inputs)} frozen snapshot(s) verified"

    ok_receipt, receipt_msg = _receipt_check(source)
    if not ok_receipt:
        reject("receipt", receipt_msg)
    else:
        checks["receipt"] = "verified"

    budget, budget_msg = _budget_summary(record, source)
    if not budget:
        reject("budget", budget_msg)
    else:
        checks["budget"] = budget_msg

    # A name collision is not a blocker: restore always allocates a fresh ID.
    runs_dir = dest / "runs"
    duplicates = []
    if runs_dir.is_dir():
        for candidate in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
            branch = _read_json(candidate / BRANCH_FILE)
            if isinstance(branch, dict) and branch.get("source_run_id") == source.name:
                duplicates.append(candidate.name)
    checks["name"] = ("fresh branch ID allocated" if duplicates
                      else "no existing branch for this source")
    return _assessment(source, dest, record, checks, reasons, budget, bool(duplicates),
                       source_available=source_available, source_id=source_id, dest_id=dest_id)


def _assessment(source: Path, dest: Path, record: dict | None, checks: dict,
                reasons: list[str], budget: dict, duplicate_name: bool,
                *, source_available: bool = False, source_id: str = "",
                dest_id: str = "") -> dict:
    ok = not reasons
    impact = (
        f"Source A: {source} (unchanged, read-only)\n"
        f"Destination B: {dest}\n"
        "Creates a new run branch with a fresh ID; does not switch the active workspace, "
        "does not inherit code-run or data-send permissions, and requires fresh approval before sending."
    )
    if budget:
        impact += (f"\nRequests used: {budget['used_requests']}/{budget['max_requests']}"
                   f" · pending: {budget['pending_receipts']}"
                   f" · remaining tokens: {budget['remaining_tokens']}")
        if budget["max_run_seconds"]:
            impact += f" · active seconds remaining: {budget['remaining_run_seconds']:.1f}"
    return {
        "ok": ok,
        "source_run": str(source),
        "source_run_id": source.name,
        "destination_base": str(dest),
        "source_workspace_id": source_id or checkpoint_workspace_id(record),
        "destination_workspace_id": dest_id,
        "source_workspace_available": source_available,
        "duplicate_name": duplicate_name,
        "checks": checks,
        "reasons": reasons,
        "budget": budget,
        "impact": impact,
    }


def restore_as_new_run(source_run: str | Path, destination_base: str | Path,
                       *, expected_source_id: str = "") -> dict:
    """Copy a verified run to a fresh branch at B; never writes to A or calls HTTP."""
    assessment = assess_restore(source_run, destination_base,
                                expected_source_id=expected_source_id)
    if not assessment["ok"]:
        return {"ok": False, "assessment": assessment}
    source = Path(assessment["source_run"])
    dest = Path(assessment["destination_base"])
    record = _read_json(source / CHECKPOINT_FILE)
    if record is None:
        raise BranchError("Checkpoint vanished during restore")
    from . import sharing_store as SS
    branch_id = "branch-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8]
    target = dest / "runs" / branch_id
    source_root = Path(record["workspace_root"]).resolve() if assessment["source_workspace_available"] else None
    additions = _project_additions(source_root, dest)
    if not assessment["destination_workspace_id"]:
        from . import run_spec as RS
        identity = RS.new_workspace_identity()
        additions[RS.IDENTITY_FILE] = RS.identity_bytes(identity)
        assessment["destination_workspace_id"] = identity
    with tempfile.TemporaryDirectory(prefix=".ws-restore-", dir=dest) as temp:
        staged = Path(temp) / branch_id
        staged.mkdir()
        copied = _stage_branch(source, staged, dest, assessment, record)
        _publish_branch(staged, target, additions)
    return {
        "ok": True, "branch_dir": str(target), "branch_id": branch_id,
        "assessment": assessment, "files_copied": copied,
        "project_files_copied": [rel for rel in additions if rel != SS.SHARING_FILE],
    }


def _stage_branch(source: Path, target: Path, dest: Path, assessment: dict, record: dict) -> int:
    from . import atomic_io

    copied = 0
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        rel = _safe_rel(path, source)
        if rel is None or any(part.startswith(".ws-") or part == ".locks"
                              for part in Path(rel).parts) or rel == BRANCH_FILE:
            continue
        data = path.read_bytes()
        atomic_io.atomic_write(target / rel, data)
        copied += 1

    source_available = assessment["source_workspace_available"]

    checkpoint_sha = hashlib.sha256((source / CHECKPOINT_FILE).read_bytes()).hexdigest()
    branch_meta = {
        "schema": BRANCH_SCHEMA,
        "branch_id": target.name,
        "source_run_id": source.name,
        "source_workspace_id": assessment["source_workspace_id"],
        "source_checkpoint_sha256": checkpoint_sha,
        "destination_workspace_id": assessment["destination_workspace_id"],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_workspace_available": source_available,
        "inherited_permissions": [],
        "requires_reapproval": True,
        "budget_receipts_preserved": True,
    }
    atomic_io.atomic_write(target / BRANCH_FILE,
                           json.dumps(branch_meta, ensure_ascii=False, indent=2).encode("utf-8"))

    new_checkpoint = dict(record)
    new_checkpoint["workspace_id"] = assessment["destination_workspace_id"]
    new_checkpoint["workspace_root"] = str(dest)
    new_checkpoint["source_run"] = source.name
    new_checkpoint["source_workspace_id"] = assessment["source_workspace_id"]
    new_checkpoint["branch_id"] = target.name
    if record.get("research_project") is not None:
        from . import research_project as RP, research_sharing as S, sharing_store as SS
        # Grant IDs belong to the source workspace. Keep its receipt there.
        # Resume still validates the destination's live grants for every input.
        project = record["research_project"]
        if not isinstance(project, dict) or not isinstance(project.get("artifacts"), dict):
            raise BranchError("Invalid research project checkpoint")
        bindings = dict(project["artifacts"])
        prior = RP._read_binding(target, "sharing", bindings.get("sharing"))
        S.validate_store(prior)
        stores = [prior, SS.read_store(dest)[0]]
        if "generated_sharing" in bindings:
            generated = RP._read_binding(target, "generated_sharing", bindings.pop("generated_sharing"))
            S.validate_store(generated)
            stores.append(generated)
        excluded = set(record.get("excluded_grant_ids", []))
        excluded.update(g["id"] for store in stores for g in store["grants"] if g["scope"] == "provider")
        new_checkpoint["excluded_grant_ids"] = sorted(excluded)
        empty = RP.canonical(S.empty_store())
        sharing = "research/sharing.json"
        atomic_io.atomic_write(target / sharing, empty)
        bindings["sharing"] = {"path": sharing, "sha256": RP.sha(empty)}
        new_checkpoint["research_project"] = {**project, "artifacts": bindings}
    if "options" in new_checkpoint:
        new_checkpoint["options"] = {**record["options"], "run_experiments": False}
    atomic_io.atomic_write(target / CHECKPOINT_FILE,
                           json.dumps(new_checkpoint, ensure_ascii=False, indent=2).encode("utf-8"))
    resume = _read_json(target / RESUME_FILE)
    if isinstance(resume, dict):
        resume["workspace_id"] = assessment["destination_workspace_id"]
        resume["workspace_root"] = str(dest)
        resume["branch_id"] = target.name
        resume["source_run"] = source.name
        resume["source_workspace_id"] = assessment["source_workspace_id"]
        resume["allow_run"] = False
        resume["run_experiments"] = False
        atomic_io.atomic_write(target / RESUME_FILE,
                               json.dumps(resume, ensure_ascii=False, indent=2).encode("utf-8"))
    return copied
