"""Offline interaction contracts for the discovery concept implementation."""
import os
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget
from core import storage, ui_main
from core.discovery_ui import DiscoveryWorkspace, display_count
from core.ui_design import configure_typography, theme_stylesheet

APP = QApplication.instance() or QApplication([])
configure_typography(APP)


class DiscoveryWindow(ui_main.MainWindow):
    def __init__(self):
        # Build real discovery pages without feed workers or a research workspace.
        QMainWindow.__init__(self)
        self.news, self.repos, self.papers = [], [], []
        self.sel_news, self.sel_repos, self.sel_papers = set(), set(), set()
        self.bookmarks = set()
        self._paper_chk, self._repo_chk = {}, {}
        self.hn_kind, self.trange, self.trend_query = "top", "daily", ""
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.pages = {"news": self._build_news_page(), "trend": self._build_trend_page(),
                      "papers": self._build_papers_page(), "saved": self._build_saved_page()}
        for page in self.pages.values():
            self.stack.addWidget(page)
        self.resize(1220, 816)

    def _set_page(self, key):
        self.stack.setCurrentWidget(self.pages[key])

    def showEvent(self, event):
        QMainWindow.showEvent(self, event)

    def closeEvent(self, event):
        QMainWindow.closeEvent(self, event)

    def load_papers(self, force):
        self.last_paper_source = self.cbo_psource.currentText()


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    APP.setStyleSheet(theme_stylesheet(True))
    window = DiscoveryWindow()
    window.show()
    settle()
    yield window
    window.close()
    window.deleteLater()
    settle()
    APP.setStyleSheet(theme_stylesheet(True))


def settle():
    for _ in range(4):
        APP.processEvents()


def stories(count=3):
    return [{"id": f"n{i}", "title": f"Research story {i} <methods>",
             "source": "HackerNews" if i % 2 == 0 else "Dev.to",
             "desc": f"Publisher description {i}", "published": "2026-11-28T08:00:00",
             "url": f"https://example.org/story/{i}", "author": "Researcher"}
            for i in range(count)]


def papers(count=3):
    return [{"id": f"p{i}", "title": f"Attention methods {i}", "source": "arXiv",
             "authors": ["A. Researcher", "B. Scientist"], "venue": "Research venue",
             "published": "2026-01-01", "abstract": f"Abstract with evidence {i}.",
             "url": f"https://example.org/paper/{i}",
             "pdf_url": f"https://example.org/paper/{i}.pdf" if i % 2 == 0 else ""}
            for i in range(count)]


def repositories(count=3):
    return [{"id": f"r{i}", "full_name": f"research/project-{i}", "desc": "Useful repository",
             "lang": "Python", "stars": "1,234", "forks": 12,
             "stars_period": None if i == 0 else i - 1,
             "url": f"https://github.com/research/project-{i}"} for i in range(count)]


def test_reading_a_story_does_not_select_ai_context(win):
    win.news = stories()
    win._render_news()
    row = win._news_rows["n1"]
    QTest.mouseClick(row, Qt.LeftButton)
    assert win.news_inspector.item["id"] == "n1"
    assert win.sel_news == set()
    assert win.news_inspector.title.text() == "Research story 1 <methods>"
    assert win.news_inspector.title.textFormat() == Qt.PlainText
    row.setFocus()
    QTest.keyClick(row, Qt.Key_Space)
    assert win.sel_news == {"n1"}
    assert win.news_inspector.use_in_ai.isChecked()


def test_news_source_picker_and_rail_share_one_filter(win):
    win.news = stories()
    win._render_news()
    win.news_sources.buttons[2].click()
    assert win.cbo_source.currentText() == "Dev.to"
    assert list(win._news_rows) == ["n1"]
    assert win.news_inspector.item["id"] == "n1"
    win.news_sources.buttons[2].click()
    assert win.news_sources.buttons[2].isChecked()
    win.cbo_source.setCurrentIndex(0)
    assert win.news_sources.buttons[0].isChecked()
    assert len(win._news_rows) == 3


def test_filtering_to_empty_clears_stale_reader_actions(win):
    win.news = stories()
    win._render_news()
    win.txt_search.setText("no matching title")
    win._search_timer.stop()
    win._render_news()
    assert win.news_inspector.item is None
    assert not win.news_inspector.open_button.isEnabled()
    assert not win.news_inspector.save_button.isEnabled()
    assert win._news_rows == {}


def test_saved_story_view_updates_in_place_and_keeps_ai_selection(win):
    win.news = stories()
    win._render_news()
    win._toggle_news("n0")
    win.news_inspector.save_button.click()
    assert storage.get_bookmarks() == ["n0"]
    win.btn_saved_stories.click()
    assert list(win._news_rows) == ["n0"]
    win.news_inspector.save_button.click()
    assert win._news_rows == {}
    assert win.sel_news == {"n0"}
    assert not win.news_inspector.save_button.isEnabled()


