"""Failed local writes preserve conversations and cannot reset quota silently."""
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import atomic_io, budget, storage, workspace


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")


def test_failed_replace_preserves_original_store_and_reports_the_error(tmp_path, monkeypatch):
    storage.set_setting("original", "retained")
    path = tmp_path / "store.json"
    original = path.read_bytes()

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(atomic_io.os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        storage.set_setting("new", "unsaved")
    assert path.read_bytes() == original
    assert storage.get_setting("original") == "retained"
    assert storage.get_setting("new", None) is None
    assert not list(tmp_path.glob(".ws-*.tmp"))


@pytest.mark.parametrize("content", ['{"chats":', '[]', 'null'])
def test_mutations_do_not_overwrite_a_corrupt_or_invalid_store(tmp_path, content):
    path = tmp_path / "store.json"
    path.write_text(content, encoding="utf-8")
    assert storage.get_setting("mode", "default") == "default"
    with pytest.raises(OSError, match="existing file was preserved"):
        storage.set_setting("mode", "new")
    assert path.read_text(encoding="utf-8") == content


def test_quota_flags_real_storage_failure(tmp_path, monkeypatch):
    counter = budget.Budget()
    original = (tmp_path / "store.json").read_bytes() if (tmp_path / "store.json").exists() else None

    def fail(*args):
        raise OSError("quota store unavailable")

    monkeypatch.setattr(atomic_io.os, "replace", fail)
    counter.wait_slot("crew", "test-model", "test", "test")
    counter.record("test-model", True, 1, 2, "test")
    assert counter.snapshot()["save_failed"] is True
    assert counter.day_used == 1
    if original is not None:
        assert (tmp_path / "store.json").read_bytes() == original


def test_store_initializes_missing_parent_folders(tmp_path, monkeypatch):
    path = tmp_path / "nested" / "store.json"
    monkeypatch.setattr(storage, "_db_path", lambda: path)
    storage.set_setting("mode", "eco")
    assert json.loads(path.read_text(encoding="utf-8"))["settings"]["mode"] == "eco"


def test_saving_settings_does_not_acquire_the_workspace_lock():
    finished, errors = threading.Event(), []

    def save():
        try:
            storage.set_setting("mode", "balanced")
        except Exception as exc:
            errors.append(exc)
        finally:
            finished.set()

    writer = threading.Thread(target=save, daemon=True)
    try:
        with workspace._LOCK:
            writer.start()
            assert finished.wait(2), "Storage writes must not wait on the workspace lock"
    finally:
        writer.join(timeout=2)
    assert not writer.is_alive() and not errors
