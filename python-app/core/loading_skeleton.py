"""Lightweight page transitions and accessible async loading surfaces."""
from __future__ import annotations

import math
import weakref

from PySide6.QtCore import QEasingCurve, QObject, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QStackedWidget, QStyle, QVBoxLayout, QWidget

from .ui_design import SLATE


def use_animation(widget):
    from .labs_ui import reduced_motion
    return not reduced_motion() and widget.style().styleHint(QStyle.SH_Widget_Animation_Duration, None, widget) != 0


class PageTransition(QWidget):
    """Briefly soften an incoming page without capturing or disabling its controls."""

    def __init__(self, stack):
        super().__init__(stack)
        self.setObjectName("pageTransition")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._fade = QVariantAnimation(self)
        self.hide()
        self._fade.setDuration(160)
        self._fade.setStartValue(100)
        self._fade.setEndValue(0)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.valueChanged.connect(lambda _: self.update())
        self._fade.finished.connect(self.hide)
        stack.currentChanged.connect(self._reveal)

    def _reveal(self, index):
        self.hide()
        stack = self.parentWidget()
        if index < 0 or not stack.isVisible() or not use_animation(stack):
            return
        self.setGeometry(stack.rect())
        self.raise_()
        self.show()
        self._fade.start()

    def hideEvent(self, event):
        self._fade.stop()
        # An ancestor may be hidden mid-transition. Never restore a frozen overlay.
        if not self.isHidden():
            self.hide()
        super().hideEvent(event)

    def paintEvent(self, event):
        color = QColor(SLATE["canvas"])
        color.setAlpha(self._fade.currentValue())
        with QPainter(self) as painter:
            painter.fillRect(event.rect(), color)


class _SharedPulse(QObject):
    """One repaint clock per application, never one timer per row or page."""
    def __init__(self, parent):
        super().__init__(parent)
        self._views = weakref.WeakSet()
        self.phase = 0
        self.timer = QTimer(self)
        self.timer.setInterval(140)
        self.timer.timeout.connect(self._tick)

    def add(self, view):
        self._views.add(view)
        if not self.timer.isActive():
            self.phase = 0
            self.timer.start()

    def discard(self, view):
        self._views.discard(view)
        if not self._views:
            self.timer.stop()

    def _tick(self):
        self.phase = (self.phase + 1) % 16
        for view in tuple(self._views):
            try:
                visible = view.isVisible() and not view.window().isMinimized()
            except RuntimeError:
                visible = False
            if visible:
                view.update()
            else:
                self.discard(view)


def shared_pulse():
    app = QApplication.instance()
    if app is None:
        return None
    pulse = getattr(app, "_discovery_loading_pulse", None)
    if pulse is None:
        pulse = app._discovery_loading_pulse = _SharedPulse(app)
    return pulse


def _mix(base, accent, weight):
    return QColor(*[round(a + (b-a) * weight) for a, b in
                    zip(base.getRgb()[:3], accent.getRgb()[:3])])


