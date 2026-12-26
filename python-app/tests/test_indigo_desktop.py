"""Desktop theme contracts, verified against actual Qt widgets and assets."""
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


def test_clear_desktop_keeps_native_surfaces_opaque_and_navigation_readable():
    sheet = design.theme_stylesheet()
    assert design.SLATE["primary"] == "#26272D"
    assert design.SLATE["sidebar"] == "#F1F2F6"
    assert design.SLATE["surface"] == "#FFFFFF"
    assert design.SLATE["canvas"] == "#FBFBFC"
    assert design.SLATE["nav_ink"] != design.SLATE["accent_ink"]
    assert "QFrame#workflowPane" in sheet and "rgba(" in sheet
    assert not any(value in sheet.upper() for value in ("#BFA274", "#D1B68B", "#A88C5F"))


def test_preview_maps_repeated_passage_after_astral_character_to_source(tmp_path):
    from PySide6.QtGui import QTextCursor
    from core.research_studio_ui import ResearchStudioPanel

    text = "# Sensor 🔬\n\nSame words.\n\n## Results\n\nSame words.\n"
    (tmp_path / "draft.md").write_bytes(text.encode())
    panel = ResearchStudioPanel()
    panel.set_workspace(tmp_path)
    panel.open_report_history("draft.md", text)
    assert panel.w_versions.isHidden()
    assert panel.w_preview.toPlainText().startswith("Sensor 🔬")
    cursor = panel.w_preview.textCursor()
    cursor.movePosition(QTextCursor.End)
    cursor.movePosition(QTextCursor.PreviousBlock)
    cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
    panel.w_preview.setTextCursor(cursor)
    start = text.rindex("Same words.")
    assert panel._span == (start, start + len("Same words."))
    panel.w_proposed_text.setPlainText("Second passage.")
    panel.btn_w_compare.click()
    panel.btn_w_accept.click()
    assert panel.w_reader.toPlainText() == text[:start] + "Second passage.\n"
    panel.btn_w_history.click()
    panel.w_versions.setCurrentRow(1)
    assert panel.w_preview.toPlainText().count("Same words.") == 2
    assert not panel.btn_w_compare.isEnabled()
    panel.set_workspace(None)
    assert not panel.w_preview.toPlainText()
    panel.deleteLater()


def test_measurement_location_uses_cell_names_instead_of_mapping_repr():
    from core.study_ui import measurement_location

    spot = {"row": 8, "columns": {"value": {"index": 3, "name": "Output"}, "unit": {"name": "Unit"}}}
    assert measurement_location(spot) == "Row 8 · Output, Unit"
    assert measurement_location({"page": 7, "line": 2}) == "Page 7 · Line 2"
