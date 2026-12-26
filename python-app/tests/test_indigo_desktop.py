"""Indigo desktop contracts, verified against actual Qt widgets and assets."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtGui import QFontDatabase, QFontInfo
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QPlainTextEdit

from core import ui_design as design

APP = QApplication.instance() or QApplication([])


def test_indigo_roles_render_with_three_distinct_local_faces():
    design.configure_typography(APP)
    APP.setStyleSheet(design.theme_stylesheet())
    for cls, name, family, target in (
        (QLabel, "deskTitle", "Montserrat", 375),
        (QLabel, "sectionhead", "Montserrat", 440),
        (QPushButton, "primary", "Inter", 465),
        (QPushButton, "nav", "Inter", 400),
        (QPlainTextEdit, "passage", "Open Sans", 365),
    ):
        widget = cls()
        widget.setObjectName(name)
        widget.ensurePolished()
        assert family in QFontDatabase.families()
        assert QFontInfo(widget.font()).family() == family
        assert int(widget.font().weight()) == target
        widget.deleteLater()


def test_indigo_has_no_graphite_or_brass_fallback():
    sheet = design.theme_stylesheet()
    assert design.SLATE["primary"] == "#614BCE"
    assert design.SLATE["sidebar"] == "#202134"
    assert design.SLATE["surface"] == "#FFFFFF"
    assert design.SLATE["canvas"] == "#F5F5F9"
    assert not any(value in sheet.upper() for value in ("#BFA274", "#D1B68B", "#A88C5F"))
