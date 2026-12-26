"""Offline interaction contracts for the discovery concept implementation."""
import os
import socket
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget
from core import storage, ui_main, services, news_feeds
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


@pytest.fixture(autouse=True)
def offline_transport(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **kw: pytest.fail("Unexpected network request"))


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    previous_style = APP.styleSheet()
    dark_style = theme_stylesheet(True)
    if previous_style != dark_style:
        APP.setStyleSheet(dark_style)
    window = DiscoveryWindow()
    window.show()
    settle()
    try:
        yield window
    finally:
        window.close()
        window.deleteLater()
        # processEvents does not flush deferred deletions without an event loop.
        # Destroy only this fixture before applying a global stylesheet again.
        APP.sendPostedEvents(window, QEvent.DeferredDelete)
        settle()
        if APP.styleSheet() != previous_style:
            APP.setStyleSheet(previous_style)


def settle():
    for _ in range(4):
        APP.processEvents()


def stories(count=3):
    return [{"id": f"n{i}", "title": f"Research story {i} <methods>",
             "source": news_feeds.PUBLISHERS[i % 2].label,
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
    assert win.cbo_source.currentText() == "Simon Willison"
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


def test_repo_refresh_error_keeps_loaded_results_and_next_result_recovers(win):
    win.repos = repositories()
    win._render_trending()
    win._trend_error("Offline")
    assert win.repo_table.rowCount() == 3
    assert "Offline" in win.trend_state.text()
    assert win.btn_repo_open.isEnabled()
    win.repos = repositories()
    win._render_trending()
    assert win.repo_table.rowCount() == 3
    assert not win.trend_state.property("error")


@pytest.fixture
def feed_jobs(win, monkeypatch):
    from PySide6.QtCore import QObject, Signal

    class DeferredJob(QObject):
        failed = Signal(str)
        finished = Signal()

        def __init__(self, fn, ok):
            super().__init__()
            self.fn, self.ok = fn, ok

        def complete(self):
            try:
                result = self.fn()
            except Exception as exc:
                self.failed.emit(str(exc))
            else:
                self.ok(result)
            finally:
                self.finished.emit()

    jobs = []

    def run(fn, ok, *args, modal=True, on_error=None, on_finished=None, **kwargs):
        assert modal is False, "Discovery failures must not open blocking dialogs"
        job = DeferredJob(lambda: fn(*args, **kwargs), ok)
        if on_error:
            job.failed.connect(on_error)
        if on_finished:
            job.finished.connect(on_finished)
        jobs.append(job)
        return job

    monkeypatch.setattr(win, "_run", run)
    return jobs


def dns_failure(*_a, **_k):
    import requests
    raise requests.ConnectionError("NameResolutionError: [Errno 11001] getaddrinfo failed")


def _publisher_story(source, name):
    data = f"<rss><channel><item><title>{name}</title><link>{source.page}/{name}</link></item></channel></rss>".encode()
    return news_feeds.parse_feed(source, data)[0]


def test_news_partial_failure_keeps_last_good_new_source_and_does_not_load_legacy(win, feed_jobs, monkeypatch):
    hf, simon, mit, deepmind = news_feeds.PUBLISHERS
    old = _publisher_story(hf, "saved")
    fresh = _publisher_story(simon, "fresh")
    storage.set_cache(news_feeds.cache_key(hf.key), [old])
    legacy = {"id":"hn-old","title":"Legacy story","source":"HackerNews","url":"https://news.ycombinator.com/item?id=1"}
    storage.set_cache("news_top", [legacy])
    storage.toggle_bookmark(legacy["id"])
    win.sel_news.add(legacy["id"])
    monkeypatch.setattr(news_feeds, "fetch_publishers", lambda _:
        {feed.key:news_feeds.FeedResult(feed, status, items) for feed,status,items in
         [(hf,"timeout",()),(simon,"ready",(fresh,)),(mit,"blocked",()),(deepmind,"rate_limited",())]})
    win.load_news(True)
    feed_jobs[-1].complete()
    assert {item["id"] for item in win.news} == {old["id"],fresh["id"]}
    assert "showing last good articles" in win.news_state.text()
    assert "rate limited" in win.news_state.text() and "access denied" in win.news_state.text()
    assert storage.get_cache(news_feeds.cache_key(hf.key),86400) == [old]
    assert storage.get_cache("news_top",86400) == [legacy] and legacy["id"] in storage.get_bookmarks()
    assert legacy["id"] not in win.sel_news


def test_news_total_failure_saves_old_feed_and_retry_only_refreshes_selected_source(win, feed_jobs, monkeypatch):
    import time
    hf = news_feeds.PUBLISHERS[0]
    old = _publisher_story(hf, "saved")
    storage.set_cache(news_feeds.cache_key(hf.key), [old])
    clock = time.time()
    monkeypatch.setattr(storage.time, "time", lambda: clock + 2 * 86400)
    monkeypatch.setattr(news_feeds, "fetch_publishers", lambda keys:
        {k:news_feeds.FeedResult(news_feeds.BY_KEY[k], "unavailable") for k in keys})
    assert storage.get_cache(news_feeds.cache_key(hf.key),1800) is None
    win.load_news(False)
    feed_jobs[-1].complete()
    assert win.news == [old] and not win._news_loaded
    assert "showing last good articles" in win.news_state.text()
    calls = []
    monkeypatch.setattr(news_feeds, "fetch_publishers", lambda keys: calls.append(keys.copy()) or
        {hf.key:news_feeds.FeedResult(hf, "ready", (old,))})
    win.cbo_source.setCurrentText(hf.label)
    win.load_news(True, selected_only=True)
    feed_jobs[-1].complete()
    assert calls == [{hf.key}]
    assert win._news_loaded and win.news_state.isHidden()


def test_github_refresh_failure_keeps_cache_and_ignores_old_errors(win, feed_jobs, monkeypatch):
    old = repositories()
    storage.set_cache("trend_v4_daily_all", old)
    monkeypatch.setattr(services, "fetch_trending", dns_failure)
    win.load_trending(True)
    first = feed_jobs[-1]
    first.complete()
    assert win.repos == old and "DNS" in win.trend_state.text()
    fresh = repositories(1)
    monkeypatch.setattr(services, "fetch_trending", lambda *_: fresh)
    win.load_trending(True)
    feed_jobs[-1].complete()
    first.failed.emit("getaddrinfo failed")
    assert win.repos == fresh and win.trend_state.isHidden()


def test_repository_search_failure_does_not_keep_unrelated_trending(win, feed_jobs, monkeypatch):
    monkeypatch.setattr(services, "fetch_trending", lambda *_: repositories())
    win.load_trending(True)
    feed_jobs[-1].complete()
    monkeypatch.setattr(services, "search_repos", dns_failure)
    win.trend_query = "unrelated query"
    win.load_trending(True)
    feed_jobs[-1].complete()
    assert not win.repos and win.repo_table.rowCount() == 0
    assert not win.btn_repo_open.isEnabled()
    assert "DNS" in win.trend_state.text()


def test_repository_search_can_retry_the_same_query_after_dns_failure(win, feed_jobs, monkeypatch):
    monkeypatch.setattr(services, "search_repos", dns_failure)
    win.txt_repo_search.setText("attention")
    win.on_search_repos()
    feed_jobs[-1].complete()
    assert win.trend_state.property("error")
    monkeypatch.setattr(services, "search_repos", lambda *_: repositories(1))
    win.on_search_repos()
    assert len(feed_jobs) == 2
    feed_jobs[-1].complete()
    assert win.repo_table.rowCount() == 1 and win.trend_state.isHidden()


def test_papers_dns_error_keeps_results_and_retry_unlocks_button(win, feed_jobs, monkeypatch):
    old = papers()
    storage.set_cache("papers_v2_arxiv__All", old)
    monkeypatch.setattr(services, "fetch_research", dns_failure)
    ui_main.MainWindow.load_papers(win, True)
    assert not win.b_load.isEnabled()
    feed_jobs[-1].complete()
    assert win.papers == old and win.b_load.isEnabled()
    assert win.lbl_papers_info.text() == "3 papers · 0 selected"
    assert "DNS" in win.paper_state.text()
    assert win.paper_inspector.item["id"] == old[0]["id"]
    monkeypatch.setattr(services, "fetch_research", lambda *_: papers(1))
    ui_main.MainWindow.load_papers(win, True)
    feed_jobs[-1].complete()
    assert win.paper_state.isHidden() and win.b_load.isEnabled()


def test_old_paper_request_cannot_unlock_or_replace_a_new_request(win, feed_jobs, monkeypatch):
    monkeypatch.setattr(services, "fetch_research", lambda *_: papers(2))
    ui_main.MainWindow.load_papers(win, True)
    first = feed_jobs[-1]
    win.txt_pquery.setText("another topic")
    ui_main.MainWindow.load_papers(win, True)
    second = feed_jobs[-1]
    first.failed.emit("getaddrinfo failed")
    assert not win.b_load.isEnabled()
    second.complete()
    first.ok(papers(3))
    assert len(win.papers) == 2 and win.paper_state.isHidden()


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



def test_news_official_sources_open_and_all_four_filter_choices_are_present(win, monkeypatch):
    opened = []
    monkeypatch.setattr(ui_main.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    assert [win.cbo_source.itemText(i) for i in range(win.cbo_source.count())] == [
        "All", *news_feeds.BY_LABEL, "X", "Reddit"]
    for source in news_feeds.PUBLISHERS:
        win.cbo_source.setCurrentText(source.label)
        win.btn_news_source_site.click()
    assert opened == [source.page for source in news_feeds.PUBLISHERS]
