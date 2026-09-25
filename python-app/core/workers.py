"""QThread workers để UI không bị đơ khi gọi mạng."""
from __future__ import annotations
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
    """
    chunk = Signal(str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, gen_factory, *args, **kwargs):
        super().__init__()
        self._gen = gen_factory
        self._args = args
        self._kwargs = kwargs

    def run(self):
        try:
            final = ""
            for partial in self._gen(*self._args, **self._kwargs):
                final = partial
                self.chunk.emit(partial)
            self.done.emit(final)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))
