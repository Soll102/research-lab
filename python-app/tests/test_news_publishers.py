"""Publisher feeds: safe parse, fair caps, typed offline failure, active source policy."""
from hashlib import sha256
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import news_feeds as F


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *a,**kw: pytest.fail("Unexpected network"))


def item(title,url="",date="Sun, 20 Dec 2026 12:05:00 +0700",extra=""):
    return f"<item><title>{escape(title)}</title><link>{escape(url)}</link><pubDate>{date}</pubDate>{extra}</item>"


def rss(*items):
    return ("<rss version='2.0'><channel>"+"".join(items)+"</channel></rss>").encode()


def stub(url,data=None,status=200,headers=None):
    return SimpleNamespace(url=url,status_code=status,headers=headers or {"Content-Type":"application/rss+xml"},
                           iter_content=lambda _: iter([data or b""]),close=lambda:None)


def test_rss_story_author_date_plain_summary_and_link_validation():
    s=F.PUBLISHERS[0]
    body=rss(item("Hugging Face & research","https://huggingface.co/blog/lab?utm_source=rss#source",
                extra="<description><![CDATA[<p>Measured result</p><script>bad</script>]]></description>"),
             item("Unrelated site","https://elsewhere.example/blog"),
             item("Non-web protocol","javascript:alert(1)"),
             item("Duplicate","https://huggingface.co/blog/lab"))
    [article]=F.parse_feed(s,body)
    assert article["title"]=="Hugging Face & research"
    assert article["url"]=="https://huggingface.co/blog/lab"
    assert article["desc"]=="Measured result"
    assert article["published"]=="2026-12-20T05:05:00+00:00"


def test_atom_first_party_selection_preserves_updated_only_status():
    s=F.PUBLISHERS[1]
    body=b"""<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>Agent experiment</title><link rel="self" href="/tags/llms.atom"/>
        <link href="https://example.org/raw"/><link href="/2026/Dec/20/agent/"/>
        <updated>2026-12-20</updated><author><name>Simon</name></author>
        <summary type="html">&lt;p&gt;Measured evidence.&lt;/p&gt;</summary></entry></feed>"""
    [article]=F.parse_feed(s,body)
    assert article["url"]=="https://simonwillison.net/2026/Dec/20/agent/"
    assert article["date_basis"]=="updated" and article["published"]=="2026-12-20"
    assert article["author"]=="Simon" and article["desc"]=="Measured evidence."


def test_rss_guid_only_if_public_permalink():
    s=F.PUBLISHERS[3]
    body=rss(item("Opaque",extra="<guid>opaque-id</guid>"),
             item("Non-link GUID",extra="<guid isPermaLink='false'>https://deepmind.google/blog/test</guid>"),
             item("Known URL",extra="<guid isPermaLink='true'>https://deepmind.google/blog/item</guid>"))
    assert [row["title"] for row in F.parse_feed(s,body)]==["Known URL"]


@pytest.mark.parametrize("body",[
    b"<html>captcha or error</html>", b"<rss><channel>", b"<rss/>",
    b"<!DOCTYPE rss [<!ENTITY injected 'injected'>]><rss><channel/></rss>",
    b"<rss><channel><item><title>No URL</title></item></channel></rss>",
    "<rss><channel/></rss>".encode("utf16"),
])
def test_invalid_feed_does_not_count_as_real_empty(body):
    with pytest.raises(F.FeedInvalid):
        F.parse_feed(F.PUBLISHERS[0],body)
    assert F.parse_feed(F.PUBLISHERS[0],rss())==()


def test_sufficient_items_from_each_publisher_stay_visible_under_ui_cap():
    rows=[]
    for s in F.PUBLISHERS:
        parsed=F.parse_feed(s,rss(*(item(f"Story {i}",s.page+f"/article-{i}") for i in range(30))))
        assert len(parsed)==16
        rows.extend(parsed)
    old={"id":"a","source":"HackerNews","url":"https://news.ycombinator.com/item?id=1","title":"Old"}
    bad=dict(rows[0],source_key={})
    assert len(F.active_items([old,bad,*rows]))==64
    assert set(r["source_key"] for r in F.active_items(rows))==set(F.BY_KEY)
    assert F.active_items(rows,key="simon-willison")==rows[16:32]


@pytest.mark.parametrize("http,state",[(403,"blocked"),(202,"blocked"),(429,"rate_limited"),
                                       (404,"unavailable"),(503,"unavailable")])
def test_blocked_deferred_or_rate_limited_never_retries(http,state):
    source=F.PUBLISHERS[2]; calls=[]
    def get(url,**kw):
        calls.append((url,kw))
        return stub(url,status=http)
    result=F.fetch_publisher(source,http_get=get)
    assert result.status==state and result.http_status==http and len(calls)==1
    assert not calls[0][1]["allow_redirects"]
    assert "Authorization" not in calls[0][1]["headers"]


def test_expected_official_redirect_is_bounded_and_hashes_final_bytes():
    source=F.PUBLISHERS[1]; calls=[]
    official="https://feeds.simonwillison.net/feed.atom"
    data=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Post</title><link href="https://simonwillison.net/post/"/></entry></feed>'
    def get(url,**kw):
        calls.append(url)
        return (stub(url,status=302,headers={"Location":official}) if url==source.feed
                else stub(url,data,headers={"Content-Type":"application/atom+xml"}))
    result=F.fetch_publisher(source,http_get=get)
    assert result.status=="ready" and result.response_sha256==sha256(data).hexdigest()
    assert result.final_url==official and result.received_at.endswith("+00:00")
    assert calls==[source.feed,official]


def test_redirect_away_from_publisher_is_blocked_without_next_get():
    source=F.PUBLISHERS[3]; calls=[]
    def get(url,**kw):
        calls.append(url)
        return stub(url,status=302,headers={"Location":"https://unrelated.example/rss"})
    assert F.fetch_publisher(source,http_get=get).status=="redirect_rejected"
    assert calls==[source.feed]


def test_stream_body_and_network_errors_have_distinct_results(monkeypatch):
    source=F.PUBLISHERS[0]
    def timeout(*a,**kw): raise requests.Timeout("timed out")
    assert F.fetch_publisher(source,http_get=timeout).status=="timeout"
    assert F.fetch_publisher(source,http_get=lambda url,**kw:stub(url,rss())).status=="empty"
    assert F.fetch_publisher(source,http_get=lambda url,**kw:stub(url,b"bad!")).status=="invalid"
    monkeypatch.setattr(F,"MAX_BYTES",32)
    assert F.fetch_publisher(source,http_get=lambda url,**kw:stub(url,b"x"*33)).status=="too_large"


def test_new_cache_keys_do_not_overlap_legacy_keys():
    assert [F.cache_key(p.key) for p in F.PUBLISHERS] == [
        "news_publishers_v1_hugging-face","news_publishers_v1_simon-willison",
        "news_publishers_v1_mit-news-ai","news_publishers_v1_google-deepmind",
    ]
    with pytest.raises(ValueError):
        F.cache_key("news_top")


def test_only_requested_publisher_fetches_in_selected_mode(monkeypatch):
    calls=[]
    def fetch(source):
        calls.append(source.key)
        return F.FeedResult(source,"empty")
    monkeypatch.setattr(F,"fetch_publisher",fetch)
    assert list(F.fetch_publishers({"mit-news-ai"}))==["mit-news-ai"]
    assert calls==["mit-news-ai"]
