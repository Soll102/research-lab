"""Exercise real helper __main__ code under an outer isolated, guarded process.

Run directly from the outer shell with python -I -B. No child process is used.
Only synthetic source roots and fake Git responses are allowed in this exercise.
"""
import sys

if not sys.flags.isolated or not sys.flags.safe_path:
    raise SystemExit("This CLI boundary exercise requires python -I -B")

import contextlib
from importlib import machinery
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import time
import types

TESTS = Path(__file__).absolute().parent
sys.path.insert(0, str(TESTS))
from run_ai_review_followup_offline import APP, FollowupBoundary, _absolute

sys.path.remove(str(TESTS))


class CliBoundary(FollowupBoundary):
    def __init__(self, root):
        super().__init__(root)
        self.forbidden = set()

    def opened(self, path, mode, flags):
        if isinstance(path, (str, bytes, os.PathLike)) and _absolute(path) in self.forbidden:
            # No exemptions: even an attempted override read fails the exercise.
            self.deny("bootstrap_override_read")
        return super().opened(path, mode, flags)


def exercise(boundary):
    checks = boundary.self_check()
    try:
        subprocess.Popen(["offline-cli-boundary-never-execute"])
    except PermissionError:
        checks += 1
    else:
        raise AssertionError("Child-process boundary failed")
    boundary.counts.clear()

    class NoApplicationImports:
        def find_spec(self, fullname, path=None, target=None):
            if fullname == "core" or fullname.startswith("core."):
                boundary.deny("application_import")

    sys.meta_path.insert(0, NoApplicationImports())
    source = {name: (APP / "tools" / name).read_bytes()
              for name in ("check_release_inputs.py", "write_build_manifest.py")}
    contract = types.ModuleType("synthetic_fixture_contract")
    contract.__file__ = str(APP / "tools/check_release_inputs.py")
    exec(compile(source["check_release_inputs.py"], contract.__file__, "exec"), contract.__dict__)
    root = boundary.root / "checkout"
    for name in contract.REQUIRED_RELEASE_INPUTS:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"# synthetic mandatory input\n")
    for name, data in source.items():
        (root / "tools" / name).write_bytes(data)
    lib = Path(sys.base_prefix) / "Lib"

    def fake_git(arguments, **kwargs):
        if arguments == ["git", "rev-parse", "--show-toplevel"]:
            stdout = str(boundary.root)
        elif arguments == ["git", "rev-parse", "--verify", "HEAD"]:
            stdout = "a" * 40
        else:
            assert arguments[:7] == ["git", "--no-optional-locks", "status", "--porcelain=1", "-z", "--untracked-files=all", "--"]
            stdout = b""
        return subprocess.CompletedProcess(arguments, 0, stdout=stdout, stderr="")

    subprocess.run = fake_git
    results = []
    for helper in source:
        for module in ("argparse", "json"):
            for suffix in dict.fromkeys((".py", ".pyc", *machinery.EXTENSION_SUFFIXES)):
                candidate = root / "tools" / (module + suffix)
                candidate.write_bytes(b"INERT_BOOTSTRAP_SHADOW = True\n")
                spec = machinery.PathFinder.find_spec(module, [str(root / "tools")])
                assert spec is not None and Path(spec.origin) == candidate
                boundary.forbidden.add(_absolute(candidate))
                # Force actual cold stdlib resolution under the unchanged real
                # isolated sys.path; never add tools/cwd for sibling imports.
                for name in tuple(sys.modules):
                    if name == "argparse" or name == "json" or name.startswith("json."):
                        del sys.modules[name]
                assert "" not in sys.path
                assert all(Path(path).absolute() not in {root, root / "tools"} for path in sys.path)
                sys.modules["check_release_inputs"] = types.ModuleType("forged_sibling_must_not_be_used")
                script = root / "tools" / helper
                if helper == "check_release_inputs.py":
                    arguments = [str(script), "--root", str(root)]
                else:
                    arguments = [str(script), "--capture-source", "--source-root", str(root),
                                 "--output", str(boundary.root / "must-not-exist.json")]
                diagnostic = io.StringIO()
                with contextlib.redirect_stderr(diagnostic), contextlib.redirect_stdout(io.StringIO()):
                    sys.argv = arguments
                    try:
                        runpy.run_path(str(script), run_name="__main__")
                    except SystemExit as exc:
                        exit_code = exc.code
                    else:
                        raise AssertionError("Helper did not return its real CLI exit")
                assert exit_code == 2 and "Unexpected importable release input" in diagnostic.getvalue()
                assert Path(sys.modules["argparse"].__file__).is_relative_to(lib)
                if "json" in sys.modules:
                    assert Path(sys.modules["json"].__file__).is_relative_to(lib)
                assert not (boundary.root / "must-not-exist.json").exists()
                results.append({"helper": helper, "shadow": module + suffix, "main_exit": exit_code})
                boundary.forbidden.remove(_absolute(candidate))
                candidate.unlink()
    # A valid tree must remain usable through the same __main__ entry path,
    # including exact sibling loading while the forged module is still present.
    for helper in source:
        script = root / "tools" / helper
        output = boundary.root / "synthetic-source-capture.json"
        sys.argv = ([str(script), "--root", str(root)] if helper == "check_release_inputs.py" else
                    [str(script), "--capture-source", "--source-root", str(root), "--output", str(output)])
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                runpy.run_path(str(script), run_name="__main__")
            except SystemExit as exc:
                assert exc.code == 0
            else:
                raise AssertionError("Helper did not return its real CLI exit")
        results.append({"helper": helper, "valid_main_exit": 0})
    print(json.dumps({"execution": "isolated outer process; guarded runpy __main__; fake Git; no children",
                      "helper_main_results": results, "guard_self_checks_passed": checks,
                      "application_modules_imported": sorted(name for name in sys.modules if name == "core" or name.startswith("core.")),
                      "unexpected_boundary_attempts": boundary.counts}, sort_keys=True))
    return 3 if boundary.counts else 0


def _cleanup_temp(path: Path):
    """Retry Windows temp cleanup when the OS recreates an empty cache folder."""
    for _ in range(12):
        try:
            shutil.rmtree(path)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) != 145 or not path.is_dir():
                raise
            time.sleep(0.1)
    if any(p.is_file() for p in path.rglob("*")):
        raise OSError(145, "Windows temp cleanup left files behind", str(path))


def main():
    parent = Path(os.environ["LOCALAPPDATA"]) / "Temp/opencode"
    directory = Path(tempfile.mkdtemp(prefix="ai-build-cli-boundaries-", dir=parent))
    try:
        boundary = CliBoundary(directory)
        boundary.install()
        with contextlib.chdir(directory):
            return exercise(boundary)
    finally:
        _cleanup_temp(directory)


if __name__ == "__main__":
    raise SystemExit(main())
