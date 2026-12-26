"""Shared native UI colors and locally bundled Indigo typography."""
from pathlib import Path
import os
import re
import sys

FONT_BODY = "Inter"
FONT_TITLE = "Montserrat"
FONT_READING = "Open Sans"
FONT_MONO = "IBM Plex Mono"
_FONT_IDS = None


def configure_labs_tool_scroll(scroll, body, name):
    """Keep a short Tools viewport from squeezing form controls to zero height."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFrame, QLayout, QSizePolicy
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    scroll.setMinimumSize(0, 0)
    scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
    scroll.setAccessibleName(name)
    body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    layout = body.layout()
    if layout is not None:
        if hasattr(layout, "setSizeConstraints"):
            # Qt 6.10+: protect vertical content while allowing wraps at the pane width.
            layout.setSizeConstraints(QLayout.SetNoConstraint, QLayout.SetMinimumSize)
        else:
            layout.setSizeConstraint(QLayout.SetMinimumSize)
    scroll.setWidget(body)


def action_row(layout, *actions):
    """Show full labels where they fit and retain them for screen readers."""
    from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget

    class ActionRow(QWidget):
        def __init__(self):
            super().__init__()
            self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            row = QHBoxLayout(self)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            self.labels = []
            for button, short in actions:
                title = button.text()
                button.setAccessibleName(title)
                if not button.toolTip():
                    button.setToolTip(title)
                self.labels.append((button, title, short))
                row.addWidget(button)
            row.addStretch()

        def resizeEvent(self, event):
            super().resizeEvent(event)
            needed = self.layout().spacing() * (len(self.labels) - 1)
            for button, title, _ in self.labels:
                width = button.fontMetrics().horizontalAdvance
                needed += button.sizeHint().width() + width(title) - width(button.text())
            for button, title, short in self.labels:
                button.setText(title if needed <= self.width() else short)

    layout.addWidget(ActionRow())


def _install_button_focus(app):
    """Keep keyboard focus visible without painting a focus ring on clicks."""
    from PySide6.QtCore import QObject, QEvent, Qt
    from PySide6.QtWidgets import QPushButton, QToolButton
    if hasattr(app, "_labs_focus"):
        return

    class ButtonFocus(QObject):
        def watch(self, widget):
            # Qt announces the new focus object before delivering FocusIn.
            if isinstance(widget, (QPushButton, QToolButton)):
                widget.installEventFilter(self)

        def eventFilter(self, widget, event):
            kind = event.type()
            if kind not in (QEvent.FocusIn, QEvent.MouseButtonPress, QEvent.KeyPress):
                return False
            if kind == QEvent.FocusIn:
                if event.reason() in (Qt.PopupFocusReason, Qt.ActiveWindowFocusReason):
                    return False
                keyboard = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
            else:
                keyboard = kind == QEvent.KeyPress
            if bool(widget.property("keyboardFocus")) != keyboard:
                widget.setProperty("keyboardFocus", keyboard)
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.update()
            return False

    app._labs_focus = ButtonFocus(app)
    app.focusObjectChanged.connect(app._labs_focus.watch)
    app._labs_focus.watch(app.focusObject())


def configure_font_rendering():
    """Select Qt's smooth outline rasterizer before creating QApplication."""
    if sys.platform == "win32":
        # Native Windows rendering adds colored, stepped edges to the bundled
        # small UI glyphs. Qt ships FreeType in its Windows platform plugin.
        # Keep explicit platform overrides (including offscreen tests) intact.
        os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=freetype")


def configure_typography(app):
    """Load a bundled, application-local font; no system font installation."""
    global _FONT_IDS
    from PySide6.QtGui import QFont, QFontDatabase
    if _FONT_IDS is None:
        base = Path(__file__).resolve().parents[1] / "assets/fonts"
        _FONT_IDS = [QFontDatabase.addApplicationFont(str(base / name))
                     for name in ("Inter.ttf", "Montserrat.ttf", "OpenSans.ttf", "IBMPlexMono-Regular.ttf")]
    families = QFontDatabase.applicationFontFamilies(_FONT_IDS[0]) if _FONT_IDS[0] >= 0 else []
    font = QFont(families[0] if families else "Segoe UI", 10)
    font.setPointSizeF(10.5)
    font.setWeight(QFont.Normal)
    font.setStyleStrategy(QFont.PreferAntialias | QFont.NoSubpixelAntialias)
    # Keep vertical stems crisp without snapping small curves horizontally
    # to the pixel grid (full hinting uses harsher GDI metrics on Windows).
    font.setHintingPreference(QFont.PreferVerticalHinting)
    _install_button_focus(app)
    app.setFont(font)
    return font.family()

