"""ARC-01: Qt-free RunCoordinator lifecycle, timing, gate, privacy and import-boundary tests."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.crew import CrewAwaitingApproval, CrewStopped
from core.run_coordinator import RunCoordinator, RunEvent, validate_run_spec
from core.run_spec import APPROVAL_GATES, RunSpecChanged, build_run_spec


class FakeClock:
    def __init__(self, now: float = 100.0):
        self.now = float(now)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += float(seconds)


class FakeCrew:
    """Minimal fake DAG runner exercising step logs, approval gates and finalization."""

    def __init__(
        self,
        *,
        run_id: str,
        run_dir: Path,
        clock: FakeClock,
        log,
        gate,
        should_stop,
        task_kind: str,
        question: str,
        provider_recipient: str = "openrouter",
        gates_to_open=APPROVAL_GATES,
        processing_per_step: float = 2.5,
        finalize_fn=None,
    ):
        self.run_id = run_id
        self.dir = run_dir
        self.clock = clock
        self.log = log
        self.gate = gate
        self.should_stop = should_stop
        self.task_kind = task_kind
        self.question = question
        self.provider_recipient = provider_recipient
        self.gates_required = bool(gates_to_open)
        self._gates_to_open = tuple(gates_to_open)
        self._processing_per_step = processing_per_step
        self._finalize_fn = finalize_fn
        self.calls = 0
        self.tokens = 0
        self.models_used = ["fake/model:free"]
        self.report = ""

    def run(self) -> dict:
        self.dir.mkdir(parents=True, exist_ok=True)
        for idx, stage in enumerate(self._gates_to_open, start=1):
            if self.should_stop():
                raise CrewStopped("Stopped before step")
            self.clock.advance(self._processing_per_step)
            self.calls += 1
            self.tokens += 100
            self.log(SimpleNamespace(stage=stage, ok=True, title=f"Step {idx}"))
            if self.gate is not None:
                subject = f"sha256-{stage}-{idx}"
                approved = self.gate(stage, {"title": stage, "subject_sha256": subject})
                if not approved:
                    return {
                        "id": self.run_id,
                        "run_id": self.run_id,
                        "status": "rejected",
                        "execution_status": "rejected",
                        "dir": str(self.dir),
                        "task_kind": self.task_kind,
                        "calls": self.calls,
                        "tokens": self.tokens,
                    }
        self.report = "# Synthetic Draft\n\nComplete."
        (self.dir / "08_report.md").write_text(self.report, encoding="utf-8")
        summary = {
            "id": self.run_id,
            "run_id": self.run_id,
            "question": self.question,
            "status": "needs_review",
            "execution_status": "complete",
            "dir": str(self.dir),
            "task_kind": self.task_kind,
            "has_report": True,
            "calls": self.calls,
            "tokens": self.tokens,
            "readiness": {"state": "needs_review", "publication_ready": False},
        }
        if self._finalize_fn is not None:
            return self._finalize_fn(self.dir, summary)
        return summary


@pytest.mark.parametrize(
    "workflow, expected_task_kind",
    [
        ("literature_synthesis", "survey"),
        ("paper_from_existing_results", "paper"),
    ],
)
def test_coordinator_runs_both_workflows_without_qt_and_separates_timing(
    tmp_path, workflow, expected_task_kind
):
    clock = FakeClock(1000.0)
    secret_question = "SENTINEL_QUESTION_ALPHA_999 comparing retrieval latency"
    secret_chat = "SENTINEL_PRIVATE_CHAT_BODY_777"
    secret_key = "sk-or-v1-SENTINEL_SECRET_KEY_555"
    note = tmp_path / "notes.md"
    note.write_text("SENTINEL_FILE_CONTENT_333", encoding="utf-8")

    spec = build_run_spec(
        workspace_base=tmp_path,
        workflow=workflow,
        question=secret_question,
        words=3000,
        requests=20,
        workspace_files=("notes.md",) if workflow == "literature_synthesis" else (),
        project={"project_id": "proj-b"} if workflow == "paper_from_existing_results" else None,
        project_file="projects/proj-b.json" if workflow == "paper_from_existing_results" else "",
        material_paths=("notes.md",) if workflow == "paper_from_existing_results" else (),
        recipient="openrouter",
        chat_context=secret_chat if workflow == "literature_synthesis" else "",
    )

    events: list[RunEvent] = []
    seen_gates: list[tuple[str, str]] = []
    coordinator_holder: list[RunCoordinator] = []

    def on_gate(payload: dict) -> None:
        seen_gates.append((payload["stage"], payload["subject_sha256"]))
        # Simulate 10 seconds of human reading time at every gate.
        clock.advance(10.0)
        coord = coordinator_holder[0]
        # Content hash mismatch must be rejected before valid approval.
        assert coord.approve(True, gate_id=payload["gate_id"], subject_sha256="wrong-hash") is False
        assert coord.approve(True, gate_id=payload["gate_id"], subject_sha256=payload["subject_sha256"]) is True
        # Single-use: second decision on the same gate is rejected.
        assert coord.approve(False, gate_id=payload["gate_id"], subject_sha256=payload["subject_sha256"]) is False

    def crew_factory(log, **options):
        assert options["task_kind"] == expected_task_kind
        return FakeCrew(
            run_id=f"run-{expected_task_kind}",
            run_dir=tmp_path / "runs" / f"run-{expected_task_kind}",
            clock=clock,
            log=log,
            gate=options["gate"],
            should_stop=options["should_stop"],
            task_kind=options["task_kind"],
            question=options["question"],
            processing_per_step=3.0,
        )

    coord = RunCoordinator(
        clock=clock,
        on_event=events.append,
        on_gate=on_gate,
        crew_factory=crew_factory,
    )
    coordinator_holder.append(coord)

    prepared = coord.prepare(
        spec.question,
        secret_key,
        task_kind=spec.task_kind,
        max_requests=spec.limits.requests,
        article_words=spec.limits.words,
        gates_enabled=True,
        run_experiments=False,
        allow_run=False,
        chat_context=spec.chat_context,
        seed_papers=spec.seed_papers,
        workspace_base=tmp_path,
        workspace_files=spec.input_rels if workflow == "literature_synthesis" else [],
        project_file=spec.project_file or None,
        research_mode=spec.research_mode,
        autonomous_web=spec.search_mode == "web",
        retention=spec.retention,
        run_spec=spec,
    )
    result = coord.start(prepared)
    assert result["execution_status"] == "complete"
    assert result["task_kind"] == expected_task_kind
    assert [stage for stage, _ in seen_gates] == list(APPROVAL_GATES)

    # Single-attempt guard: re-entering start() does not execute the DAG twice.
    assert coord.start(prepared) is None

    # Active processing (4 * 3.0s = 12.0s) is separated from approval wait (4 * 10.0s = 40.0s).
    assert coord.approval_wait_seconds == pytest.approx(40.0)
    assert coord.processing_seconds == pytest.approx(12.0)

    # Sequence numbers are strictly increasing 1..N, every event has attempt_id and step.
    assert [e.sequence for e in events] == list(range(1, len(events) + 1))
    assert all(e.attempt_id == coord.attempt_id for e in events)
    assert all(e.step for e in events)
    assert events[0].kind == "prepared"
    assert events[1].kind == "started"
    assert events[-1].kind == "finalized"
    assert events[-1].run_id == f"run-{expected_task_kind}"
    assert events[-1].error_code == ""

    # Privacy: no private content, key, or file path leaks into RunEvent payloads.
    serialized = json.dumps([e.to_dict() for e in events])
    for secret in (secret_question, secret_chat, secret_key, "SENTINEL_FILE_CONTENT_333", str(tmp_path)):
        assert secret not in serialized


def test_coordinator_gate_timeout_never_auto_approves_and_stop_wakes_gate():
    clock = FakeClock(50.0)
    events: list[RunEvent] = []
    coord = RunCoordinator(clock=clock, gate_timeout_s=0.0, on_event=events.append)

    with pytest.raises(CrewAwaitingApproval):
        coord.await_gate("research_plan", {"subject_sha256": "abc"})
    assert coord.events[-1].kind == "gate_opened"

    # Now test stop() during an active gate wait.
    stop_events: list[RunEvent] = []
    stop_coord = RunCoordinator(
        clock=FakeClock(50.0),
        gate_timeout_s=30.0,
        on_event=stop_events.append,
        on_gate=lambda payload: stop_coord.stop(),
    )
    with pytest.raises(CrewStopped):
        stop_coord.await_gate("literature", {"subject_sha256": "def"})
    assert any(e.kind == "stop_requested" and e.error_code == "stopped" for e in stop_events)
    # Approval after stop is always rejected.
    assert stop_coord.approve(True, gate_id="any") is False


def test_coordinator_resume_and_finalize_commands(tmp_path):
    clock = FakeClock(200.0)
    saved_dir = tmp_path / "runs" / "saved-1"
    saved_dir.mkdir(parents=True)

    coord_no_resume = RunCoordinator(clock=clock)
    coord_no_resume.prepare("A valid research question here")
    with pytest.raises(ValueError, match="saved run"):
        coord_no_resume.resume()

    events: list[RunEvent] = []
    resumed_calls = []

    def resume_factory(resume_from, api_key, *, log, expected_workspace_id, review_only, **restore_options):
        resumed_calls.append((resume_from, expected_workspace_id, review_only))
        return FakeCrew(
            run_id="saved-1",
            run_dir=Path(resume_from),
            clock=clock,
            log=log,
            gate=restore_options["gate"],
            should_stop=restore_options["should_stop"],
            task_kind="survey",
            question="Saved question",
            gates_to_open=("quality",),
            processing_per_step=1.5,
        )

    coord = RunCoordinator(
        clock=clock,
        on_event=events.append,
        on_gate=lambda payload: coord.approve(True, gate_id=payload["gate_id"], subject_sha256=payload["subject_sha256"]),
        resume_factory=resume_factory,
    )
    prepared = coord.prepare(
        "Saved question",
        "",
        resume_from=saved_dir,
        expected_workspace_id="ws-v2-" + "a" * 32,
        review_only=True,
    )
    result = coord.resume(prepared)
    assert result["execution_status"] == "complete"
    assert resumed_calls == [(str(saved_dir), "ws-v2-" + "a" * 32, True)]

    # Explicit finalize command records success and save_failed cleanly.
    ok_final = RunCoordinator(
        finalize_fn=lambda run_dir, summary, **kw: {**summary, "persistence_status": "committed", "save_failed": False}
    )
    committed = ok_final.finalize(saved_dir, {"id": "saved-1", "status": "ok"})
    assert committed["persistence_status"] == "committed"
    assert ok_final.events[-1].kind == "finalized"
    assert ok_final.events[-1].error_code == ""

    bad_final = RunCoordinator(
        finalize_fn=lambda run_dir, summary, **kw: {**summary, "persistence_status": "save_failed", "save_failed": True}
    )
    failed = bad_final.finalize(saved_dir, {"id": "saved-1", "status": "save_failed"})
    assert failed["save_failed"] is True
    assert bad_final.events[-1].kind == "finalized"
    assert bad_final.events[-1].error_code == "save_failed"


def test_validate_run_spec_rejects_drifted_arguments(tmp_path):
    spec = build_run_spec(
        workspace_base=tmp_path,
        workflow="literature_synthesis",
        question="Compare evidence for retrieval augmentation",
        words=3000,
        requests=20,
    )
    with pytest.raises(RunSpecChanged):
        validate_run_spec(
            spec,
            question="Different question",
            task_kind="survey",
            max_requests=20,
            article_words=3000,
            gates_enabled=True,
            run_experiments=False,
            allow_run=False,
            chat_context="",
            seed_papers=[],
            workspace_files=[],
            resume_from="",
            research_mode=None,
            project_file=None,
            retention="minimal",
        )


def test_run_coordinator_import_boundaries_and_no_circular_pairs():
    """CI boundary gate: run_coordinator must never depend on Qt, HTTP, benchmarks or UI."""
    coord_path = ROOT / "core" / "run_coordinator.py"
    tree = ast.parse(coord_path.read_text(encoding="utf-8"), filename=str(coord_path))

    forbidden_roots = {
        "PySide6",
        "PyQt5",
        "PyQt6",
        "qtpy",
        "httpx",
        "requests",
        "urllib",
        "urllib3",
        "aiohttp",
        "benchmarks",
    }
    forbidden_core = {
        "providers",
        "services",
        "feed_http",
        "ui_main",
        "labs_ui",
        "labs_presenter",
        "workers",
        "workspace_ui",
        "research_quality_ui",
        "research_materials_ui",
        "research_authoring_ui",
        "send_preview_ui",
        "privacy_retention_ui",
    }

    imported_core: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top not in forbidden_roots, f"Forbidden import in run_coordinator: {alias.name}"
                if top == "core" and "." in alias.name:
                    mod = alias.name.split(".")[1]
                    assert mod not in forbidden_core, f"Forbidden core import in run_coordinator: {alias.name}"
                    imported_core.add(mod)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                if node.module:
                    mod = node.module.split(".")[0]
                    assert mod not in forbidden_core, f"Forbidden relative import in run_coordinator: .{node.module}"
                    imported_core.add(mod)
                else:
                    for alias in node.names:
                        assert alias.name not in forbidden_core, f"Forbidden relative import in run_coordinator: .{alias.name}"
                        imported_core.add(alias.name)
            elif node.module:
                top = node.module.split(".")[0]
                assert top not in forbidden_roots, f"Forbidden import in run_coordinator: {node.module}"
                if top == "core" and "." in node.module:
                    mod = node.module.split(".")[1]
                    assert mod not in forbidden_core, f"Forbidden core import in run_coordinator: {node.module}"
                    imported_core.add(mod)

    # No circular import pairs: none of the core modules imported by run_coordinator may import run_coordinator.
    for mod in imported_core:
        mod_path = ROOT / "core" / f"{mod}.py"
        if not mod_path.exists():
            continue
        mod_tree = ast.parse(mod_path.read_text(encoding="utf-8"), filename=str(mod_path))
        for node in ast.walk(mod_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "run_coordinator" not in alias.name.split("."), f"Circular import: {mod} -> run_coordinator"
            elif isinstance(node, ast.ImportFrom):
                if node.module and "run_coordinator" in node.module.split("."):
                    raise AssertionError(f"Circular import: {mod} -> run_coordinator")
                for alias in node.names:
                    assert alias.name != "run_coordinator", f"Circular import: {mod} -> run_coordinator"


def test_importing_run_coordinator_in_fresh_process_does_not_load_qt():
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(ROOT)!r}); "
        "import core.run_coordinator as rc; "
        "assert 'PySide6' not in sys.modules; "
        "assert 'PyQt5' not in sys.modules; "
        "assert 'PyQt6' not in sys.modules; "
        "assert hasattr(rc, 'RunCoordinator')"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
