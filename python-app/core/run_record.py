"""Read and verify the native Labs commit, without modifying a saved run."""
from __future__ import annotations

from pathlib import Path

from .research_project import json_bytes, read_bytes, read_record, sha, unlinked
from .run_summary import SUMMARY_VERSION

IDENTITY_FIELDS = ("run_id", "attempt_id", "commit_id")


def commit_id_for(manifest: dict) -> str:
    """Bind every persisted field except the digest itself, including errors."""
    return sha({key: value for key, value in manifest.items() if key != "commit_id"})


def validate_manifest(value: dict) -> None:
    """Legacy records may have opaque IDs. A sequence marks a content-bound commit."""
    if not isinstance(value, dict):
        raise ValueError("Invalid run.json")
    for key, supported in (("schema", 1), ("summary_version", SUMMARY_VERSION)):
        version = value.get(key, supported)
        if type(version) is not int or version != supported:
            raise ValueError(f"Unsupported run.json {key}")
    if "commit_sequence" not in value:
        return
    if (type(value["commit_sequence"]) is not int or value["commit_sequence"] < 1
            or value.get("summary_version") != SUMMARY_VERSION
            or any(not isinstance(value.get(k), str) or not value[k].strip() for k in IDENTITY_FIELDS)
            or value.get("id") != value["run_id"] or value.get("save_failed")
            or value.get("status") == "save_failed" or commit_id_for(value) != value["commit_id"]):
        raise ValueError("Invalid run.json commit or changed metadata")


def read_manifest(path: Path) -> dict:
    value = json_bytes(read_record(path))
    validate_manifest(value)
    return value


def verify_report(base: Path, manifest: dict) -> None:
    """An interrupted run can have no draft. A claimed draft must be the same bytes."""
    if not manifest.get("has_report"):
        return
    expected = manifest.get("report_sha256")
    report = unlinked(base, "08_report.md")
    if not expected or not report.is_file() or sha(read_bytes(report)) != expected:
        raise ValueError("Missing or changed 08_report.md. Preserve the draft and verify this run.")
