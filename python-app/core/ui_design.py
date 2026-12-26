"""Shared native UI colors and locally bundled IBM Plex typography."""
from pathlib import Path
import os
import re
import sys

FONT_BODY = "IBM Plex Sans"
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
                     for name in ("IBMPlexSans-Regular.ttf", "IBMPlexSans-Medium.ttf",
                                  "IBMPlexSans-SemiBold.ttf", "IBMPlexSans-Bold.ttf",
                                  "IBMPlexSans-Italic.ttf", "IBMPlexMono-Regular.ttf")]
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

_GRAPHITE = {
    # Matte Graphite Studio (Design 03): low-glare obsidian/graphite surfaces,
    # muted brushed brass accent, desaturated status inks, and green-on-black charts.
    "canvas": "#111214", "surface": "#16181B", "raised": "#25292F",
    "rule": "#282B32", "ink": "#E6E8EC", "strong": "#F1F3F6",
    "muted": "#929AA7", "disabled": "#838A96", "accent": "#BFA274",
    "accent_hover": "#D1B68B", "accent_ink": "#14120E", "error": "#C78A89",
    "success": "#5E9677", "working": "#BFA274", "warning": "#9E825E",
    "sidebar": "#16181B", "well": "#0B0C0E", "selected": "#1D2024",
    "hover_fill": "#1D2024", "disabled_bg": "#131417", "control_rule": "#697381",
    "hover_rule": "#86909F", "focus": "#BFA274", "primary_focus": "#433720",
    "secondary": "#A2A8B4", "primary": "#BFA274", "primary_hover": "#D1B68B",
    "primary_pressed": "#A88C5F", "chart_input": "#555C69", "chart_output": "#3EB46E",
    "chart_bg": "#0B0C0E", "chart_grid": "#1A1D22", "chart_line": "#3EB46E",
    "chart_baseline": "#555C69",
}
# Labs widgets can be built before Qt loads the application stylesheet.
SLATE = dict(_GRAPHITE)

# Canonical QSS literals are mapped once to semantic roles.
# A single substitution avoids replacing a light value a second time when it
# happens to match another dark token.
_QSS_COLOR_ROLES = {
    "#0F1013": "canvas", "#16181C": "surface", "#2E3138": "raised",
    "#26282E": "rule", "#E8EAED": "ink", "#F2F4F8": "strong",
    "#A6ACB8": "muted", "#606572": "disabled", "#9B8A6E": "accent",
    "#B0A184": "accent_hover", "#111214": "accent_ink", "#F09595": "error",
    "#0B0C0E": "sidebar", "#1E2025": "selected", "#3A3D45": "hover_rule",
    "#4A4E58": "disabled", "#C7CEDA": "secondary", "#DCE7F5": "strong",
    "#111216": "well", "#1B1D22": "selected", "#8B909A": "muted",
    "#D6D1C7": "primary", "#17191C": "accent_ink", "#E2DDD3": "primary_hover",
}


def set_theme(dark: bool = True) -> None:
    SLATE.clear()
    SLATE.update(_GRAPHITE)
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
                            (QPalette.Link, "ink"), (QPalette.LinkVisited, "muted"),
                            (QPalette.PlaceholderText, "muted"),
                            (QPalette.ToolTipBase, "surface"), (QPalette.ToolTipText, "ink")):
            palette.setColor(role, QColor(SLATE[token]))
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText,
                     QPalette.PlaceholderText):
            palette.setColor(QPalette.Disabled, role, QColor(SLATE["disabled"]))
        palette.setColor(QPalette.Disabled, QPalette.Button, QColor(SLATE["disabled_bg"]))
        app.setPalette(palette)


def _compile_stylesheet(text: str) -> str:
    # Reuse the existing Lucide check asset, bundled with the other app icons.
    check_asset = (Path(__file__).resolve().parents[1] / "assets" / "icons" / "check.svg").as_posix()
    tokens = {**SLATE, "font_body": FONT_BODY, "font_mono": FONT_MONO, "check_asset": check_asset}
    def replace(match):
        value = match.group(0)
        return tokens[value[1:-1]] if value.startswith("@") else SLATE[_QSS_COLOR_ROLES[value.upper()]]
    pattern = "@[a-z_]+@|" + "|".join(_QSS_COLOR_ROLES)
    return re.sub(pattern, replace, text, flags=re.IGNORECASE)


def theme_stylesheet(dark: bool | None = None) -> str:
    # Matte Graphite Studio (Design 03) is the active desktop appearance.
    set_theme(True)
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
QLabel#benchHeading {{ color: {SLATE['strong']}; background: transparent; font-size: 22px; font-weight: 700; }}
QLabel#benchCount {{ color: {SLATE['strong']}; background: transparent; font-size: 13px; }}
QLabel#benchCaption, QLabel#benchStatus {{ color: {SLATE['muted']}; background: transparent; font-size: 13px; font-weight: 400; }}
QLabel#benchStatus[state="error"] {{ color: {SLATE['error']}; }}
QLabel#benchEmptyTitle {{ color: {SLATE['strong']}; background: transparent; font-size: 18px; font-weight: 600; }}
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
    border: 0; border-bottom: 1px solid {SLATE['rule']}; padding: 12px 8px; font-size: 13px; font-weight: 600;
}}
QComboBox QAbstractItemView {{
    background: {SLATE['surface']}; color: {SLATE['ink']};
    selection-background-color: {SLATE['raised']}; border: 1px solid {SLATE['rule']};
}}
"""
    return style
