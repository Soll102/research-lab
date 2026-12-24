"""Offline native UI checks for the leaderboard and question editor."""
import os
import sys
from pathlib import Path
from unittest.mock import Mock, call

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QPushButton, QTabWidget
from core import bench_data as BD
from core.bench_ui import BenchmarksPage, ModelNameDelegate, SORT_ROLE, build_benchmarks_page
from core.ui_main import ResearchQuestionInput
from core.ui_design import configure_typography, theme_stylesheet

APP = QApplication.instance() or QApplication([])
configure_typography(APP)
APP.setStyleSheet(theme_stylesheet(True))


class Window:
    def __init__(self):
        self.jobs = []
        self.page = None

    def _run(self, job, paint, **kw):
        self.jobs.append((job, paint))

    def _set_page(self, page):
        self.page = page


def settle():
    APP.processEvents()
    QTest.qWait(100)
    APP.processEvents()


@pytest.fixture
def page():
    widget = BenchmarksPage(Window())
    widget.resize(1000, 700)
    widget.show()
    settle()
    yield widget
    widget.close()
    widget.deleteLater()
    APP.processEvents()


def rows():
    return [
        {"name": "Fixture Alpha", "creator": "Provider A", "score": 70, "tok_s": 120},
        {"name": "Fixture Beta", "creator": "Provider B", "score": 90, "tok_s": 80},
        {"name": "Fixture Missing", "creator": "Provider A", "score": None, "tok_s": None},
        {"name": "Fixture Zero", "creator": "Provider B", "score": 0, "tok_s": 0},
    ]


@pytest.fixture
def aa_cache(monkeypatch):
    monkeypatch.setattr(BD.storage, "get_aa_key", lambda: "fixture-aa-key")
    get_cache = Mock(return_value=None)
    set_cache = Mock()
    request = Mock(side_effect=AssertionError("Unexpected AA request"))
    monkeypatch.setattr(BD.storage, "get_cache", get_cache)
    monkeypatch.setattr(BD.storage, "set_cache", set_cache)
    monkeypatch.setattr(BD, "_get", request)
    return get_cache, set_cache, request


def aa_page(page, total_pages=4, version=5):
    return {
        "intelligence_index_version": version,
        "data": [{"name": f"Fixture {page}", "evaluations": {
            "artificial_analysis_intelligence_index": 50 + page}}],
        "pagination": {"page": page, "page_size": 200,
                       "total_pages": total_pages, "has_more": page < total_pages},
    }


def test_fetch_aa_collects_every_page_before_caching(aa_cache):
    get_cache, set_cache, request = aa_cache
    pages = [aa_page(page) for page in range(1, 5)]
    request.side_effect = pages
    result = BD.fetch_aa(max_age_s=0)
    assert BD.AA_URL == "https://artificialanalysis.ai/api/v2/language/models/free"
    assert BD.CACHE_AA == "bench_aa_models_v5"
    headers = {"x-api-key": "fixture-aa-key", "Accept": "application/json"}
    assert request.call_args_list == [call(BD.AA_URL, headers)] + [
        call(BD.AA_URL, headers, {"page": page}) for page in range(2, 5)]
    assert result["data"] == [row for payload in pages for row in payload["data"]]
    assert result["intelligence_index_version"] == 5
    assert result["pagination"] == pages[-1]["pagination"]
    assert len(pages[0]["data"]) == 1
    get_cache.assert_called_once_with(BD.CACHE_AA, 0)
    set_cache.assert_called_once_with(BD.CACHE_AA, result)
    assert [row["score"] for row in BD.normalize_aa(result)] == [54, 53, 52, 51]
    assert all(row["index_version"] == 5 for row in BD.normalize_aa(result))


def test_fetch_aa_uses_complete_fresh_cache(aa_cache):
    get_cache, set_cache, request = aa_cache
    cached = aa_page(1, total_pages=1)
    get_cache.return_value = cached
    assert BD.fetch_aa() is cached
    request.assert_not_called()
    set_cache.assert_not_called()


