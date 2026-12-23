"""Commit a Labs result once. History repair only reads its immutable manifest."""
from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from uuid import uuid4

from . import storage, workspace
from .research_project import json_bytes, read_record, sha, unlinked
from .run_summary import SUMMARY_VERSION

# Serialize local commit/recovery, not execution. A run may be resumed with the
# same id and directory. Never let a late repair race that replacement.
_COMMIT_LOCK = threading.RLock()
_INDEX_FIELDS = (
    "id", "run_id", "attempt_id", "commit_id", "commit_sequence", "question", "ts", "status",
    "execution_status", "error", "seconds", "calls", "tokens", "reasoning_tokens",
    "power", "models", "papers", "dir", "has_report", "task_kind", "verdict",
    "revise_rounds", "warnings", "validation_passed", "readiness",
)


def commit_id_for(manifest: dict) -> str:
    """Bind every persisted field except the digest itself, including execution errors."""
    return sha({key: value for key, value in manifest.items() if key != "commit_id"})


def _read_manifest(path: Path) -> dict:
    value = json_bytes(read_record(path))
    if not isinstance(value, dict):
        raise ValueError("Invalid run.json")
    for key in ("schema", "summary_version"):
        version = value.get(key, 1)
        if type(version) is not int or version != 1:
            raise ValueError(f"Unsupported run.json {key}")
    return value


def _next_sequence(base: Path, run_id: str, retry_archive: str | None) -> int:
    # No wall-clock ordering, profile access, or dependency on a successful
    # index write. Explicit retry archives the previous manifest before running.
    path = unlinked(base, "run.json")
    if not path.exists() and retry_archive:
        path = unlinked(base, f"{retry_archive}/run.json")
    if not path.exists():
        return 1
    prior = _read_manifest(path)
    if prior.get("id") != run_id or "commit_id" not in prior:
        return 1  # a legacy result or an explicitly reused output directory
    _validate(prior, base, run_id, prior["commit_id"])
    return prior["commit_sequence"] + 1


def _validate(manifest: dict, base: Path, run_id: str, commit_id: str) -> None:
    if not isinstance(run_id, str) or not run_id.strip() or not isinstance(commit_id, str) or not commit_id.strip():
        raise ValueError("Both expected_run_id and expected_commit_id are required")
    if manifest.get("id") != run_id or manifest.get("run_id") != run_id or manifest.get("dir") != str(base):
        raise ValueError("Run ID or directory does not match the selected run")
    sequence = manifest.get("commit_sequence")
    if (manifest.get("summary_version") != SUMMARY_VERSION or type(sequence) is not int or sequence < 1
            or not isinstance(manifest.get("attempt_id"), str) or not manifest["attempt_id"].strip()
            or manifest.get("save_failed") or manifest.get("status") == "save_failed"):
        raise ValueError("Not a committed Labs result")
    if manifest.get("commit_id") != commit_id or commit_id_for(manifest) != commit_id:
        raise ValueError("run.json does not match the expected commit_id")


def _index(manifest: dict) -> None:
    row = {key: manifest[key] for key in _INDEX_FIELDS if key in manifest}
    storage.save_crew_run(row, expected_commit_id=manifest["commit_id"])


def repair_index(run_dir: str | Path, *, expected_run_id: str, expected_commit_id: str) -> dict:
    """Refresh only the compact history row. Never regenerate or rewrite run artifacts."""
    with _COMMIT_LOCK:
        path = unlinked(Path(run_dir), "run.json")
        manifest = _read_manifest(path)
        _validate(manifest, path.parent, expected_run_id, expected_commit_id)
        _index(manifest)
        return dict(manifest, persistence_status="committed", save_failed=False, index_pending=False)


def _failure(result: dict, kind: str, exc: Exception) -> None:
    warning = "save_failed" if kind == "save" else f"{kind}_pending"
    message = f"{type(exc).__name__}: {str(exc)[:240]}"
    result[warning] = True
    result[f"{kind}_error"] = message
    result["warnings"] = [*result.get("warnings", []), warning]
    result.setdefault("persistence_errors", []).append(f"{kind}: {message}")


def finalize_run(
    run_dir: str | Path,
    summary: dict,
    *,
    write: Callable[[str, str], object] | None = None,
    post_commit: Mapping[str, Callable[[dict], object]] | None = None,
    retry_archive: str | None = None,
) -> dict:
    """Perform one atomic result write and return transient persistence flags separately.

    Only the execution summary is committed. The side effects receive that
    summary, not each other's failures. A failed save has no usable commit ID.
    """
    with _COMMIT_LOCK:
        try:
            base = Path(run_dir).resolve()
            run_id = summary["id"]
            manifest = dict(summary, summary_version=SUMMARY_VERSION, run_id=run_id,
                            dir=str(base), attempt_id=uuid4().hex,
                            commit_sequence=_next_sequence(base, run_id, retry_archive))
            manifest["commit_id"] = commit_id_for(manifest)
            text = json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False)
            if write is None:
                workspace.atomic_write(unlinked(base, "run.json"), text.encode("utf-8"))
            else:
                write("run.json", text)
        except Exception as exc:  # serialization and atomic replacement share the failure contract
            result = dict(summary, status="save_failed", persistence_status="save_failed", index_pending=False)
            result.pop("commit_id", None)
            _failure(result, "save", exc)
            return result

        result = dict(manifest, persistence_status="committed", save_failed=False, index_pending=False)
        for kind, callback in {**(post_commit or {}), "index": _index}.items():
            try:
                callback(manifest)
            except Exception as exc:  # a failed projection must not suppress any other one
                _failure(result, kind, exc)
        return result
