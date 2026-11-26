# Workspace — local folder read/write for AI Labs

Date: 2026-10-28
Status: design proposal (not implemented)

## Problem

Today every artifact the app produces lives in a hidden folder:

- Run artifacts: `%LOCALAPPDATA%\AILabs\crew\run-YYYYmmdd-HHMMSS\`
- Single store: `%LOCALAPPDATA%\AILabs\store.json`
- Sandbox experiment output (CSV, figures, intermediate files) lives in a
  throwaway jail dir and only `figure.png` + metrics are copied back.

Consequences:

1. Users cannot point AI Labs at their own project folder.
2. Local datasets cannot feed an experiment — the Data Agent only has
   read-only web tools (`tool_search_papers`, `tool_news`, `tool_trending`,
   `tool_abstract`, `tool_fulltext`).
3. Reports/PDFs/BibTeX must be manually fished out of AppData.
4. Chat answers can only be exported via the per-conversation `.md` menu.

## Proposal: one user-chosen folder = the Workspace

The user locates **one local folder** (Settings page + a picker on the new
Workspace page). Its path is stored as `workspace_root` in `store.json`
(settings section, same `get_setting`/`set_setting` path as every other
option). Everything file-related in the app is scoped to that folder through
a single new module.

### New module: `core/workspace.py`

Follows the exact conventions of `core/storage.py` (module-level
`threading.RLock`, atomic temp-file-then-`os.replace` writes):

```python
# core/workspace.py  (sketch)
import os, threading
from pathlib import Path
from . import storage

_LOCK = threading.RLock()
MAX_READ_BYTES  = 2 * 1024 * 1024     # 2 MB read cap
MAX_WRITE_BYTES = 1 * 1024 * 1024     # 1 MB write cap
TEXT_EXT = {".md", ".txt", ".csv", ".json", ".py", ".tex", ".bib",
            ".ris", ".yaml", ".yml", ".toml", ".log", ".tsv"}

def root() -> Path | None:
    p = storage.get_setting("workspace_root", "")
    if not p:
        return None
    rp = Path(p).expanduser().resolve()
    return rp if rp.is_dir() else None

def _jail(rel: str | Path) -> Path:
    """Resolve inside the workspace root or raise. The ONLY path entry point."""
    r = root()
    if r is None:
        raise RuntimeError("No workspace set")
    target = (r / rel).resolve()
    if not target.is_relative_to(r):        # blocks ".." and symlink escape
        raise PermissionError("Path escapes the workspace")
    return target

