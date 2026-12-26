"""ARC-01: Qt-free orchestration coordinator for prepare, start, approve, stop, resume and finalize.

Keeps workflow execution, single-use gate approval, stop handling, timing
separation (active processing vs. human approval wait), and privacy-safe
lifecycle events independent of PySide6, HTTP adapters, and benchmarks.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
import threading
import time
import uuid

from .run_spec import RunSpec, RunSpecChanged, workspace_identity


@dataclass(frozen=True)
class RunEvent:
    """Privacy-safe lifecycle event. Never carries prompts, drafts, paths or secrets."""

    kind: str
    run_id: str
    attempt_id: str
    step: str
    sequence: int
    error_code: str = ""
    status: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "run_id": self.run_id,
            "attempt_id": self.attempt_id,
            "step": self.step,
            "sequence": self.sequence,
            "error_code": self.error_code,
            "status": self.status,
        }


@dataclass(frozen=True)
class PreparedRun:
    """Validated execution parameters pinned before a single run attempt starts."""

    attempt_id: str
    run_spec: RunSpec | None
    resume_from: str
    expected_workspace_id: str
    review_only: bool
    preserve_resume_settings: bool
    max_tokens: int
    project_file: str | None
    research_mode: str | None
    args: dict
    retry_plan: object | None = None


def validate_run_spec(
    spec: RunSpec,
    *,
    question: str,
    task_kind: str,
    max_requests: int,
    article_words: int,
    gates_enabled: bool,
    run_experiments: bool,
    allow_run: bool,
    chat_context: str,
    seed_papers,
    workspace_files,
    resume_from,
    research_mode,
    project_file,
    retention: str = "",
) -> None:
    """Refuse a run whose arguments drifted from the approved preview."""
    checks = (
        ("question", question, spec.question),
        ("task_kind", task_kind or "research", spec.task_kind),
        ("max_requests", max_requests, spec.limits.requests),
        ("article_words", article_words, spec.limits.words),
        ("gates_enabled", bool(gates_enabled), bool(spec.gates)),
        ("run_experiments", bool(run_experiments), spec.run_experiments),
        ("allow_run", bool(allow_run), spec.allow_run),
        ("chat_context", chat_context or "", spec.chat_context),
        ("seed_papers", list(seed_papers or []), spec.seed_papers),
        ("research_mode", research_mode, spec.research_mode),
        ("project_file", project_file, spec.project_file or None),
        ("resume_from", resume_from or "", spec.resume_from),
        ("retention", retention or "minimal", spec.retention),
    )
    for name, actual, expected in checks:
        if actual != expected:
            raise RunSpecChanged(f"CrewWorker {name} differs from the approved RunSpec")
    if not spec.resume_from:
        workspace_rels = spec.input_rels if all(
            item.source == "workspace" for item in spec.inputs
        ) else []
        if list(workspace_files or []) != workspace_rels:
            raise RunSpecChanged("CrewWorker inputs differ from the approved RunSpec")


class RunCoordinator:
    """Framework-agnostic coordinator for one Labs run attempt."""

    GATE_TIMEOUT_S = 900.0

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        stop_flag: dict | None = None,
        gate_timeout_s: float = GATE_TIMEOUT_S,
        on_event: Callable[[RunEvent], None] | None = None,
        on_step: Callable[[object], None] | None = None,
        on_gate: Callable[[dict], None] | None = None,
        crew_factory: Callable[..., object] | None = None,
        resume_factory: Callable[..., object] | None = None,
        finalize_fn: Callable[..., dict] | None = None,
        workspace_identity_fn: Callable[[Path | str], str] = workspace_identity,
    ):
        self._clock = clock
        self._stop_flag = stop_flag if stop_flag is not None else {"stop": False}
        self.gate_timeout_s = float(gate_timeout_s)
        self._on_event = on_event
        self._on_step = on_step
        self._on_gate = on_gate
        self._crew_factory = crew_factory
        self._resume_factory = resume_factory
        self._finalize_fn = finalize_fn
        self._workspace_identity_fn = workspace_identity_fn

        self._attempt_id = uuid.uuid4().hex
        self._run_id = ""
        self._current_step = "prepare"
        self._seq_lock = threading.Lock()
        self._sequence = 0
        self._events: list[RunEvent] = []

        self._gate_lock = threading.Lock()
        self._gate_event = threading.Event()
        self._gate_id: str | None = None
        self._gate_stage: str = ""
        self._gate_subject_sha256: str = ""
        self._gate_deadline: float = 0.0
        self._gate_decided: bool = False
        self._gate_ok: bool = False

        self._start_lock = threading.Lock()
        self._started_run = False
        self._prepared: PreparedRun | None = None
        self._approval_wait_seconds = 0.0
        self._processing_seconds = 0.0

    @property
    def attempt_id(self) -> str:
        return self._attempt_id

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def events(self) -> tuple[RunEvent, ...]:
        with self._seq_lock:
            return tuple(self._events)

    @property
    def approval_wait_seconds(self) -> float:
        return self._approval_wait_seconds

    @property
    def processing_seconds(self) -> float:
        return self._processing_seconds

    def _emit(
        self,
        kind: str,
        step: str,
        *,
        run_id: str | None = None,
        error_code: str = "",
        status: str = "",
    ) -> RunEvent:
        with self._seq_lock:
            if run_id:
                self._run_id = str(run_id)
            self._sequence += 1
            event = RunEvent(
                kind=kind,
                run_id=self._run_id,
                attempt_id=self._attempt_id,
                step=str(step or ""),
                sequence=self._sequence,
                error_code=str(error_code or ""),
                status=str(status or ""),
            )
            self._events.append(event)
        if self._on_event is not None:
            self._on_event(event)
        return event

    def prepare(
        self,
        question: str,
        api_key: str = "",
        *,
        allow_run: bool = False,
        timeout_s: int = 120,
        max_papers: int = 8,
        out_dir=None,
        power: bool = False,
        power_cap: int = 32768,
        power_step_timeout: int = 900,
        chat_context: str = "",
        seed_papers: list | None = None,
        task_kind: str = "research",
        want_reasoning: bool = False,
        deep: bool = False,
        deep_report: bool = False,
        budget_mode: str = "balanced",
        run_experiments: bool = True,
        gates_enabled: bool = True,
        workspace_base=None,
        workspace_files: list[str] | None = None,
        long_run: bool = False,
        article_words: int = 9000,
        context_chars: int = 180000,
        max_requests: int = 0,
        section_words: int = 1800,
        resume_from=None,
        article_quality: bool = False,
        project_file: str | None = None,
        research_mode: str | None = None,
        role_models: dict[str, list[str]] | None = None,
        autonomous_web: bool = True,
        max_run_seconds: int = 0,
        max_tokens: int = 0,
        preserve_resume_settings: bool = False,
        run_spec: RunSpec | None = None,
        retention: str = "",
        expected_workspace_id: str = "",
        review_only: bool = False,
        retry_plan=None,
    ) -> PreparedRun:
        if run_spec is not None:
            if not resume_from and autonomous_web != (run_spec.search_mode == "web"):
                raise ValueError("Search mode differs from the confirmed run.")
            validate_run_spec(
                run_spec,
                question=question,
                task_kind=task_kind,
                max_requests=max_requests,
                article_words=article_words,
                gates_enabled=gates_enabled,
                run_experiments=run_experiments,
                allow_run=allow_run,
                chat_context=chat_context,
                seed_papers=seed_papers,
                workspace_files=workspace_files,
                resume_from=resume_from,
                research_mode=research_mode,
                project_file=project_file,
                retention=retention,
            )
        if retry_plan is not None:
            from .selective_rerun import RetryPlan
            if (not isinstance(retry_plan, RetryPlan) or not resume_from or review_only or allow_run
                    or Path(resume_from).absolute() != retry_plan.run_dir or self._resume_factory is not None
                    or (workspace_base and Path(workspace_base).resolve() != retry_plan.base)
                    or (expected_workspace_id and expected_workspace_id != retry_plan.workspace_id)):
                raise ValueError("The selected rerun differs from the confirmed request.")
            preserve_resume_settings = True
            expected_workspace_id = retry_plan.workspace_id
        if review_only and not resume_from:
            raise ValueError("Local review requires a saved run.")

        args = dict(
            question=question,
            api_key=api_key,
            should_stop=lambda: bool(self._stop_flag.get("stop", False)),
            allow_run=allow_run,
            timeout_s=timeout_s,
            max_papers=max_papers,
            out_dir=out_dir,
            power=power,
            power_cap=power_cap,
            power_step_timeout=power_step_timeout,
            chat_context=chat_context or "",
            seed_papers=list(seed_papers or []),
            task_kind=task_kind or "research",
            want_reasoning=bool(want_reasoning),
            deep=bool(deep),
            deep_report=bool(deep_report),
            run_experiments=bool(run_experiments),
            workspace_base=workspace_base,
            workspace_files=list(workspace_files or []),
            long_run=long_run,
            article_words=article_words,
            context_chars=context_chars,
            max_requests=max_requests,
            section_words=section_words,
            article_quality=article_quality,
            autonomous_web=autonomous_web,
            semi_autonomous=bool(gates_enabled),
            project_file=project_file,
            research_mode=research_mode,
            gate=self.await_gate if gates_enabled else None,
            role_models={key: list(models) for key, models in (role_models or {}).items()},
            budget_mode=budget_mode if budget_mode in ("eco", "balanced", "premium") else "balanced",
            max_run_seconds=max_run_seconds,
            retention=retention or getattr(run_spec, "retention", "") or "minimal",
        )
        prepared = PreparedRun(
            attempt_id=self._attempt_id,
            run_spec=run_spec,
            resume_from=str(resume_from) if resume_from else "",
            expected_workspace_id=expected_workspace_id,
            review_only=bool(review_only),
            preserve_resume_settings=bool(preserve_resume_settings),
            max_tokens=int(max_tokens or 0),
            project_file=project_file,
            research_mode=research_mode,
            args=args,
            retry_plan=retry_plan,
        )
        self._prepared = prepared
        self._emit("prepared", "prepare", status="ready")
        return prepared

    def await_gate(
        self,
        stage: str,
        payload: dict | None = None,
        *,
        timeout_s: float | None = None,
    ) -> bool:
        """Emit a gate prompt and block until explicit approval/rejection, stop, or timeout.

        Timeout never grants approval. Human wait time is tracked separately
        from active processing time.
        """
        from .crew import CrewAwaitingApproval, CrewStopped

        gate_id = uuid.uuid4().hex
        subject_sha256 = str((payload or {}).get("subject_sha256") or "")
        wait_limit = self.gate_timeout_s if timeout_s is None else float(timeout_s)
        wait_start = self._clock()
        deadline = wait_start + wait_limit
        with self._gate_lock:
            self._gate_ok = False
            self._gate_decided = False
            self._gate_event.clear()
            self._gate_id = gate_id
            self._gate_stage = stage
            self._gate_subject_sha256 = subject_sha256
            self._gate_deadline = deadline
        self._current_step = stage
        self._emit("gate_opened", stage, status="awaiting_approval")
        try:
            if self._on_gate is not None:
                self._on_gate({**(payload or {}), "stage": stage, "gate_id": gate_id})
            while True:
                if self._stop_flag.get("stop", False):
                    raise CrewStopped("User pressed Stop at an approval gate.")
                with self._gate_lock:
                    if self._gate_decided:
                        return self._gate_ok
                left = deadline - self._clock()
                if left <= 0:
                    raise CrewAwaitingApproval(
                        "Approval gate timed out; approval is still required. Resume to review the gate."
                    )
                self._gate_event.wait(timeout=min(left, 0.25))
        finally:
            self._approval_wait_seconds += max(0.0, self._clock() - wait_start)
            with self._gate_lock:
                self._gate_id = None
                self._gate_stage = ""
                self._gate_subject_sha256 = ""

    def approve(
        self,
        ok: bool,
        *,
        gate_id: str | None = None,
        subject_sha256: str | None = None,
    ) -> bool:
        """Accept at most one explicit decision for the current, unexpired gate and content hash."""
        with self._gate_lock:
            if (
                type(ok) is not bool
                or self._gate_id is None
                or self._gate_decided
                or gate_id != self._gate_id
                or (subject_sha256 is not None and subject_sha256 != self._gate_subject_sha256)
                or self._stop_flag.get("stop", False)
                or self._clock() >= self._gate_deadline
            ):
                return False
            self._gate_ok = ok
            self._gate_decided = True
            stage = self._gate_stage
            self._gate_event.set()
        self._emit(
            "gate_decided",
            stage,
            status="approved" if ok else "rejected",
            error_code="" if ok else "rejected",
        )
        return True

    def stop(self) -> None:
        """Request stop immediately and wake any blocked approval gate."""
        self._stop_flag["stop"] = True
        self._gate_event.set()
        self._emit("stop_requested", self._current_step or "run", error_code="stopped", status="stopping")

    def _on_crew_step(self, step) -> None:
        stage = getattr(step, "stage", None) or (step.get("stage") if isinstance(step, dict) else "step")
        ok = getattr(step, "ok", True) if not isinstance(step, dict) else step.get("ok", True)
        self._current_step = str(stage or "step")
        self._emit(
            "step",
            self._current_step,
            error_code="" if ok else "step_failed",
            status="ok" if ok else "failed",
        )
        if self._on_step is not None:
            self._on_step(step)

    def _failure_result(self, exc: Exception, crew, prepared: PreparedRun) -> dict:
        folder = getattr(crew, "dir", None) or prepared.resume_from or prepared.args.get("out_dir")
        result = {
            "status": "error",
            "execution_status": "error",
            "error": f"{type(exc).__name__}: {exc}",
            "id": getattr(crew, "run_id", None),
            "dir": str(folder) if folder else None,
            "has_report": bool(getattr(crew, "report", None)),
            "steps": [],
            "calls": getattr(crew, "calls", None),
            "tokens": getattr(crew, "tokens", None),
            "models": getattr(crew, "models_used", None),
        }
        budget = getattr(crew, "production_budget", None)
        if budget is not None:
            try:
                result["production_usage"] = budget.snapshot()
            except Exception:
                result["production_usage"] = None
        return result

    def _start_or_resume(self, prepared: PreparedRun | None) -> dict | None:
        with self._start_lock:
            if self._started_run:
                return None
            self._started_run = True

        run_cfg = prepared or self._prepared
        if run_cfg is None:
            raise RuntimeError("RunCoordinator.prepare() must be called before start().")

        crew = None
        run_start = self._clock()
        self._current_step = "resume" if run_cfg.resume_from else "start"
        self._emit("started", self._current_step, status="running")
        try:
            if run_cfg.run_spec is not None:
                base = run_cfg.args.get("workspace_base") or run_cfg.run_spec.workspace_base
                if (
                    Path(base).resolve() != Path(run_cfg.run_spec.workspace_base).resolve()
                    or self._workspace_identity_fn(base) != run_cfg.run_spec.workspace_id
                ):
                    raise PermissionError("Workspace changed after confirmation. Review the run again.")

            if run_cfg.resume_from:
                if run_cfg.review_only and self._resume_factory is None:
                    from . import workspace_branch
                    workspace_branch.writable_checkpoint(run_cfg.resume_from)
                restore_options = {
                    k: run_cfg.args[k]
                    for k in (
                        "allow_run",
                        "should_stop",
                        "gate",
                        "max_requests",
                        "power_step_timeout",
                        "semi_autonomous",
                    )
                }
                if run_cfg.preserve_resume_settings and self._resume_factory is None:
                    from . import crew_state
                    from .config import CREW_BUDGET_MODES
                    saved = crew_state.read_json(Path(run_cfg.resume_from), "context/checkpoint.json")
                    original = saved.get("options") or {}
                    restore_options.update(
                        max_requests=saved.get("max_requests")
                        or (saved.get("production_budget") or {}).get("max_requests")
                        or CREW_BUDGET_MODES.get(original.get("budget_mode"), {}).get("max_requests", 80),
                        power_step_timeout=original.get("power_step_timeout", 180),
                        semi_autonomous=bool(saved.get("semi_autonomous", False)),
                    )
                if run_cfg.retry_plan is not None:
                    from . import crew_state, workspace
                    if not run_cfg.args["api_key"]:
                        raise PermissionError("Configure OpenRouter before starting the rerun.")
                    with workspace.metadata_update(run_cfg.retry_plan.base):
                        if restore_options["should_stop"]():
                            raise InterruptedError("Rerun cancelled before any work.")
                        crew = crew_state.retry_from(
                            run_cfg.resume_from, run_cfg.retry_plan.node, run_cfg.args["api_key"],
                            retry_plan=run_cfg.retry_plan,
                            log=self._on_crew_step, expected_workspace_id=run_cfg.expected_workspace_id,
                            **restore_options,
                        )
                elif self._resume_factory is not None:
                    crew = self._resume_factory(
                        run_cfg.resume_from,
                        run_cfg.args["api_key"],
                        log=self._on_crew_step,
                        expected_workspace_id=run_cfg.expected_workspace_id,
                        review_only=run_cfg.review_only,
                        **restore_options,
                    )
                else:
                    from . import crew_state
                    crew = crew_state.resume(
                        run_cfg.resume_from,
                        run_cfg.args["api_key"],
                        log=self._on_crew_step,
                        expected_workspace_id=run_cfg.expected_workspace_id,
                        review_only=run_cfg.review_only,
                        **restore_options,
                    )
                if getattr(crew, "gates_required", False):
                    crew.gate = self.await_gate
            else:
                options = dict(run_cfg.args)
                if run_cfg.max_tokens:
                    from .run_budget import RunBudget
                    options["production_budget"] = RunBudget(run_cfg.max_tokens, options["max_requests"], None)
                if self._crew_factory is not None:
                    crew = self._crew_factory(log=self._on_crew_step, **options)
                else:
                    from .crew import Crew
                    crew = Crew(log=self._on_crew_step, **options)
                if run_cfg.run_spec is not None:
                    crew._checkpoint_workspace_id = run_cfg.run_spec.workspace_id
                    if run_cfg.run_spec.recipient and run_cfg.run_spec.recipient != getattr(crew, "provider_recipient", ""):
                        raise PermissionError("The recipient changed. Confirm the run again.")
                    crew.expected_workspace_inputs = {
                        item.rel: item.sha256 for item in run_cfg.run_spec.inputs if item.source == "workspace"
                    }

            if getattr(crew, "run_id", None):
                self._run_id = str(crew.run_id)
            pinned = getattr(run_cfg.run_spec, "payload_sha256", "") if run_cfg.run_spec is not None else ""
            if pinned:
                crew.expected_payload_sha256 = pinned
            result = (crew.run(max_revise=0) if run_cfg.retry_plan is not None
                      and run_cfg.retry_plan.node == "reviewer" else crew.run())
            if not isinstance(result, dict):
                raise ValueError("Crew returned no result")
        except Exception as exc:  # noqa: BLE001
            result = self._failure_result(exc, crew, run_cfg)
            self._processing_seconds = max(0.0, (self._clock() - run_start) - self._approval_wait_seconds)
            self._emit(
                "failed",
                self._current_step or "run",
                run_id=result.get("id") or self._run_id,
                error_code=type(exc).__name__,
                status="error",
            )
            return result

        self._processing_seconds = max(0.0, (self._clock() - run_start) - self._approval_wait_seconds)
        result_run_id = result.get("run_id") or result.get("id") or self._run_id
        exec_status = str(result.get("execution_status") or result.get("status") or "")
        error_code = "" if exec_status in ("complete", "ok") else exec_status
        if result.get("save_failed"):
            error_code = "save_failed"
        self._emit(
            "finalized",
            "finalize",
            run_id=str(result_run_id or ""),
            error_code=error_code,
            status=exec_status,
        )
        return result

    def run_pilot(self, base, runner, preview, *, approved_fingerprint,
                  should_stop=lambda: False, should_pause=lambda: False, on_observe=None):
        """Coordinate a single, explicitly approved bounded session, including Resume."""
        from . import agent_pilot
        with self._start_lock:
            if self._started_run or self._prepared is not None:
                raise RuntimeError("A coordinator runs only one confirmed attempt.")
            self._started_run = True
        started = self._clock()
        self._run_id = preview.plan_id
        self._current_step = "prepare"
        self._emit("started", self._current_step, status="running")

        def observe(state):
            self._current_step = state.get("current_step") or "review"
            self._emit("step", self._current_step, status=state["status"])
            if on_observe:
                on_observe(state)

        try:
            result = agent_pilot.execute(
                base, runner, preview, approved_fingerprint=approved_fingerprint,
                should_stop=lambda: self._stop_flag.get("stop", False) or should_stop(),
                should_pause=should_pause, observe=observe,
            )
        except Exception as exc:
            self._emit("failed", self._current_step, error_code=type(exc).__name__, status="error")
            raise
        finally:
            self._processing_seconds = max(0.0, self._clock() - started)
        self._emit("finalized", self._current_step, status=result["status"],
                   error_code="" if result["status"] == "awaiting_review" else result["stop_reason"])
        return result

    def start(self, prepared: PreparedRun | None = None) -> dict | None:
        """Start a prepared run attempt (single-attempt guarded)."""
        return self._start_or_resume(prepared)

    def resume(self, prepared: PreparedRun | None = None) -> dict | None:
        """Resume a prepared saved run attempt (single-attempt guarded)."""
        run_cfg = prepared or self._prepared
        if run_cfg is None or not run_cfg.resume_from:
            raise ValueError("Resume requires a prepared saved run.")
        return self._start_or_resume(run_cfg)

    def finalize(
        self,
        run_dir: str | Path,
        summary: dict,
        *,
        write: Callable[[str, str], object] | None = None,
        post_commit: Mapping[str, Callable[[dict], object]] | None = None,
        retry_archive: str | None = None,
    ) -> dict:
        """Commit a run summary via run_finalize and record the lifecycle event."""
        if self._finalize_fn is not None:
            result = self._finalize_fn(
                run_dir,
                summary,
                write=write,
                post_commit=post_commit,
                retry_archive=retry_archive,
            )
        else:
            from .run_finalize import finalize_run
            result = finalize_run(
                run_dir,
                summary,
                write=write,
                post_commit=post_commit,
                retry_archive=retry_archive,
            )
        self._emit(
            "finalized",
            "finalize",
            run_id=str(result.get("run_id") or result.get("id") or self._run_id),
            error_code="save_failed" if result.get("save_failed") else "",
            status=str(result.get("persistence_status") or result.get("status") or ""),
        )
        return result
