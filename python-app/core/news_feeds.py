"""Official AI News RSS/Atom feeds, without page scraping or authentication."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit
import re
import time
from xml.etree import ElementTree as ET

import requests
from urllib3.exceptions import HTTPError as TransportError
from . import feed_http

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS_PER_SOURCE = 16
ATOM = "{http://www.w3.org/2005/Atom}"
DC = "{http://purl.org/dc/elements/1.1/}"


@dataclass(frozen=True)
class Publisher:
    key: str
    label: str
    feed: str
    page: str
    hosts: tuple[str, ...]


PUBLISHERS = (
    Publisher("hugging-face", "Hugging Face Blog", "https://huggingface.co/blog/feed.xml",
              "https://huggingface.co/blog", ("huggingface.co",)),
    Publisher("simon-willison", "Simon Willison", "https://simonwillison.net/tags/llms.atom",
              "https://simonwillison.net/tags/llms/", ("simonwillison.net", "feeds.simonwillison.net")),
    Publisher("mit-news-ai", "MIT News AI", "https://news.mit.edu/rss/topic/artificial-intelligence2",
              "https://news.mit.edu/topic/artificial-intelligence2", ("news.mit.edu",)),
    Publisher("google-deepmind", "Google DeepMind News", "https://deepmind.google/blog/rss.xml",
              "https://deepmind.google/blog/", ("deepmind.google",)),
)
BY_KEY = {p.key: p for p in PUBLISHERS}
BY_LABEL = {p.label: p for p in PUBLISHERS}
TERMINAL = {"ready", "empty"}
STATUS_LABELS = {"ready": "Updated", "empty": "No articles in the current feed",
                 "blocked": "Feed access denied or deferred", "rate_limited": "Feed rate limited",
                 "unavailable": "Feed unavailable", "timeout": "Feed timed out",
                 "invalid": "Invalid or unsupported feed response",
                 "redirect_rejected": "Unexpected feed redirect", "too_large": "Feed exceeds size limit"}


@dataclass(frozen=True)
class FeedResult:
    source: Publisher
    status: str
    items: tuple[dict, ...] = ()
    http_status: int | None = None
    final_url: str = ""
    received_at: str = ""
    response_bytes: int = 0
    response_sha256: str = ""

    @property
    def label(self) -> str:
        return STATUS_LABELS[self.status]


class FeedInvalid(ValueError):
    pass


def allowed_url(source: Publisher, raw: str, base: str, *, feed: bool = False) -> str:
    """Allow only this publisher's known site origins and canonical HTTPS."""
    try:
        if (not isinstance(raw, str) or not raw or len(raw) > 2500
                or re.search(r"[\x00-\x20\\]", raw.strip())):
            return ""
        parts = urlsplit(urljoin(base, raw.strip()))
        if (parts.netloc.lower() not in source.hosts or parts.scheme not in {"http", "https"}
                or not parts.path or parts.path == "/" or (feed and parts.scheme != "https")):
            return ""
        return urlunsplit(("https", parts.netloc.lower(), parts.path, parts.query if feed else "", ""))
    except ValueError:
        return ""


