"""QThread workers so the UI does not freeze during network calls."""
from __future__ import annotations

import threading
import time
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

    GATE_TIMEOUT_S = 900       # unattended run: auto-approve after 15 minutes

    def __init__(self, question: str, api_key: str, stop_flag: dict,
                 allow_run: bool = False, timeout_s: int = 120, max_papers: int = 8,
                 out_dir=None, power: bool = False, power_cap: int = 32768,
                 power_step_timeout: int = 900,
                 chat_context: str = "", seed_papers: list | None = None,
                 task_kind: str = "research", want_reasoning: bool = False,
                 deep: bool = False, deep_report: bool = False,
                 budget_mode: str = "balanced",
                 run_experiments: bool = True, gates_enabled: bool = False):
        super().__init__()
        self._gate_event = threading.Event()
        self._gate_ok = True
        self.args = dict(question=question, api_key=api_key,
                         should_stop=lambda: bool(stop_flag.get("stop", False)),
                         allow_run=allow_run, timeout_s=timeout_s,
                         max_papers=max_papers, out_dir=out_dir, power=power,
                         power_cap=power_cap, power_step_timeout=power_step_timeout,
                         chat_context=chat_context or "",
                        seed_papers=list(seed_papers or []),
                        task_kind=task_kind or "research",
                        want_reasoning=bool(want_reasoning),
                        deep=bool(deep),
                        deep_report=bool(deep_report),
                        run_experiments=bool(run_experiments),
                        gate=self._gate_cb if gates_enabled else None,
                        budget_mode=budget_mode
                         if budget_mode in ("eco", "balanced", "premium")
                         else "balanced")

    def _gate_cb(self, stage: str, payload: dict) -> bool:
        """Called from the worker thread; emits a signal and blocks until the UI
        answers. Timeout = auto-approve so an unattended run still finishes."""
        self._gate_ok = True
        self._gate_event.clear()
        data = dict(payload or {})
        data["stage"] = stage
        self.gate.emit(data)
        answered = self._gate_event.wait(timeout=self.GATE_TIMEOUT_S)
        return True if not answered else self._gate_ok

    def decide(self, ok: bool) -> None:
        """UI thread: approve (True) or reject (False) the pending gate."""
        self._gate_ok = bool(ok)
        self._gate_event.set()

    def run(self):
        from .crew import Crew
        try:
            crew = Crew(log=lambda s: self.step.emit(s), **self.args)
            self.done.emit(crew.run())
        except Exception as e:  # noqa: BLE001
            self.done.emit({"status": "error", "error": str(e), "steps": [],
                            "calls": 0, "tokens": 0, "models": {}})

class PolishWorker(QThread):
    """Run QC + controlled polish on an existing run folder, off the UI thread."""

    step = Signal(object)
    done = Signal(object)

    def __init__(self, question: str, api_key: str, run_dir: str, stop_flag: dict,
                 task_kind: str = "research", lang: str = "keep",
                 max_rounds: int = 5, template: str = "plain"):
        super().__init__()
        self.args = dict(question=question, api_key=api_key, run_dir=run_dir,
                         stop_flag=stop_flag, task_kind=task_kind, lang=lang,
                         max_rounds=max_rounds, template=template)

    def run(self):
        from . import crew_polish as CP
        from .crew import Crew
        try:
            a = self.args
            crew = Crew(a["question"], a["api_key"], out_dir=a["run_dir"],
                        log=lambda s: self.step.emit(s))
            res = CP.run_polish(a["question"], a["api_key"], a["run_dir"],
                                task_kind=a["task_kind"], lang=a["lang"],
                                max_rounds=a["max_rounds"],
                                template=a.get("template", "plain"),
                                stop=lambda: bool(a["stop_flag"].get("stop", False)),
                                crew=crew)
            self.done.emit(res)
        except Exception as e:  # noqa: BLE001
            self.done.emit({"status": "error", "error": str(e), "steps": []})
