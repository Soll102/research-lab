"""Bind a packaged artifact to exact, allowlisted application source bytes."""
import sys

if not sys.flags.isolated or not sys.flags.safe_path:
    print("Release helper requires isolated startup: python -I -B tools/write_build_manifest.py", file=sys.stderr)
    raise SystemExit(2)

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import subprocess
import types
from pathlib import Path


def _load_exact_contract():
    # -I deliberately removes the sibling directory from the import path.
    # Read the declared source explicitly; never add tools/cwd to sys.path or
    # accept a preloaded module/cache with the same import name.
    path = Path(__file__).absolute().with_name("check_release_inputs.py")
    for candidate in (*reversed(path.parents), path):
        if candidate.is_symlink() or getattr(candidate.lstat(), "st_file_attributes", 0) & 0x400:
            raise RuntimeError("Linked release checker source: " + str(path))
    module = types.ModuleType("_ai_labs_exact_release_contract")
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    return module


CONTRACT = _load_exact_contract()
native_or_bytecode = CONTRACT.native_or_bytecode
require_release_inputs = CONTRACT.require_release_inputs


SOURCE_POLICY = "ai-labs-package-inputs-v7-exact-data"
ROOT_INPUTS = (
    "app.py", "app.ico", "build_exe.ps1", "requirements.txt",
    "requirements-win-build.in", "requirements-win.lock.txt",
    "requirements-win-test.in", "requirements-win-test.lock.txt",
    "tools/check_release_inputs.py", "tools/write_build_manifest.py",
)
BUNDLED_TREES = ("assets", "tools/orchestra_worker", "tools/research_worker")
BUNDLED_EXACT = ("app.ico", "core/theme.qss", *CONTRACT.EXPERIMENT_WORKER_FILES)
BLOCKED_PARTS = {
    "data", "storage", "output", "dist", "build", "venv", ".venv",
    ".venv-win-build", ".git", ".pytest_cache", "__pycache__",
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _package_versions(lock_text: str) -> dict[str, str]:
    versions = {}
    for line in lock_text.splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+)==([^\\\s]+)", line)
        if match:
            name = re.sub(r"[-_.]+", "-", match.group(1)).lower()
            versions[name] = match.group(2)
    return dict(sorted(versions.items()))


def _unlinked(base: Path, path: Path) -> Path:
    """Reject links/junctions before resolving or reading their targets."""
    try:
        relative = path.relative_to(base)
    except ValueError as exc:
        raise RuntimeError("Release input is outside its declared root") from exc
    current = base
    for part in ("", *relative.parts):
        current /= part
        if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
            raise RuntimeError("Linked release input: " + str(path))
        try:
            attributes = getattr(current.lstat(), "st_file_attributes", 0)
        except FileNotFoundError:
            continue  # Optional workflow or a missing input checked before hashing.
        # Python 3.11 has no Path.is_junction(); reject Windows reparse points
        # using lstat metadata before following any directory entry.
        if attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
            raise RuntimeError("Reparse-point release input: " + str(path))
    return path


def _bundled_file(relative: str) -> bool:
    """Declared data trees contain only reviewed file types or exact resources."""
    path = Path(relative)
    parts = path.parts
    if relative in ("assets/sources.json", CONTRACT.EXPERIMENT_RECIPE):
        return True
    if len(parts) == 3 and parts[:2] == ("assets", "fonts"):
        return path.suffix == ".ttf" or path.name in {
            "README.md", "OFL.txt", "IBM-Plex-OFL.txt", "Lato-OFL.txt",
            "Inter-OFL.txt", "Montserrat-OFL.txt", "OpenSans-OFL.txt",
        }
    if len(parts) == 3 and parts[:2] == ("assets", "icons"):
        return path.suffix == ".svg" or path.name == "LICENSE.txt"
    if parts[:2] == ("assets", "latex"):
        return (len(parts) == 3 and path.name in {"sources.json", "venue_profiles.json", "NOTICE.md"}
                or len(parts) == 4 and path.suffix in {".sty", ".bst"})
    if any(relative.startswith(tree + "/") for tree in BUNDLED_TREES[1:]):
        return path.suffix.lower() == ".py" or path.name in {
            "Dockerfile", "NOTICE", "LICENSE", "requirements.lock", "upstream_manifest.json",
        }
    return False


