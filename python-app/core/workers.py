"""QThread workers so the UI does not freeze during network calls."""
from __future__ import annotations

import time
from pathlib import Path
from PySide6.QtCore import QThread, Signal


class Worker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def run(self):  # run in background
        try:
            self.done.emit(self._fn(*self._args, **self._kwargs))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


class StreamWorker(QThread):
    """Run a generator that emits accumulated text (AI streaming).

    gen_factory(*args, **kwargs) must return a generator yielding str;
    each yield is the whole content so far.

    Coalesce signals: the accumulated string keeps growing; emitting every chunk would
    queue thousands of string copies for the UI to process for one long answer. Here we
    emit at most once every `min_emit` seconds, and always emit the final version before
    reporting done — the UI only needs the newest state each frame.
    """

    chunk = Signal(str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, gen_factory, *args, min_emit: float = 0.04, **kwargs):
        super().__init__()
        self._gen = gen_factory
        self._args = args
        self._kwargs = kwargs
        self._min_emit = min_emit

    def run(self):
        try:
            final = ""
            last = 0.0
            for partial in self._gen(*self._args, **self._kwargs):
                final = partial
                now = time.monotonic()
                if now - last >= self._min_emit:
                    self.chunk.emit(partial)
                    last = now
            if final:
                self.chunk.emit(final)   # newest version, independent of the emit cadence
            self.done.emit(final)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