@pytest.mark.parametrize("stale", [None, aa_page(1, total_pages=1)])
@pytest.mark.parametrize("failed_page", [None, {"error": "Unavailable"}])
def test_fetch_aa_failed_middle_page_falls_back_without_caching_partial(aa_cache, stale, failed_page):
    get_cache, set_cache, request = aa_cache
    get_cache.side_effect = [None, stale]
    request.side_effect = [aa_page(1), failed_page, aa_page(3), aa_page(4)]
    assert BD.fetch_aa(max_age_s=0) is stale
    assert request.call_count == 2
    assert get_cache.call_args_list == [call(BD.CACHE_AA, 0), call(BD.CACHE_AA, 30 * 86400)]
    set_cache.assert_not_called()


@pytest.mark.parametrize("second_page", [aa_page(1), aa_page(2, version=4)])
def test_fetch_aa_rejects_repeated_pages_and_mixed_index_versions(aa_cache, second_page):
    _, set_cache, request = aa_cache
    request.side_effect = [aa_page(1), second_page]
    assert BD.fetch_aa(max_age_s=0) is None
    assert request.call_count == 2
    set_cache.assert_not_called()


def test_fetch_aa_bounds_page_count(aa_cache):
    _, set_cache, request = aa_cache
    request.side_effect = [aa_page(1, total_pages=BD._AA_MAX_PAGES + 1)]
    assert BD.fetch_aa(max_age_s=0) is None
    assert request.call_count == 1
    set_cache.assert_not_called()


@pytest.mark.parametrize(("performance", "legacy_speed", "expected"), [
    ({"median_output_tokens_per_second": 123.5}, 90, 123.5),
    ({"median_output_tokens_per_second": 0}, 90, 0),
    ({"median_output_tokens_per_second": None}, 90, 90),
    ({}, 90, 90),
    ({}, None, None),
])
def test_normalize_aa_nested_speed_and_index_version(performance, legacy_speed, expected):
    payload = aa_page(1, total_pages=1)
    payload["data"][0].update(performance=performance,
                               median_output_tokens_per_second=legacy_speed)
    row = BD.normalize_aa(payload)[0]
    assert row["tok_s"] == expected
    assert row["index_version"] == 5
    assert BD.aa_unreleased(payload)[0]["index_version"] == 5
    del payload["intelligence_index_version"]
    assert "index_version" not in BD.normalize_aa(payload)[0]


def test_openrouter_panel_and_fetch_are_removed(monkeypatch):
    win = Window()
    page = build_benchmarks_page(win)
    monkeypatch.setattr(BD, "fetch_or_rankings", lambda *a, **k: pytest.fail("Unexpected OpenRouter request"))
    monkeypatch.setattr(BD, "fetch_aa", lambda **kw: {"data": [{"name": "Fixture", "evaluations": {
        "artificial_analysis_intelligence_index": 70}}]})
    win._bench_refresh()
    assert not page.findChildren(QTabWidget)
    job, paint = win.jobs.pop()
    paint(job())
    assert page.model.rowCount() == 1 and not page.loading
    assert all("OpenRouter" not in button.text() for button in page.findChildren(QPushButton))
    page.deleteLater()


def test_benchmark_fallback_is_labelled(aa_cache):
    get_cache, _, request = aa_cache
    get_cache.side_effect = [None, {"data": [{"name": "Offline", "evaluations": {
        "artificial_analysis_intelligence_index": 70}}]}]
    request.side_effect = [None]
    win = Window()
    page = build_benchmarks_page(win)
    win._bench_refresh()
    job, paint = win.jobs.pop()
    paint(job())
    assert page.model.rowCount() == 1
    assert "outdated" in page.status.text()
    assert not page.status.isHidden()
    page.deleteLater()


def test_search_provider_and_sort_keep_missing_values_honest(page):
    page.show_rows(rows())
    assert page.proxy.index(0, 0).data() == "Fixture Beta"
    assert page.proxy.index(3, 2).data() == "—"
    page.table.sortByColumn(2, Qt.AscendingOrder)
    assert page.proxy.index(0, 2).data(SORT_ROLE) == 0
    assert page.proxy.index(3, 2).data() == "—"
    page.search.setText("fixture alpha")
    assert page.proxy.rowCount() == 1
    page.provider.setCurrentIndex(page.provider.findData("Provider B"))
    assert page.proxy.rowCount() == 0 and page.stack.currentIndex() == 1
    assert page.empty_title.text() == "No matching models"
    page.search.clear()
    assert page.proxy.rowCount() == 2


