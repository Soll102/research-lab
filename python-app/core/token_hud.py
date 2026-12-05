"""Lightweight native usage chart; no Matplotlib/NumPy on the UI path."""
import time
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from . import budget
from .ui_design import SLATE

def channel_pen(channel):
    """Line pattern and labels distinguish series in both neutral themes."""
    return QPen(QColor(SLATE[{"in": "chart_input", "out": "chart_output"}[channel]]), 1.8,
                Qt.DashLine if channel == "in" else Qt.SolidLine)


class UsageChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.history, self.models = [], []
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName("Token history and requests by model")

    def sizeHint(self):
        return QSize(640, 210)

    def set_data(self, history, models):
        self.history, self.models = list(history), list(models)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.fillRect(self.rect(), QColor(SLATE["canvas"]))
        font = QFont(self.font())
        font.setPointSizeF(9.5)
        p.setFont(font)
        area = QRectF(self.rect()).adjusted(12, 12, -12, -12)
        split = area.width() * .62 if area.width() > 440 else area.width()
        left = QRectF(area.left(), area.top(), split - 12, area.height())
        self._history_plot(p, left)
        if area.width() > 440:
            right = QRectF(left.right() + 24, area.top(), area.right() - left.right() - 24, area.height())
            self._model_plot(p, right)

    def _history_plot(self, p, area):
        p.setPen(QColor(SLATE["muted"]))
        p.drawText(QPointF(area.left(), area.top() + 12), "Tokens over time")
        plot = area.adjusted(36, 32, -8, -24)
        peak = max([1] + [max(h["in"], h["out"]) for h in self.history])
        for step in range(4):
            y = plot.top() + plot.height() * step / 3
            p.setPen(QPen(QColor(SLATE["rule"]), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        if len(self.history) < 2:
            p.setPen(QColor(SLATE["muted"]))
            p.drawText(plot, int(Qt.AlignCenter), "Waiting for activity…")
            return
        t0, t1 = self.history[0]["time"], self.history[-1]["time"]
        span = max(.001, t1 - t0)
        for key in ("out", "in"):
            path = QPainterPath()
            for i, sample in enumerate(self.history):
                point = QPointF(plot.left() + (sample["time"] - t0) / span * plot.width(),
                                plot.bottom() - sample[key] / peak * plot.height())
                path.moveTo(point) if i == 0 else path.lineTo(point)
            p.setPen(channel_pen(key))
            p.drawPath(path)
        p.setPen(QColor(SLATE["muted"]))
        p.drawText(QPointF(area.left(), plot.top() + 8), f"{peak:,}")
        p.drawText(QPointF(plot.left(), area.bottom() - 3), "0")
        p.drawText(QRectF(plot.left(), area.bottom() - 18, plot.width(), 18),
                   int(Qt.AlignRight), f"{span:.0f}s")
        for key, label, offset in (("out", "Output", 116), ("in", "Input", 192)):
            x = area.left() + offset
            p.setPen(channel_pen(key))
            p.drawLine(QPointF(x, area.top() + 8), QPointF(x + 16, area.top() + 8))
            p.setPen(QColor(SLATE["muted"]))
            p.drawText(QPointF(x + 22, area.top() + 12), label)

    def _model_plot(self, p, area):
        p.setPen(QColor(SLATE["muted"]))
        p.drawText(QPointF(area.left(), area.top() + 12), "Requests by model · top 5")
        if not self.models:
            p.drawText(area.adjusted(0, 24, 0, 0), int(Qt.AlignCenter), "No requests yet")
            return
        maximum = max(value for _, value in self.models) or 1
        spacing = max(24, (area.height() - 28) / len(self.models))
        for i, (name, value) in enumerate(self.models):
            y = area.top() + 30 + i * spacing
            label = p.fontMetrics().elidedText(name.split("/")[-1], Qt.ElideMiddle, max(40, int(area.width() - 28)))
            p.setPen(QColor(SLATE["muted"]))
            p.drawText(QPointF(area.left(), y), label)
            p.drawText(QRectF(area.left(), y - 12, area.width(), 16), int(Qt.AlignRight), str(value))
            p.fillRect(QRectF(area.left(), y + 5, area.width() * value / maximum, 4), QColor(SLATE["chart_input"]))


class TokenHUD(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = False
        self._history = []
        self._signature = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        header = QHBoxLayout()
        title = QLabel("Token usage · today (UTC)")
        title.setObjectName("crewhead")
        header.addWidget(title, 1)
        self.lbl_summary = QLabel("—")
        self.lbl_summary.setObjectName("usageSummary")
        header.addWidget(self.lbl_summary)
        layout.addLayout(header)
        self.chart = UsageChart(self)
        layout.addWidget(self.chart, 1)
        row = QHBoxLayout()
        self.lbl_tokens = self._stat(row, "Tokens")
        self.lbl_cost = self._stat(row, "Cost")
        self.lbl_left = self._stat(row, "Quota left")
        layout.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self.refresh)

    def _stat(self, row, label):
        box = QVBoxLayout()
        caption = QLabel(label)
        caption.setObjectName("meta")
        value = QLabel("—")
        value.setObjectName("usageValue")
        value.setAccessibleName(label)
        box.addWidget(caption)
        box.addWidget(value)
        row.addLayout(box)
        return value

    def set_active(self, on):
        if on and not self._active:
            self._history.clear()
            self._signature = None
        self._active = bool(on)
        self._sync_timer()
        self.refresh()

    def _sync_timer(self):
        self._timer.start() if self._active and self.isVisible() else self._timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_timer()
        self.refresh()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def refresh(self):
        if not self.isVisible():
            return 0
        snap = budget.BUDGET.snapshot()
        ti, to, calls = (int(snap.get(key, 0)) for key in ("tokens_in", "tokens_out", "calls"))
        left = int(snap.get("day_remaining", max(0, snap.get("cap", 0) - calls)))
        models = sorted(((k, int(v)) for k, v in (snap.get("by_model") or {}).items()
                         if k in budget.FREE_MODELS), key=lambda row: -row[1])[:5]
        signature = (ti, to, calls, left, tuple(models))
        if signature == self._signature:
            return calls
        self._signature = signature
        self._history.append({"time": time.monotonic(), "in": ti, "out": to, "calls": calls})
        self._history = self._history[-120:]
        self.lbl_summary.setText(f"{calls} requests · {snap.get('used_pct', 0)}% of day cap")
        self.lbl_tokens.setText(f"{ti:,} in / {to:,} out")
        self.lbl_cost.setText("$0.00")
        self.lbl_left.setText(f"{left} left")
        self.lbl_left.setToolTip(
            f"Labs can use {snap.get('crew_remaining', 0)} requests; "
            f"{snap.get('chat_reserve', 0)} reserved for chat.\n"
            "Resets at 00:00 UTC (07:00 Vietnam time).")
        self.chart.set_data(self._history, models)
        return calls
