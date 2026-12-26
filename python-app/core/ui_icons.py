"""Lucide SVG icons rendered at the requested size and device pixel ratio."""
from pathlib import Path
from PySide6.QtCore import QByteArray, QEasingCurve, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QPushButton, QWidget
from .ui_design import SLATE

ASSETS = Path(__file__).resolve().parents[1] / "assets/icons"
_ICONS = {}


class VectorIconEngine(QIconEngine):
    def __init__(self, name, color=None):
        super().__init__()
        self.name, self.color = name, color
        self._svg = (ASSETS / ("star.svg" if name == "star-filled" else name + ".svg")).read_bytes()
        self._renderers = {}

    def clone(self):
        return VectorIconEngine(self.name, self.color)

    def _renderer(self, mode, state):
        color = SLATE.get(self.color, self.color) if self.color else SLATE["ink"]
        if mode == QIcon.Disabled:
            color = SLATE["disabled"]
        elif not self.color and (state == QIcon.On or mode == QIcon.Active):
            color = SLATE["accent_hover"]
        if color not in self._renderers:
            svg = self._svg.replace(b"currentColor", color.encode()).replace(b'stroke-width="2"', b'stroke-width="1.6"')
            if self.name == "star-filled":
                svg = svg.replace(b'fill="none"', ('fill="' + color + '"').encode())
            self._renderers[color] = QSvgRenderer(QByteArray(svg))
        return self._renderers[color]

    def paint(self, painter, rect, mode, state):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        self._renderer(mode, state).render(painter, QRectF(rect))
        painter.restore()

    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, pixmap.rect(), mode, state)
        painter.end()
        return pixmap


def icon(name, color=None):
    key = (name, color)
    if key not in _ICONS:
        _ICONS[key] = QIcon(VectorIconEngine(name, color))
    return _ICONS[key]


NAV_ICONS = {"workflow": "flask-conical", "news": "newspaper", "trend": "trending-up", "papers": "book-open",
             "bench": "leaderboard", "ai": "message-square", "crew": "house",
             "saved": "bookmark", "settings": "settings-2"}
BUTTON_ICONS = {
    "Refresh": "refresh-cw", "Refresh Quota": "refresh-cw", "Search": "search", "Load papers": "download",
    "Run Labs": "play", "Stop": "square", "Stop here": "square", "Send": "play", "Copy": "copy",
    "Rename": "pencil", "Delete": "trash-2", "Save": "save", "New Chat": "plus", "Open Folder": "folder-open",
    "Locate…": "folder-open", "Results folder": "folder-open", "Open": "folder-open", "Resume": "play",
    "Export PDF": "download", "Export Report .md": "download", "Focus results": "panel-left-close",
    "Approve && continue": "check", "Scan for new models": "refresh-cw",
}
ALIASES = {"↻ Refresh": ("Refresh", "refresh-cw"), "+  New Chat": ("New Chat", "plus"),
           "→ Labs": ("Labs", "flask-conical"), "PDF ↗": ("PDF", "external-link"),
           "✕": ("", "x"), "⋯": ("", "ellipsis"), "★": ("", "star-filled"), "☆": ("", "star")}


def decorate_button(button):
    old = button.text()
    text, name = ALIASES.get(old, (old, BUTTON_ICONS.get(old)))
    if not name:
        return
    if text != old:
        button.setText(text)
    color = "primary" if button.objectName() == "primary" else None
    button.setIcon(icon(name, color))
    button.setIconSize(QSize(18, 18))
    if not button.accessibleName():
        meaning = {"x": "Clear", "ellipsis": "More options", "star": "Bookmark", "star-filled": "Remove bookmark"}
        button.setAccessibleName(button.toolTip() or text.replace("&&", "&") or meaning.get(name, name.replace("-", " ")))


def decorate_buttons(widget):
    for button in widget.findChildren(QPushButton):
        decorate_button(button)


class ClearButton(QPushButton):
    """Animate only the hover tint. Qt retains text, focus and input handling."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self._hover = None
        self._opacity = 0.0

    def _set_opacity(self, opacity):
        self._opacity = opacity
        self.update()

    def _highlight(self, target):
        from .loading_skeleton import use_animation
        if self._hover is not None:
            self._hover.stop()
        if self._opacity == target:
            return
        if not use_animation(self):
            self._set_opacity(target)
            return
        if self._hover is None:
            self._hover = QVariantAnimation(self)
            self._hover.setDuration(150)
            self._hover.setEasingCurve(QEasingCurve.OutCubic)
            self._hover.valueChanged.connect(self._set_opacity)
        self._hover.setStartValue(self._opacity)
        self._hover.setEndValue(target)
        self._hover.start()

    def enterEvent(self, event):
        super().enterEvent(event)
        self._highlight(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._highlight(0.0)

    def hideEvent(self, event):
        if self._hover is not None:
            self._hover.stop()
        self._opacity = 0.0
        super().hideEvent(event)

    def _is_dark(self):
        widget = self
        while widget is not None:
            if widget.property("jenniDark"):
                return True
            widget = widget.parentWidget()
        return False

    def _paint_highlight(self):
        if self._opacity and self.isEnabled() and not self.isChecked() and not self.isDown():
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(Qt.NoPen)
                if self._is_dark():
                    tint = QColor("#FFFFFF")
                    tint.setAlphaF(self._opacity * 0.07)
                else:
                    tint = QColor(SLATE["primary"])
                    tint.setAlphaF(self._opacity * (0.015 if self.objectName() == "nav" else 0.04))
                painter.setBrush(tint)
                painter.drawRoundedRect(self.rect(), 8, 8)

    def paintEvent(self, event):
        self._paint_highlight()
        super().paintEvent(event)


class IconView(QWidget):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setObjectName("iconView")
        self._name = name
        self._icon = icon(name, "nav_ink")
        self.setFixedSize(20, 20)

    def set_color(self, color):
        self._icon = icon(self._name, color)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        self._icon.paint(painter, self.rect())