# Only navigation lives on a dark background. All semantic roles for content
# (including graphs, tables and dialogs) use the light document surface.
_INDIGO = {
    "canvas": "#FFFFFF", "surface": "#FFFFFF", "raised": "#E6E5F2",
    "rule": "#DCDDE8", "ink": "#18344E", "strong": "#102D49",
    "muted": "#55576F", "disabled": "#62657A", "accent": "#006ABD",
    "accent_hover": "#004982", "accent_ink": "#FFFFFF", "error": "#A72A43",
    "success": "#11654F", "working": "#006ABD", "warning": "#974019",
    "sidebar": "#005BA7", "nav_ink": "#FFFFFF", "nav_active": "#004982",
    "nav_hover": "#006ABD", "nav_focus": "#FFFFFF", "nav_muted": "#E0F3FF",
    "well": "#F2F8FE", "selected": "#E4F3FF", "hover_fill": "#EBF5FF",
    "disabled_bg": "#EEEEF4", "control_rule": "#7A7D94", "hover_rule": "#746C9B",
    "focus": "#006ABD", "primary_focus": "#F5F2FF", "secondary": "#474A62",
    "primary": "#006ABD", "primary_hover": "#005BA7", "primary_pressed": "#004982",
    "chart_input": "#63718B", "chart_output": "#147969", "chart_bg": "#FFFFFF",
    "chart_grid": "#E3E3ED", "chart_line": "#006ABD", "chart_baseline": "#878CA1",
}
SLATE = dict(_INDIGO)


def set_theme(dark: bool = True) -> None:
    SLATE.clear()
    SLATE.update(_INDIGO)
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is not None:
        palette = app.palette()
        for role, token in ((QPalette.Window, "canvas"), (QPalette.WindowText, "ink"),
                            (QPalette.Base, "surface"), (QPalette.AlternateBase, "selected"),
                            (QPalette.Text, "ink"),
                            (QPalette.Button, "surface"), (QPalette.ButtonText, "ink"),
                            (QPalette.Highlight, "raised"), (QPalette.HighlightedText, "strong"),
                            (QPalette.Link, "accent"), (QPalette.LinkVisited, "muted"),
                            (QPalette.PlaceholderText, "muted"),
                            (QPalette.ToolTipBase, "surface"), (QPalette.ToolTipText, "ink")):
            palette.setColor(role, QColor(SLATE[token]))
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText,
                     QPalette.PlaceholderText):
            palette.setColor(QPalette.Disabled, role, QColor(SLATE["disabled"]))
        palette.setColor(QPalette.Disabled, QPalette.Button, QColor(SLATE["disabled_bg"]))
        app.setPalette(palette)


def _compile_stylesheet(text: str) -> str:
    check_asset = (Path(__file__).resolve().parents[1] / "assets/icons/check-inverse.svg").as_posix()
    tokens = {**SLATE, "font_body": FONT_BODY, "font_title": FONT_TITLE,
              "font_reading": FONT_READING, "font_mono": FONT_MONO, "check_asset": check_asset}
    return re.sub(r"@([a-z_]+)@", lambda match: tokens[match[1]], text)


def theme_stylesheet(dark: bool | None = None) -> str:
    # The legacy theme preference does not change the approved desktop design.
    set_theme(False)
    qss = (Path(__file__).with_name("theme.qss")).read_text(encoding="utf-8")
    return _compile_stylesheet(qss)

def labs_tabs_stylesheet() -> str:
    return f"""
QTabWidget::pane {{ border: 0; background: {SLATE['canvas']}; }}
QTabBar {{ background: {SLATE['canvas']}; border: 0; }}
"""

