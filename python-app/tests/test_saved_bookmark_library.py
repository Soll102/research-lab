"""No-network Qt and store regression tests for Saved bookmark identity."""
from types import SimpleNamespace
import socket

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton
from test_discovery_ui import (
    DiscoveryWindow, papers, repositories, settle, stories, win,
)
from core import storage, ui_main


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*_, **__):
        raise AssertionError("Saved must not make network requests")
    monkeypatch.setattr(socket.socket, "connect", forbidden)


def open_saved(window):
    # Use the production page-switch handler without starting the unrelated app workers.
    window.nav = {}
    window._quota_timer = SimpleNamespace(stop=lambda: None)
    ui_main.MainWindow._set_page(window, "saved")
    settle()


def click(button):
    QTest.mouseClick(button, Qt.LeftButton)
    settle()


def cards(window):
    return [item for idx in range(window.saved_layout.count())
            if (item := window.saved_layout.itemAt(idx).widget()).objectName() == "card"]


def titles(window):
    return [card.findChild(QLabel, "title").text() for card in cards(window)]


def test_zero_then_two_same_totals_across_feed_tabs_and_restart(win):
    open_saved(win)
    assert win.lbl_saved_count.text().startswith("0 saved items")
    assert cards(win) == []
    assert win.lbl_count.text() == ""

    win._set_page("news")
    win.news = stories()
    win._render_news()
    for bid in ("n0", "n1"):
        win._inspect_news(bid)
        click(win.news_inspector.save_button)
    assert storage.get_bookmarks() == ["n0", "n1"]
    assert win.lbl_count.text() == ""
    assert not win.lbl_count.isVisible()

    win.txt_search.setText("no matching story text")
    win._search_timer.stop()
    if win.btn_saved_stories_compact.isVisible():
        win.btn_saved_stories_compact.setFocus()
        QTest.keyClick(win.btn_saved_stories_compact, Qt.Key_Space)
    else:
        click(win.btn_saved_stories)
    assert win._news_saved_only
    win._render_news()
    assert win._news_rows == {}
    assert "whole library" in win.news_layout.itemAt(0).widget().text()
    assert win.lbl_count.text() == ""

    win.news = []
    open_saved(win)
    assert len(cards(win)) == 2
    assert win.lbl_saved_count.text().startswith("2 saved items")
    assert any("Research story 0" in title and "&lt;methods&gt;" in title for title in titles(win))

    reopen = DiscoveryWindow()
    try:
        reopen.show()
        open_saved(reopen)
        assert reopen.news == []
        assert len(cards(reopen)) == 2
        assert reopen.lbl_saved_count.text() == "2 saved items"
        remove = cards(reopen)[0].findChild(QPushButton)
        click(remove)
        assert len(cards(reopen)) == 1
        assert reopen.lbl_saved_count.text() == "1 saved item"
        assert storage.get_bookmarks() == ["n0"]
    finally:
        reopen.close()
        reopen.deleteLater()


def test_old_id_only_bookmark_recovers_from_expired_cache_and_keeps_placeholder(win, monkeypatch):
    news = {**stories(1)[0], "id": "hn-9876", "title": "Archive story from former Top feed"}
    paper = {**papers(1)[0], "id": "arxiv-demo", "title": "Past paper from a cleared search"}
    repo = {**repositories(1)[0], "id": "gh-example/past", "full_name": "past-project"}
    ids = [news["id"], paper["id"], repo["id"], "hn-unknown-offline"]
    for bid in ids:
        storage.toggle_bookmark(bid)
    with monkeypatch.context() as cache_clock:
        cache_clock.setattr(storage.time, "time", lambda: 100)
        storage.set_cache("news_top", [news])
        storage.set_cache("papers_v2_arXiv_demo_", [paper])
        storage.set_cache("trend_v4_daily_all", [repo])
        storage.set_cache("chat_not_a_discovery_cache", [{"id": ids[-1], "title": "DO NOT SHOW"}])
    assert storage.get_cache("news_top", 60) is None
    win.news = []
    open_saved(win)
    assert storage.get_bookmarks() == ids
    assert len(cards(win)) == 4
    assert any("Archive story from former Top feed" in title for title in titles(win))
    assert any("Past paper from a cleared search" in title for title in titles(win))
    assert any("past-project" in title for title in titles(win))
    assert any("Past saved item" in title for title in titles(win))
    assert win.lbl_saved_count.text() == "3 saved items with details · 1 older bookmark without details"
    assert all("DO NOT SHOW" not in title for title in titles(win))

    # Overwrite the expired test caches: recovered details are independent snapshots.
    for key in ("news_top", "papers_v2_arXiv_demo_", "trend_v4_daily_all"):
        storage.set_cache(key, [])
    reopen = DiscoveryWindow()
    try:
        reopen.show()
        open_saved(reopen)
        assert len(cards(reopen)) == 4
        assert any("Archive story from former Top feed" in title for title in titles(reopen))
        old_card = next(card for card in cards(reopen) if card.findChild(QLabel, "title").text() == "Past saved item")
        click(old_card.findChild(QPushButton))
        assert storage.get_bookmarks() == ids[:-1]
        assert len(cards(reopen)) == 3
    finally:
        reopen.close()
        reopen.deleteLater()


