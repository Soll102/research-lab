"""Bootstrap definitions and excluded-dependency challenges; no target imports."""
import ast
import builtins
from importlib import machinery
import json
import io
from pathlib import Path
import types

import pytest

from test_ai_review_followup import APP, _load_tool, _source_fixture


@pytest.mark.parametrize("helper", ["check_release_inputs", "write_build_manifest"])
def test_boundaries_guard_precedes_nonbuiltin_imports_and_launches_are_isolated(helper):
    text = (APP / "tools" / (helper + ".py")).read_text(encoding="utf-8")
    tree = ast.parse(text)
    assert isinstance(tree.body[0], ast.Expr)  # module documentation
    assert isinstance(tree.body[1], ast.Import) and tree.body[1].names[0].name == "sys"
    guard = tree.body[2]
    assert isinstance(guard, ast.If)
    assert "sys.flags.isolated" in ast.unparse(guard.test)
    assert "sys.flags.safe_path" in ast.unparse(guard.test)
    assert any(isinstance(node, ast.Raise) for node in ast.walk(guard))
    assert not any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(guard))
    script = (APP / "build_exe.ps1").read_text(encoding="utf-8")
    workflow = (APP.parent / ".github/workflows/ai-labs-windows-build.yml").read_text(encoding="utf-8")
    assert '& $bootstrapPython -I -B $releaseInputCheck --root $PSScriptRoot' in script
    assert script.count('& $buildPython -I -B (Join-Path $PSScriptRoot "tools\\write_build_manifest.py")') == 2
    assert "python -I -B tools/check_release_inputs.py --root ." in workflow
    assert "python tools/check_release_inputs.py" not in workflow
    assert "python -I -B tests/run_ai_build_boundaries_cli_offline.py" in workflow
    assert "python -I -B tests/run_ai_build_inventory_offline.py -k boundaries" in workflow
    assert "$bootstrapPython $releaseInputCheck" not in script
    assert not any(isinstance(node, ast.ImportFrom) and node.module == "check_release_inputs"
                   for node in ast.walk(tree))
    if helper == "write_build_manifest":
        assert "sys.path.insert" not in text and "sys.path.append" not in text


def test_boundaries_packaging_inputs_resolve_outside_the_generated_spec_directory():
    script = (APP / "build_exe.ps1").read_text(encoding="utf-8")
    # PyInstaller resolves icon and data paths relative to the generated spec.
    # Keep destination paths relative so the app can find bundled resources.
    assert "--specpath $workPath" in script
    assert '--icon (Join-Path $PSScriptRoot "app.ico")' in script
    assert '$source = Join-Path $PSScriptRoot $relative' in script
    assert '$destination = Split-Path -Parent $relative' in script
    assert '$bundleFiles += "$source;$destination"' in script


def test_boundaries_packaging_exclusion_contract_matches_source_rejection():
    contract = _load_tool("check_release_inputs")
    script = (APP / "build_exe.ps1").read_text(encoding="utf-8")
    block = script.split("$releaseExcludedNamespaces = @(", 1)[1].split(")", 1)[0]
    expected = {part.strip().strip('"') for part in block.replace("\n", "").split(",") if part.strip()}
    assert expected == contract.EXCLUDED_ROOT_TREES
    assert 'foreach ($m in $releaseExcludedNamespaces) { $excl += "--exclude-module"; $excl += $m }' in script


@pytest.mark.parametrize("helper", ["check_release_inputs", "write_build_manifest"])
def test_boundaries_unsafe_flag_refusal_runs_before_any_nonbuiltin_import(helper):
    # Simulate only the unsafe flags; actual isolated __main__ entry execution
    # is measured separately by the outer-shell CLI-boundary runner.
    path = APP / "tools" / (helper + ".py")
    source = path.read_bytes()
    attempts = []
    fake_sys = types.SimpleNamespace(flags=types.SimpleNamespace(isolated=0, safe_path=False), stderr=io.StringIO())
    def imports(name, *args, **kwargs):
        attempts.append(name)
        assert name == "sys", "Unsafe startup reached a non-builtin import"
        return fake_sys
    namespace = {"__name__": "__main__", "__file__": str(path),
                 "__builtins__": {**vars(builtins), "__import__": imports}}
    with pytest.raises(SystemExit) as exc:
        exec(compile(source, str(path), "exec"), namespace)
    assert exc.value.code == 2 and attempts == ["sys"]
    assert "isolated startup" in fake_sys.stderr.getvalue()