def _tree_inputs(root: Path, tree: str, *, bundled: bool) -> list[Path]:
    result = []

    def visit(directory: Path):
        _unlinked(root, directory)
        with os.scandir(directory) as entries:
            for entry in entries:
                path = directory / entry.name
                lower = entry.name.lower()
                # Exact file lists are passed to the packager. Never visit, hash
                # or package caches, or accept other generated/secret trees.
                if lower in BLOCKED_PARTS or lower.startswith((".env", ".venv")) or lower == "store.json":
                    if lower == "__pycache__" and entry.is_dir(follow_symlinks=False):
                        _unlinked(root, path)
                        continue
                    raise RuntimeError("Forbidden entry in release input tree: " + str(path))
                _unlinked(root, path)
                if entry.is_dir(follow_symlinks=False):
                    visit(path)
                elif entry.is_file(follow_symlinks=False):
                    relative = path.relative_to(root).as_posix()
                    if bundled:
                        if not _bundled_file(relative):
                            raise RuntimeError("Unreviewed bundled release input: " + relative)
                        result.append(path)
                    elif path.suffix.lower() in {".py", ".qss"}:
                        result.append(path)
                    elif native_or_bytecode(path.name):
                        raise RuntimeError("Unsupported executable release input: " + relative)
                else:
                    raise RuntimeError("Nonregular release input: " + str(path))

    visit(root / tree)
    return result


def _bundle_data_paths(root: Path) -> list[Path]:
    """Exact first-party PyInstaller data inputs. No cache or example traversal."""
    files = [_unlinked(root,root / name) for name in BUNDLED_EXACT]
    for tree in BUNDLED_TREES:
        files.extend(_tree_inputs(root,tree,bundled=True))
    return sorted(set(files))


def _source_state(root: Path) -> dict:
    """Hash declared sources, even ignored/untracked ones; never scan the repo.

    Git supplies revision/status metadata only. Filesystem enumeration is limited
    to core source and the declared data trees, plus exact maintenance resources.
    Unknown bundled files fail before read. The packager consumes only this
    manifest's exact data files; no tree is handed to PyInstaller verbatim.
    The generated .spec, tests, .env, user data, venv and outputs are not inputs.
    """
    root = Path(os.path.abspath(root))
    try:
        # The first capture must reject missing mandatory modules, as well as
        # shadows that were never part of any earlier inventory.
        require_release_inputs(root)
        repo_root = Path(subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], cwd=root, check=True,
            capture_output=True, text=True, timeout=5).stdout.strip())
        repo_root = Path(os.path.abspath(repo_root))
        root.relative_to(repo_root)
        _unlinked(repo_root, root)
        revision = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"], cwd=repo_root, check=True,
            capture_output=True, text=True, timeout=5).stdout.strip()
        if not re.fullmatch(r"[0-9a-f]{40,64}", revision):
            raise RuntimeError("Git did not report an exact source revision")
        code_paths = [_unlinked(root, root / name) for name in ROOT_INPUTS]
        code_paths.extend(_tree_inputs(root, "core", bundled=False))
        bundled = _bundle_data_paths(root)
        data_inputs = [path.relative_to(root).as_posix() for path in bundled]
        paths = code_paths + bundled
        workflow = repo_root / ".github/workflows/ai-labs-windows-build.yml"
        _unlinked(repo_root, workflow)
        if workflow.is_file():
            paths.append(workflow)
        source_files = []
        for path in sorted(set(paths)):
            data = path.read_bytes()  # Missing/unreadable inputs fail closed.
            if path.suffix.lower() == ".py":
                CONTRACT.validate_dependency_source(root, path, data)
            source_files.append({"path": path.relative_to(repo_root).as_posix(),
                                 "bytes": len(data), "sha256": _sha256(data)})
        status = subprocess.run(
            ["git", "--no-optional-locks", "status", "--porcelain=1", "-z", "--untracked-files=all", "--",
             *(item["path"] for item in source_files)], cwd=repo_root, check=True,
            capture_output=True, timeout=15).stdout
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Cannot establish exact release source identity") from exc
    return {"revision": revision, "dirty": bool(status),
            "status_sha256": _sha256(status), "policy": SOURCE_POLICY,
            "content_sha256": _sha256(_canonical(source_files)),
            "bundle_data": data_inputs, "bundle_data_sha256": _sha256(_canonical(data_inputs)),
            "file_count": len(source_files), "files": source_files, "status": "available"}


