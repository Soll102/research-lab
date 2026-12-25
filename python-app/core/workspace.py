"""User-selected output folder and bounded, workspace-relative text I/O.

File access is not code execution: experiments still pass the sandbox AST scan.
A run pins its base folder so changing Settings cannot redirect an active run.
"""
from __future__ import annotations

import os
import stat
import threading
import time
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath

from . import config, profile_lock, storage
from .atomic_io import atomic_write as _atomic_write

_LOCK = threading.RLock()
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_WRITE_BYTES = 1 * 1024 * 1024
MAX_FILES = 2000
TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".py", ".tex", ".bib",
            ".ris", ".yaml", ".yml", ".toml", ".log", ".qss", ".html"}
SUBFOLDERS = ("runs", "experiments", "notes", "exports", "data")


def root() -> Path | None:
    p = storage.get_setting("workspace_root", "")
    if not p:
        return None
    try:
        rp = Path(p).expanduser().resolve()
        return rp if rp.is_dir() else None
    except (OSError, ValueError, RuntimeError):
        return None


def active_base() -> Path:
    """Unset uses storage; a missing configured folder must not redirect writes."""
    r = root()
    if r is not None:
        return r
    if storage.get_setting("workspace_root", ""):
        raise FileNotFoundError("Workspace is unavailable. Locate it again or choose a new folder.")
    return config.storage_dir().resolve()


def _jail(rel: str | Path, *, base: Path | None = None) -> Path:
    base = Path(base).resolve() if base is not None else active_base()
    raw = str(rel).replace("\\", "/")
    # Windows drive-relative paths and NTFS alternate streams are not workspace names.
    if Path(raw).is_absolute() or PureWindowsPath(raw).drive or ":" in raw \
            or ".." in raw.split("/"):
        raise PermissionError(f"Not a workspace-relative path: {rel}")
    target = (base / raw).resolve()
    if not target.is_relative_to(base):
        raise PermissionError(f"Path escapes the workspace: {rel}")
    return target


def _layout(base: Path) -> Path:
    with _LOCK:
        for name in SUBFOLDERS:
            _jail(name, base=base).mkdir(parents=True, exist_ok=True)
    return base


def set_root(path: str | Path) -> Path:
    rp = Path(path).expanduser().resolve()
    if not rp.is_dir():
        raise NotADirectoryError(f"Not a folder: {rp}")
    _layout(rp)  # validate and initialize before persisting the selection
    storage.set_setting("workspace_root", str(rp))
    return rp


def create(path: str | Path) -> Path:
    """Create a new folder, never reuse or overwrite an existing project."""
    rp = Path(path).expanduser().absolute()
    rp.mkdir(parents=False, exist_ok=False)
    return set_root(rp)


def clear_root() -> None:
    storage.set_setting("workspace_root", "")


def ensure_layout(*, base: Path | None = None) -> Path:
    return _layout(Path(base).resolve() if base is not None else active_base())


def label() -> str:
    try:
        return str(active_base())
    except FileNotFoundError:
        return "Workspace unavailable — locate the folder again"


