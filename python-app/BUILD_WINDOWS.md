# Reproducible Windows build

Defer EXE builds until all R0–R5 roadmap work is complete. During development,
run the app from source and use `python -I -B tests/smoke_packaged.py source`
for the offline startup check. Add `--saved-runs` for the catalog check.

For final packaging, run `build_exe.ps1` from PowerShell on Windows x64 with Python 3.11 or newer.
Both packaging helpers require isolated interpreter startup before any non-builtin
imports. Invoke the helpers with `-I -B`. For a manual input check use
`python -I -B tools/check_release_inputs.py --root .`; manifest capture/writing
uses `python -I -B tools/write_build_manifest.py ...`. An ordinary helper launch
exits 2 before argparse/json or sibling modules can load from tools or the cwd.
The manifest loads its checker from the exact declared `.py` source after link
validation; it never adds the unchecked tools directory to `sys.path` or accepts
a same-name cached/sibling module. The two helpers are required/hash-bound inputs.
The script creates/uses `.venv-win-build`, installs the fully pinned and
hash-checked `requirements-win.lock.txt`, and writes artifacts only under
`dist/reproducible/` and PyInstaller work files under `build/reproducible/`.
It does not recursively clear the existing `dist/` or `build/` trees.
The bootstrap and effective build interpreter are inspected with isolated
`-I -B` startup before installation. Both must report Windows x64
(`win-amd64`), Python 3.11 or newer, and the same major/minor version. An existing
build environment from another interpreter stops the build before pip runs;
choose a matching bootstrap Python or manage that environment explicitly.
The lock targets Python 3.11; accepting a newer interpreter here does not
establish that its dependency graph, wheels or packaged runtime are compatible.

Research Lab is the application display name and executable filename.

The default produces `dist/reproducible/Research Lab.exe`; `-FastStart` produces an
onedir build at `dist/reproducible/Research Lab/Research Lab.exe`. Both builds inspect the
PyInstaller archive for `core.feed_http` and `core.labs_ui` and stop if either
module is missing. The build script includes these first-party modules explicitly; missing
modules stop the build before a package is emitted.
Archive checks use the pinned PyInstaller 6.22.3 reader under isolated `-I -B`
startup to inspect the raw table of contents. Exactly one CArchive entry of type
`z`, named `PYZ.pyz`, must contain both exact dotted keys, `core.feed_http` and
`core.labs_ui`, with PYZ module type `0`. CArchive data, slash paths, literal quote
characters, packages/namespaces and lookalike names cannot satisfy this check.
Brief viewer text omits entry types and cannot establish that membership.
Inspection reads archive metadata without extracting, importing or executing
packaged modules; it does not validate their bytecode or runtime behavior.
In onefile packages PyInstaller can mark data entries as binary when the
source passes its executable-access check on Windows. The manifest verifier
accepts either record type for the declared resources, checks the exact
uncompressed length and SHA-256, and rejects duplicate normalized paths.

## Windows job map

Pushes and pull requests run two independent checks. `windows-offline` installs
`requirements-win-test.lock.txt` with hashes and runs all four offline modes.
`windows-package` checks release inputs and synthetic helper/archive boundaries.

After completing R0–R5, manually dispatch the workflow with `roadmap_complete`
checked. It defaults to false. Once both checks pass on the same commit,
`windows-exe` builds `-FastStart` (onedir) and the default onefile package,
runs each through `tests/smoke_packaged.py`, and saves both manifests.
A skipped packaging job provides no release evidence.

Each successful build writes `dist/reproducible/build-manifest.json` with the
source revision and scoped Git status, exact source-content SHA-256, lock SHA-256,
installed locked/tool versions, and file-level plus package-level SHA-256 checksums.
The schema-2 source inventory uses policy `ai-labs-package-inputs-v7-exact-data`:

- Exact root inputs: `app.py`, `app.ico`, `build_exe.ps1`, `requirements.txt`, the
  four Windows `.in`/lock files, and the two release-check/manifest helpers.
- Every `.py`/`.qss` source under `core` (case-insensitive suffixes, including
  Windows `.PY`), including dirty, untracked and ignored
  source files. The inventory comes from these directories, not Git's index.
- Reviewed files in the three complete `--add-data` trees: fonts/icons/LaTeX
  resources and source metadata under `assets`, plus Python code, Dockerfiles,
  NOTICE/LICENSE, worker locks and upstream metadata under the two worker trees.
  Unknown bundled files, secret-like entries, generated/user directories, links,
  junctions, missing or unreadable inputs fail before a manifest is emitted.
- The Windows workflow when present. Git is required for revision/status;
  status text is diagnostic only, never the source-content identity.

Only `app.py` is a permitted app-root Python module. Unexpected root Python,
native-extension or legacy-bytecode files and package/namespace directories
are explicit blockers, checked by names and metadata before source reads.
Native suffix checks use the running interpreter's `EXTENSION_SUFFIXES`, with
conservative `.pyd`/`.so`/`.pyo` checks too. The tools root similarly permits only
the two declared packaging helpers and the two worker directories. Adding an
intentional first-party root module requires reviewing and updating the contract
and inventory; it must not be silently omitted or removed to pass a build.

