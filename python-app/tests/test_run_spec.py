"""UI-01 unit checks for the immutable RunSpec preview-to-worker contract."""
from __future__ import annotations

from dataclasses import FrozenInstanceError
import os
from pathlib import Path
import sys
import tempfile

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["NEWSREPORTS_NO_AUTO_MODEL_REFRESH"] = "1"
_TEMP = tempfile.TemporaryDirectory(prefix="run-spec-tests-")
_ROOT = Path(_TEMP.name)
for _name, _sub in (("LOCALAPPDATA", "local"), ("APPDATA", "roaming"),
                    ("USERPROFILE", "home"), ("HOME", "home"), ("TEMP", "temp"), ("TMP", "temp")):
    os.environ[_name] = str(_ROOT / _sub)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import run_spec as RS  # noqa: E402
from core.workers import CrewWorker  # noqa: E402


def _workspace(tmp_path: Path) -> Path:
    base = tmp_path / "workspace"
    base.mkdir()
    (base / "notes.md").write_text("Initial notes", encoding="utf-8")
    return base


def test_run_spec_is_versioned_immutable_and_never_carries_credentials(tmp_path):
    base = _workspace(tmp_path)
    spec = RS.build_run_spec(
        workspace_base=base, workflow="literature_synthesis",
        question="Compare two published methods in detail.",
        words=3000, requests=80, workspace_files=["notes.md"],
        role_models={"manager": ["model-a", "model-b"]},
    )
    assert spec.spec_version == RS.RUN_SPEC_VERSION == 1
    assert spec.workspace_id.startswith("ws-")
    assert "api_key" not in spec.to_dict()
    assert "offline-test-key" not in spec.digest()
    with pytest.raises(FrozenInstanceError):
        spec.question = "tampered"
    with pytest.raises(FrozenInstanceError):
        spec.limits = RS.RunLimits(words=12000, requests=80)
    assert spec.digest() == RS.build_run_spec(
        workspace_base=base, workflow="literature_synthesis",
        question="Compare two published methods in detail.",
        words=3000, requests=80, workspace_files=["notes.md"],
        role_models={"manager": ["model-a", "model-b"]},
    ).digest()


def test_v1_mapping_limits_gates_and_no_research_mode_without_project(tmp_path):
    base = _workspace(tmp_path)
    survey = RS.build_run_spec(
        workspace_base=base, workflow="literature_synthesis",
        question="Survey the evidence on urban warming.", words=6000, requests=42,
        workspace_files=["notes.md"])
    assert survey.task_kind == "survey"
    assert survey.search_mode == "web"
    assert survey.limits.words == 6000 and survey.limits.requests == 42
    assert survey.gates == RS.APPROVAL_GATES and len(survey.gates) == 4
    assert not survey.run_experiments and not survey.allow_run
    assert survey.research_mode is None
    assert survey.retention in RS.RETENTION_POLICIES

    paper = RS.build_run_spec(
        workspace_base=base, workflow="paper_from_existing_results",
        question="Write a paper from the approved measurements.",
        words=3000, requests=80,
        project={"project_id": "proj-1"}, project_file="research/proj-1.json",
        material_paths=["notes.md"])
    assert paper.task_kind == "paper"
    assert paper.search_mode == "none"
    assert paper.research_mode == "paper_from_existing_results"
    assert paper.project_id == "proj-1"
    assert paper.inputs[0].source == "material"


def test_input_fingerprints_invalidate_a_preview_when_bytes_change(tmp_path):
    base = _workspace(tmp_path)
    first = RS.build_run_spec(
        workspace_base=base, workflow="literature_synthesis",
        question="Compare two published methods in detail.",
        words=3000, requests=80, workspace_files=["notes.md"])
    second = RS.build_run_spec(
        workspace_base=base, workflow="literature_synthesis",
        question="Compare two published methods in detail.",
        words=3000, requests=80, workspace_files=["notes.md"])
    assert first.changed_reason(second) is None
    (base / "notes.md").write_text("Edited on disk", encoding="utf-8")
    changed = RS.build_run_spec(
        workspace_base=base, workflow="literature_synthesis",
        question="Compare two published methods in detail.",
        words=3000, requests=80, workspace_files=["notes.md"])
    assert first.changed_reason(changed) == "inputs"
    assert first.digest() != changed.digest()
    assert first.inputs[0].sha256 != changed.inputs[0].sha256


@pytest.mark.parametrize("override", [
    {"words": 9000},
    {"requests": 0},
    {"requests": 401},
    {"workflow": "unknown"},
    {"seed_papers": "not-json"},
])
def test_invalid_limits_or_structure_are_rejected(tmp_path, override):
    base = _workspace(tmp_path)
    kwargs = dict(workspace_base=base, workflow="literature_synthesis",
                  question="Compare two published methods in detail.",
                  words=3000, requests=80)
    kwargs.update(override)
    with pytest.raises(RS.RunSpecError):
        RS.build_run_spec(**kwargs)