def list_files(rel: str = "", depth: int = 6, *, base: Path | None = None) -> list[dict]:
    from .run_spec import IDENTITY_FILE
    base = Path(base).resolve() if base is not None else active_base()
    top = _jail(rel, base=base)
    out: list[dict] = []

    def walk(d: Path, lvl: int) -> None:
        if lvl > max(1, min(int(depth), 12)) or len(out) >= MAX_FILES:
            return
        try:
            entries = sorted(d.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for e in entries:
            if e.name == IDENTITY_FILE or e.name.startswith(".ws-init-"):
                continue
            if len(out) >= MAX_FILES:
                return
            try:
                # Do not follow directory links/junctions, cycles or escaped files.
                if e.is_symlink() or e.resolve() != e.absolute():
                    continue
                if e.is_dir() and e.name == profile_lock.WORKSPACE_LOCK_DIR:
                    continue
                if e.is_dir():
                    walk(e, lvl + 1)
                elif e.is_file():
                    st = e.stat()
                    out.append({"path": e.relative_to(base).as_posix(),
                                "size": st.st_size, "mtime": st.st_mtime})
            except (OSError, ValueError, RuntimeError):
                continue

    walk(top, 1)
    return out


def read_text(rel: str, *, base: Path | None = None) -> str:
    p = _jail(rel, base=base)
    if p.suffix.lower() not in TEXT_EXT:
        raise ValueError(f"Not a readable text type: {p.suffix or p.name}")
    with p.open("rb") as f:
        data = f.read(MAX_READ_BYTES + 1)
    if len(data) > MAX_READ_BYTES:
        raise ValueError("File too large to read (cap 2 MB)")
    return data.decode("utf-8", errors="replace")


def write_text(rel: str, content: str, *, base: Path | None = None,
               overwrite: bool = True) -> Path:
    p = _jail(rel, base=base)
    if p.suffix.lower() not in TEXT_EXT:
        raise ValueError(f"Not a writable text type: {p.suffix or p.name}")
    data = content.encode("utf-8")
    if len(data) > MAX_WRITE_BYTES:
        raise ValueError("Content too large to write (cap 1 MB)")
    with _LOCK:
        if not overwrite and p.exists():
            raise FileExistsError(str(rel))
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(p, data)
    return p


def _workspace_lock_base(path: Path, base: Path | None = None) -> Path | None:
    """Find the workspace root whose layout marks this write as workspace metadata."""
    if base is not None:
        return Path(base).resolve()
    candidate = path.parent
    for _ in range(12):
        if all((candidate / name).is_dir() for name in SUBFOLDERS):
            return candidate
        parent = candidate.parent
        if parent == candidate:
            break
        candidate = parent
    return None


@contextmanager
def metadata_update(base: Path):
    """Hold the same locks as atomic_write across a short read/modify/write."""
    with _LOCK, profile_lock.workspace_write_lock(base):
        yield


def atomic_write(path: Path, data: bytes, *, base: Path | None = None) -> Path:
    """Internal artifact writer; callers must resolve their path through _jail first.

    Unlike user text edits, trusted pipeline snapshots can exceed the 1 MB edit cap.
    Flush before replacement so an interrupted checkpoint leaves the previous one intact.
    Short workspace metadata writes take the workspace writer lock; profile settings
    are not routed through this function and never wait on that lock.
    """
    lock_base = _workspace_lock_base(Path(path), base)
    with _LOCK:
        if lock_base is None:
            return _atomic_write(path, data)
        with profile_lock.workspace_write_lock(lock_base):
            return _atomic_write(path, data)


def results_base(*, base: Path | None = None) -> Path:
    return _jail("runs", base=ensure_layout(base=base))


def experiments_dir(run_id: str, *, base: Path | None = None) -> Path:
    d = _jail(f"experiments/{run_id}", base=ensure_layout(base=base))
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_experiment_dir(run_id: str, *, base: Path | None = None) -> Path:
    """Each execution gets fresh outputs; retries/resumes cannot reuse stale metrics."""
    parent = experiments_dir(run_id, base=base)
    with _LOCK:
        for n in range(1, 10000):
            d = _jail(f"attempt-{n:03d}", base=parent)
            try:
                d.mkdir(exist_ok=False)
                return d
            except FileExistsError:
                continue
    raise FileExistsError("Could not allocate an experiment attempt folder")


def exports_dir() -> Path:
    return _jail("exports", base=ensure_layout())


def notes_dir() -> Path:
    return _jail("notes", base=ensure_layout())


def new_run_dir(ts: str | None = None, *, base: Path | None = None) -> Path:
    ts = ts or time.strftime("%Y%m%d-%H%M%S")
    with _LOCK:
        parent = results_base(base=base)
        for n in range(10000):
            d = _jail(f"run-{ts}" + (f"-{n}" if n else ""), base=parent)
            try:
                d.mkdir(exist_ok=False)
                return d
            except FileExistsError:
                continue
    raise FileExistsError("Could not allocate a unique run folder")


def saved_run_dirs(root: Path):
    """Discover both original runs and restored branches, excluding linked folders."""
    if not root.is_dir() or root.resolve(strict=True) != root.absolute():
        return
    with os.scandir(root) as entries:
        for entry in entries:
            if not entry.name.startswith(("run-", "branch-")) or not entry.is_dir(follow_symlinks=False):
                continue
            if os.name == "nt" and entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            yield root / entry.name


def legacy_runs_dir() -> Path:
    return config.data_dir() / "crew"
