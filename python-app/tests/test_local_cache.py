"""Offline contracts for bounded cache writes and lossless bookmark migration."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import local_cache as cache, storage


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "store.json"
    monkeypatch.setattr(storage, "_db_path", lambda: path)
    return path


def legacy(store):
    store.write_text(json.dumps({
        "settings": {"layout": "wide"},
        "bookmarks": ["saved", "missing"],
        "cache": {
            "news_top": {"ts": 100, "data": [{"id": "saved", "title": "Old story"}]},
            "papers_search": {"ts": time.time(), "data": ["fresh"]},
        },
    }), encoding="utf-8")


def test_migration_saves_expired_cards_before_eviction_and_keeps_unresolved_ids(store, monkeypatch):
    legacy(store)
    write = cache.atomic_write

    def verify_order(path, payload):
        original = json.loads(store.read_bytes())
        assert "cache" in original
        assert original["bookmark_entries"]["saved"]["title"] == "Old story"
        write(path, payload)

    monkeypatch.setattr(cache, "atomic_write", verify_order)
    storage.set_setting("layout", "compact")
    result = json.loads(store.read_bytes())
    assert "cache" not in result
    assert result["bookmarks"] == ["saved", "missing"]
    assert storage.get_cache("papers_search") == ["fresh"]
    assert storage.get_cache_status()["entries"] == 1
    assert {row["title"] for row in storage.get_bookmark_library()[1]} == {"Old story", "Past saved item"}


@pytest.mark.parametrize("failure", ["bookmarks", "cache", "cleanup"])
def test_failed_migration_preserves_source_and_can_retry(store, monkeypatch, failure):
    legacy(store)
    old = json.loads(store.read_bytes())
    write = storage.atomic_write

    def fail(path, payload):
        stage = "cache" if path != store else "bookmarks" if "cache" in json.loads(payload) else "cleanup"
        if stage == failure:
            raise OSError("disk full")
        write(path, payload)

    with monkeypatch.context() as patch:
        patch.setattr(cache, "atomic_write", fail)
        patch.setattr(storage, "atomic_write", fail)
        storage.set_cache("news_top", [])
        assert json.loads(store.read_bytes())["cache"] == old["cache"]
        assert storage.get_bookmark_library()[0] == old["bookmarks"]
        if failure == "bookmarks":
            assert store.read_bytes() == json.dumps(old).encode()
    assert storage.get_cache("papers_search") == ["fresh"]
    saved = json.loads(store.read_bytes())
    assert "cache" not in saved
    assert saved["bookmark_entries"]["saved"]["title"] == "Old story"
    assert storage.get_cache_status()["entries"] == 1


def test_failed_write_never_leaks_into_snapshot(store, monkeypatch):
    path = store.with_name("cache.json")
    value = [{"name": "committed"}]
    cache.set(path, "story", value)
    value[0]["name"] = "mutated"
    before = path.read_bytes()

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(cache, "atomic_write", fail)
    storage.set_cache("story", ["pending"])
    assert path.read_bytes() == before
    assert storage.get_cache("story") == [{"name": "committed"}]


@pytest.mark.parametrize("payload", [b"{", b'{"cache_version":2,"entries":{}}',
                                    b'{"cache_version":1,"entries":{"k":{"ts":"bad","data":1}}}'])
def test_lenient_read_never_authorizes_overwriting_damaged_data(store, payload):
    path = store.with_name("cache.json")
    path.write_bytes(payload)
    assert storage.get_cache("key") is None
    legacy(store)
    storage.set_cache("key", "attempt")
    assert path.read_bytes() == payload
    assert "cache" in json.loads(store.read_bytes())


def test_ttl_offline_cutoff_and_eviction_priority(tmp_path):
    path = tmp_path / "cache.json"
    cache.set(path, "papers_first", [1], now=100)
    cache.set(path, "news_recent", [2], now=101)
    assert cache.get(path, "news_recent", now=1901) is None
    assert cache.get(path, "news_recent", 7000, now=1901) == [2]
    assert cache.status(path, now=1901)["stale"] == 1
    cache.set(path, "papers_second", [3], now=2000, max_items=2)
    assert cache.get(path, "news_recent", 7000, now=2001) is None
    assert cache.get(path, "papers_first", now=2002) == [1]
    cache.set(path, "papers_third", [4], now=2003, max_items=2)
    assert cache.get(path, "papers_second", now=2004) is None
    assert cache.get(path, "papers_first", 10**9, now=100 + cache.STALE_GRACE_SECONDS) is None
    assert cache.prune(path, now=3000 + cache.STALE_GRACE_SECONDS)["entries"] == 0


def test_exact_file_budget_counts_unicode_keys_and_envelope(tmp_path):
    path = tmp_path / "cache.json"
    for i in range(20):
        cache.set(path, f'新聞"{i}', "é" * 10, now=100 + i, max_bytes=210)
        assert path.stat().st_size == cache.status(path)["bytes"] <= 210
    before = path.read_bytes()
    cache.set(path, '新聞"19', "oversized" * 100, now=120, max_bytes=210)
    assert path.read_bytes() == before
    assert cache.get(path, '新聞"19', now=121) == "é" * 10


def test_settings_writes_never_serialize_cache(store, monkeypatch):
    storage.set_cache("papers_search", ["x" * 1_000_000])
    cache_file = store.with_name("cache.json")
    before = cache_file.stat().st_mtime_ns
    monkeypatch.setattr(cache, "_encode", lambda obj: pytest.fail("Re-encoded cache"))
    storage.set_setting("layout", "compact")
    assert storage.get_cache_status()["bytes"] > 1_000_000
    assert cache_file.stat().st_mtime_ns == before
    assert store.stat().st_size < 1000