The helper never scans the repository as a whole. It excludes real dotenv files,
root data/storage, venvs, tests, generated `.spec`, build/dist and other outputs;
it skips `core/__pycache__`. Cache/generated trees inside a whole copied data tree
are rejected because they would otherwise become unreviewed package contents.
Known excluded root trees are not enumerated or read; fixed metadata-only
`__init__` probes reject converting one into a regular source/native/bytecode
package. Python source is parsed and compiled without execution. Compilation
rejects invalid module scopes, duplicate arguments and misplaced future imports
that parsing alone accepts; it does not check runtime behavior. Static imports, relative
imports and literal `import_module`/`__import__` calls naming an excluded prefix
are rejected before any child read/descent. This includes excluded namespace
children, nested packages and native children. Comments and unrelated text data
are not import declarations. Computed targets and file-based import loaders have
no declared packaging contract and fail closed with an explicit diagnostic.
Module, import-function and file-loader identities propagate consistently through
simple name assignment chains, annotated assignments and chained assignments.
An alias of `importlib`/`builtins` or an importlib utility/machinery module retains
its identity; aliased file loaders and computed import targets retain the same
explicit-contract refusal. Possible identities are retained conservatively across
reassignments rather than erased. Assigning a recognized identity to an object
attribute, subscript or destructuring target requires an explicit contract.
Literal permitted imports and unrelated data aliases remain usable. Analysis does
not track identities through container values, function arguments/returns or
arbitrary reflection/Python execution. Earlier v3/v4/v5 snapshots cannot compare
equivalent under v6.
Unknown root directories, including new namespace packages, fail explicitly.
The manifest checks the Python bytes it hashes; the pre-install checker checks
only the app/declared helper/core/worker source trees. No excluded child is read
to determine its dependency origin. Matching PyInstaller module exclusions add
a packaging boundary after validation; an excluded dependency is an error before
that stage, never a supported source silently removed to make a package pass.
This is a maintained source-dependency contract, not a Python execution sandbox
or approval of arbitrary reflection/generated Python. Such a loader needs review
and an explicit dependency contract before packaging can use it.
Loose bytecode or native extension files under `core` are rejected before reads;
they could otherwise override Python source without participating in its identity.
The build captures the source inventory before PyInstaller and requires identical
revision/policy/content afterward. Source or lock changes during that interval
stop manifest publication. This is a cooperative consistency check, not an
immutable build sandbox or protection against edits changed and reverted between
the two captures. It records packaging identity; executable behavior still needs
its own runtime validation.

After changing `tools/orchestra_worker`, its upstream metadata or runtime lock,
prepare a fresh runtime manifest with
`python -I -B tools/orchestra_worker/build_runtime.py --install --lock <reviewed-lock.json> --manifest <new-runtime-manifest.json>`.
Then rerun `python -I -B tools/orchestra_worker/build_runtime.py --check --manifest <new-runtime-manifest.json>`.
The package build manifest is separate; do not reuse an old Orchestra manifest
after changing its bound inputs.

`requirements-win-build.in` is the short direct-pin input and includes the
packaging tool. `requirements-win.lock.txt` locks the resolved Windows x64
Python 3.11 dependency graph with artifact hashes. The test-only input and lock
add pytest, pydantic and tqdm. The last two support offline Orchestra import
checks. Regenerate both locks after reviewing package changes.

```powershell
uv pip compile requirements-win-build.in --python-version 3.11 --python-platform x86_64-pc-windows-msvc --generate-hashes --output-file requirements-win.lock.txt
uv pip compile requirements-win-test.in --python-version 3.11 --python-platform x86_64-pc-windows-msvc --generate-hashes --output-file requirements-win-test.lock.txt
```

Use a fresh Windows x64 Python 3.11 environment to repeat the offline test job.
Run these commands from `python-app` in a Git checkout. The runner copies
application sources and test inputs into a temporary directory, including
non-ignored local source edits. It excludes local profiles and dotenv files.
The Python network guard permits loopback for the local HTTP fixtures. This
guard is for cooperative tests and does not sandbox arbitrary subprocesses.

```powershell
python -m pip install --disable-pip-version-check --require-hashes -r requirements-win-test.lock.txt
python -m pip check
python -I -B -X utf8 tests/run_offline.py collect
python -I -B -X utf8 tests/run_offline.py test
python -I -B -X utf8 tests/run_offline.py validate-labs
python -I -B -X utf8 tests/run_offline.py validate-research
```

The package path additionally runs `tests/test_ai_windows_build.ps1`,
`tests/run_ai_review_followup_offline.py`, the inventory and boundary selections
of `tests/run_ai_build_inventory_offline.py`, and
`tests/run_ai_build_boundaries_cli_offline.py` before the two build/smoke pairs.
The configured commands are not evidence that CI or release has passed.

For build-only acceptance and affected existing build regressions, run
`python -I -B tests/run_ai_build_inventory_offline.py`. This runner reuses the
same filesystem/native/process/network guard and additionally denies all `core`
imports. It executes no application or JSON/chat tests, never loads synthetic
modules/binaries, and uses only fake Git and complete temporary source trees.
PathFinder probes resolve inert overrides without importing them. These checks
cannot replace package/runtime verification.

The separate CLI-boundary exercise is an isolated process started directly by
the outer shell. After installing the same guard, it runs the actual helpers as
`__main__` against a synthetic complete source tree, forces cold argparse/json
imports, and checks inert source/bytecode/current-ABI native neighbors without
opening or executing them. Both helpers must return exit 2 for those shadows and
exit 0 for valid synthetic inputs. Git is fake, no child process is permitted,
and this is helper-entry evidence rather than a real package/CI run. Static
assertions separately enforce isolated flags and exclusions at actual call sites.

These offline checks do not run installation, PyInstaller, an EXE, native
Credential Manager or the Windows workflow itself. Packaging and runtime checks
are separate commands.
