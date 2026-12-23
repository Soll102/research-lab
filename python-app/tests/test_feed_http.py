"""Transient DNS/HTTP recovery without changing DNS, TLS, or provider transport."""
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import feed_http, services


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(requests.sessions.Session, "request",
                        lambda *_a, **_k: pytest.fail("Unexpected network request"))
    monkeypatch.setattr(feed_http.time, "sleep", lambda *_: None)


class Response:
    def __init__(self, data=None, status=200):
        self.data = data
        self.status_code = status
        self.closed = False

    def json(self):
        return self.data

    def close(self):
        self.closed = True

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Server Error", response=self)


def test_dns_failure_retries_once_with_original_tls_headers_and_proxy(monkeypatch):
    calls = []
    response = Response([])

    def transport(url, **kwargs):
        calls.append((url, kwargs))
        if len(calls) == 1:
            raise requests.ConnectionError("NameResolutionError: [Errno 11001] getaddrinfo failed")
        return response

    monkeypatch.setattr(requests, "get", transport)
    result = feed_http.get("https://api.github.com/search/repositories",
                           headers={"Accept": "application/json"},
                           proxies={"https": "http://configured-proxy:8080"})
    assert result is response and len(calls) == 2
    assert calls[0] == calls[1]
    assert calls[0][1]["timeout"] == (5, 15)
    assert "verify" not in calls[0][1]


@pytest.mark.parametrize("error,attempts", [
    (requests.ConnectionError("getaddrinfo failed"), 2),
    (requests.Timeout("timed out"), 2),
    (requests.exceptions.SSLError("certificate invalid"), 1),
    (requests.exceptions.ProxyError("proxy failed"), 1),
])
def test_retry_is_bounded_and_does_not_bypass_tls_or_proxy(error, attempts):
    calls = []

    def fail(*_a, **_k):
        calls.append(1)
        raise error

    with pytest.raises(type(error)):
        feed_http.get("https://example.org", http_get=fail)
    assert len(calls) == attempts


def test_transient_http_response_is_closed_before_retry():
    first, second = Response(status=503), Response([])
    responses = iter((first, second))
    assert feed_http.get("https://example.org", http_get=lambda *_a, **_k: next(responses)) is second
    assert first.closed and not second.closed


@pytest.mark.parametrize("status", [401, 403, 404, 429])
def test_auth_and_rate_limits_are_not_retried_by_discovery_transport(status):
    calls = []
    response = Response(status=status)
    assert feed_http.get("https://example.org", http_get=lambda *_a, **_k: calls.append(1) or response) is response
    assert len(calls) == 1


def test_news_isolates_failed_publishers_and_never_calls_legacy_services(monkeypatch):
    from core import news_feeds
    monkeypatch.setattr(services, "fetch_hackernews", lambda *a: pytest.fail("Legacy feed"))
    monkeypatch.setattr(services, "fetch_devto", lambda *a: pytest.fail("Legacy feed"))
    success, failure = news_feeds.PUBLISHERS[:2]
    story = {"id":"synthetic","source":success.label,"title":"A real fixture","published":"2026-12-05"}
    monkeypatch.setattr(news_feeds, "fetch_publishers", lambda: {
        success.key:news_feeds.FeedResult(success,"ready",(story,)),
        failure.key:news_feeds.FeedResult(failure,"unavailable")})
    items, errors = services.fetch_news()
    assert items == [story]
    assert errors == {failure.label:"Feed unavailable"}


def test_failed_hackernews_item_batch_is_not_reported_as_empty_success(monkeypatch):
    session = requests.Session()
    monkeypatch.setattr(requests, "Session", lambda: session)
    monkeypatch.setattr(session, "get", lambda *_a, **_k: Response([101, 102]))
    monkeypatch.setattr(services, "_hn_item", lambda *_: None)
    with pytest.raises(requests.ConnectionError):
        services.fetch_hackernews(limit=2)


@pytest.mark.parametrize("fetch,payload", [
    (lambda: services.fetch_devto(1), []),
    (lambda: services.fetch_hf_daily("2026-12-05", 1), [{"paper": {"id": "2601.00001", "title": "Paper"}}]),
    (lambda: services.fetch_hf_search("attention", 1), []),
    (lambda: services.fetch_openalex_hot("attention", per_page=1), {"results": []}),
    (lambda: services.search_repos("attention", per_page=1), {"items": []}),
])
def test_discovery_adapters_recover_from_transient_dns(monkeypatch, fetch, payload):
    calls = []

    def transport(*_a, **_k):
        calls.append(1)
        if len(calls) == 1:
            raise requests.ConnectionError("getaddrinfo failed")
        return Response(payload)

    monkeypatch.setattr(requests, "get", transport)
    assert isinstance(fetch(), list)
    assert len(calls) == 2


def test_transport_error_messages_hide_proxy_credentials_and_internal_trace():
    raw = "HTTPSConnectionPool(host='secret'): NameResolutionError([Errno 11001] getaddrinfo failed)"
    assert "DNS" in feed_http.error_message(raw)
    assert "secret" not in feed_http.error_message(raw)
    assert "password" not in feed_http.error_message("ProxyError http://user:password@proxy.invalid")
