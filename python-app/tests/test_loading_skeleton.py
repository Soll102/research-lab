"""Offline Qt behavior and painting for discovery loading states."""
import os
from pathlib import Path
import socket
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit, QWidget

from core import bench_data, loading_skeleton as LS, news_feeds, services, storage, ui_main
from core.bench_ui import BenchmarksPage
from test_discovery_ui import APP, win, feed_jobs, papers, repositories, _publisher_story


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("AI_LABS_REDUCE_MOTION", "1")
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **kw: pytest.fail("Unexpected network"))
    monkeypatch.setattr(storage, "get_github_token", lambda: "synthetic-only")


def settle(delay=0):
    APP.processEvents()
    if delay:
        QTest.qWait(delay)
    APP.processEvents()


def quick(view):
    # Exercise real event-loop/layout switching without waiting 140 ms in every case.
    view._delay.setInterval(0)
    return view


@pytest.mark.parametrize("profile", sorted(LS.LoadingSkeleton.PROFILES))
def test_each_profile_paints_at_wide_narrow_and_short_geometry(profile):
    content = QLineEdit("unchanged local content")
    view = LS.LoadingSurface(content, profile, "A data set is loading", delay_ms=0)
    try:
        view.show()
        view.set_loading(True)
        settle()
        assert view.showing_skeleton and not content.isVisible()
        assert view.status.isVisible() and view.status.accessibleName() == "A data set is loading"
        assert view.skeleton._pulse is None
        for width, height in [(1000, 530), (325, 230), (52, 82)]:
            view.resize(width, height)
            settle()
            pixmap = view.skeleton.grab()
            assert not pixmap.isNull()
            sample = pixmap.toImage()
            distinct = {sample.pixelColor(x, y).name()
                        for x in range(0, sample.width(), max(1, sample.width()//40))
                        for y in range(0, sample.height(), max(1, sample.height()//40))}
            assert len(distinct) >= 2, (profile, width, height)
        view.set_loading(False)
        assert content.isVisible() and content.text() == "unchanged local content"
    finally:
        view.close()
        view.deleteLater()
        settle()


def test_fast_completion_never_swaps_out_content():
    live = QWidget()
    view = LS.LoadingSurface(live, "papers", "Loading test papers", delay_ms=85)
    try:
        view.resize(500, 400)
        view.show()
        view.set_loading(True)
        assert live.isVisible() and view._delay.isActive()
        view.set_loading(False)
        settle(110)
        assert live.isVisible() and not view.showing_skeleton and not view._delay.isActive()
    finally:
        view.close()
        view.deleteLater()
        settle()


def test_shared_clock_starts_for_visible_skeletons_only(monkeypatch):
    monkeypatch.setattr(LS, "use_animation", lambda _widget: True)
    first = LS.LoadingSurface(QWidget(), "stories", "Loading fixture", delay_ms=0)
    second = LS.LoadingSurface(QWidget(), "leaderboard", "Loading fixture", delay_ms=0)
    try:
        first.set_loading(True)
        settle()
        clock = LS.shared_pulse()
        assert not clock.timer.isActive()
        for view in (first, second):
            view.set_loading(True)
            view.show()
        settle()
        assert clock.timer.isActive()
        assert first.skeleton._pulse is second.skeleton._pulse is clock
        first.hide()
        settle()
        assert clock.timer.isActive() and first.skeleton._pulse is None
        second.set_loading(False)
        settle()
        assert not clock.timer.isActive()
    finally:
        for view in (first, second):
            view.close()
            view.deleteLater()
        settle()


def test_trending_load_uses_skeleton_only_when_no_rows(win, feed_jobs, monkeypatch):
    win._set_page("trend")
    view = quick(win._trend_loading_view)
    monkeypatch.setattr(services, "fetch_trending", lambda *_: repositories(2))
    win.load_trending(True)
    settle()
    assert view.showing_skeleton and not win.repo_table.isVisible()
    feed_jobs[-1].complete()
    settle()
    assert not view.showing_skeleton and win.repo_table.rowCount() == 2
    old = win.repos
    old_cell = win.repo_table.item(0,1)

    def unavailable(*_):
        raise RuntimeError("DNS hostname couldn't be resolved")
    monkeypatch.setattr(services, "fetch_trending", unavailable)
    win.load_trending(True)
    settle()
    assert not view.showing_skeleton and win.repo_table.isVisible() and win.repos == old
    assert win.repo_table.item(0,1) is old_cell
    feed_jobs[-1].complete()
    assert win.repo_table.rowCount() == 2 and win.trend_state.property("error")


def test_repository_search_stale_and_cancel_cleanup(win, feed_jobs, monkeypatch):
    win._set_page("trend")
    view = quick(win._trend_loading_view)
    monkeypatch.setattr(services, "search_repos", lambda *_: [])
    win.trend_query = "first"
    win.load_trending(True)
    first = feed_jobs[-1]
    settle()
    assert view.showing_skeleton
    win.trend_query = "second"
    win.load_trending(True)
    second = feed_jobs[-1]
    first.finished.emit()
    settle()
    assert view.showing_skeleton and view.loading
    second.finished.emit()  # worker ended without a success/error signal
    settle()
    assert not view.loading and not view.showing_skeleton
    assert win.repo_table.rowCount() == 0 and "No repositories match" in win.trend_state.text()
    win.load_trending(True)
    feed_jobs[-1].complete()
    settle()
    assert not view.loading and "No repositories match" in win.trend_state.text()


def test_papers_filters_change_and_cached_failure_never_leave_skeleton_stuck(win, feed_jobs, monkeypatch):
    win._set_page("papers")
    view = quick(win._papers_loading_view)
    monkeypatch.setattr(services, "fetch_research", lambda *_: papers(2))
    ui_main.MainWindow.load_papers(win, True)
    settle()
    assert view.showing_skeleton and not win.b_load.isEnabled()
    first = feed_jobs[-1]
    win.txt_pquery.setText("new filters")
    first.complete()
    settle()
    assert not view.loading and not view.showing_skeleton and not win.papers and win.b_load.isEnabled()
    assert "Filters changed" in win.lbl_papers_info.text()
    ui_main.MainWindow.load_papers(win, True)
    feed_jobs[-1].complete()
    assert win.papers == papers(2)
    old_row = win._paper_rows["p0"]
    monkeypatch.setattr(services, "fetch_research", lambda *_: (_ for _ in ()).throw(RuntimeError("unavailable")))
    ui_main.MainWindow.load_papers(win, True)
    settle()
    assert not view.showing_skeleton and win.papers_scroll.isVisible()
    assert win._paper_rows["p0"] is old_row
    feed_jobs[-1].complete()
    assert win.papers == papers(2) and win.b_load.isEnabled()
    assert "Previously loaded" in win.paper_state.text() or "previously loaded" in win.paper_state.text()


class BenchHost:
    def __init__(self):
        self.job = self.paint = self.failed = self.finished = None

    def _run(self, job, paint, *, modal, on_error, on_finished):
        assert modal is False
        self.job, self.paint, self.failed, self.finished = job, paint, on_error, on_finished


def test_leaderboard_initial_empty_error_cancel_and_preserve_last_rows(monkeypatch):
    owner = BenchHost()
    view = BenchmarksPage(owner)
    quick(view.loading_view)
    try:
        view.resize(610, 425)
        view.show()
        view.refresh()
        settle()
        assert view.loading_view.showing_skeleton
        monkeypatch.setattr(bench_data, "fetch_aa", lambda **kw: {"data": []})
        owner.paint(owner.job())
        settle()
        assert not view.loading and not view.loading_view.showing_skeleton
        assert view.empty_title.text() == "No model scores returned"
        view.refresh()
        owner.failed("network unavailable")
        assert not view.loading and view.empty_title.text() == "Benchmark feed unavailable"
        view.refresh()
        owner.finished()
        assert not view.loading and "stopped" in view.status.text()
        view.show_rows([{"name":"Fixture M", "score":42, "tok_s":20}])
        view.refresh()
        settle()
        assert not view.loading_view.showing_skeleton and view.table.isVisible()
        owner.failed("service failed")
        assert view.model.rowCount() == 1 and view.table.isVisible()
    finally:
        view.close()
        view.deleteLater()
        settle()


def test_news_skeleton_tracks_selected_feed_not_social_or_saved_results(win, feed_jobs, monkeypatch):
    win._set_page("news")
    view = quick(win._news_loading_view)
    target = news_feeds.PUBLISHERS[0]
    found = _publisher_story(target, "synthetic-one")
    monkeypatch.setattr(news_feeds, "fetch_publishers", lambda keys: {
        key: news_feeds.FeedResult(news_feeds.BY_KEY[key], "ready", (found,) if key == target.key else ())
        for key in keys})
    win.load_news(False)
    active = feed_jobs[-1]
    settle()
    assert view.showing_skeleton
    win.cbo_source.setCurrentText("X")
    settle()
    assert not view.showing_skeleton and not view.isVisible() and win.news_social.isVisible()
    win.cbo_source.setCurrentText("All")
    settle()
    assert view.showing_skeleton and not win.news_social.isVisible()
    active.complete()
    settle()
    assert not view.showing_skeleton and win.news_scroll.isVisible() and len(win.news)==1
    win.load_news(True)
    settle()
    assert not view.showing_skeleton and len(win.news)==1
    feed_jobs[-1].finished.emit()
    assert not view.loading and win.news_scroll.isVisible() and len(win.news)==1
