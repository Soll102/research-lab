"""Link-only News source tests; desktop launcher and outbound network are intercepted."""
from pathlib import Path
import socket
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import news_social as S, news_feeds, services, storage
from core.news_social_ui import NewsSocialPanel, QDesktopServices
from test_discovery_ui import win, settle, stories


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr(services, "fetch_news", lambda *a, **k: pytest.fail("Unexpected feed request"))
    monkeypatch.setattr(news_feeds, "fetch_publishers", lambda *a, **k: pytest.fail("Unexpected publisher request"))


@pytest.mark.parametrize(("platform","source","url"), [
    ("X", "@OpenAI", "https://x.com/OpenAI"),
    ("X", "https://www.x.com/AnthropicAI/", "https://x.com/AnthropicAI"),
    ("Reddit", "r/LocalLLaMA", "https://www.reddit.com/r/LocalLLaMA/new/"),
    ("Reddit", "https://reddit.com/r/MachineLearning/new/", "https://www.reddit.com/r/MachineLearning/new/"),
])
def test_only_canonical_platform_destinations(platform,source,url):
    assert S.source_link(platform,source).url == url


@pytest.mark.parametrize(("platform","source"), [
    ("X", "https://other.example/OpenAI"),
    ("X", "https://x.com@other.example/OpenAI"),
    ("X", "https://x.com/OpenAI/status/123"),
    ("X", "https://x.com/settings"),
    ("X", "https://x.com/OpenAI?access_token=discarded"),
    ("X", "javascript:1"),
    ("Reddit", "https://reddit.com/r/MachineLearning/new.rss"),
    ("Reddit", "https://reddit.com/r/MachineLearning/comments/1/title"),
    ("Reddit", "https://old.reddit.com/r/MachineLearning"),
    ("Reddit", "https://reddit.com/r/../new"),
    ("Reddit", "/r/all"),
])
def test_rectifies_nothing_outside_official_profile_community_routes(platform,source):
    with pytest.raises(ValueError):
        S.source_link(platform,source)


def test_local_source_lists_are_bounded_case_deduplicated_and_can_be_empty():
    assert S.local_sources({"X":["OpenAI", "@openai", "https://other.example/u"],"Reddit":[]}) == {
        "X":["OpenAI"],"Reddit":[]}
    assert len(S.local_sources({"X":[f"source{i}" for i in range(100)]})["X"])==12


def test_news_source_rail_opens_social_panels_without_turning_links_into_news(win,monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices,"openUrl",lambda url:opened.append(url.toString()) or True)
    win.news = stories()
    win._render_news()
    win._toggle_news("n0")
    win.news_sources.buttons[win.cbo_source.findText("X")].click()
    settle()
    assert win.cbo_source.currentText()=="X"
    assert win.news_social.isVisible() and not win.news_scroll.isVisible()
    assert "not a live feed" in win.news_social.notice.text()
    assert win.news_inspector.isHidden() and win.btn_sum_news.isHidden()
    assert win.sel_news == {"n0"} and win.news == stories()
    assert not opened # switching sources must not open the browser
    win.news_social.open_buttons["OpenAI"].click()
    win.news_sources.buttons[win.cbo_source.findText("Reddit")].click()
    assert win.cbo_source.currentText()=="Reddit"
    assert "discontinued RSS" in win.news_social.notice.text()
    win.news_social.open_buttons["MachineLearning"].click()
    assert opened == ["https://x.com/OpenAI", "https://www.reddit.com/r/MachineLearning/new/"]
    win.news_sources.buttons[0].click()
    settle()
    assert not win.news_social.isVisible() and win.news_scroll.isVisible()
    assert len(win._news_rows)==3 and win.sel_news == {"n0"}


def test_source_add_remove_persists_locally_across_reopen(win,monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices,"openUrl",lambda url:opened.append(url.toString()) or True)
    win.cbo_source.setCurrentText("Reddit")
    panel = win.news_social
    panel.field.setText("https://www.reddit.com/r/MLQuestions/new/")
    panel.add_button.click()
    assert "MLQuestions" in storage.get_setting(S.SETTINGS_KEY)["Reddit"]
    assert not opened # Adding does not fetch or launch anything.
    reopened = NewsSocialPanel()
    reopened.configure("Reddit")
    reopened.open_buttons["MLQuestions"].click()
    assert opened == ["https://www.reddit.com/r/MLQuestions/new/"]
    reopened.remove_buttons["MLQuestions"].click()
    fresh = NewsSocialPanel()
    fresh.configure("Reddit")
    assert "MLQuestions" not in fresh.open_buttons
    reopened.deleteLater()
    fresh.deleteLater()


def test_compact_source_selection_keeps_story_controls_hidden(win):
    win.resize(720,720)
    settle()
    assert win.cbo_source.isVisible()
    win.cbo_source.setCurrentText("X")
    win.resize(740,720)
    settle()
    assert win.news_social.isVisible()
    assert not win.btn_saved_stories_compact.isVisible()
    assert not win.news_state.isVisible()
