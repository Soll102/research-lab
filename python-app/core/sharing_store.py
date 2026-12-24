"""PRIV-01: one versioned, compare-and-swap writer for research_sharing.json.

Materials, Authoring and Quality share this single update path. Each write
acquires the workspace writer lock, re-reads the live store, checks the caller's
expected ``(rev, sha256)`` stamp, increments ``rev`` and writes atomically. A
stale panel cannot silently overwrite a grant made by another panel.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import profile_lock, research_sharing as S, workspace as WS
from .research_project import canonical, unlinked

SHARING_FILE = "research_sharing.json"


class SharingConflict(ValueError):
    """The sharing store changed after the caller last read it."""


def sharing_path(base) -> Path:
    return unlinked(Path(base), SHARING_FILE)


def _parse(raw: bytes | None) -> tuple[dict, int, str | None]:
    if raw is None:
        return S.empty_store(), 0, None
    store = json.loads(raw.decode("utf-8"))
    S.validate_store(store)
    rev = store.get("rev", 0)
    if type(rev) is not int or rev < 0:
        raise ValueError("Invalid sharing store revision")
    return store, rev, hashlib.sha256(raw).hexdigest()


def store_stamp(base) -> tuple[int, str | None]:
    """Current ``(rev, sha256)`` of the on-disk store; ``(0, None)`` if absent."""
    path = sharing_path(base)
    raw = path.read_bytes() if path.is_file() else None
    return _parse(raw)[1:]


def read_store(base) -> tuple[dict, tuple[int, str | None]]:
    """Read the live store together with the stamp it was read at."""
    path = sharing_path(base)
    raw = path.read_bytes() if path.is_file() else None
    store, rev, digest = _parse(raw)
    return store, (rev, digest)


def require_stamp(base, expected: tuple[int, str | None]) -> dict:
    """Validate that the on-disk store still matches an earlier preview/stamp."""
    store, current = read_store(base)
    if current != tuple(expected):
        raise SharingConflict("Sharing permissions changed after review; confirm again")
    return store


def update_store(base, mutate, *, expected: tuple[int, str | None] | None = None) -> tuple[dict, tuple[int, str | None]]:
    """Apply ``mutate(store) -> store`` under the workspace lock with CAS check."""
    path = sharing_path(base)
    with profile_lock.workspace_write_lock(Path(base).resolve()):
        raw = path.read_bytes() if path.is_file() else None
        store, rev, digest = _parse(raw)
        if expected is not None and (rev, digest) != tuple(expected):
            raise SharingConflict("Sharing permissions changed after review; confirm again")
        updated = mutate(store)
        updated["rev"] = rev + 1
        S.validate_store(updated)
        WS.atomic_write(path, canonical(updated))
    return updated, (updated["rev"], hashlib.sha256(canonical(updated)).hexdigest())
