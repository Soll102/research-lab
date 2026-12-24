"""DATA-02a: versioned private backup, sanitized export and clean restore."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import backup, storage  # noqa: E402


def _make_state(profile: Path, base: Path, legacy: Path):
    profile.mkdir(parents=True, exist_ok=True)
    base.mkdir(parents=True, exist_ok=True)
    legacy.mkdir(parents=True, exist_ok=True)
    store = {
        "settings": {"theme": "light", "openrouter_key": "LEGACY_PLAINTEXT_KEY",
                     "openrouter_credential_ref": "secret-uuid", "workspace_root": str(base)},
        "cache": {"discovery": {"ts": 1, "data": "CACHE_MUST_NOT_EXPORT"}},
        "bookmarks": [f"bm-{i}" for i in range(40)],
        "bookmark_entries": {f"bm-{i}": {"id": f"bm-{i}", "title": f"Item {i}"} for i in range(40)},
        "chats": [{"id": f"c-{i}", "messages": [{"role": "user", "content": "hi"}]} for i in range(65)],
        "chat_current": "c-0",
        "usage": {"2026-11-21": {"calls": 3}},
        "crew_runs": [{"id": "run-1", "status": "ok"}],
    }
    (profile / "store.json").write_text(json.dumps(store), encoding="utf-8")
    (profile / "lessons.json").write_text(json.dumps([{"text": "lesson", "tag": "x", "count": 1}]), encoding="utf-8")
    (profile / "writer.lock").write_text("active", encoding="utf-8")
    (profile / ".env").write_text("OPENROUTER_API_KEY=SECRET", encoding="utf-8")
    (base / "runs").mkdir()
    (base / "runs" / "run-1").mkdir()
    (base / "runs" / "run-1" / "08_report.md").write_text("Saved report", encoding="utf-8")
    (base / "research_project.json").write_text('{"project_id":"p1"}', encoding="utf-8")
    (base / ".locks").mkdir()
    (base / ".locks" / "workspace.lock").write_text("lock", encoding="utf-8")
    (base / "notes" / "attached").mkdir(parents=True)
    (base / "notes" / "attached" / "secret.env").write_text("SECRET", encoding="utf-8")
    (legacy / "old-run").mkdir()
    (legacy / "old-run" / "run.json").write_text('{"id":"old"}', encoding="utf-8")
    return store


def test_backup_manifest_is_versioned_sanitized_and_covers_all_recoverable_data(tmp_path):
    profile, base, legacy = tmp_path / "profile", tmp_path / "base", tmp_path / "legacy"
    _make_state(profile, base, legacy)
    package = tmp_path / "package"
    manifest = backup.create_backup(package, profile_dir=profile,
                                    workspace_dir=base, legacy_runs_dir=legacy)
    assert manifest["backup_version"] == backup.BACKUP_VERSION == 1
    assert manifest["summary"]["categories"] == ["legacy_runs", "profile", "workspace"]
    paths = {row["path"] for row in manifest["files"]}
    assert "profile/store.json" in paths
    assert "profile/lessons.json" in paths
    assert "workspace/runs/run-1/08_report.md" in paths
    assert "legacy_runs/old-run/run.json" in paths
    for row in manifest["files"]:
        data = (package / row["path"]).read_bytes()
        assert row["size"] == len(data)
        assert row["sha256"] == hashlib.sha256(data).hexdigest()
        assert not Path(row["path"]).is_absolute() and ".." not in row["path"].split("/")
    raw = (package / "profile/store.json").read_text(encoding="utf-8")
    assert "LEGACY_PLAINTEXT_KEY" not in raw and "secret-uuid" not in raw
    assert "CACHE_MUST_NOT_EXPORT" not in raw
    assert all(not any(part.startswith(".env") or part.endswith(".lock") for part in p.split("/"))
               for p in paths)
    restored = json.loads(raw)
    assert len(restored["bookmarks"]) == 40 and len(restored["bookmark_entries"]) == 40
    assert len(restored["chats"]) == 65
    assert restored["settings"]["theme"] == "light"


def test_restore_into_empty_target_twice_never_duplicates_or_touches_source(tmp_path):
    profile, base, legacy = tmp_path / "profile", tmp_path / "base", tmp_path / "legacy"
    original = _make_state(profile, base, legacy)
    package = tmp_path / "package"
    backup.create_backup(package, profile_dir=profile, workspace_dir=base, legacy_runs_dir=legacy)
    for attempt in range(2):
        out_profile, out_base, out_legacy = (tmp_path / f"out-{attempt}" / name
                                             for name in ("profile", "base", "legacy"))
        summary = backup.restore_backup(package, profile_dir=out_profile,
                                        workspace_dir=out_base, legacy_runs_dir=out_legacy)
        assert summary["files"] >= 5
        restored = json.loads((out_profile / "store.json").read_text(encoding="utf-8"))
        assert len(restored["bookmarks"]) == 40
        assert len(restored["chats"]) == 65
        assert restored["usage"] == original["usage"]
        assert (out_base / "runs" / "run-1" / "08_report.md").read_text(encoding="utf-8") == "Saved report"
        assert (out_legacy / "old-run" / "run.json").read_text(encoding="utf-8") == '{"id":"old"}'
        assert not (out_profile / "writer.lock").exists()
        assert not (out_base / ".locks").exists()
    # Source is untouched (still has plaintext key and cache; no deletions).
    assert "LEGACY_PLAINTEXT_KEY" in (profile / "store.json").read_text(encoding="utf-8")
    assert (base / "runs" / "run-1" / "08_report.md").is_file()


def test_verify_rejects_tampering_secrets_and_unknown_fields_before_writing(tmp_path):
    profile, base, legacy = tmp_path / "profile", tmp_path / "base", tmp_path / "legacy"
    _make_state(profile, base, legacy)
    package = tmp_path / "package"
    backup.create_backup(package, profile_dir=profile, workspace_dir=base, legacy_runs_dir=legacy)
    backup.verify_backup(package)

    target = package / "workspace" / "runs" / "run-1" / "08_report.md"
    target.write_text("Tampered report", encoding="utf-8")
    with pytest.raises(backup.BackupError, match="hash mismatch"):
        backup.restore_backup(package, profile_dir=tmp_path / "r1" / "profile",
                              workspace_dir=tmp_path / "r1" / "base",
                              legacy_runs_dir=tmp_path / "r1" / "legacy")
    assert not (tmp_path / "r1").exists()
    target.write_text("Saved report", encoding="utf-8")

    store = package / "profile" / "store.json"
    data = json.loads(store.read_text(encoding="utf-8"))
    data["settings"]["openrouter_key"] = "INJECTED_SECRET"
    store.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(backup.BackupError):
        backup.restore_backup(package, profile_dir=tmp_path / "r2" / "profile",
                              workspace_dir=tmp_path / "r2" / "base",
                              legacy_runs_dir=tmp_path / "r2" / "legacy")
    assert not (tmp_path / "r2").exists()

    data["settings"].pop("openrouter_key")
    data["future_unknown_field"] = 1
    manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
    store.write_text(json.dumps(data), encoding="utf-8")
    for row in manifest["files"]:
        if row["path"] == "profile/store.json":
            row["sha256"] = hashlib.sha256(store.read_bytes()).hexdigest()
            row["size"] = store.stat().st_size
    (package / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(backup.BackupError, match="Unknown store.json fields"):
        backup.restore_backup(package, profile_dir=tmp_path / "r3" / "profile",
                              workspace_dir=tmp_path / "r3" / "base",
                              legacy_runs_dir=tmp_path / "r3" / "legacy")
    assert not (tmp_path / "r3").exists()


def test_backup_destination_must_be_empty_and_does_not_export_cache_bytes(tmp_path):
    profile, base, legacy = tmp_path / "profile", tmp_path / "base", tmp_path / "legacy"
    _make_state(profile, base, legacy)
    package = tmp_path / "package"
    manifest = backup.create_backup(package, profile_dir=profile,
                                    workspace_dir=base, legacy_runs_dir=legacy)
    assert all(b"OPENROUTER_API_KEY" not in (package / row["path"]).read_bytes()
               for row in manifest["files"])
    with pytest.raises(backup.BackupError, match="must be empty"):
        backup.create_backup(package, profile_dir=profile,
                             workspace_dir=base, legacy_runs_dir=legacy)
