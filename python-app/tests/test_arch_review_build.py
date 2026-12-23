"""Deterministic packaging and build-manifest regression checks."""
import hashlib
import json
from pathlib import Path
import types


ROOT = Path(__file__).resolve().parents[1]


def _load_tool(path, name):
    module = types.ModuleType(name)
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    return module


def _direct_pins(path):
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "-")) and "==" in line:
            name, version = line.split("==", 1)
            pins[name.lower().replace("_", "-")] = version
    return pins


def _lock_pins(path):
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "==" in line and not line.startswith(("#", "-")):
            name, version = line.split("==", 1)
            pins[name.lower().replace("_", "-")] = version.split()[0].rstrip("\\")
    return pins


def test_reproducible_windows_lock_pins_runtime_and_build_tools():
    build_input = _direct_pins(ROOT / "requirements-win-build.in")
    build_lock = _lock_pins(ROOT / "requirements-win.lock.txt")
    assert build_input["pyinstaller"] == "6.22.3"
    assert build_input["pip"] == "26.2"
    for name, version in build_input.items():
        assert build_lock[name] == version
    assert all("--hash=sha256:" in line for line in
               (ROOT / "requirements-win.lock.txt").read_text(encoding="utf-8").splitlines()
               if line.strip().startswith("--hash="))
    test_pins = _lock_pins(ROOT / "requirements-win-test.lock.txt")
    assert test_pins["pytest"] == "9.1.1"
    assert test_pins["pyinstaller"] == "6.22.3"
    for name in ("pydantic", "tqdm"):
        assert test_pins[name] == _direct_pins(ROOT / "requirements-win-test.in")[name]
        assert name not in build_input


def test_windows_packaging_declares_dynamic_untracked_modules_and_manifest():
    script = (ROOT / "build_exe.ps1").read_text(encoding="utf-8")
    assert "requirements-win.lock.txt" in script
    assert "--require-hashes" in script
    assert "--hidden-import core.feed_http" in script
    assert "--hidden-import core.labs_ui" in script
    assert "check_release_inputs.py" in script
    assert "from PyInstaller.archive.readers import CArchiveReader, PKG_ITEM_PYZ" in script
    assert "--recursive --brief" not in script
    assert "write_build_manifest.py" in script
    assert "Remove-Item -Recurse" not in script
    assert "pip install --upgrade pyinstaller" not in script
    workflow = (ROOT.parent / ".github" / "workflows" / "ai-labs-windows-build.yml").read_text(
        encoding="utf-8")
    assert "-I -B tools/check_release_inputs.py --root ." in workflow
    assert "if: steps.sources.outputs.present" not in workflow
    assert "Skipped executable packaging" not in workflow


def test_clean_checkout_release_gate_fails_explicitly_for_missing_package_inputs(tmp_path, capsys):
    checker = _load_tool(ROOT / "tools" / "check_release_inputs.py", "release_input_check_test")
    expected = set(checker.REQUIRED_RELEASE_INPUTS)
    assert set(checker.missing_release_inputs(tmp_path)) == expected
    exit_code = checker.main(["--root", str(tmp_path)])
    assert exit_code == 2
    message = capsys.readouterr().err
    assert "Release packaging blocked" in message
    assert "core/feed_http.py" in message and "core/labs_ui.py" in message

    for relative in checker.REQUIRED_RELEASE_INPUTS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("synthetic release input\n", encoding="utf-8")
    assert checker.missing_release_inputs(tmp_path) == []


def test_manifest_hashes_directory_and_lock(tmp_path, monkeypatch):
    from test_ai_review_followup import _source_fixture

    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    manifest = tool.build_manifest(artifact, lock, root, "onedir")
    assert manifest["lock"]["sha256"] == hashlib.sha256(lock.read_bytes()).hexdigest()
    assert manifest["lock"]["packages"] == {"pyinstaller": "6.22.3", "requests": "2.34.2"}
    assert manifest["artifact"]["file_count"] == 2
    assert manifest["artifact"]["sha256"] == hashlib.sha256(json.dumps(
        manifest["artifact"]["files"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
