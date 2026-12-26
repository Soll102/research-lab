"""Workspace-bound receipts of explicitly validated local material snapshots.

A receipt is a content binding, not an approval or a provider grant. Restoration
is strictly read-only, and changed/missing snapshots require explicit validation.
"""
from __future__ import annotations

from pathlib import Path
import re

from . import crew_research as CR, research_project as P, run_spec as RS, workspace as WS

_SCHEMA = 1
_PREVIEW = re.compile(r"runs/material-review-[a-f0-9]{32}")


def receipt_path(base, relative, project):
    relative = P.relative_path(relative)
    return P.unlinked(base, ".labs-material-reviews/" + P.sha([relative, project["project_id"]]) + ".json")


def _binding(base, relative, project, preview_relative, workspace_id):
    return {"schema": _SCHEMA, "workspace_id": workspace_id,
            "workspace_root": str(Path(base).resolve()), "project_file": relative,
            "project_id": project["project_id"], "project_sha256": P.sha(project),
            "preview": preview_relative}


def save_review(base, relative, project, preview, inventory, registry):
    """Called only after an explicit Validate / freeze inputs succeeds."""
    base = Path(base).absolute()
    relative = P.relative_path(relative)
    if P.load_project(base, relative) != project:
        raise ValueError("Saved project changed during validation")
    preview_relative = Path(preview).absolute().relative_to(base).as_posix()
    if not _PREVIEW.fullmatch(preview_relative):
        raise ValueError("Invalid local validation snapshot path")
    P.unlinked(base, preview_relative)
    identity = RS.initialize_workspace_identity(base)
    body = {**_binding(base, relative, project, preview_relative, identity),
            "inventory_sha256": inventory["sha256"], "registry_sha256": registry["sha256"]}
    record = {**body, "receipt_sha256": P.sha(body)}
    WS.atomic_write(receipt_path(base, relative, project), P.canonical(record), base=base)


def load_review(base, relative, project):
    """Return a freshly verified frozen bundle, or None when never validated."""
    base = Path(base).absolute()
    relative = P.relative_path(relative)
    path = receipt_path(base, relative, project)
    if not path.exists():
        return None
    record = P.json_bytes(P.read_bytes(path))
    if not isinstance(record, dict):
        raise ValueError("Invalid validation receipt")
    body = {k: v for k, v in record.items() if k != "receipt_sha256"}
    if record.get("receipt_sha256") != P.sha(body):
        raise ValueError("Validation receipt integrity mismatch")
    preview_relative = body.get("preview", "")
    if not isinstance(preview_relative, str) or not _PREVIEW.fullmatch(preview_relative):
        raise ValueError("Invalid validation snapshot path")
    identity = RS.workspace_identity(base)
    expected = _binding(base, relative, project, preview_relative, identity)
    if (not identity or type(body.get("schema")) is not int or set(body) != {*expected, "inventory_sha256", "registry_sha256"}
            or any(body[k] != v for k, v in expected.items())
            or P.load_project(base, relative) != project):
        raise ValueError("Validation receipt belongs to different inputs")
    preview = P.unlinked(base, preview_relative)
    inventory, registry = CR.restore_bundle(project, base, preview)
    if (body["inventory_sha256"] != inventory["sha256"]
            or body["registry_sha256"] != registry["sha256"]):
        raise ValueError("Validated inventory or observations changed")
    return preview, inventory, registry