class LoadingSkeleton(QWidget):
    """Paint only a viewport's worth of list or table shapes. No fake items."""
    PROFILES = {"stories", "papers", "repositories", "leaderboard"}

    def __init__(self, profile, status, parent=None):
        if profile not in self.PROFILES:
            raise ValueError("Unknown loading skeleton profile.")
        super().__init__(parent)
        self.profile = profile
        self.setObjectName("discoveryLoadingSkeleton")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setMinimumSize(0, 0)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._pulse = None
        self.setAccessibleName(status)
        self.setAccessibleDescription("Progress indicator for incoming data.")

    def sizeHint(self):
        return QSize(280, 220)

    def showEvent(self, event):
        super().showEvent(event)
        if use_animation(self):
            self._pulse = shared_pulse()
            if self._pulse is not None:
                self._pulse.add(self)

    def hideEvent(self, event):
        if self._pulse is not None:
            self._pulse.discard(self)
            self._pulse = None
        super().hideEvent(event)

    def _colors(self):
        base = QColor(SLATE["raised"])
        accent = QColor(SLATE["rule"])
        phase = self._pulse.phase if self._pulse is not None else 0
        weight = .22 + .12 * (1 - math.cos(phase * math.tau / 16)) if self._pulse is not None else .28
        return _mix(base, accent, weight), _mix(base, accent, min(.66, weight + .18))

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        if w < 30 or h < 6:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        shade, strong = self._colors()

        def bar(x, y, width, height=9, color=shade, radius=3):
            clipped = min(width, w-x-1)
            if clipped > 2 and y < h:
                painter.setBrush(color)
                painter.drawRoundedRect(QRectF(x, y, clipped, height), radius, radius)

        margin = 10 if w < 380 else 14
        inner = w - 2 * margin
        line = QColor(SLATE["rule"])
        if self.profile in {"stories", "papers"}:
            x = margin + 25
            body = max(16, inner - 26)
            step = 104
            for i in range(min(7, (h + step - 1)//step)):
                y = i * step
                bar(margin, y+18, 14, 14, radius=3)
                bar(x, y+19, body * (.80 if i % 3 == 0 else .91), 11, strong)
                if self.profile == "papers" or i % 3 != 1:
                    bar(x, y+37, body * (.56 if i % 2 == 0 else .68), 9)
                bar(x, y+57, min(body * .27, 118), 8)
                bar(x, y+75, min(body * .35, 160), 7)
                if y+step-1 < h:
                    painter.fillRect(QRectF(margin, y+step-1, inner, 1), line)
            return

        if self.profile == "repositories":
            columns = ((0, .05), (.09, .24), (.36, .25), (.67, .12), (.84, .12))
            if w < 610:
                columns = ((0, .06), (.10, .36), (.53, .18), (.76, .18))
            step = 76
        else:
            columns = ((0, .31), (.42, .18), (.66, .13), (.84, .13))
            if w < 760:
                columns = ((0, .48), (.58, .14), (.78, .16))
            if w < 520:
                columns = ((0, .58), (.73, .21))
            step = 50
        header = 36
        painter.fillRect(QRectF(margin, 0, inner, header), QColor(SLATE["well"]))
        for fraction, width in columns:
            bar(margin + inner * fraction + 4, 13, min(inner * width * .62, 100), 8, strong)
        painter.fillRect(QRectF(margin, header-1, inner, 1), line)
        for i in range(min(10, max(0, h-header+step-1)//step)):
            y = header + i*step
            for j, (fraction, width) in enumerate(columns):
                span = inner * width
                bar(margin+inner*fraction+4, y+step/2-5,
                    span * (.79 if (i+j)%3 else .57), 10, strong if j == 0 else shade)
            if y+step-1 < h:
                painter.fillRect(QRectF(margin, y+step-1, inner, 1), line)


class LoadingSurface(QStackedWidget):
    """Keep live content in place; switch views only for a real empty load."""
    def __init__(self, content, profile, status, parent=None, delay_ms=140):
        super().__init__(parent)
        self.setObjectName("discoveryLoadingSurface")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setMinimumSize(0, 0)
        self.content = content
        self.addWidget(content)
        self.placeholder = QWidget()
        holder = QVBoxLayout(self.placeholder)
        holder.setContentsMargins(0, 2, 0, 0)
        holder.setSpacing(2)
        self.status = QLabel(status)
        self.status.setObjectName("discoveryLead")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setAccessibleName(status)
        holder.addWidget(self.status)
        self.skeleton = LoadingSkeleton(profile, status)
        holder.addWidget(self.skeleton, 1)
        self.addWidget(self.placeholder)
        self.setCurrentWidget(self.content)
        self.loading = False
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(delay_ms)
        self._delay.timeout.connect(self._reveal)

    def _reveal(self):
        if self.loading and self.isVisible():
            self.setCurrentWidget(self.placeholder)

    @property
    def showing_skeleton(self):
        return self.currentWidget() is self.placeholder and self.placeholder.isVisible()

    def set_loading(self, active):
        changed = bool(active) != self.loading
        self.loading = bool(active)
        if not self.loading:
            self._delay.stop()
            self.setCurrentWidget(self.content)
        elif self.isVisible() and self.currentWidget() is not self.placeholder and (changed or not self._delay.isActive()):
            self._delay.start()

    def hideEvent(self, event):
        self._delay.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self.loading and self.currentWidget() is not self.placeholder:
            self._delay.start()