def test_direct_run_spec_accepts_none_or_tuple_role_models(tmp_path):
    base = _workspace(tmp_path)
    common = dict(
        spec_version=RS.RUN_SPEC_VERSION,
        workspace_id=RS.initialize_workspace_identity(base),
        workspace_base=str(base),
        workflow="literature_synthesis",
        task_kind="survey",
        question="Compare two published methods in detail.",
        limits=RS.RunLimits(words=3000, requests=80),
        inputs=RS.fingerprint_inputs(base, ["notes.md"]),
    )
    none_roles = RS.RunSpec(**common, role_models=None)
    assert none_roles.role_models == ()
    assert none_roles.role_models_dict == {}
    tuple_roles = RS.RunSpec(**common, role_models=(("manager", ["model-a"]),))
    assert tuple_roles.role_models_dict == {"manager": ["model-a"]}
    assert none_roles.digest() == RS.RunSpec(**common).digest()


def test_worker_rejects_changed_attachment_before_snapshot(tmp_path):
    from core.crew import Crew
    path = tmp_path / "notes.md"
    path.write_text("Initial text", encoding="utf8")
    pinned, = RS.fingerprint_inputs(tmp_path, [path.name])
    crew = Crew("Compare two methods", "offline", workspace_base=tmp_path, out_dir=tmp_path / "run",
                workspace_files=[path.name])
    crew.expected_workspace_inputs = {pinned.rel: pinned.sha256}
    path.write_text("Changed text", encoding="utf8")
    with pytest.raises(PermissionError, match="attached file changed"):
        crew._prepare_workspace_inputs()
    assert not (crew.dir / "inputs/notes.md").exists()


def test_worker_refuses_arguments_that_drift_from_the_preview(tmp_path):
    base = _workspace(tmp_path)
    spec = RS.build_run_spec(
        workspace_base=base, workflow="literature_synthesis",
        question="Compare two published methods in detail.",
        words=3000, requests=80, workspace_files=["notes.md"])
    args = dict(question=spec.question, task_kind=spec.task_kind,
                max_requests=spec.limits.requests, article_words=spec.limits.words,
                gates_enabled=True, run_experiments=False, allow_run=False,
                chat_context="", seed_papers=[], workspace_files=["notes.md"],
                resume_from=None, research_mode=None, project_file=None)
    CrewWorker._validate_run_spec(spec, **args)
    with pytest.raises(RS.RunSpecChanged):
        CrewWorker._validate_run_spec(spec, **{**args, "max_requests": 400})
    with pytest.raises(RS.RunSpecChanged):
        CrewWorker._validate_run_spec(spec, **{**args, "workspace_files": []})
    with pytest.raises(RS.RunSpecChanged):
        CrewWorker._validate_run_spec(spec, **{**args, "research_mode": "literature_synthesis"})


def test_concurrent_initialization_keeps_one_complete_identity(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from core import workspace

    assert RS.workspace_identity(tmp_path) == ""
    assert not list(tmp_path.iterdir())
    with ThreadPoolExecutor(max_workers=6) as executor:
        ids = list(executor.map(RS.initialize_workspace_identity, [tmp_path] * 24))
    assert set(ids) == {RS.workspace_identity(tmp_path)}
    assert [p.name for p in tmp_path.iterdir()] == [RS.IDENTITY_FILE]
    assert not workspace.list_files(base=tmp_path)


@pytest.mark.parametrize("denials", [1, 20])
def test_identity_read_during_exclusive_publish_never_replaces_marker(tmp_path, monkeypatch, denials):
    marker = tmp_path / RS.IDENTITY_FILE
    original = RS.new_workspace_identity()
    marker.write_bytes(RS.identity_bytes(original))
    attempts = []
    real = Path.open

    def locked(path, mode="r", *args, **kwargs):
        if path == marker and mode == "rb":
            attempts.append(path)
            if len(attempts) <= denials:
                raise PermissionError(13, "Sharing violation")
        return real(path, mode, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", locked)
        if denials == 1:
            assert RS.initialize_workspace_identity(tmp_path) == original
        else:
            with pytest.raises(PermissionError):
                RS.initialize_workspace_identity(tmp_path)
        assert 1 < len(attempts) <= 5
    assert marker.read_bytes() == RS.identity_bytes(original)
    assert list(tmp_path.iterdir()) == [marker]


@pytest.mark.parametrize("raw", [b"", b"{}", b'{"schema":2}', b" " * 514])
def test_corrupt_identity_is_never_regenerated(tmp_path, raw):
    marker = tmp_path / RS.IDENTITY_FILE
    marker.write_bytes(raw)
    with pytest.raises(RS.RunSpecError):
        RS.initialize_workspace_identity(tmp_path)
    assert marker.read_bytes() == raw
