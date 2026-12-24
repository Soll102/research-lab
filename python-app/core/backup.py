"""DATA-02a: versioned, private backup and clean restore of recoverable state.

A backup package contains only recoverable user data: a sanitized ``store.json``
(no credentials, no cache, no legacy plaintext keys), ``lessons.json``, the
workspace tree (including old runs) and legacy ``crew`` runs. Every entry is
recorded with a relative path, byte size and SHA-256 in ``manifest.json``.

Restore never mutates the source, refuses unknown fields or secrets, checks the
whole package before writing, and is idempotent on repeated restores.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import config, profile_lock, storage, workspace
from .atomic_io import atomic_write
from .research_project import canonical

BACKUP_VERSION = 1
MANIFEST_NAME = "manifest.json"
CATEGORIES = ("profile", "workspace", "legacy_runs")

_KNOWN_STORE_KEYS = {
    "settings", "cache", "bookmarks", "bookmark_entries", "ai_history",
    "chat_migrated_v1", "chats", "chat_current", "usage", "openrouter_usage_v2",
    "crew_runs",
}
_SECRET_KEYS = set(storage._SECRET_FIELDS) | {
    "openrouter_credential_ref", "custom_api_credential_ref", "github_credential_ref",
    "aa_key", "aa_credential_ref",
}
_FORBIDDEN_PARTS = {".locks", "__pycache__"}


class BackupError(ValueError):
    """Backup or restore cannot proceed safely."""


def _is_secret_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    low = key.lower()
    return (key in _SECRET_KEYS or low.endswith(("_key", "_token", "_secret", "_credential_ref", "_api_key"))
            or "password" in low or "authorization" in low or low in ("cookie", "session"))


def _scrub(value):
    """Strip secret-shaped keys recursively without exporting raw legacy JSON."""
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items() if not _is_secret_key(k)}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def _sanitize_store_bytes(raw: bytes) -> bytes:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupError("Unreadable store.json") from exc
    if not isinstance(data, dict):
        raise BackupError("store.json must be an object")
    unknown = set(data) - _KNOWN_STORE_KEYS
    if unknown:
        raise BackupError("Unknown store.json fields: " + ", ".join(sorted(map(str, unknown))))
    cleaned = _scrub({k: v for k, v in data.items() if k != "cache"})
    return canonical(cleaned)


def _safe_rel(rel: str) -> str:
    if not isinstance(rel, str) or not rel or "\\" in rel or ":" in rel:
        raise BackupError("Invalid backup entry path: " + repr(rel))
    parts = rel.split("/")
    if any(part in ("", ".", "..") or part in _FORBIDDEN_PARTS for part in parts):
        raise BackupError("Unsafe backup entry path: " + repr(rel))
    if any(_is_secret_key(part) or part.startswith(".env") or part.endswith(".lock")
           or part.startswith(".ws-") for part in parts):
        raise BackupError("Forbidden backup entry path: " + repr(rel))
    return rel


def _collect_files(root: Path, *, prefix: str) -> dict[str, bytes]:
    root = Path(root)
    if not root.is_dir():
        return {}
    out: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if hasattr(path, "is_junction") and path.is_junction():
            continue
        rel = path.relative_to(root).as_posix()
        if any(part in _FORBIDDEN_PARTS or part.endswith(".lock")
               or part.startswith(".ws-") or part.startswith(".env")
               or _is_secret_key(part) for part in rel.split("/")):
            continue
        entry = _safe_rel(prefix + "/" + rel)
        out[entry] = path.read_bytes()
    return out


def _profile_files(profile: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    store = profile / "store.json"
    if store.is_file() and not store.is_symlink():
        files["profile/store.json"] = _sanitize_store_bytes(store.read_bytes())
    lessons = profile / "lessons.json"
    if lessons.is_file() and not lessons.is_symlink():
        files["profile/lessons.json"] = lessons.read_bytes()
    return files


def _manifest(entries: dict[str, bytes]) -> dict:
    files = [{"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
              "category": path.split("/", 1)[0]}
             for path, data in sorted(entries.items())]
    return {"backup_version": BACKUP_VERSION, "files": files,
            "summary": {"files": len(files), "bytes": sum(f["size"] for f in files),
                        "categories": sorted({f["category"] for f in files})}}


def create_backup(destination, *, profile_dir=None, workspace_dir=None,
                  legacy_runs_dir=None) -> dict:
    """Snapshot recoverable state under ``destination`` while holding the profile lock."""
    destination = Path(destination).resolve()
    if destination.exists() and any(destination.iterdir()):
        raise BackupError("Backup destination must be empty")
    profile = Path(profile_dir or config.data_dir()).resolve()
    base = Path(workspace_dir or workspace.active_base()).resolve()
    legacy = Path(legacy_runs_dir or workspace.legacy_runs_dir()).resolve()
    with profile_lock.profile_writer_session():
        entries = _profile_files(profile)
        entries.update(_collect_files(base, prefix="workspace"))
        entries.update(_collect_files(legacy, prefix="legacy_runs"))
        manifest = _manifest(entries)
        destination.mkdir(parents=True, exist_ok=True)
        for rel, data in sorted(entries.items()):
            atomic_write(destination / _safe_rel(rel), data)
        atomic_write(destination / MANIFEST_NAME, canonical(manifest))
    return manifest


def verify_backup(package: Path) -> tuple[dict, dict[str, bytes]]:
    """Validate the manifest, every entry hash and secret/path safety before restore."""
    package = Path(package).resolve()
    manifest_path = package / MANIFEST_NAME
    if not manifest_path.is_file():
        raise BackupError("Backup manifest is missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupError("Unreadable backup manifest") from exc
    if (not isinstance(manifest, dict) or manifest.get("backup_version") != BACKUP_VERSION
            or not isinstance(manifest.get("files"), list)):
        raise BackupError("Unsupported backup manifest version")
    entries: dict[str, bytes] = {}
    for row in manifest["files"]:
        if not isinstance(row, dict) or set(row) != {"path", "size", "sha256", "category"}:
            raise BackupError("Invalid backup manifest entry")
        rel = _safe_rel(row["path"])
        if row["category"] != rel.split("/", 1)[0] or row["category"] not in CATEGORIES:
            raise BackupError("Backup entry category mismatch")
        if rel in entries or rel == MANIFEST_NAME:
            raise BackupError("Duplicate backup entry")
        path = package / rel
        if not path.is_file() or path.is_symlink():
            raise BackupError("Missing backup file: " + rel)
        data = path.read_bytes()
        if len(data) != row["size"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise BackupError("Backup content hash mismatch: " + rel)
        if rel == "profile/store.json":
            data = _sanitize_store_bytes(data)
        entries[rel] = data
    return manifest, entries


def _target_entries(entries: dict[str, bytes], *, profile_dir: Path, workspace_dir: Path,
                    legacy_runs_dir: Path) -> dict[Path, bytes]:
    from . import research_sharing, run_spec, sharing_store

    out: dict[Path, bytes] = {}
    for rel, data in entries.items():
        category, sub = rel.split("/", 1)
        root = {"profile": profile_dir, "workspace": workspace_dir,
                "legacy_runs": legacy_runs_dir}[category]
        target = (root / Path(sub)).resolve()
        if not target.is_relative_to(root.resolve()):
            raise BackupError("Backup entry escapes its target root")
        # Keep the archived receipts in the private package. Activating them
        # here would make a copy writable as the original workspace.
        if target == workspace_dir / run_spec.IDENTITY_FILE:
            continue
        if target == workspace_dir / sharing_store.SHARING_FILE:
            data = canonical(research_sharing.empty_store())
        if target == profile_dir / "store.json":
            store = json.loads(data)
            settings = store.setdefault("settings", {})
            if not isinstance(settings, dict):
                raise BackupError("Invalid settings in the saved profile")
            settings["workspace_root"] = str(workspace_dir)
            data = canonical(store)
        out[target] = data
    return out


def _assert_empty_or_identical(targets: dict[Path, bytes]) -> None:
    for path, data in targets.items():
        if path.exists():
            if not path.is_file() or path.is_symlink() or path.read_bytes() != data:
                raise BackupError("Restore target is not empty or has different content: " + str(path))


def restore_backup(package, *, profile_dir=None, workspace_dir=None,
                   legacy_runs_dir=None) -> dict:
    """Pre-validate and restore into a clean target; repeated restore never doubles data."""
    profile = Path(profile_dir or config.data_dir()).resolve()
    base = Path(workspace_dir or workspace.active_base()).resolve()
    legacy = Path(legacy_runs_dir or workspace.legacy_runs_dir()).resolve()
    manifest, entries = verify_backup(Path(package))
    targets = _target_entries(entries, profile_dir=profile, workspace_dir=base,
                              legacy_runs_dir=legacy)
    with profile_lock.profile_writer_session():
        _assert_empty_or_identical(targets)
        # Every existing target was verified byte-identical above, so skipping it
        # keeps originals intact on a partial failure; each file is replaced atomically.
        for path, data in sorted(targets.items()):
            if path.is_file() and path.read_bytes() == data:
                continue
            atomic_write(path, data)
    return manifest["summary"]