def test_paper_inspector_uses_current_metadata_and_pdf_link(win, monkeypatch):
    opened = []
    monkeypatch.setattr(ui_main.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    win.papers = papers()
    win._render_papers()
    win._inspect_paper("p0")
    assert win.paper_inspector.field_values["Venue"].text() == "Research venue"
    assert win.paper_inspector.field_values["Year"].text() == "2026"
    assert win.paper_inspector.field_values["DOI"].text() == "—"
    win.paper_inspector.open_button.click()
    assert opened == ["https://example.org/paper/0.pdf"]
    win._inspect_paper("p1")
    assert win.paper_inspector.open_button.text() == "Open paper"
    win.paper_inspector.open_button.click()
    assert opened[-1] == "https://example.org/paper/1"
    assert win.sel_papers == set()


def test_paper_selection_keeps_rows_reader_and_scroll_position(win):
    win._set_page("papers")
    win.papers = papers(40)
    win._render_papers()
    win._inspect_paper("p10")
    settle()
    bar = win.papers_scroll.verticalScrollBar()
    assert bar.maximum() > 100
    bar.setValue(bar.maximum() // 2)
    before, row = bar.value(), win._paper_rows["p10"]
    win.paper_inspector.use_in_ai.click()
    settle()
    assert win._paper_rows["p10"] is row
    assert win._paper_chk["p10"].isChecked()
    assert win.paper_inspector.item["id"] == "p10"
    assert bar.value() == before


@pytest.mark.parametrize("value,expected", [(None, "—"), ("unknown", "—"),
                                          (0, "0"), ("1,234", "1,234"), (-1, "—")])
def test_missing_counts_are_not_invented(value, expected):
    assert display_count(value) == expected


def test_repository_table_selection_actions_and_bookmark(win):
    win.repos = repositories(30)
    win._render_trending()
    assert win.repo_table.item(0, 4).text() == "—"
    assert win.repo_table.item(1, 4).text() == "0"
    win.repo_table.setCurrentCell(2, 1)
    assert win._focused_repo["id"] == "r2"
    assert win.sel_repos == set()
    win._repo_chk["r2"].click()
    assert win.sel_repos == {"r2"}
    win.btn_repo_save.click()
    assert "r2" in storage.get_bookmarks()
    assert win.btn_repo_save.text() == "Saved repo"
    assert win.saved_layout.count() == 1


def test_repo_error_clears_stale_actions_and_next_result_recovers(win):
    win.repos = repositories()
    win._render_trending()
    win._trend_error("Offline")
    assert win.repo_table.rowCount() == 0
    assert "Offline" in win.trend_state.text()
    assert not win.btn_repo_open.isEnabled()
    win.repos = repositories()
    win._render_trending()
    assert win.repo_table.rowCount() == 3
    assert not win.trend_state.property("error")


def test_legacy_missing_period_stars_remain_unknown(win):
    win.repos = [dict(repositories(1)[0], stars_period=0, period="")]
    win._render_trending()
    assert win.repo_table.item(0, 4).text() == "—"


def test_repository_checkboxes_fit_and_selection_preserves_scroll(win):
    from PySide6.QtWidgets import QStyle, QStyleOptionButton
    win._set_page("trend")
    win.repos = repositories(40)
    win._render_trending()
    settle()
    checkbox = win._repo_chk["r10"]
    option = QStyleOptionButton()
    option.initFrom(checkbox)
    indicator = checkbox.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, checkbox)
    assert checkbox.rect().contains(indicator)
    bar = win.repo_table.verticalScrollBar()
    assert bar.maximum() > 0
    bar.setValue(bar.maximum() // 2)
    before = bar.value()
    win._toggle_repo("r10")
    settle()
    assert bar.value() == before
    assert win._repo_chk["r10"] is checkbox
    assert checkbox.isChecked()


@pytest.mark.parametrize("page", ["news", "papers"])
@pytest.mark.parametrize("width", [640, 900, 1220])
def test_reader_panes_reflow_for_small_desktop_windows(win, page, width):
    win.news = stories(12)
    win.papers = papers(12)
    win.news[0]["title"] = "LongUnbrokenTitle" * 12
    win.papers[0]["title"] = "LongUnbrokenTitle" * 12
    win._render_news()
    win._render_papers()
    win._set_page(page)
    win.resize(width, 816)
    settle()
    workspace = win.pages[page] if page == "news" else win.paper_workspace
    assert isinstance(workspace, DiscoveryWorkspace)
    compact = workspace.width() < 1050
    assert workspace.rail.isVisible() == (not compact)
    assert workspace.picker.isVisible() == compact
    if page == "news":
        assert win.btn_saved_stories_compact.isVisible() == compact
    assert workspace.splitter.orientation() == (Qt.Vertical if workspace.width() < 760 else Qt.Horizontal)
    for scroll in (win.news_scroll, win.papers_scroll, win.news_inspector, win.paper_inspector):
        if scroll.isVisible():
            assert scroll.horizontalScrollBar().maximum() == 0


@pytest.mark.parametrize("dark", [False, True])
def test_both_themes_support_discovery_without_rebuilding_state(win, dark):
    win.news = stories()
    win._render_news()
    win._inspect_news("n1")
    win._toggle_news("n1")
    APP.setStyleSheet(theme_stylesheet(dark))
    settle()
    assert win.news_inspector.item["id"] == "n1"
    assert win.sel_news == {"n1"}
    assert win.news_inspector.use_in_ai.isChecked()
