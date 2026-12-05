# Project review — 5 December 2026

The review covers the desktop app, research workflow, search tools, persistent
storage, exports, benchmark adapters and packaging helper. Existing feature work
in the checkout is retained in the resulting source snapshot.

## Fixed issues

| Trigger | Previous behavior | Result |
|---|---|---|
| Storage replacement fails | Failure was swallowed; quota could report a successful save | Errors propagate and quota records the persistence failure; original bytes remain intact |
| A malformed store is followed by a settings write | Empty fallback state could replace the original file | Mutations refuse unreadable storage; reads retain their default-value behavior |
| Workspace creation overlaps a settings write | Sharing the workspace writer introduced a lock-order risk | Both stores use a lock-free atomic I/O helper under their own state locks |
| Click a conversation row | A second `eventFilter` definition replaced selection handling | One filter handles both conversation clicks and chat scrolling |
| Load QC findings | Missing `json` import silently hid findings | Findings are parsed and displayed |
| Export a plain LaTeX report with a figure | An unescaped f-string brace evaluated `figure` as a variable | Figure environments export without `NameError` |
| Close during research, polishing or streaming | Running QThreads could outlive their window | Cancellation is requested and closure waits for workers to finish saving |
| Packaging resources are missing | The self-test treated a `MISSING` string as success | Missing files fail the self-test |
| PyInstaller or its installation fails | PowerShell could continue and announce success | Native exit codes and the expected executable are checked |
| Windows checks out hash-pinned files | Line-ending conversion could invalidate their recorded hashes | Git attributes preserve pinned asset/upstream bytes and normalize Python source endings |

## Repository cleanup

- Removed 277 generated experiment snapshots from Git tracking. Their existing
  local copies, historical summaries and reproduction scripts remain available.
- Deleted the four retired Lato/Manrope font binaries and updated the asset
  manifest. Their license notices remain for historical artwork attribution.
- Added ignore rules for machine-specific agent configuration, overnight session
  notes, research benchmark results and Ruff caches.
- Removed unused imports, local variables and obsolete stylesheet constants;
  retained the pinned upstream implementation unchanged.
- Added a small Ruff configuration for undefined names, unused bindings and
  syntax errors. Generated data and pinned upstream code are excluded.

## Checks

```powershell
python -m pytest python-app/tests -q
python -m ruff check python-app
python python-app/benchmarks/labs/benchmark.py validate
python python-app/benchmarks/research/benchmark.py validate
```

The PowerShell build script is parsed without executing a build. Required bundle
resource checks are tested with isolated fixtures. Asset, LaTeX and upstream
manifest hashes are also verified against the Git index, so the check covers the
bytes being committed. No live model requests or Docker builds are part of this
review's verification.