class CrewWorker(QThread):
    """Run one crew research session in a separate thread.

    `step` is emitted after each step (Step from core.crew) so the UI can draw progress;
    `done` emits the summary dict. Needs `stop_flag` (dict) so the user can press Stop —
    the crew checks it at every step and before every request.
    """

    step = Signal(object)
    gate = Signal(object)      # HITL gate payload; UI answers with decide(ok)
    done = Signal(object)

    GATE_TIMEOUT_S = 900       # pending approval expires without granting permission

    def __init__(self, question: str, api_key: str, stop_flag: dict,
                 allow_run: bool = False, timeout_s: int = 120, max_papers: int = 8,
                 out_dir=None, power: bool = False, power_cap: int = 32768,
                 power_step_timeout: int = 900,
                 chat_context: str = "", seed_papers: list | None = None,
                 task_kind: str = "research", want_reasoning: bool = False,
                 deep: bool = False, deep_report: bool = False,
                 budget_mode: str = "balanced",
                 run_experiments: bool = True, gates_enabled: bool = True,
                 workspace_base=None, workspace_files: list[str] | None = None,
                 long_run: bool = False, article_words: int = 9000,
                 context_chars: int = 180000, max_requests: int = 0,
                 section_words: int = 1800, resume_from=None, article_quality: bool = False,
                 project_file: str | None = None, research_mode: str | None = None,
                 role_models: dict[str, list[str]] | None = None,
                  autonomous_web: bool = True, max_run_seconds: int = 0,
                  max_tokens: int = 0, preserve_resume_settings: bool = False,
                  run_spec=None, retention: str = "", expected_workspace_id: str = "",
                  review_only: bool = False, retry_plan=None):
        super().__init__()
        from .run_coordinator import RunCoordinator

        self.coordinator = RunCoordinator(
            stop_flag=stop_flag,
            gate_timeout_s=self.GATE_TIMEOUT_S,
            on_step=lambda s: self.step.emit(s),
            on_gate=lambda payload: self.gate.emit(payload),
        )
        self._prepared = self.coordinator.prepare(
            question,
            api_key,
            allow_run=allow_run,
            timeout_s=timeout_s,
            max_papers=max_papers,
            out_dir=out_dir,
            power=power,
            power_cap=power_cap,
            power_step_timeout=power_step_timeout,
            chat_context=chat_context,
            seed_papers=seed_papers,
            task_kind=task_kind,
            want_reasoning=want_reasoning,
            deep=deep,
            deep_report=deep_report,
            budget_mode=budget_mode,
            run_experiments=run_experiments,
            gates_enabled=gates_enabled,
            workspace_base=workspace_base,
            workspace_files=workspace_files,
            long_run=long_run,
            article_words=article_words,
            context_chars=context_chars,
            max_requests=max_requests,
            section_words=section_words,
            resume_from=resume_from,
            article_quality=article_quality,
            project_file=project_file,
            research_mode=research_mode,
            role_models=role_models,
            autonomous_web=autonomous_web,
            max_run_seconds=max_run_seconds,
            max_tokens=max_tokens,
            preserve_resume_settings=preserve_resume_settings,
            run_spec=run_spec,
            retention=retention,
            expected_workspace_id=expected_workspace_id,
            review_only=review_only,
            retry_plan=retry_plan,
        )
        self.run_spec = run_spec
        self.review_only = review_only
        self.expected_workspace_id = expected_workspace_id
        self.resume_from = resume_from
        self.project_file = project_file
        self.research_mode = research_mode
        self.max_tokens = max_tokens
        self.preserve_resume_settings = preserve_resume_settings
        self.args = self._prepared.args
        if gates_enabled:
            self.args["gate"] = self._gate_cb

    @staticmethod
    def _validate_run_spec(spec, *, question, task_kind, max_requests, article_words,
                           gates_enabled, run_experiments, allow_run, chat_context,
                           seed_papers, workspace_files, resume_from, research_mode,
                           project_file, retention=""):
        """Refuse a worker whose arguments drifted from the approved preview."""
        from .run_coordinator import validate_run_spec
        validate_run_spec(
            spec,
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

    def _failure_result(self, exc: Exception, crew) -> dict:
        """Keep known observations on setup/checkpoint errors. Missing counts are unknown."""
        return self.coordinator._failure_result(exc, crew, self._prepared)

    def _gate_cb(self, stage: str, payload: dict) -> bool:
        """Called from the worker thread; emits a signal and blocks until the UI
        answers. Timeout pauses the run; silence cannot grant approval."""
        self.coordinator.gate_timeout_s = float(self.GATE_TIMEOUT_S)
        return self.coordinator.await_gate(stage, payload, timeout_s=self.GATE_TIMEOUT_S)

    def decide(self, ok: bool, *, gate_id: str | None = None,
               subject_sha256: str | None = None) -> bool:
        """Accept one explicit decision for the current, unexpired prompt."""
        return self.coordinator.approve(ok, gate_id=gate_id, subject_sha256=subject_sha256)

    def run(self):
        # A CrewWorker represents one attempt. Re-entry must not execute the DAG twice.
        self.coordinator.gate_timeout_s = float(self.GATE_TIMEOUT_S)
        result = self.coordinator.start(self._prepared)
        if result is not None:
            self.done.emit(result)

class ResearchExportWorker(QThread):
    progress=Signal(object)
    done=Signal(object)

    def __init__(self,project,profile,image_digest,stop_flag,*,runtime_backend="docker"):
        super().__init__()
        self.project=project;self.profile=profile;self.image_digest=image_digest;self.stop_flag=stop_flag
        self.runtime_backend = runtime_backend

    def run(self):
        from . import research_export as EXPORT,isolated_jobs as JOB
        self.progress.emit({'status':'compiling','message':'Checking pinned sources and isolated runtime'})
        try:
            def run_compile(spec):
                return JOB.run_isolated(dict(spec, runtime_backend=self.runtime_backend),
                                        should_stop=lambda: bool(self.stop_flag.get("stop")))

            result = EXPORT.compile_draft(self.project, self.profile, self.image_digest, runner=run_compile)
        except Exception as exc:
            result={'status':'failed','pdf':None,'error':str(exc),'publication_ready':False}
        self.done.emit(result)


class ResearchEngineWorker(QThread):
    progress=Signal(object)
    done=Signal(object)
    def __init__(self,request,api_key,stop_flag,*,workspace_base=None,output=None):
        super().__init__();self.request=request;self.api_key=api_key;self.stop_flag=stop_flag;self.workspace_base=workspace_base;self.output=output
    def run(self):
        from .research_engines import run_engine
        try:
            result=run_engine(self.request,api_key=self.api_key,should_stop=lambda:bool(self.stop_flag.get('stop')),on_progress=self.progress.emit,workspace_base=self.workspace_base,output=self.output)
        except Exception as exc:result={'schema':1,'engine':self.request.get('engine'),'execution_status':'failed','document':None,'error':type(exc).__name__,'quality':{'manuscript':'needs_review'}}
        self.done.emit(result)


class PolishWorker(QThread):
    """Run QC + controlled polish on an existing run folder, off the UI thread."""

    step = Signal(object)
    done = Signal(object)

    def __init__(self, question: str, api_key: str, run_dir: str, stop_flag: dict,
                 task_kind: str = "research", *,
                 max_rounds: int = 5, template: str = "plain",
                 role_models: dict[str, list[str]] | None = None, expected_report_sha256: str | None = None,
                 expected_recipient: str = ""):
        super().__init__()
        self.args = dict(question=question, api_key=api_key, run_dir=run_dir,
                         stop_flag=stop_flag, task_kind=task_kind,
                         max_rounds=max_rounds, template=template, expected_report_sha256=expected_report_sha256,
                         expected_recipient=expected_recipient,
                         role_models={role: list(pool) for role, pool in (role_models or {}).items()})

    def run(self):
        from . import crew_polish as CP
        from .crew import Crew, CrewStopped
        try:
            a = self.args
            stop = lambda: bool(a["stop_flag"].get("stop", False))
            def check_access():
                CP.check_saved_draft(Path(a["run_dir"]), a["expected_recipient"], a["expected_report_sha256"])

            check_access()
            crew = Crew(a["question"], a["api_key"], out_dir=a["run_dir"],
                        should_stop=stop, max_requests=max(1, 2 * a["max_rounds"]),
                         allow_run=False, run_experiments=False, initialize_run_metadata=False,
                        role_models=a["role_models"],
                        log=lambda s: self.step.emit(s))
            if crew.provider_recipient != a["expected_recipient"]:
                raise PermissionError("The provider changed. Confirm AI polish again.")
            crew.before_provider_dispatch = check_access
            res = CP.run_polish(a["question"], a["api_key"], a["run_dir"],
                                task_kind=a["task_kind"],
                                max_rounds=a["max_rounds"],
                                template=a.get("template", "plain"),
                                stop=stop, crew=crew, expected_report_sha256=a["expected_report_sha256"])
            self.done.emit({**res, "requests": crew.requests, "tokens": crew.tokens})
        except CrewStopped as e:
            self.done.emit({"status": "cancelled" if self.args["stop_flag"].get("stop") else "stopped",
                            "error": str(e), "requests": getattr(locals().get("crew"), "requests", 0),
                            "tokens": getattr(locals().get("crew"), "tokens", 0)})
        except Exception as e:  # noqa: BLE001
            self.done.emit({"status": "error", "error": str(e), "steps": []})
