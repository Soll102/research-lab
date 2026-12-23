"""Offline branding and compatibility checks for the desktop Research Lab name."""
import os
from unittest.mock import patch

import pytest
import test_labs_ui as harness  # Sets offscreen mode and isolates test stores before imports.
from PySide6.QtWidgets import QLabel
from core import config, credentials, news_social, ui_main
from app import APP_ID, _apply_qt_identity


@pytest.fixture
def desktop():
    case = harness.LabsUiTests()
    case.setUp()
    app = harness.APP
    original = (app.applicationName(), app.organizationName(), app.applicationDisplayName())
    try:
        yield case, app
    finally:
        case.tearDown()
        app.setApplicationName(original[0])
        app.setOrganizationName(original[1])
        app.setApplicationDisplayName(original[2])


def test_fresh_install_creates_research_lab_data_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert config.data_dir() == tmp_path / "ResearchLab"
    assert config.data_dir().is_dir()


@pytest.mark.parametrize("legacy_name", ["AILabs", "NewsReports"])
@pytest.mark.parametrize("empty_new_folder", [False, True])
def test_rename_preserves_legacy_data_in_place(tmp_path, monkeypatch, legacy_name, empty_new_folder):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    legacy = tmp_path / legacy_name
    legacy.mkdir()
    original = b'{"quota":17,"history":["saved conversation"]}'
    (legacy / "store.json").write_bytes(original)
    if empty_new_folder:
        (tmp_path / "ResearchLab").mkdir()
    assert config.data_dir() == legacy
    assert (legacy / "store.json").read_bytes() == original
    assert not (tmp_path / "ResearchLab" / "store.json").exists()


def test_populated_new_namespace_takes_precedence_without_changing_legacy(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    for name in ("ResearchLab", "AILabs", "NewsReports"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "store.json").write_text(name, encoding="utf-8")
    assert config.data_dir() == tmp_path / "ResearchLab"
    for name in ("ResearchLab", "AILabs", "NewsReports"):
        assert (tmp_path / name / "store.json").read_text(encoding="utf-8") == name


def test_branding_updates_desktop_identity_and_reuses_existing_settings(desktop):
    case, qt = desktop
    _apply_qt_identity(qt)
    assert qt.applicationDisplayName() == "Research Lab"
    assert qt.applicationName() == qt.organizationName() == "Research Lab"
    assert APP_ID == "ResearchLab.Research"
    assert config.APP_NAME == "ResearchLab"
    assert config.LEGACY_APP_NAMES == ("AILabs", "NewsReports")
    assert credentials.WindowsCredentialStore._PREFIX == "AI_labs/"

    local = case.base / "test-local"
    legacy_store = local / "AILabs" / "store.json"
    legacy_store.parent.mkdir(parents=True)
    legacy_store.write_bytes(b'{"settings":{"example":"keep"}}')
    with patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
        assert config.data_dir() / "store.json" == legacy_store
    assert not (local / "ResearchLab").exists()
    assert legacy_store.read_bytes() == b'{"settings":{"example":"keep"}}'

    with (patch.object(ui_main.MainWindow, "_start_background_work"),
          patch.object(ui_main.MainWindow, "load_news"),
          patch.object(ui_main, "enable_dark_title_bar")):
        win = ui_main.MainWindow()
        case.windows.append(win)
        win.resize(1280, 850)
        win.show()
        qt.processEvents()
        assert win.windowTitle() == "Research Lab — OpenRouter Free"
        mark = win.sidebar.findChild(QLabel, "brand")
        assert mark.isVisible() and mark.text() == "Research Lab"
        win._set_page("settings")
        qt.processEvents()
        about = win.pages["settings"].findChild(QLabel, "settingsLead")
        assert about.isVisible() and "for Research Lab." in about.text()
        assert all("Research Lab" in note and "AI Labs" not in note
                   for note in news_social.PLATFORM_NOTICES.values())


@pytest.mark.filterwarnings("error::DeprecationWarning")
def test_pdf_font_override_preserves_code_and_inline_emphasis(desktop):
    from PySide6.QtGui import QTextDocument

    document = QTextDocument()
    document.setHtml('<p><i>Formatted prose</i></p><p style="font-family: Consolas">code</p>')
    ui_main._force_serif_font(document, "Times New Roman")
    prose = document.firstBlock().begin().fragment().charFormat()
    code = document.lastBlock().begin().fragment().charFormat()
    assert prose.fontFamilies() == ["Times New Roman"] and prose.fontItalic()
    assert code.fontFamilies() == ["Consolas"]


def test_pdf_creator_changes_without_branding_user_content(desktop, tmp_path):
    pytest.importorskip("PySide6.QtPdf")
    from PySide6.QtPdf import QPdfDocument
    case, qt = desktop
    _apply_qt_identity(qt)
    source = "# Example report\\n\\nA short offline report.\\n"
    path = tmp_path / "example.pdf"
    ui_main.report_to_pdf(source, str(path), api_key="")
    doc = QPdfDocument()
    try:
        assert doc.load(str(path)) == QPdfDocument.Error.None_
        assert doc.metaData(QPdfDocument.MetaDataField.Creator) == "Research Lab"
        assert doc.pageCount() >= 1
        text = doc.getAllText(0).text()
        assert "Example report" in text and "Research Lab" not in text
    finally:
        doc.close()


def test_generated_figure_software_metadata_uses_visible_brand(tmp_path):
    from PIL import Image
    from core.research_figures import render_plot
    from test_research_figures import fixture, recipe
    registry, approval = fixture()
    plot = tmp_path / "sample.png"
    record = render_plot(registry, approval, recipe(), plot)
    assert record["lineage_status"] == "verified_render"
    with Image.open(plot) as png:
        assert png.info["Software"] == "Research Lab fixed plot recipe 1"
