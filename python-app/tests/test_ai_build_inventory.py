"""Independent import-surface and entry-contract expectations; synthetic only."""
from importlib import machinery
import json
from pathlib import Path
import sys

import pytest

from test_ai_review_followup import _load_tool, _source_fixture


# Explicit expectations from app.py, ui_main's unconditional imports/constructor,
# and their first-party import closure; not derived from the checker's roster.
ENTRY_INPUTS = (
    "app.py", "core/__init__.py", "core/ui_main.py", "core/ui_design.py", "core/ui_icons.py",
    "core/discovery_ui.py", "core/workers.py", "core/budget.py", "core/chat.py", "core/config.py",
    "core/credentials.py", "core/md.py", "core/storage.py", "core/atomic_io.py", "core/services.py",
    "core/backup.py", "core/profile_lock.py", "core/run_spec.py", "core/send_preview.py",
    "core/send_preview_ui.py", "core/sharing_store.py",
    "core/privacy_retention.py", "core/privacy_retention_ui.py", "core/workspace_branch.py",
    "core/local_cache.py",
    "core/material_review.py",
    "assets/fonts/Inter.ttf", "assets/fonts/Inter-OFL.txt",
    "assets/fonts/Montserrat.ttf", "assets/fonts/Montserrat-OFL.txt",
    "assets/fonts/OpenSans.ttf", "assets/fonts/OpenSans-OFL.txt",
    "assets/fonts/IBMPlexMono-Regular.ttf", "assets/fonts/IBM-Plex-OFL.txt",
    "assets/icons/check.svg", "assets/icons/check-inverse.svg", "assets/icons/flask-conical.svg",
    "core/feed_http.py", "core/token_hud.py", "core/model_catalog.py", "core/model_health.py",
    "core/labs_presenter.py", "core/labs_ui.py", "core/study_ui.py", "core/bench_ui.py", "core/workspace_ui.py",
    "core/research_authoring_ui.py",
    "core/orchestra_ui.py", "core/research_quality_ui.py", "core/research_resources.py",
    "core/bookmark_library.py", "core/crew_claim_batch.py", "core/crew_editorial.py",
    "core/crew_entailment.py", "core/free_model_pool_ui.py", "core/loading_skeleton.py",
    "core/news_feeds.py", "core/news_social.py", "core/news_social_ui.py", "core/run_summary.py",
    "core/bounded_agent.py", "core/manuscript_reviewer.py", "core/model_gateway.py", "core/research_projects_ui.py", "core/research_studio_ui.py", "core/research_workspace.py", "core/run_coordinator.py", "core/run_finalize.py", "core/run_history.py", "core/run_presentation.py", "core/run_record.py", "core/runs_presenter.py", "core/selective_rerun.py", "core/writing_assistant.py",
    "core/agent_pilot.py", "core/agent_pilot_ui.py", "core/pilot_evidence.py",
    "core/draft_science.py", "core/passage_assistance.py", "core/project_results.py", "core/project_signoff.py",
    "core/study_statistics.py",
    "core/review_checks.py", "core/studio_requests.py", "core/studio_tasks_ui.py",
    "core/version_exports.py", "tools/orchestra_worker/adapter.py",
)


def test_inventory_contains_independent_mandatory_entry_expectations(tmp_path, monkeypatch, capsys):
    tool, root, _, _, _ = _source_fixture(tmp_path, monkeypatch)
    checker = _load_tool("check_release_inputs")
    assert set(ENTRY_INPUTS) <= set(checker.REQUIRED_RELEASE_INPUTS)
    assert checker.main(["--root", str(root)]) == 0
    expected = {"python-app/" + path for path in ENTRY_INPUTS}
    assert expected <= {row["path"] for row in tool._source_state(root)["files"]}


@pytest.mark.parametrize("missing", ENTRY_INPUTS + (
    "tools/check_release_inputs.py", "tools/write_build_manifest.py", "requirements-win.lock.txt",
    "requirements-win-test.lock.txt",
))
def test_inventory_missing_entry_fails_before_first_capture(tmp_path, monkeypatch, capsys, missing):
    tool, root, _, _, _ = _source_fixture(tmp_path, monkeypatch)
    checker = _load_tool("check_release_inputs")
    assert checker.main(["--root", str(root)]) == 0
    capsys.readouterr()
    (root / missing).unlink()

    def no_content_reads(path):
        pytest.fail("A missing mandatory input was accepted until content reads: " + str(path))

    monkeypatch.setattr(Path, "read_bytes", no_content_reads)
    assert checker.main(["--root", str(root)]) == 2
    assert missing in capsys.readouterr().err
    with pytest.raises(RuntimeError, match="required inputs are absent"):
        tool._source_state(root)


ROOT_OVERRIDES = tuple(dict.fromkeys((
    "requests.py", "requests.PY", "requests.pyc", "requests.pyo", "requests.pyw",
    *("requests" + suffix for suffix in machinery.EXTENSION_SUFFIXES),
    "requests/__init__.py", "requests/__init__.pyc",
    *("requests/__init__" + suffix for suffix in machinery.EXTENSION_SUFFIXES),
    "namespace", "tools/requests.py", "tools/requests.pyc",
)))