DEPENDENCIES = (
    "from experiments.unbound import INERT_SYNTHETIC_VERSION",
    "import experiments.unbound",
    "import experiments.nested.child",
    "from experiments.nested import child",
    "import tests.unbound",
    "from data.native_child import INERT_SYNTHETIC_VERSION",
    "from storage.nested import child",
    "import importlib; importlib.import_module('experiments.unbound')",
    "import importlib as loader; loader.import_module('experiments.nested.child')",
    "from importlib import import_module as load; load('experiments.unbound')",
    "from importlib import import_module; import_module('.unbound', 'experiments')",
    "__import__('experiments.unbound')",
    "import importlib; load = importlib.import_module; load('experiments.unbound')",
    "import importlib; getattr(importlib, 'import_module')('experiments.unbound')",
)


@pytest.mark.parametrize("dependency", DEPENDENCIES)
def test_boundaries_namespace_dependency_is_rejected_before_excluded_read_or_descent(tmp_path, monkeypatch, capsys, dependency):
    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    checker = _load_tool("check_release_inputs")
    before = tool._source_state(root)
    snapshot = tmp_path / "before.json"
    snapshot.write_text(json.dumps(before), encoding="utf-8")
    excluded = []
    for name in ("experiments/unbound.py", "experiments/nested/child.py",
                 "experiments/nested/__init__.py", "tests/unbound.py",
                 "storage/nested/child.py", "data/native_child" + machinery.EXTENSION_SUFFIXES[0]):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"INERT_SYNTHETIC_VERSION = 1\n")
        excluded.append(path)
    # Resolve only; do not import the namespace, nested package or native child.
    spec = machinery.PathFinder.find_spec("experiments", [str(root)])
    assert spec is not None and spec.submodule_search_locations is not None
    spec = machinery.PathFinder.find_spec("unbound", [str(root / "experiments")])
    assert spec is not None and Path(spec.origin) == root / "experiments/unbound.py"
    nested = machinery.PathFinder.find_spec("nested", [str(root / "experiments")])
    assert nested is not None and Path(nested.origin) == root / "experiments/nested/__init__.py"
    native = machinery.PathFinder.find_spec("native_child", [str(root / "data")])
    assert native is not None and isinstance(native.loader, machinery.ExtensionFileLoader)
    (root / "app.py").write_text(dependency + "\n", encoding="utf-8")
    read_bytes, read_text, scandir = Path.read_bytes, Path.read_text, tool.os.scandir

    def no_read(path, *args, **kwargs):
        assert path not in excluded, "Excluded dependency content was read"
        return read_bytes(path, *args, **kwargs)

    def no_text(path, *args, **kwargs):
        assert path not in excluded, "Excluded dependency content was read"
        return read_text(path, *args, **kwargs)

    def no_descent(path):
        assert not any(Path(path).is_relative_to(root / name) for name in ("experiments", "data", "storage", "tests"))
        return scandir(path)

    monkeypatch.setattr(Path, "read_bytes", no_read)
    monkeypatch.setattr(Path, "read_text", no_text)
    monkeypatch.setattr(tool.os, "scandir", no_descent)
    for version in (2, 3):
        for path in excluded:
            path.write_bytes(f"INERT_SYNTHETIC_VERSION = {version}\n".encode())
        assert checker.main(["--root", str(root)]) == 2
        assert "Excluded release dependency" in capsys.readouterr().err
        with pytest.raises(RuntimeError, match="Excluded release dependency"):
            tool._source_state(root)
        with pytest.raises(RuntimeError, match="Excluded release dependency"):
            tool.build_manifest(artifact, lock, root, "onedir", snapshot)