class _Plain(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"}:
            self.ignored += 1
        elif not self.ignored and tag in {"p", "br", "li", "div", "h1", "h2", "h3"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template"} and self.ignored:
            self.ignored -= 1
        elif not self.ignored and tag in {"p", "li", "div"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)


def _plain(value: str, limit: int) -> str:
    parser = _Plain()
    parser.feed((value or "")[:24000])
    return " ".join("".join(parser.parts).split())[:limit]


def _node_text(node, *tags):
    for tag in tags:
        found = node.find(tag)
        if found is not None:
            text = "".join(found.itertext()).strip()
            if text:
                return text
    return ""


def feed_date(value: str) -> str:
    """Normalize timestamps to UTC, preserving calendar dates without fake time."""
    value = (value or "").strip()
    if len(value) == 10:
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return ""
    try:
        return parsed.astimezone(timezone.utc).isoformat() if parsed.tzinfo else parsed.date().isoformat()
    except (ValueError, OverflowError):
        return ""


def _item_id(source, url):
    return f"newsfeed-{source.key}-{sha256(url.encode('utf8')).hexdigest()[:24]}"


def parse_feed(source: Publisher, data: bytes, *, final_url: str | None = None) -> tuple[dict, ...]:
    """Parse RSS 2/Atom; no DTD, script, external article links or invented rows."""
    if len(data) > MAX_BYTES:
        raise FeedInvalid("oversized")
    if not data or b"\0" in data or re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.I):
        raise FeedInvalid("unsafe_xml")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise FeedInvalid("bad_xml") from error
    if root.tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise FeedInvalid("missing_channel")
        entries, atom = channel.findall("item"), False
    elif root.tag == ATOM + "feed":
        entries, atom = root.findall(ATOM + "entry"), True
    else:
        raise FeedInvalid("not_rss_or_atom")
    base = final_url or source.feed
    result = {}
    for node in entries[:180]:
        if atom:
            title = _plain(_node_text(node, ATOM + "title"), 300)
            links = [allowed_url(source, link.get("href", ""), base)
                     for link in node.findall(ATOM + "link") if link.get("rel", "alternate") == "alternate"]
            url = next((link for link in links if link), "")
            published = feed_date(_node_text(node, ATOM + "published"))
            updated = feed_date(_node_text(node, ATOM + "updated")) if not published else ""
            summary = _plain(_node_text(node, ATOM + "summary", ATOM + "content"), 1600)
            author = _plain(_node_text(node, ATOM + "author/" + ATOM + "name"), 160)
        else:
            title = _plain(_node_text(node, "title"), 300)
            url = allowed_url(source, _node_text(node, "link"), base)
            guid = node.find("guid")
            if not url and guid is not None and guid.get("isPermaLink", "true").lower() == "true":
                raw = (guid.text or "").strip()
                if raw.startswith(("https://", "http://", "/")):
                    url = allowed_url(source, raw, base)
            published = feed_date(_node_text(node, "pubDate", DC + "date"))
            updated = ""
            summary = _plain(_node_text(node, "description"), 1600)
            author = _plain(_node_text(node, DC + "creator", "author"), 160)
        if not title or not url:
            continue
        story = {"id": _item_id(source, url), "title": title, "source": source.label,
                 "source_key": source.key, "url": url, "desc": summary, "author": author,
                 "published": published or updated, "date_basis": "published" if published else (
                     "updated" if updated else "unknown")}
        if url not in result or story["published"] > result[url]["published"]:
            result[url] = story
    if entries and not result:
        raise FeedInvalid("no_usable_entries")
    return tuple(sorted(result.values(), key=lambda row: row["published"], reverse=True)[:MAX_ROWS_PER_SOURCE])


def _anonymous(request):
    request.headers.pop("Authorization", None)
    request.headers.pop("Cookie", None)
    return request


def _body_chunks(response):
    reader = getattr(getattr(response, "raw", None), "read1", None)
    if reader is not None:
        while chunk := reader(16384, decode_content=True):
            yield chunk
    else:
        yield from response.iter_content(16384)


def fetch_publisher(source: Publisher, *, http_get=None) -> FeedResult:
    url, deadline, seen = source.feed, time.monotonic() + 16, set()
    for _ in range(3):
        if time.monotonic() >= deadline:
            return FeedResult(source, "timeout", final_url=url)
        if url in seen:
            return FeedResult(source, "redirect_rejected", final_url=url)
        seen.add(url)
        response = None
        status = None
        try:
            response = feed_http.get(url, http_get=http_get, attempts=1, timeout=(4, 6),
                         allow_redirects=False, stream=True, auth=_anonymous,
                         headers={"User-Agent": "AI-Labs-News/1.0",
                                  "Accept": "application/rss+xml,application/atom+xml,application/xml,text/xml",
                                  "Accept-Encoding": "identity"})
            status = response.status_code
            actual = getattr(response, "url", url) or url
            if actual != url and not allowed_url(source, actual, url, feed=True):
                return FeedResult(source, "redirect_rejected", http_status=status, final_url=url)
            if status in {301, 302, 303, 307, 308}:
                destination = allowed_url(source, response.headers.get("Location", ""), url, feed=True)
                if not destination:
                    return FeedResult(source, "redirect_rejected", http_status=status, final_url=url)
                url = destination
                continue
            if status != 200:
                state = ("rate_limited" if status == 429 else "blocked" if status in {202, 401, 403, 451}
                         else "unavailable")
                return FeedResult(source, state, http_status=status, final_url=url)
            kind = str(response.headers.get("Content-Type", "")).partition(";")[0].strip().lower()
            if kind and kind not in {"application/rss+xml", "application/atom+xml", "application/xml", "text/xml"}:
                return FeedResult(source, "invalid", http_status=status, final_url=url)
            size = str(response.headers.get("Content-Length", ""))
            if size.isdigit() and int(size) > MAX_BYTES:
                return FeedResult(source, "too_large", http_status=status, final_url=url)
            raw = bytearray()
            for chunk in _body_chunks(response):
                if time.monotonic() >= deadline:
                    return FeedResult(source, "timeout", http_status=status, final_url=url)
                if len(raw) + len(chunk) > MAX_BYTES:
                    return FeedResult(source, "too_large", http_status=status, final_url=url)
                raw.extend(chunk)
            received_at = datetime.now(timezone.utc).isoformat()
            items = parse_feed(source, bytes(raw), final_url=actual)
            return FeedResult(source, "ready" if items else "empty", items, status,
                              actual, received_at, len(raw), sha256(raw).hexdigest())
        except FeedInvalid:
            return FeedResult(source, "invalid", http_status=status, final_url=url)
        except (requests.Timeout, TimeoutError):
            return FeedResult(source, "timeout", http_status=status, final_url=url)
        except (requests.RequestException, TransportError, OSError):
            return FeedResult(source, "unavailable", http_status=status, final_url=url)
        finally:
            if response is not None:
                response.close()
    return FeedResult(source, "redirect_rejected", final_url=url)


def fetch_publishers(keys=None) -> dict[str, FeedResult]:
    selected = [p for p in PUBLISHERS if keys is None or p.key in keys]
    if not selected:
        return {}
    with ThreadPoolExecutor(max_workers=len(selected)) as pool:
        results = list(pool.map(fetch_publisher, selected))
    return {res.source.key: res for res in results}


def active_items(values, key: str | None = None) -> list[dict]:
    """Keep legacy/malformed rows out of the active feed and AI context."""
    result, counts, seen = [], {}, set()
    for row in (values if isinstance(values, (list, tuple)) else ())[:MAX_ROWS_PER_SOURCE * 8]:
        if not isinstance(row, dict) or not isinstance(row.get("source_key"), str):
            continue
        source = BY_KEY.get(row["source_key"])
        if not source or (key and source.key != key) or row.get("source") != source.label:
            continue
        url, title, identifier = row.get("url"), row.get("title"), row.get("id")
        if (not isinstance(title, str) or not title.strip() or not isinstance(url, str)
                or allowed_url(source, url, source.page) != url or identifier != _item_id(source, url)
                or identifier in seen or counts.get(source.key, 0) >= MAX_ROWS_PER_SOURCE):
            continue
        seen.add(identifier)
        counts[source.key] = counts.get(source.key, 0) + 1
        result.append({**row, **{name: row.get(name) if isinstance(row.get(name), str) else ""
                                 for name in ("author", "desc", "published")}})
    return result


def cache_key(source_key):
    if source_key not in BY_KEY:
        raise ValueError("Unknown News source")
    return "news_publishers_v1_" + source_key