@pytest.mark.parametrize("relative", ROOT_OVERRIDES)
def test_inventory_rejects_root_shadows_before_reads_and_build_comparison(tmp_path, monkeypatch, capsys, relative):
    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    checker = _load_tool("check_release_inputs")
    first = tool._source_state(root)
    snapshot = tmp_path / "before.json"
    snapshot.write_text(json.dumps(first), encoding="utf-8")
    target = root / relative
    namespace = relative == "namespace"
    if namespace:
        target.mkdir()
        forbidden = target / "child.py"
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        forbidden = target
    forbidden.write_bytes(b"INERT_SYNTHETIC_VERSION = 1\n")
    if not relative.startswith("tools/"):
        module = "namespace" if namespace else "requests"
        spec = machinery.PathFinder.find_spec(module, [str(root)])
        if not relative.endswith((".pyo", ".pyw")):
            assert spec is not None, relative
            if namespace:
                assert spec.submodule_search_locations is not None
            else:
                assert Path(spec.origin) == target
    original_read = Path.read_bytes

    def no_shadow_read(path):
        assert path != forbidden, "Import override contents must be rejected before reading"
        return original_read(path)

    monkeypatch.setattr(Path, "read_bytes", no_shadow_read)
    before_modules = dict(sys.modules)
    for version in (2, 3):
        forbidden.write_bytes(f"INERT_SYNTHETIC_VERSION = {version}\n".encode())
        assert checker.main(["--root", str(root)]) == 2
        assert "import" in capsys.readouterr().err.lower()
        with pytest.raises(RuntimeError, match="import"):
            tool._source_state(root)
        with pytest.raises(RuntimeError, match="import"):
            tool.build_manifest(artifact, lock, root, "onedir", snapshot)
    forbidden.unlink()
    if namespace or "/" in relative and not relative.startswith("tools/"):
        target.parent.rmdir() if not namespace else target.rmdir()
    assert tool._source_state(root)["content_sha256"] == first["content_sha256"]
    assert sys.modules == before_modules  # PathFinder never executed/loaded an override.


def test_inventory_windows_uppercase_source_add_edit_delete_is_bound(tmp_path, monkeypatch):
    tool, root, lock, artifact, _ = _source_fixture(tmp_path, monkeypatch)
    initial = tool._source_state(root)
    source = root / "core/ignored_case.PY"
    source.write_bytes(b"INERT_SYNTHETIC_VERSION = 1\n")
    spec = machinery.PathFinder.find_spec("ignored_case", [str(root / "core")])
    assert spec is not None and Path(spec.origin) == source
    assert "ignored_case" not in sys.modules
    added = tool._source_state(root)
    assert any(row["path"] == "python-app/core/ignored_case.PY" for row in added["files"])
    assert added["content_sha256"] != initial["content_sha256"]
    snapshot = tmp_path / "before.json"
    snapshot.write_text(json.dumps(initial), encoding="utf-8")
    with pytest.raises(RuntimeError, match="changed during packaging"):
        tool.build_manifest(artifact, lock, root, "onedir", snapshot)
    snapshot.write_text(json.dumps(added), encoding="utf-8")
    source.write_bytes(b"INERT_SYNTHETIC_VERSION = 2\n")
    changed = tool._source_state(root)
    assert changed["content_sha256"] != added["content_sha256"]
    assert initial["status_sha256"] == added["status_sha256"] == changed["status_sha256"]
    with pytest.raises(RuntimeError, match="changed during packaging"):
        tool.build_manifest(artifact, lock, root, "onedir", snapshot)
    snapshot.write_text(json.dumps(changed), encoding="utf-8")
    source.unlink()
    with pytest.raises(RuntimeError, match="changed during packaging"):
        tool.build_manifest(artifact, lock, root, "onedir", snapshot)
    assert tool._source_state(root)["content_sha256"] == initial["content_sha256"]


def test_inventory_runtime_extension_suffix_is_used(tmp_path, monkeypatch):
    tool, root, _, _, _ = _source_fixture(tmp_path, monkeypatch)
    # A future interpreter ABI must not depend on a hard-coded cp311 suffix.
    monkeypatch.setattr(machinery, "EXTENSION_SUFFIXES", [".future_abi.native"])
    (root / "requests.future_abi.native").write_bytes(b"inert fake native")
    with pytest.raises(RuntimeError, match="Unexpected importable"):
        tool._source_state(root)


@pytest.mark.parametrize("relative", ["data/__init__.py", "tests/__init__.pyc", "skills/__init__.PY"])
def test_inventory_excluded_tree_cannot_become_regular_package(tmp_path, monkeypatch, relative):
    tool, root, _, _, _ = _source_fixture(tmp_path, monkeypatch)
    path = root / relative
    path.parent.mkdir()
    path.write_bytes(b"inert excluded initializer")
    original = Path.read_bytes

    def no_initializer_read(candidate):
        assert candidate != path
        return original(candidate)

    monkeypatch.setattr(Path, "read_bytes", no_initializer_read)
    with pytest.raises(RuntimeError, match="Excluded tree contains an importable package"):
        tool._source_state(root)


def test_inventory_harmless_secret_generated_trees_are_never_read_or_enumerated(tmp_path, monkeypatch):
    tool, root, _, _, _ = _source_fixture(tmp_path, monkeypatch)
    initial = tool._source_state(root)
    forbidden = []
    for name in (".env", "requests.txt", "data/private.py", "storage/history.json", "build/output.py",
                 "dist/artifact.exe", ".venv/site.py", "core/__pycache__/stale.pyc"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"inert forbidden fixture content")
        forbidden.append(path)
    original_read, original_scan = Path.read_bytes, tool.os.scandir

    def no_read(path):
        assert path not in forbidden
        return original_read(path)

    def no_descend(path):
        assert Path(path) not in {root / name for name in ("data", "storage", "build", "dist", ".venv")}
        return original_scan(path)

    monkeypatch.setattr(Path, "read_bytes", no_read)
    monkeypatch.setattr(tool.os, "scandir", no_descend)
    assert tool._source_state(root) == initial