def test_model_names_wrap_at_words_before_splitting_characters(page):
    text = "Claude Sonnet 5.5 (Max, Default Fallback)"
    layout, _ = ModelNameDelegate.text_layout(text, page.table.font(), 180)
    lines = [text[line.textStart():line.textStart() + line.textLength()]
             for line in (layout.lineAt(i) for i in range(layout.lineCount()))]
    assert len(lines) > 1 and any("Default" in line for line in lines)


def test_loading_error_and_retry_keep_previous_rows(page):
    page.show_rows(rows())
    page.refresh()
    assert page.loading and not page.refresh_button.isEnabled()
    assert page.status.property("state") == "loading"
    page.refresh()
    assert len(page.win.jobs) == 1
    _, paint = page.win.jobs.pop()
    paint({"error": "Feed unavailable"})
    assert not page.loading and page.refresh_button.isEnabled()
    assert page.status.property("state") == "error"
    assert page.model.rowCount() == 4 and page.stack.currentIndex() == 0


def test_narrow_speed_sort_keeps_the_selected_measurement_visible(page):
    page.show_rows(rows())
    page.resize(375, 700)
    page.sort_picker.setCurrentIndex(1)
    settle()
    assert not page.table.isColumnHidden(3) and page.table.isColumnHidden(2)
    assert page.proxy.index(0, 3).data(SORT_ROLE) == 120
    assert page.table.horizontalScrollBar().maximum() == 0


@pytest.mark.parametrize("width", [320, 375, 414, 768])
def test_leaderboard_reflows_long_names_without_horizontal_scroll(page, width):
    long_name = "FixtureModelWithoutSpaces" * 8
    page.show_rows([{ "name": long_name, "creator": "A very long provider name", "score": 70, "tok_s": 100}])
    reflow = QSignalSpy(page.reflow.timeout)
    page.resize(width, 700)
    # Geometry changes can restart the debounce timer during a busy event loop.
    # Wait for the actual layout pass, then check the same visible dimensions.
    APP.processEvents()
    assert reflow.count() or reflow.wait(2000)
    APP.processEvents()
    assert page.width() == width
    assert page.table.horizontalScrollBar().maximum() == 0
    assert page.table.rowHeight(0) > 48
    assert page.search.geometry().right() <= page.contentsRect().right()
    assert page.refresh_button.geometry().right() <= page.contentsRect().right()


@pytest.mark.parametrize("width", [320, 375, 414, 768])
def test_question_wraps_preserves_text_and_keeps_overflow_accessible(width):
    widget = ResearchQuestionInput()
    text = "Research question:\n\n" + "LongQuestionWithoutSpaces" * 50 + "\n\nFinal question."
    widget.setPlainText(text)
    widget.resize(width, 144)
    widget.show()
    settle()
    assert widget.toPlainText() == text
    assert widget.horizontalScrollBar().maximum() == 0
    assert widget.height() <= widget.MAX_HEIGHT
    assert widget.verticalScrollBar().maximum() > 0
    block = widget.document().findBlockByNumber(2)
    assert block.layout().lineCount() > 1
    widget.resize(max(180, width // 2), widget.height())
    settle()
    assert widget.toPlainText() == text and widget.horizontalScrollBar().maximum() == 0
    widget.close()
    widget.deleteLater()


def test_question_paste_does_not_import_hidden_html_fonts():
    widget = ResearchQuestionInput()
    mime = QMimeData()
    mime.setHtml('<p style="white-space:nowrap;color:white;font-size:1px">Readable research question.</p>')
    mime.setText("Readable research question.")
    widget.insertFromMimeData(mime)
    assert widget.toPlainText() == "Readable research question."
    assert not widget.acceptRichText()
    widget.deleteLater()
