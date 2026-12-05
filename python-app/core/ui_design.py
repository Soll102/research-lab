"""Shared native UI colors and locally bundled IBM Plex typography."""
from pathlib import Path
import os
import re
import sys

FONT_BODY = "IBM Plex Sans"
FONT_MONO = "IBM Plex Mono"
_FONT_IDS = None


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
    app.setFont(font)
    return font.family()

SLATE = {
    "canvas": "#0F1013", "surface": "#16181C", "raised": "#2E3138",
    "rule": "#26282E", "ink": "#E8EAED", "strong": "#F2F4F8",
    "muted": "#A6ACB8", "disabled": "#606572", "accent": "#B7BDC6",
    "accent_hover": "#D3D7DD", "accent_ink": "#17191C", "error": "#DBADAD",
    "success": "#82B58E", "working": "#88AFC9", "warning": "#D0AC75",
    "sidebar": "#0B0C0E", "well": "#111216", "selected": "#1E2025",
    "hover_rule": "#4A4E58", "secondary": "#BBC0C8", "primary": "#D6D9DE",
    "primary_hover": "#E6E8EC", "chart_input": "#929BA7", "chart_output": "#D9DDE3",
}

_DARK = dict(SLATE)
_LIGHT = {
    "canvas": "#FFFFFF", "surface": "#FFFFFF", "raised": "#F1F4F7",
    "rule": "#DCE2E8", "ink": "#344255", "strong": "#202D3B",
    "muted": "#657487", "disabled": "#96A1AD", "accent": "#315F7A",
    "accent_hover": "#264B63", "accent_ink": "#FFFFFF", "error": "#A34444",
    "success": "#247248", "working": "#315F7A", "warning": "#8A6130",
    "sidebar": "#F8FAFC", "well": "#F5F7FA", "selected": "#EAF0F5",
    "hover_rule": "#98A6B4", "secondary": "#48586A", "primary": "#284E68",
    "primary_hover": "#1F4058", "chart_input": "#8496A8", "chart_output": "#385570",
}
# Canonical QSS literals are mapped once to semantic roles for either theme.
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


def set_theme(dark: bool) -> None:
    SLATE.clear()
    SLATE.update(_DARK if dark else _LIGHT)
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is not None:
        palette = app.palette()
        for role, token in ((QPalette.Window, "canvas"), (QPalette.WindowText, "ink"),
                            (QPalette.Base, "surface"), (QPalette.Text, "ink"),
                            (QPalette.Button, "surface"), (QPalette.ButtonText, "ink"),
                            (QPalette.Highlight, "raised"), (QPalette.HighlightedText, "strong"),
                            (QPalette.Link, "ink"), (QPalette.LinkVisited, "muted"),
                            (QPalette.PlaceholderText, "muted"),
                            (QPalette.ToolTipBase, "surface"), (QPalette.ToolTipText, "ink")):
            palette.setColor(role, QColor(SLATE[token]))
        app.setPalette(palette)


def _compile_stylesheet(text: str) -> str:
    tokens = {**SLATE, "font_body": FONT_BODY, "font_mono": FONT_MONO}
    def replace(match):
        value = match.group(0)
        return tokens[value[1:-1]] if value.startswith("@") else SLATE[_QSS_COLOR_ROLES[value.upper()]]
    pattern = "@[a-z_]+@|" + "|".join(_QSS_COLOR_ROLES)
    return re.sub(pattern, replace, text, flags=re.IGNORECASE)


def theme_stylesheet(dark: bool | None = None) -> str:
    if dark is None:
        from . import storage
        dark = storage.get_setting("theme", "light") == "dark"
    set_theme(dark)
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
    border: 1px solid {SLATE['rule']}; border-radius: 8px;
    padding: 12px; font-size: 15px; font-weight: 400;
    selection-background-color: {SLATE['accent']}; selection-color: {SLATE['accent_ink']};
}}
QTextEdit#labsQuestion:focus {{ border-color: {SLATE['accent']}; }}
QTextEdit#labsQuestion:disabled {{ color: {SLATE['disabled']}; }}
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
QPushButton#benchRefresh:focus {{ border: 1px solid {SLATE['accent']}; }}
QPushButton#benchRefresh:pressed {{ background: {SLATE['raised']}; }}
QPushButton#benchRefresh:disabled {{ color: {SLATE['disabled']}; border-color: {SLATE['rule']}; }}
QPushButton#benchSettings {{ background: {SLATE['surface']}; color: {SLATE['ink']}; border: 1px solid {SLATE['rule']}; padding: 8px 16px; }}
QPushButton#benchSettings:hover, QPushButton#benchSettings:focus {{ border-color: {SLATE['accent']}; }}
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