def test_duplicate_ids_and_same_story_url_are_one_bookmark_not_one_per_feed(win):
    first, second = stories(2)
    second["url"] = first["url"]
    win._set_page("news")
    win.news = [first, second]
    win._render_news()
    win._inspect_news(first["id"])
    click(win.news_inspector.save_button)
    win._inspect_news(second["id"])
    assert win.news_inspector.save_button.text() == "Saved story"
    assert storage.get_bookmarks() == [first["id"]]
    assert win.lbl_count.text() == ""
    click(win.news_inspector.save_button)
    assert storage.get_bookmarks() == []

    # Simulate old data that recorded both provider IDs and repeated one.
    storage.save_bookmark("news", first)
    storage.save_bookmark("news", second)
    paper = {**papers(1)[0], "url": first["url"]}
    storage.save_bookmark("paper", paper)
    raw = storage._load_all()
    raw["bookmarks"].append(second["id"])
    storage._save_all(raw)
    open_saved(win)
    assert len(cards(win)) == 2
    assert win.lbl_saved_count.text() == "2 saved items"
    story_row = next(row for row in win._saved_rows if row["kind"] == "news")
    ids = tuple(story_row["ids"])
    assert set(ids) == {first["id"], second["id"]}
    story_card = next(card for card in cards(win)
                      if "Research story" in card.findChild(QLabel, "title").text())
    click(story_card.findChild(QPushButton))
    win._remove_saved_ids(ids)
    assert storage.get_bookmarks() == [paper["id"]]
    assert len(cards(win)) == 1


def test_saved_refresh_is_local_and_preserves_paper_selection(win, monkeypatch):
    win._set_page("papers")
    win.papers = papers(35)
    win._render_papers()
    win._inspect_paper("p12")
    win.paper_inspector.use_in_ai.setFocus()
    QTest.keyClick(win.paper_inspector.use_in_ai, Qt.Key_Space)
    settle()
    paper_row = win._paper_rows["p12"]
    click(win.paper_inspector.save_button)
    assert win.sel_papers == {"p12"}

    open_saved(win)
    storage.save_bookmark("repo", repositories(1)[0])
    for route in ("load_news", "load_trending", "load_papers"):
        monkeypatch.setattr(win, route, lambda *a, **kw: pytest.fail("Saved refresh fetched feeds"))
    click(win.btn_saved_refresh)
    assert len(cards(win)) == 2
    assert win.lbl_saved_count.text() == "2 saved items"
    assert win.lbl_count.text() == ""
    paper_card = next(card for card in cards(win)
                      if "Attention methods 12" in card.findChild(QLabel, "title").text())
    click(paper_card.findChild(QPushButton))
    assert win._paper_rows["p12"] is paper_row
    assert win._paper_chk["p12"].isChecked()
    assert storage.get_bookmarks() == ["r0"]
    assert win.lbl_saved_count.text() == "1 saved item"
    assert win.lbl_count.text() == ""


def test_saved_store_unreadable_does_not_replace_existing_library(win, monkeypatch):
    storage.save_bookmark("news", stories(1)[0])
    open_saved(win)
    assert len(cards(win)) == 1
    with monkeypatch.context() as broken_disk:
        broken_disk.setattr(storage, "get_bookmark_library",
                            lambda *_: (_ for _ in ()).throw(OSError("fixture unreadable")))
        click(win.btn_saved_refresh)
    assert "Could not read" in win.lbl_saved_count.text()
    assert len(cards(win)) == 1
    assert storage.get_bookmarks() == ["n0"]

def test_news_footer_counts_only_nonzero_news_selection(win):
    win._set_page("news")
    win.news = stories(3)
    win.sel_papers.add("unrelated-paper")
    win.sel_repos.add("unrelated-repository")
    storage.save_bookmark("news", win.news[2])
    win._render_saved()
    win._render_news()
    assert win.lbl_count.text() == "" and not win.lbl_count.isVisible()
    win._inspect_news("n0")
    check = win.news_inspector.use_in_ai
    check.setFocus()
    QTest.keyClick(check, Qt.Key_Space)
    settle()
    assert win.sel_news == {"n0"}
    assert win.lbl_count.isVisible() and win.lbl_count.text() == "1 story selected for AI"
    assert "Saved" not in win.lbl_count.text()
    assert win.lbl_saved_count.text() == "1 saved item"