def _artifact_files(artifact: Path) -> list[dict]:
    _unlinked(artifact, artifact)
    if artifact.is_file():
        targets = [(artifact.name, artifact)]
    elif artifact.is_dir():
        targets = []
        for path in artifact.rglob("*"):
            _unlinked(artifact, path)
            if path.is_file():
                targets.append((path.relative_to(artifact).as_posix(), path))
    else:
        raise FileNotFoundError(f"Packaged artifact not found: {artifact}")
    files = []
    for name, path in sorted(targets):
        data = path.read_bytes()
        files.append({"path": name, "bytes": len(data), "sha256": _sha256(data)})
    if not files:
        raise RuntimeError("Empty packaged artifact")
    return files


def build_manifest(artifact: Path, lock: Path, source_root: Path, build_mode: str,
                   source_snapshot: Path | None = None) -> dict:
    source = _source_state(source_root)
    if source_snapshot is not None:
        expected = json.loads(source_snapshot.read_text(encoding="utf-8"))
        for key in ("policy", "revision", "content_sha256", "files", "bundle_data", "bundle_data_sha256"):
            if source.get(key) != expected.get(key):
                raise RuntimeError("Release source changed during packaging; rebuild before publishing")
    if Path(os.path.abspath(lock)) != Path(os.path.abspath(source_root)) / "requirements-win.lock.txt":
        raise RuntimeError("Release lock must be the source inventory's requirements-win.lock.txt")
    lock_bytes = lock.read_bytes()
    lock_record = next(item for item in source["files"]
                       if item["path"].endswith("/requirements-win.lock.txt")
                       or item["path"] == "requirements-win.lock.txt")
    if lock_record["sha256"] != _sha256(lock_bytes):
        raise RuntimeError("Release lock changed while writing the manifest")
    versions = _package_versions(lock_bytes.decode("utf-8"))
    installed = {}
    for name in versions:
        try:
            installed[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            installed[name] = None
    files = _artifact_files(artifact)
    return {
        "schema": 2, "build_mode": build_mode, "source": source,
        "lock": {"path": lock.name, "sha256": _sha256(lock_bytes),
                 "packages": versions, "installed_versions": installed},
        "toolchain": {"python": sys.version.split()[0], "platform": platform.platform(),
                      "machine": platform.machine(), "pyinstaller": installed.get("pyinstaller")},
        "artifact": {"path": artifact.name, "kind": "directory" if artifact.is_dir() else "file",
                     "file_count": len(files), "bytes": sum(item["bytes"] for item in files),
                     "sha256": _sha256(_canonical(files)), "files": files},
    }


def verify_packaged_sandbox(artifact: Path, build_mode: str, manifest: dict) -> None:
    """Verify exact data bytes and Python module presence without executing the EXE."""
    from PyInstaller import __version__
    from PyInstaller.archive.readers import (
        CArchiveReader, PKG_ITEM_BINARY, PKG_ITEM_DATA, PKG_ITEM_PYZ,
    )
    from PyInstaller.loader.pyimod01_archive import PYZ_ITEM_MODULE

    if __version__ != "6.22.3":
        raise RuntimeError("Package inspection requires PyInstaller 6.22.3")
    executable = artifact / "Research Lab.exe" if build_mode == "onedir" else artifact
    package = CArchiveReader(str(executable))
    embedded = [name for name, row in package.toc.items() if row[-1] == PKG_ITEM_PYZ]
    if embedded != ["PYZ.pyz"]:
        raise RuntimeError("Packaged EXE has an unexpected Python archive layout")
    toc = package.open_embedded_archive(embedded[0]).toc
    for module in ("core.experiment_settings", "core.experiment_ui", "core.experiment_batch_ui",
                   "core.experiment_batch", "core.sandbox_experiments", "core.experiment_profiles",
                   "core._reviewed_experiment_inputs", "core._sealed_experiment_inputs",
                   "core.fixed_regression_handoff"):
        record = toc.get(module)
        if not isinstance(record,tuple) or len(record)!=3 or record[0]!=PYZ_ITEM_MODULE:
            raise RuntimeError("Packaged archive is missing Python module " + module)

    source = manifest["source"]
    rel_root = next(row["path"].removesuffix("app.ico") for row in source["files"]
                    if row["path"].endswith("/app.ico") or row["path"]=="app.ico")
    expected = {row["path"][len(rel_root):]:row for row in source["files"]
                if row["path"].startswith(rel_root)
                and row["path"][len(rel_root):] in source["bundle_data"]}
    if set(expected) != set(source["bundle_data"]):
        raise RuntimeError("Declared data inputs are missing source identities")
    worker_prefixes = ("assets/", "tools/experiment_worker/", "tools/orchestra_worker/", "tools/research_worker/")
    if build_mode == "onedir":
        names = {row["path"].removeprefix("_internal/"):row for row in manifest["artifact"]["files"]
                 if row["path"].startswith("_internal/")}
        unmatched = {name for name in names if name.casefold().startswith(worker_prefixes)} - expected.keys()
        for name,row in expected.items():
            packaged = names.get(name)
            if packaged is None or (packaged["bytes"],packaged["sha256"]) != (row["bytes"],row["sha256"]):
                raise RuntimeError("Packaged data identity mismatch: " + name)
    else:
        # PyInstaller 6.22.3 emits DATA as BINARY when os.access(X_OK)
        # succeeds, including ordinary files on Windows. Check only the
        # declared names and exact bytes, never extract a module or link.
        names = {}
        for key, entry in package.toc.items():
            name = key.replace("\\", "/")
            if name not in expected and not name.casefold().startswith(worker_prefixes):
                continue
            if name in names or entry[-1] not in (PKG_ITEM_DATA, PKG_ITEM_BINARY):
                raise RuntimeError("Unexpected packaged entry: " + name)
            names[name] = key
        unmatched = names.keys() - expected.keys()
        for name, row in expected.items():
            key = names.get(name)
            if key is None or package.toc[key][2] != row["bytes"]:
                raise RuntimeError("Packaged data identity mismatch: " + name)
            data = package.extract(key)
            if len(data) != row["bytes"] or _sha256(data) != row["sha256"]:
                raise RuntimeError("Packaged data identity mismatch: " + name)
    if unmatched:
        raise RuntimeError("Unexpected first-party data in archive: " + ", ".join(sorted(unmatched)))
    manifest["sandbox_bundle_verified"] = {"files":len(expected),"modules":9,
                                           "bundle_data_sha256":source["bundle_data_sha256"]}


def verify_installed_lock(source_root: Path, source: dict) -> None:
    """Check the current interpreter against the exact release lock, no installs."""
    lock = _unlinked(source_root,source_root / "requirements-win.lock.txt")
    data = lock.read_bytes()
    recorded = next(r for r in source["files"] if r["path"].endswith("/requirements-win.lock.txt")
                    or r["path"]=="requirements-win.lock.txt")
    if _sha256(data)!=recorded["sha256"]:
        raise RuntimeError("Release lock changed during toolchain verification")
    mismatches=[]
    for name, required in _package_versions(data.decode("utf-8")).items():
        try:
            installed=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            installed=None
        if installed != required:
            mismatches.append(f"{name}: installed={installed or 'missing'}, locked={required}")
    if mismatches:
        raise RuntimeError("Installed toolchain does not match release lock: " + "; ".join(mismatches))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifact", type=Path)
    parser.add_argument("--lock", type=Path)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--build-mode", choices=("onefile", "onedir"))
    parser.add_argument("--source-snapshot", type=Path)
    parser.add_argument("--capture-source", action="store_true")
    parser.add_argument("--require-installed-lock", action="store_true")
    parser.add_argument("--verify-sandbox-bundle", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.capture_source and args.verify_sandbox_bundle:
        parser.error("--verify-sandbox-bundle requires a packaged artifact")
    if not args.capture_source and None in (args.artifact, args.lock, args.build_mode):
        parser.error("--artifact, --lock and --build-mode are required for a build manifest")
    try:
        manifest = (_source_state(args.source_root) if args.capture_source else build_manifest(
            args.artifact, args.lock, args.source_root, args.build_mode, args.source_snapshot))
        if args.require_installed_lock:
            verify_installed_lock(Path(os.path.abspath(args.source_root)),
                                  manifest if args.capture_source else manifest["source"])
        if args.verify_sandbox_bundle:
            verify_packaged_sandbox(args.artifact,args.build_mode,manifest)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print("Release manifest blocked: " + str(exc), file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
