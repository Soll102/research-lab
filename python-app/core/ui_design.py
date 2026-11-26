"""Scoped native UI rules using the app's existing Slate design tokens.

Hallmark: modern-minimal, native workbench; no animation or decorative chrome.
Pre-emit critique: Philosophy 4, Hierarchy 5, Execution 4, Specificity 5,
Restraint 5, Variety 4. Native QSS uses generated literals instead of CSS vars.
"""
from pathlib import Path
import os
import sys

FONT_BODY = "Lato"
_FONT_IDS = None


def configure_font_rendering():
    """Select Qt's smooth outline rasterizer before creating QApplication."""
    if sys.platform == "win32":
        # Native Windows rendering adds colored, stepped edges to the bundled
        # small Lato glyphs. Qt ships FreeType in its Windows platform plugin.
        # Keep explicit platform overrides (including offscreen tests) intact.
        os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=freetype")


def configure_typography(app):
    """Load a bundled, application-local font; no system font installation."""
    global _FONT_IDS
    from PySide6.QtGui import QFont, QFontDatabase
    if _FONT_IDS is None:
        base = Path(__file__).resolve().parents[1] / "assets/fonts"
        _FONT_IDS = [QFontDatabase.addApplicationFont(str(base / name))
                     for name in ("Lato-Regular.ttf", "Lato-Semibold.ttf", "Lato-Bold.ttf")]
    families = QFontDatabase.applicationFontFamilies(_FONT_IDS[0]) if _FONT_IDS[0] >= 0 else []
    font = QFont(families[0] if families else "Bahnschrift", 10)
    font.setPointSizeF(10.5)
    font.setWeight(QFont.DemiBold)
    font.setStyleStrategy(QFont.PreferAntialias | QFont.NoSubpixelAntialias)
    # Keep vertical stems crisp without snapping small Lato curves horizontally
    # to the pixel grid (full hinting uses harsher GDI metrics on Windows).
    font.setHintingPreference(QFont.PreferVerticalHinting)
    app.setFont(font)
    return font.family()

SLATE = {
    "canvas": "#0F1013", "surface": "#16181C", "raised": "#2E3138",
    "rule": "#26282E", "ink": "#E8EAED", "strong": "#F2F4F8",
    "muted": "#A6ACB8", "disabled": "#606572", "accent": "#378ADD",
    "accent_hover": "#55A0E6", "accent_ink": "#07131F", "error": "#F09595",
}

_DARK = dict(SLATE)
_LIGHT = {
    "canvas": "#F5F6F8", "surface": "#FFFFFF", "raised": "#EEF1F4",
    "rule": "#DDE2E7", "ink": "#34414D", "strong": "#1D2935",
    "muted": "#667380", "disabled": "#929BA4", "accent": "#286FC1",
    "accent_hover": "#1F5EA8", "accent_ink": "#FFFFFF", "error": "#B74242",
}
_EXTRA_LIGHT = {
    "#0B0C0E": "#FFFFFF", "#1E2025": "#E7EAEE", "#3A3D45": "#CCD2D9",
    "#4A4E58": "#AFB7C0", "#C7CEDA": "#394754", "#DCE7F5": "#263D55",
    "#8A3A3A": "#B84F4F", "#A64A4A": "#A83C3C", "#FFE8E8": "#FFFFFF",
}


def set_theme(dark: bool) -> None:
    SLATE.clear()
    SLATE.update(_DARK if dark else _LIGHT)


def _light_replace(text: str) -> str:
    replacements = {**_EXTRA_LIGHT, **{v: _LIGHT[k] for k, v in _DARK.items()}}
    for old in sorted(replacements, key=len, reverse=True):
        text = text.replace(old, replacements[old])
    return text


def theme_stylesheet(dark: bool | None = None) -> str:
    if dark is None:
        from . import storage
        dark = storage.get_setting("theme", "dark") != "light"
    set_theme(dark)
    qss = (Path(__file__).with_name("theme.qss")).read_text(encoding="utf-8")
    return qss if dark else _light_replace(qss)

LABS_TABS_STYLE = f"""
QTabWidget::pane {{ border: 0; background: {SLATE['canvas']}; }}
QTabBar {{ background: {SLATE['canvas']}; border: 0; }}
"""


def labs_tabs_stylesheet() -> str:
    return f"""
QTabWidget::pane {{ border: 0; background: {SLATE['canvas']}; }}
QTabBar {{ background: {SLATE['canvas']}; border: 0; }}
"""

QUESTION_STYLE = f"""
QTextEdit#labsQuestion {{
    background: {SLATE['surface']}; color: {SLATE['ink']};
    border: 1px solid {SLATE['rule']}; border-radius: 8px;
    padding: 12px; font-size: 15px; font-weight: 600;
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
    selection-color: {SLATE['strong']}; font-size: 14px; font-weight: 600;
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


BENCH_STYLE = benchmark_stylesheet()
