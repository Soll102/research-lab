"""QThread workers để UI không bị đơ khi gọi mạng."""
from __future__ import annotations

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

    def run(self):  # chạy nền
        try:
            self.done.emit(self._fn(*self._args, **self._kwargs))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


class StreamWorker(QThread):
    """Chạy một generator phát text tích lũy (streaming từ AI).

    gen_factory(*args, **kwargs) phải trả về generator yield str;
    mỗi yield là toàn bộ nội dung tính đến thời điểm đó.

    Gom (coalesce) tín hiệu: chuỗi tích lũy phình dần, nếu phát mỗi chunk thì
    một câu trả lời dài sẽ xếp hàng hàng nghìn bản sao chuỗi chờ UI xử lý. Ở đây
    chỉ phát tối đa 1 lần mỗi `min_emit` giây, và luôn phát bản cuối trước khi
    báo done — UI cũng chỉ cần trạng thái mới nhất ở mỗi nhịp vẽ.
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
                self.chunk.emit(final)   # bản mới nhất, không phụ thuộc nhịp
            self.done.emit(final)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


class CrewWorker(QThread):
    """Chạy 1 lần crew nghiên cứu ở thread riêng.

    `step` phát ra sau mỗi bước (Step của core.crew) để UI vẽ tiến độ; `done`
    phát ra dict tổng kết. Cần `stop_flag` (dict) để người dùng bấm Dừng —
    crew kiểm tra nó ở mỗi bước và trước mỗi request.
    """

    step = Signal(object)
    done = Signal(object)

    def __init__(self, question: str, api_key: str, stop_flag: dict,
                 allow_run: bool = False, timeout_s: int = 120, max_papers: int = 8,
                 out_dir=None, power: bool = False, power_cap: int = 32768,
                 power_step_timeout: int = 900,
                 chat_context: str = "", seed_papers: list | None = None,
                 task_kind: str = "research", want_reasoning: bool = False,
                 deep: bool = False, budget_mode: str = "balanced"):
        super().__init__()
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
                         budget_mode=budget_mode
                         if budget_mode in ("eco", "balanced", "premium")
                         else "balanced")

    def run(self):
        from .crew import Crew
        try:
            crew = Crew(log=lambda s: self.step.emit(s), **self.args)
            self.done.emit(crew.run())
        except Exception as e:  # noqa: BLE001
            self.done.emit({"status": "error", "error": str(e), "steps": [],
                            "calls": 0, "tokens": 0, "models": {}})