@pytest.mark.parametrize("source,relative", [
    ("from ..experiments.unbound import VALUE", "core/local.py"),
    ("from ...experiments.nested import child", "core/sub/local.PY"),
    ("from .. import experiments", "core/local.py"),
])
def test_boundaries_relative_dependency_is_checked_in_inventoried_source(tmp_path, monkeypatch, source, relative):
    tool, root, _, _, _ = _source_fixture(tmp_path, monkeypatch)
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source + "\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="relative import|Excluded release dependency"):
        tool._source_state(root)


@pytest.mark.parametrize("source", [
    "import importlib; importlib.import_module(selected_module)",
    "from importlib import import_module as load; load(module_name)",
    "__import__(input_name)",
    "from importlib.util import spec_from_file_location; spec_from_file_location('x', path)",
    "import importlib; load = importlib.import_module; load(module_name)",
    "import importlib; getattr(importlib, selected_attribute)(module_name)",
])
def test_boundaries_dynamic_import_requires_explicit_contract(tmp_path, monkeypatch, source):
    tool, root, _, _, _ = _source_fixture(tmp_path, monkeypatch)
    (root / "app.py").write_text(source + "\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="explicit dependency contract"):
        tool._source_state(root)


def test_boundaries_comments_and_data_do_not_create_import_dependencies(tmp_path, monkeypatch):
    tool, root, _, _, _ = _source_fixture(tmp_path, monkeypatch)
    (root / "app.py").write_text(
        "# from experiments.unbound import VALUE\n"
        "TEXT = 'import data.native_child'\n"
        "import json\nfrom pathlib import Path\nfrom core import config\n"
        "import importlib; importlib.import_module('json')\n", encoding="utf-8")
    state = tool._source_state(root)
    assert state["policy"] == "ai-labs-package-inputs-v7-exact-data"


@pytest.mark.parametrize("old_policy", ["ai-labs-package-inputs-v3", "ai-labs-package-inputs-v4",
                                        "ai-labs-package-inputs-v5"])
def test_boundaries_old_policy_cannot_compare_equivalent(tmp_path, monkeypatch, old_policy):
    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    state = tool._source_state(root)
    state["policy"] = old_policy
    snapshot = tmp_path / "v3.json"
    snapshot.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(RuntimeError, match="changed during packaging"):
        tool.build_manifest(artifact, lock, root, "onedir", snapshot)


ALIAS_REJECTIONS = (
    pytest.param("import importlib as il\nproxy = il\nproxy.import_module('experiments.unbound')\n",
                 "Excluded release dependency", id="review-module-literal"),
    pytest.param("import importlib\nproxy = importlib\nselected_module = 'experiments.unbound'\n"
                 "proxy.import_module(selected_module)\n", "explicit dependency contract", id="review-module-computed"),
    pytest.param("from importlib.util import spec_from_file_location as make_spec\nload = make_spec\n"
                 "source_path = 'experiments/unbound.py'\nload('unbound', source_path)\n",
                 "explicit dependency contract", id="review-file-loader"),
    pytest.param("import importlib as il\nfirst = il\nsecond = first\nload = second.import_module\n"
                 "again = load\nagain('experiments.unbound')\n", "Excluded release dependency", id="module-function-chain"),
    pytest.param("import builtins as bi\nfirst = bi\nsecond = first\nload = second.__import__\n"
                 "again = load\nagain('experiments.unbound')\n", "Excluded release dependency", id="builtins-chain"),
    pytest.param("from importlib.util import spec_from_file_location as make_spec\n"
                 "first = make_spec\nsecond = first\nsecond('unbound', 'experiments/unbound.py')\n",
                 "explicit dependency contract", id="loader-chain-literal"),
    pytest.param("import importlib.util as utilities\nproxy = utilities\nload = proxy.spec_from_file_location\n"
                 "again = load\nagain('unbound', 'experiments/unbound.py')\n",
                 "explicit dependency contract", id="util-module-loader-chain"),
    pytest.param("from importlib import machinery as modules\nproxy = modules\nload = proxy.SourceFileLoader\n"
                 "again = load\nagain('unbound', 'experiments/unbound.py')\n",
                 "explicit dependency contract", id="machinery-loader-chain"),
    pytest.param("import importlib as il\nproxy: object = il\nfirst = second = proxy\n"
                 "second.import_module('experiments.unbound')\n", "Excluded release dependency", id="annotated-chained-module"),
    pytest.param("import importlib as il\nproxy = il\nload = getattr(proxy, 'import_module')\n"
                 "load('experiments.unbound')\n", "Excluded release dependency", id="getattr-module-alias"),
    pytest.param("import importlib as il\nproxy = il\nselected_attribute = 'import_module'\n"
                 "getattr(proxy, selected_attribute)('experiments.unbound')\n",
                 "explicit dependency contract", id="getattr-computed-alias"),
    pytest.param("import importlib as il\nobject_holder.loader = il\n",
                  "explicit dependency contract", id="unsupported-target-fails-closed"),
    pytest.param("from importlib import import_module as load\nfirst = load\nsecond = first\n"
                 "selected_module = 'experiments.unbound'\nsecond(selected_module)\n",
                 "explicit dependency contract", id="computed-function-chain"),
    pytest.param("import importlib as il\nproxy = il\nutilities = proxy.util\n"
                 "make_spec = utilities.spec_from_file_location\nload = make_spec\n"
                 "source_path = 'experiments/unbound.py'\nload('unbound', source_path)\n",
                 "explicit dependency contract", id="computed-loader-module-chain"),
    pytest.param("import builtins as bi\nproxy = bi\nload = proxy.__import__\nagain = load\n"
                 "selected_module = 'experiments.unbound'\nagain(selected_module)\n",
                 "explicit dependency contract", id="computed-builtin-chain"),
    pytest.param("import importlib as il\nproxy = il\nproxy = unrelated_object\n"
                 "proxy.import_module('experiments.unbound')\n",
                 "Excluded release dependency", id="rebound-module-retains-possible-identity"),
    pytest.param("from importlib.util import spec_from_file_location as make_spec\nload = make_spec\n"
                 "holders[0] = load\n",
                 "explicit dependency contract", id="unsupported-subscript-target-fails-closed"),
)


@pytest.mark.parametrize("source,diagnostic", ALIAS_REJECTIONS)
def test_boundaries_alias_flows_fail_checker_capture_and_manifest_before_excluded_access(
        tmp_path, monkeypatch, capsys, source, diagnostic):
    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    checker = _load_tool("check_release_inputs")
    before = tool._source_state(root)
    snapshot = tmp_path / "before-alias.json"
    snapshot.write_text(json.dumps(before), encoding="utf-8")
    child = root / "experiments/unbound.py"
    child.parent.mkdir()
    child.write_bytes(b"INERT_SYNTHETIC_VERSION = 1\n")
    (root / "app.py").write_text(source, encoding="utf-8")
    original_read, original_text, original_scan = Path.read_bytes, Path.read_text, tool.os.scandir

    def no_child_read(path, *args, **kwargs):
        assert not path.is_relative_to(child.parent), "Excluded dependency was read"
        return original_read(path, *args, **kwargs)

    def no_child_text(path, *args, **kwargs):
        assert not path.is_relative_to(child.parent), "Excluded dependency was read"
        return original_text(path, *args, **kwargs)

    def no_excluded_descent(path):
        assert not Path(path).is_relative_to(child.parent), "Excluded dependency directory was enumerated"
        return original_scan(path)

    monkeypatch.setattr(Path, "read_bytes", no_child_read)
    monkeypatch.setattr(Path, "read_text", no_child_text)
    monkeypatch.setattr(tool.os, "scandir", no_excluded_descent)
    for version in (1, 2):
        child.write_bytes(f"INERT_SYNTHETIC_VERSION = {version}\n".encode())
        assert checker.main(["--root", str(root)]) == 2
        assert diagnostic in capsys.readouterr().err
        with pytest.raises(RuntimeError, match=diagnostic):
            tool._source_state(root)
        with pytest.raises(RuntimeError, match=diagnostic):
            tool.build_manifest(artifact, lock, root, "onedir", snapshot)


@pytest.mark.parametrize("source", [
    "import importlib\nimportlib.import_module('json')\n",
    "from importlib import import_module as load\nagain = load\nagain('json')\n",
    "import importlib as il\nproxy = il\nagain = proxy\nagain.import_module('json')\n",
    "import builtins as bi\nproxy = bi\nload = proxy.__import__\nload('json')\n",
    "from importlib.util import spec_from_file_location as make_spec\nfirst = make_spec\nsecond = first\n"
    "UNRELATED_DATA = 'experiments/unbound.py'\n",
    "ordinary = 'experiments.unbound'\nproxy = ordinary\nTEXT = 'proxy.import_module(selected_module)'\n",
    "import importlib as il\nproxy: object = il\nfirst = second = proxy\n"
    "load = second.import_module\nload('json')\n",
    "import importlib as il\nproxy = il\nutilities = proxy.util\n"
    "make_spec = utilities.spec_from_file_location\nunused = make_spec\n"
    "UNRELATED_DATA = 'experiments/unbound.py'\n",
])
def test_boundaries_alias_positive_controls_keep_valid_complete_tree_usable(tmp_path, monkeypatch, source):
    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    checker = _load_tool("check_release_inputs")
    (root / "app.py").write_text(source, encoding="utf-8")
    assert checker.main(["--root", str(root)]) == 0
    state = tool._source_state(root)
    snapshot = tmp_path / "valid-alias.json"
    snapshot.write_text(json.dumps(state), encoding="utf-8")
    assert tool.build_manifest(artifact, lock, root, "onedir", snapshot)["source"] == state


@pytest.mark.parametrize("relative,source", [
    pytest.param("app.py", "return 1\n", id="module-return"),
    pytest.param("core/optional.PY", "def invalid(value, value):\n    pass\n", id="duplicate-argument"),
    pytest.param("app.py", "VALUE = 1\nfrom __future__ import annotations\n", id="misplaced-future"),
    pytest.param("core/optional.py", "def invalid():\n    nonlocal missing\n", id="unbound-nonlocal"),
    pytest.param("tools/orchestra_worker/runner.py", "await task()\n", id="module-await"),
])
def test_boundaries_compile_invalid_source_fails_all_release_boundaries(
        tmp_path, monkeypatch, capsys, relative, source):
    # ast.parse accepts these trees, but the supported interpreter cannot compile
    # them as modules. Never execute the snippets or import application source.
    ast.parse(source)
    with pytest.raises(SyntaxError):
        compile(source, relative, "exec", dont_inherit=True)
    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    checker = _load_tool("check_release_inputs")
    before = tool._source_state(root)
    snapshot = tmp_path / "before-invalid-source.json"
    snapshot.write_text(json.dumps(before), encoding="utf-8")
    (root / relative).write_text(source, encoding="utf-8")

    results = []
    code = checker.main(["--root", str(root)])
    message = capsys.readouterr().err
    results.append(("checker", code == 2 and "Invalid release Python source" in message,
                    f"exit {code}: {message}"))
    invalid_capture = None
    for label, action in (
            ("capture", lambda: tool._source_state(root)),
            ("manifest", lambda: tool.build_manifest(artifact, lock, root, "onedir")),
            ("manifest-with-snapshot", lambda: tool.build_manifest(artifact, lock, root, "onedir", snapshot))):
        try:
            captured = action()
        except RuntimeError as exc:
            results.append((label, "Invalid release Python source" in str(exc), str(exc)))
        else:
            results.append((label, False, "accepted"))
            if label == "capture":
                invalid_capture = captured
    if invalid_capture is not None:
        # If invalid source entered the pre-build capture, the comparator must
        # not make it acceptable just because the same invalid bytes remain.
        snapshot.write_text(json.dumps(invalid_capture), encoding="utf-8")
        try:
            tool.build_manifest(artifact, lock, root, "onedir", snapshot)
        except RuntimeError as exc:
            results.append(("manifest-with-invalid-capture", "Invalid release Python source" in str(exc), str(exc)))
        else:
            results.append(("manifest-with-invalid-capture", False, "accepted"))
    (tmp_path / "compile-boundary-observations.json").write_text(json.dumps(results), encoding="utf-8")
    assert all(rejected for _, rejected, _ in results), results


@pytest.mark.parametrize("source", [
    pytest.param("from __future__ import annotations\ndef valid(value: Missing) -> Missing:\n"
                 "    return value\n", id="future-annotations"),
    pytest.param("def outer():\n    value = 1\n    def inner():\n        nonlocal value\n"
                 "        return value\n    return inner\n", id="valid-closure"),
    pytest.param("raise RuntimeError('synthetic source must never execute')\n", id="compile-without-execution"),
])
def test_boundaries_compile_valid_source_keeps_complete_tree_usable(tmp_path, monkeypatch, source):
    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    checker = _load_tool("check_release_inputs")
    (root / "app.py").write_text(source, encoding="utf-8")
    assert checker.main(["--root", str(root)]) == 0
    state = tool._source_state(root)
    snapshot = tmp_path / "valid-compiled-source.json"
    snapshot.write_text(json.dumps(state), encoding="utf-8")
    assert tool.build_manifest(artifact, lock, root, "onedir", snapshot)["source"] == state


def test_boundaries_compile_validation_and_hash_use_same_read_bytes(tmp_path, monkeypatch):
    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    path = root / "app.py"
    valid = b"VALUE = 1\n"
    path.write_bytes(valid)
    original_validate = tool.CONTRACT.validate_dependency_source
    original_hash = tool._sha256
    observed = {}

    def validate(base, candidate, data):
        original_validate(base, candidate, data)
        if candidate == path:
            observed["validated"] = data
            path.write_bytes(b"return 1\n")

    def digest(data):
        if data is observed.get("validated"):
            observed["hashed"] = data
        return original_hash(data)

    monkeypatch.setattr(tool.CONTRACT, "validate_dependency_source", validate)
    monkeypatch.setattr(tool, "_sha256", digest)
    state = tool._source_state(root)
    assert observed["validated"] is observed["hashed"]
    record = next(row for row in state["files"] if row["path"] == "python-app/app.py")
    assert record["sha256"] == original_hash(valid)
    snapshot = tmp_path / "before-source-mutation.json"
    snapshot.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(RuntimeError, match="Invalid release Python source"):
        tool._source_state(root)
    with pytest.raises(RuntimeError, match="Invalid release Python source"):
        tool.build_manifest(artifact, lock, root, "onedir", snapshot)


_ARCHIVE_MODULES = {"core.feed_http": (0, 17, 40), "core.labs_ui": (0, 57, 40)}
_ARCHIVE_PYZ = {"PYZ.pyz": (0, 200, 200, 0, "z")}


@pytest.mark.parametrize("outer,inner,accepted", [
    pytest.param(_ARCHIVE_PYZ, {"core": (1, 97, 40), **_ARCHIVE_MODULES}, True,
                 id="raw-module-records"),
    pytest.param({"core.feed_http": (0, 10, 10, 0, "x"), **_ARCHIVE_PYZ},
                 dict(reversed(list(_ARCHIVE_MODULES.items()))), True, id="raw-reversed-with-data-distractor"),
    pytest.param({"core.feed_http": (0, 10, 10, 0, "x"),
                  "core.labs_ui": (10, 10, 10, 0, "x"), **_ARCHIVE_PYZ},
                 {"json": (0, 17, 40)}, False, id="carchive-dotted-data-only"),
    pytest.param({"core/feed_http": (0, 10, 10, 0, "x"),
                  "core/labs_ui": (10, 10, 10, 0, "x"), **_ARCHIVE_PYZ},
                 {"json": (0, 17, 40)}, False, id="carchive-slash-data-only"),
    pytest.param(_ARCHIVE_PYZ, {"'core.feed_http'": (0, 17, 40), "'core.labs_ui'": (0, 57, 40)}, False,
                 id="literal-quoted-lookalike-names"),
    pytest.param(_ARCHIVE_PYZ, {"'core.feed_http": (0, 17, 40), "core.labs_ui'": (0, 57, 40)}, False,
                 id="literal-unbalanced-quote-names"),
    pytest.param(_ARCHIVE_PYZ, {"'core.feed_http\"": (0, 17, 40), "\"core.labs_ui'": (0, 57, 40)}, False,
                 id="literal-mismatched-quote-names"),
    pytest.param(_ARCHIVE_PYZ, {"core.feed_http": (2, 17, 40), "core.labs_ui": (2, 57, 40)}, False,
                 id="pyz-data-is-not-module"),
    pytest.param(_ARCHIVE_PYZ, {"core.feed_http": (1, 17, 40), "core.labs_ui": (1, 57, 40)}, False,
                 id="pyz-package-is-not-required-source-module"),
    pytest.param(_ARCHIVE_PYZ, {"core.feed_http": (3, 17, 0), "core.labs_ui": (3, 17, 0)}, False,
                 id="pyz-namespace-is-not-module"),
    pytest.param(_ARCHIVE_PYZ, {"core/feed_http": (0, 17, 40), "core/labs_ui": (0, 57, 40)}, False,
                 id="pyz-slash-keys-are-not-module-names"),
    pytest.param(_ARCHIVE_PYZ, {"core.FEED_HTTP": (0, 17, 40), "core.LABS_UI": (0, 57, 40)}, False,
                 id="pyz-wrong-case"),
    pytest.param(_ARCHIVE_PYZ, {"core.feed_http_backup": (0, 17, 40), "core.labs_ui.child": (0, 57, 40)}, False,
                 id="pyz-lookalike-suffixes"),
    pytest.param(_ARCHIVE_PYZ, {"core.feed_http": (0, 17, 40)}, False, id="missing-labs-module"),
    pytest.param({"PYZ.pyz": (0, 200, 200, 0, "x")}, _ARCHIVE_MODULES, False,
                 id="embedded-data-is-not-pyz"),
    pytest.param({**_ARCHIVE_PYZ, "second.pyz": (200, 200, 200, 0, "z")}, _ARCHIVE_MODULES, False,
                 id="multiple-pyz-archives-are-ambiguous"),
])
def test_boundaries_archive_membership_uses_raw_pyz_module_records(outer, inner, accepted, capsys):
    script = (APP / "build_exe.ps1").read_text(encoding="utf-8")
    before, separator, rest = script.partition('$archiveCheck = "')
    payload, closing, after = rest.partition('\n"\n')
    assert before and separator and closing and "& $buildPython -I -B -c $archiveCheck $taskExecutable" in after
    # Windows PowerShell 5.1 native argument passing removes embedded double
    # quotes. Keep Python strings single-quoted and avoid PS interpolation.
    assert '"' not in payload and "$" not in payload and "`" not in payload
    calls = []

    class SyntheticPYZ:
        toc = inner

        def extract(self, *args, **kwargs):
            pytest.fail("Archive inspection must never extract or unmarshal a module payload")

    class SyntheticCArchive:
        toc = outer

        def __init__(self, filename):
            assert filename == "never-open-synthetic.exe"
            calls.append(("reader", filename))

        def open_embedded_archive(self, name):
            assert name == "PYZ.pyz" and self.toc[name][-1] == "z"
            calls.append(("embedded", name))
            return SyntheticPYZ()

        def extract(self, *args, **kwargs):
            pytest.fail("CArchive payload extraction must never be used")

    # No real PyInstaller module is imported, and no artifact path is opened.
    imports = {
        "sys": types.SimpleNamespace(argv=["-c", "never-open-synthetic.exe"]),
        "PyInstaller": types.SimpleNamespace(__version__="6.22.3"),
        "PyInstaller.archive.readers": types.SimpleNamespace(CArchiveReader=SyntheticCArchive, PKG_ITEM_PYZ="z"),
        "PyInstaller.loader.pyimod01_archive": types.SimpleNamespace(PYZ_ITEM_MODULE=0),
    }

    def synthetic_import(name, *args, **kwargs):
        assert name in imports, "Unapproved archive inspection import: " + name
        return imports[name]

    namespace = {"__builtins__": {**vars(builtins), "__import__": synthetic_import}}
    code = compile(payload, "build_exe.ps1::archive-check", "exec", dont_inherit=True)
    if accepted:
        exec(code, namespace)
        assert "Required Python modules verified in embedded PYZ.pyz." in capsys.readouterr().out
        assert calls == [("reader", "never-open-synthetic.exe"), ("embedded", "PYZ.pyz")]
    else:
        with pytest.raises(RuntimeError, match="missing Python module|exactly one embedded PYZ"):
            exec(code, namespace)
        assert "verified" not in capsys.readouterr().out
    assert all(call[0] in {"reader", "embedded"} for call in calls)
