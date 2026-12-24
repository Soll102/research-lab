"""Cross-process writer locks for one local profile and one workspace.

Lock order is always profile first, then workspace for a short metadata mutation.
Workspace writes never acquire the profile lock, so two profiles sharing one
workspace cannot deadlock. QLockFile is keyed by the resolved local path and
never expires a live holder by age; a dead holder's stale file is recovered.
"""
from __future__ import annotations

import contextlib
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QLockFile

from . import config

WORKSPACE_LOCK_DIR = ".locks"
WORKSPACE_LOCK_NAME = "workspace.lock"
_LOCK_ACQUIRE_TIMEOUT_MS = 0


class ProfileLockBusy(RuntimeError):
    """Another live process already owns the profile writer lock."""


class WorkspaceLockBusy(OSError):
    """Another live process is updating this workspace's metadata."""


class _LockState:
    def __init__(self, path: Path):
        self.path = path
        self.guard = threading.RLock()
        self.lock = QLockFile(str(path))
        self.lock.setStaleLockTime(0)
        self.depth = 0


_profile_registry_guard = threading.Lock()
_profile_state: _LockState | None = None
_workspace_states: dict[str, _LockState] = {}
_workspace_registry_guard = threading.Lock()


def profile_lock_path() -> Path:
    """Resolve the profile directory before any state is loaded or cached."""
    return config.data_dir() / config.PROFILE_LOCK_NAME


def acquire_profile_lock() -> Path:
    """Acquire the single writer lock for this process; re-entrant in one process."""
    global _profile_state
    path = profile_lock_path()
    with _profile_registry_guard:
        if _profile_state is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            state = _LockState(path)
            if not state.lock.tryLock(_LOCK_ACQUIRE_TIMEOUT_MS):
                raise ProfileLockBusy(
                    f"Another Research Lab process is already writing to {path.parent}. "
                    "Close it or wait for it to finish, then reopen this profile.")
            state.depth = 1
            _profile_state = state
            return path
        if _profile_state.path != path:
            raise ProfileLockBusy(
                "This process already holds a profile writer lock for another profile. "
                "Release it before opening a different profile.")
        _profile_state.depth += 1
        return path


def release_profile_lock() -> None:
    global _profile_state
    with _profile_registry_guard:
        state = _profile_state
        if state is None:
            return
        state.depth -= 1
        if state.depth > 0:
            return
        _profile_state = None
        state.lock.unlock()


def profile_lock_held() -> bool:
    with _profile_registry_guard:
        return _profile_state is not None and _profile_state.depth > 0


@contextlib.contextmanager
def profile_writer_session():
    acquire_profile_lock()
    try:
        yield
    finally:
        release_profile_lock()


def run_cli_with_lock(main_fn, *, read_only: bool = False):
    """Run a CLI entry point under the profile writer lock unless it is read-only."""
    if read_only:
        return main_fn()
    try:
        with profile_writer_session():
            return main_fn()
    except ProfileLockBusy as exc:
        print(str(exc), file=sys.stderr)
        return 2


def workspace_lock_path(base: Path) -> Path:
    return Path(base).resolve() / WORKSPACE_LOCK_DIR / WORKSPACE_LOCK_NAME


def _workspace_state(base: Path) -> _LockState:
    key = str(Path(base).resolve())
    with _workspace_registry_guard:
        state = _workspace_states.get(key)
        if state is None:
            path = workspace_lock_path(Path(key))
            path.parent.mkdir(parents=True, exist_ok=True)
            state = _LockState(path)
            _workspace_states[key] = state
        return state


@contextlib.contextmanager
def workspace_write_lock(base: Path):
    """Serialize one short workspace metadata write across processes.

    Re-entrant within a process and thread. Never held across model calls or
    user dialogs. The lock file lives under .locks/, excluded from user files.
    """
    state = _workspace_state(base)
    if not state.guard.acquire(timeout=5.0):
        raise WorkspaceLockBusy(f"Another thread is updating workspace metadata at {Path(base).resolve()}.")
    try:
        if state.depth == 0:
            if not state.lock.tryLock(_LOCK_ACQUIRE_TIMEOUT_MS):
                raise WorkspaceLockBusy(
                    f"Another process is updating workspace metadata at {Path(base).resolve()}. "
                    "Retry after it finishes; the file was not changed.")
            state.depth = 1
        else:
            state.depth += 1
        try:
            yield
        finally:
            state.depth -= 1
            if state.depth == 0:
                state.lock.unlock()
    finally:
        state.guard.release()