def question_stylesheet() -> str:
    return f"""
QTextEdit#labsQuestion {{
    background: {SLATE['surface']}; color: {SLATE['ink']};
    border: 1px solid {SLATE['control_rule']}; border-radius: 8px;
    padding: 12px; font-size: 15px; font-weight: 400;
    selection-background-color: {SLATE['accent']}; selection-color: {SLATE['accent_ink']};
    placeholder-text-color: {SLATE['muted']};
}}
QTextEdit#labsQuestion:focus {{ border-color: {SLATE['focus']}; }}
QTextEdit#labsQuestion:disabled {{ color: {SLATE['disabled']}; background: {SLATE['disabled_bg']}; }}
"""

def benchmark_stylesheet() -> str:
    style = f"""
QWidget#benchmarksPage {{ background: {SLATE['canvas']}; }}
QLabel#benchHeading {{ color: {SLATE['strong']}; background: transparent; font-size: 22px; font-family: "{FONT_TITLE}"; font-weight: 440; }}
QLabel#benchCount {{ color: {SLATE['strong']}; background: transparent; font-size: 13px; }}
QLabel#benchCaption, QLabel#benchStatus {{ color: {SLATE['muted']}; background: transparent; font-size: 13px; font-weight: 400; }}
QLabel#benchStatus[state="error"] {{ color: {SLATE['error']}; }}
QLabel#benchEmptyTitle {{ color: {SLATE['strong']}; background: transparent; font-size: 18px; font-weight: 465; }}
QLineEdit#benchSearch, QComboBox#benchFilter {{
    background: {SLATE['surface']}; color: {SLATE['ink']}; border: 1px solid {SLATE['rule']};
    border-radius: 8px; padding: 8px 12px; min-height: 20px;
}}
QLineEdit#benchSearch:focus, QComboBox#benchFilter:focus {{ border-color: {SLATE['accent']}; }}
QLineEdit#benchSearch:disabled, QComboBox#benchFilter:disabled {{ color: {SLATE['disabled']}; }}
QPushButton#benchRefresh {{
    background: {SLATE['surface']}; color: {SLATE['ink']}; border: 1px solid {SLATE['rule']};
    border-radius: 8px; padding: 8px 16px; min-height: 20px;
}}
QPushButton#benchRefresh:hover {{ border-color: {SLATE['accent_hover']}; }}
QPushButton#benchRefresh[keyboardFocus="true"]:focus {{ border: 1px solid {SLATE['accent']}; }}
QPushButton#benchRefresh:pressed {{ background: {SLATE['raised']}; }}
QPushButton#benchRefresh:disabled {{ color: {SLATE['disabled']}; border-color: {SLATE['rule']}; }}
QPushButton#benchSettings {{ background: {SLATE['surface']}; color: {SLATE['ink']}; border: 1px solid {SLATE['rule']}; padding: 8px 16px; }}
QPushButton#benchSettings:hover, QPushButton#benchSettings[keyboardFocus="true"]:focus {{ border-color: {SLATE['accent']}; }}
QPushButton#benchSettings:pressed {{ background: {SLATE['raised']}; }}
QPushButton#benchSettings:disabled {{ color: {SLATE['disabled']}; }}
QTableView#benchTable {{
    background: {SLATE['canvas']}; alternate-background-color: {SLATE['surface']};
    color: {SLATE['ink']}; border: 1px solid {SLATE['rule']}; border-radius: 8px;
    gridline-color: {SLATE['rule']}; selection-background-color: {SLATE['raised']};
    selection-color: {SLATE['strong']}; font-size: 14px; font-weight: 400;
}}
QTableView#benchTable:focus {{ border-color: {SLATE['accent']}; }}
QTableView#benchTable::item {{ border: 0; padding: 8px; }}
QTableView#benchTable::item:hover {{ background: {SLATE['surface']}; }}
QHeaderView {{ background: {SLATE['surface']}; }}
QHeaderView::section {{
    background: {SLATE['surface']}; color: {SLATE['muted']};
    border: 0; border-bottom: 1px solid {SLATE['rule']}; padding: 12px 8px; font-size: 13px; font-weight: 465;
}}
QComboBox QAbstractItemView {{
    background: {SLATE['surface']}; color: {SLATE['ink']};
    selection-background-color: {SLATE['raised']}; border: 1px solid {SLATE['rule']};
}}
"""
    return style