def list_files(rel: str = "", depth: int = 3) -> list[dict]: ...
def read_text(rel: str) -> str: ...          # size + extension guards
def write_text(rel: str, content: str) -> Path: ...   # atomic, mkdir parents
def read_bytes(rel: str) -> bytes: ...
```

Rules:

- **Path jail.** Every operation goes through `_jail()`. Nothing in UI or
  crew code ever joins user-supplied strings to the root directly.
- **Read/write ≠ execute.** Running code still means `sandbox.scan_code` +
  the 3-tier sandbox. The workspace only adds file I/O.
- **No workspace → inert.** `root() is None` makes every function raise and
  the UI hides workspace affordances. Default state is exactly today's app.

### UI: an 8th sidebar page "Workspace"

`core/ui_main.py` already builds pages off the left sidebar; add one entry
between Saved and Labs (Slate theme, same card styling):

- **Header:** current root path + `Change…` (QFileDialog.getExistingDirectory)
  + `Open in Explorer` + `Reload`.
- **Left pane:** file tree (`QTreeView` on `QFileSystemModel` filtered to the
  root — free, virtualized, no custom walker needed).
- **Right pane:** read-only preview — markdown rendered with the existing
  `core/md.py` renderer, code with plain `<pre>`, images inline, CSV as a
  small table; size/extension guard messages otherwise. `Open externally`
  button (QDesktopServices.openUrl) for editing in the user's own editor.
  Deliberately **no in-app code editor** in v1 — the app is a research tool,
  not an IDE; preview + open-external covers the need without a new attack
  surface.
- Subfolders `data/`, `notes/`, `runs/`, `experiments/`, `exports/` are
  auto-created on first use (idempotent `mkdir`).

### Integration points (the "labs experience" part)

**1. Crew tool for local data** — `crew_tools.tool_workspace_files`:

```
action=list                     -> file listing (name, size, mtime)
action=read, path="data/x.csv"  -> content (truncated at 60k chars for prompts)
```

Registered exactly like the existing Data Agent tools, same 0-quota-cost
policy, only available when a workspace is set. The Data Agent prompt gets
one extra line: "Local datasets may be available via tool_workspace_files;
check `list` before claiming no data exists." This is what lets a Research
run analyze **the user's own numbers** instead of only web sources.

**2. Experiment outputs persist** — when a workspace is set,
`crew_graph`'s experiment node calls
`sandbox.run(code, workdir=workspace/experiments/<run-id>, …)`. The AST scan,
allow-list and jail semantics are unchanged; only the workdir moves from a
temp dir to a persistent one, so CSVs/models/logs survive the run. The
run-folder copy-back of `figure.png`/`05_results.json` stays as-is.

**3. Artifact mirror** — after a run finishes (and after QC & Polish),
`run.json` gains `workspace_mirror: "<root>/runs/<run-id>"` and the crew
copies the user-facing subset (`08_report.md`, `08_report_polished.md` if
present, `figure.png`, `stats.png`, `09_bibliography.bib/.ris`,
`09_paper.tex`, `REPRODUCE.md`). AppData remains the source of truth for the
UI's Progress/Report/Artifacts tabs (no behavior change when no workspace).

**4. Chat ⇄ workspace** — two small hooks on the AI page:
- Drag-and-drop (or `+ Attach` button) a file from the workspace tree into
  the chat → content appended to the next prompt (capped 50k chars, same
  `MAX_MSG_CHARS` spirit).
- `Save to workspace` on any answer → writes `notes/YYYY-mm-dd-<slug>.md`.

**5. Export buttons** — the existing PDF / BibTeX / RIS / LaTeX export
dialogs default their save path to `workspace/exports/` when a workspace is
set; the free-path dialog remains available.

### Budget / quota notes

- `tool_workspace_files` costs 0 requests (same class as `tool_news`).
- Reading a dataset adds prompt tokens; `fit_context`'s head+tail rule
  already protects against oversized prompts. The 60k-char tool cap keeps a
  single read from eating a free model's context.

### Security notes (stated plainly, same style as sandbox README)

- The workspace is **user data, not a security boundary against the user** —
  the jail exists to stop buggy/AI-generated paths (`..`, absolute paths)
  from writing outside the folder, not to stop the user themselves.
- Executables/binaries are never read into prompts; only `TEXT_EXT`.
- Writes are atomic; a crash mid-write cannot corrupt an existing file.
- The sandbox documentation's known limit (WSL can read world-readable host
  files) is unchanged — the experiment workdir inside the workspace is
  readable by the jailed process by design; that's the point of feeding it
  data.

### Test plan (additions to `tests/test_core.py`)

1. `_jail` blocks `..`, absolute paths, symlink escape (tmp tree fixture).
2. read/write size + extension guards; atomic write leaves no `.tmp` behind.
3. `root()` returns None when unset / when the folder was deleted on disk.
4. `tool_workspace_files` list/read shapes + truncation at 60k chars.
5. Artifact mirror copies exactly the user-facing subset; no mirror when
   workspace unset (today's behavior preserved).
6. Experiment workdir lands under `workspace/experiments/<run-id>`.
7. store.json gains only the `workspace_root` setting key.

### Rollout

1. `core/workspace.py` + tests (no UI) — merge-safe, feature invisible.
2. Workspace page (tree + preview + folder picker).
3. Crew tool + experiment workdir + artifact mirror.
4. Chat attach/save + export defaults.

Each step ships independently; step 1–2 already deliver the "locate folder,
read/write files" request, steps 3–4 deliver the labs integration.