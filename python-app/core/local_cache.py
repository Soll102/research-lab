"""DATA-02b: bounded, separate discovery cache with TTL and stale offline fallback.

Discovery cache entries live in ``cache.json`` beside ``store.json`` instead of
inside ``store.json``. Ordinary settings writes therefore never serialize cache
bytes. The store is bounded (64 MiB or 1,000 items, checked *before* every write),
keeps expired entries for a bounded offline / bookmark-recovery window, and marks
stale data explicitly.

Research documents, conversations, quotas and bookmarks are NOT cache and must
never be written here.
"""
from __future__ import annotations

import json
import math
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

from .atomic_io import atomic_write

CACHE_VERSION = 1
CACHE_FILE = "cache.json"
MAX_CACHE_BYTES = 64 * 1024 * 1024
MAX_CACHE_ITEMS = 1000
# Expired entries stay recoverable offline for this long before explicit pruning.
STALE_GRACE_SECONDS = 30 * 24 * 3600
DEFAULT_TTL_SECONDS = 1800

# Per-source TTL (seconds). Callers may still pass an explicit max_age_s.
SOURCE_TTL_SECONDS = (
    ("news", 1800),
    ("papers", 86400),
    ("trend", 86400),
    ("bench_aa_", 6 * 3600),
    ("bench_or_benchmarks", 12 * 3600),
    ("bench_or_rankings", 24 * 3600),
)

_LOCK = threading.RLock()
_READ_PATH = None
_READ_SIGNATURE = None
_READ_DATA = {}


class CacheError(OSError):
    """The local cache could not be read or written safely."""


def cache_path_for(directory: Path | str) -> Path:
    return Path(directory) / CACHE_FILE


def default_ttl(key: str) -> int:
    for prefix, ttl in SOURCE_TTL_SECONDS:
        if key.startswith(prefix):
            return ttl
    return DEFAULT_TTL_SECONDS


def _signature(path: Path):
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)


def _load(path: Path, *, strict: bool = False) -> dict:
    """Return private entries. Only a successful write can replace the snapshot."""
    global _READ_PATH, _READ_SIGNATURE, _READ_DATA
    try:
        signature = _signature(path)
        if path == _READ_PATH and signature == _READ_SIGNATURE:
            return _READ_DATA
        if signature is None:
            return {}
        if signature[2] > MAX_CACHE_BYTES:
            raise CacheError("Discovery cache exceeds the size limit")
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("cache_version") != CACHE_VERSION:
            raise CacheError("Unsupported discovery cache version")
        entries = doc.get("entries")
        if not isinstance(entries, dict):
            raise CacheError("Invalid discovery cache")
        for entry in entries.values():
            _validate_entry(entry)
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        if strict:
            raise CacheError("Unreadable local discovery cache") from exc
        return {}
    _READ_PATH, _READ_SIGNATURE, _READ_DATA = path, signature, entries
    return entries


def _validate_entry(entry: dict) -> None:
    if not isinstance(entry, dict) or "data" not in entry:
        raise CacheError("Missing cache data")
    for field in ("ts", "last_used", "ttl"):
        value = entry.get(field, 0) if field != "ts" else entry.get(field)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise CacheError("Invalid cache timestamp or TTL")


def _encode(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _stale(key: str, entry: dict, now: float) -> bool:
    return now - entry["ts"] >= entry.get("ttl", default_ttl(key))


def _save(path: Path, entries: dict, now: float, max_bytes: int, max_items: int) -> None:
    """Keep fresh, recently used entries first. Count actual UTF-8 bytes including keys."""
    global _READ_PATH, _READ_SIGNATURE, _READ_DATA
    prefix = b'{"cache_version":' + _encode(CACHE_VERSION) + b',"entries":{'
    suffix = b'}}'
    remaining = max_bytes - len(prefix) - len(suffix)
    if remaining < 0:
        raise CacheError("Cache budget cannot fit an empty document")

    def priority(key):
        entry = entries[key]
        return (_stale(key, entry, now), -entry.get("last_used", entry["ts"]), -entry["ts"])

    kept, chunks = {}, []
    for key in sorted(entries, key=priority):
        if len(kept) >= max_items:
            break
        entry = entries[key]
        if not 0 <= now - entry["ts"] < STALE_GRACE_SECONDS:
            continue
        chunk = _encode(key) + b":" + _encode(entry)
        size = len(chunk) + bool(chunks)
        if size <= remaining:
            remaining -= size
            kept[key] = entry
            chunks.append(chunk)
    atomic_write(path, prefix + b",".join(chunks) + suffix)
    _READ_PATH, _READ_SIGNATURE, _READ_DATA = path, _signature(path), kept


def get(path: Path, key: str, max_age_s: int | None = None, *, now: float | None = None) -> Any | None:
    """By default respect source TTL. Explicit offline reads are still age-bounded."""
    now = time.time() if now is None else now
    with _LOCK:
        entry = _load(path).get(key)
        if not entry:
            return None
        limit = entry.get("ttl", default_ttl(key)) if max_age_s is None else max_age_s
        if not 0 <= now - entry["ts"] < min(limit, STALE_GRACE_SECONDS):
            return None
        # Persist recency on the next write, never rewrite the file for a read.
        entry["last_used"] = now
        return deepcopy(entry["data"])


def set(path: Path, key: str, data: Any, *, now: float | None = None,
        max_bytes: int = MAX_CACHE_BYTES, max_items: int = MAX_CACHE_ITEMS) -> None:
    now = time.time() if now is None else now
    with _LOCK:
        entries = _load(path, strict=True).copy()
        candidate = {"ts": now, "ttl": default_ttl(key), "data": deepcopy(data)}
        # An oversized replacement must not invalidate a usable previous copy.
        if len(_encode({"cache_version": CACHE_VERSION, "entries": {key: candidate}})) > max_bytes:
            return
        entries[key] = candidate
        _save(path, entries, now, max_bytes, max_items)


def bookmark_rows(path: Path, missing: set):
    """Only copy matching rows, including expired entries, for bookmark recovery."""
    from .bookmark_library import cached_rows
    with _LOCK:
        for kind, item in cached_rows(_load(path), missing):
            yield kind, deepcopy(item)


def migrate(path: Path, legacy_cache: dict, *, now: float | None = None) -> None:
    """Merge idempotently. The caller retains the original on any failure."""
    now = time.time() if now is None else now
    with _LOCK:
        entries = _load(path, strict=True).copy()
        for key, entry in legacy_cache.items():
            _validate_entry(entry)
            if key not in entries or entries[key]["ts"] < entry["ts"]:
                entries[key] = {"ts": entry["ts"], "ttl": entry.get("ttl", default_ttl(key)),
                                "data": deepcopy(entry["data"])}
        _save(path, entries, now, MAX_CACHE_BYTES, MAX_CACHE_ITEMS)


def status(path: Path, *, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with _LOCK:
        entries = _load(path)
        signature = _signature(path)
        return {
            "entries": len(entries),
            "bytes": signature[2] if signature else 0,
            "stale": sum(_stale(k, entry, now) for k, entry in entries.items()),
            "max_bytes": MAX_CACHE_BYTES,
            "max_items": MAX_CACHE_ITEMS,
        }


def prune(path: Path, *, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with _LOCK:
        _save(path, _load(path, strict=True), now, MAX_CACHE_BYTES, MAX_CACHE_ITEMS)
        return status(path, now=now)
