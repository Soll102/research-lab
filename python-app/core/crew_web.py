"""Public-web tools for Labs. Source domains are discovered, never allow-listed.

HTTP is stateless and uses validated, pinned public IP addresses, verified TLS,
manual redirects and bounded reads. Pages, PDF excerpts and structured text are
data only: this module never executes page scripts or downloaded programs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from html import unescape
from html.parser import HTMLParser
import base64
import csv
import hashlib
import http.client
import ipaddress
import io
import json
import os
import re
import socket
import ssl
import time
from urllib.parse import parse_qs, unquote_plus, urlencode, urljoin, urlsplit, urlunsplit
from urllib import robotparser
import xml.etree.ElementTree as ET

from .content_safety import check_content

USER_AGENT = "ResearchLabBot/1.0"
MAX_RESPONSE_BYTES = 2_000_000
MAX_TEXT_CHARS = 28_000
MAX_LINKS_PER_PAGE = 50
MAX_SEARCH_HTML = 1_000_000
MAX_PDF_PAGES = 30
REDIRECTS = {301, 302, 303, 307, 308}
DATA_TYPES = {"application/json": ".json", "text/csv": ".csv",
              "application/csv": ".csv", "text/tab-separated-values": ".tsv",
              "application/x-ndjson": ".jsonl"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_url(url: str, base: str = "") -> str:
    try:
        if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\x00-\x20\\]", url.strip()):
            return ""
        parts = urlsplit(urljoin(base, url.strip()))
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            return ""
        port = parts.port
        host = parts.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if ":" in host:
            host = "[" + host + "]"
        authority = host + (f":{port}" if port and port != (443 if parts.scheme == "https" else 80) else "")
        return urlunsplit((parts.scheme, authority, parts.path or "/", parts.query, ""))
    except (ValueError, UnicodeError):
        return ""


def _addresses(url: str) -> list[str]:
    """Resolve once; all answers must be global. The connection uses this IP."""
    url = _canonical_url(url)
    if not url:
        raise ValueError("blocked_non_public_url")
    parts = urlsplit(url)
    host = parts.hostname
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("blocked_non_public_url")
    try:
        resolved = [str(ipaddress.ip_address(host))]
    except ValueError:
        resolved = list(dict.fromkeys(item[4][0] for item in socket.getaddrinfo(
            host, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM)))
    if not resolved or any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast
                           for ip in resolved):
        raise ValueError("blocked_non_public_url")
    return resolved


def _public_url(url: str) -> bool:
    try:
        return bool(_addresses(url))
    except (ValueError, OSError):
        return False


class WebLimit(RuntimeError):
    """A code-owned collection budget was exhausted."""


@dataclass
class Response:
    url: str
    status: int
    headers: dict[str, str]
    data: bytes
    truncated: bool = False


class WebClient:
    def __init__(self, *, stop=None, seconds: float = 120, max_requests: int = 50):
        self.stop = stop
        self.deadline = time.monotonic() + max(1, seconds)
        self.max_requests = max_requests
        self.requests = 0
        self.bytes = 0
        self.robots: dict[str, robotparser.RobotFileParser | bool] = {}
        self.last_request: dict[str, float] = {}

    def check(self):
        if self.stop:
            self.stop()  # CrewStopped and CrewTimedOut must propagate unchanged.
        if time.monotonic() >= self.deadline:
            raise WebLimit("collection_time_limit")

    def _request(self, url: str, max_bytes: int) -> Response:
        check_content(unquote_plus(url))
        self.check()
        if self.requests >= self.max_requests:
            raise WebLimit("http_request_limit")
        addresses = _addresses(url)
        self.check()
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port or (443 if parts.scheme == "https" else 80)
        timeout = min(12.0, max(0.1, self.deadline - time.monotonic()))
        self.requests += 1
        connection = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            # Pin the validated IP. The Host header and TLS SNI/certificate
            # checks retain the original hostname. No proxy, cookie jar or
            # environment credentials are inherited by this public collector.
            connection.sock = socket.create_connection((addresses[0], port), timeout=timeout)
            if parts.scheme == "https":
                connection.sock = ssl.create_default_context().wrap_socket(connection.sock, server_hostname=host)
            transport = connection.sock
            self.check()
            connection.request("GET", urlunsplit(("", "", parts.path or "/", parts.query, "")),
                               headers={"Host": parts.netloc, "User-Agent": USER_AGENT,
                                        "Accept": "*/*", "Accept-Encoding": "identity", "Connection": "close"})
            response = connection.getresponse()
            headers = {k.lower(): v for k, v in response.getheaders()}
            data = bytearray()
            # Redirect bodies are irrelevant. Bodies, including error pages,
            # never grow beyond the selected bound plus one byte.
            if response.status not in REDIRECTS:
                while len(data) <= max_bytes:
                    self.check()
                    # read1 can finish a Content-Length response and close its
                    # socket while still returning the final nonempty chunk.
                    # Do not set a timeout on that closed Windows socket.
                    if response.isclosed():
                        break
                    transport.settimeout(min(3.0, max(0.1, self.deadline - time.monotonic())))
                    chunk = response.read1(min(32_768, max_bytes + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
            self.bytes += len(data)
            return Response(url, response.status, headers, bytes(data[:max_bytes]), len(data) > max_bytes)
        finally:
            connection.close()

    def _allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self.robots:
            response = self.get(origin + "/robots.txt", robots=False, max_bytes=256_000)
            if response.status in {404, 410}:
                self.robots[origin] = True
            elif response.status != 200 or response.truncated:
                self.robots[origin] = False
            else:
                parser = robotparser.RobotFileParser()
                parser.set_url(origin + "/robots.txt")
                parser.parse(_decode(response).splitlines())
                self.robots[origin] = parser
        policy = self.robots[origin]
        # Evaluate per path, not once for the entire origin.
        if isinstance(policy, bool):
            return policy
        if not policy.can_fetch(USER_AGENT, url):
            return False
        gap = max(0.5, min(float(policy.crawl_delay(USER_AGENT) or 0.5), 30))
        remaining = self.last_request.get(origin, 0) + gap - time.monotonic()
        while remaining > 0:
            self.check()
            time.sleep(min(0.1, remaining))
            remaining = self.last_request.get(origin, 0) + gap - time.monotonic()
        return True

    def get(self, url: str, *, robots: bool = True, max_bytes: int = MAX_RESPONSE_BYTES) -> Response:
        current = _canonical_url(url)
        for _ in range(6):
            self.check()
            if not current:
                raise ValueError("invalid_url")
            check_content(unquote_plus(current))
            # Public address validation also occurs inside _request, immediately
            # before the pinned connection. A redirect cannot bypass it.
            if robots and not self._allowed(current):
                raise ValueError("robots_denied_or_unavailable")
            response = self._request(current, max_bytes)
            self.last_request[f"{urlsplit(current).scheme}://{urlsplit(current).netloc}"] = time.monotonic()
            if response.status not in REDIRECTS:
                return response
            target = response.headers.get("location")
            current = _canonical_url(target, current) if target else ""
        raise ValueError("redirect_limit")


def _decode(response: Response) -> str:
    charset = re.search(r"charset\s*=\s*[\"']?([\w-]+)", response.headers.get("content-type", ""), re.I)
    encoding = charset.group(1) if charset else "utf-8-sig"
    try:
        return response.data.decode(encoding, errors="replace")
    except LookupError:
        return response.data.decode("utf-8", errors="replace")


def _clean_text(value: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[\t\r ]+", " ", unescape(value or ""))).strip()


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text, self.article, self.title, self.links = [], [], [], []
        self.meta: dict[str, list[str]] = {}
        self._skip: list[str] = []
        self._main = 0
        self._in_title = False
        self._anchor = ""
        self._label: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"script", "style", "noscript", "svg", "template", "nav", "footer", "form"}:
            self._skip.append(tag)
        if self._skip:
            return
        if tag in {"main", "article"}:
            self._main += 1
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            self.meta.setdefault(name, []).append((attrs.get("content") or "")[:1000])
        if tag == "a" and attrs.get("href"):
            self._anchor, self._label = attrs["href"], []
        if tag in {"div", "p", "section", "h1", "h2", "h3", "li", "br", "tr", "pre", "blockquote"}:
            self._append("\n")
        elif tag in {"td", "th"}:
            self._append(" | ")

    def handle_endtag(self, tag):
        if self._skip:
            if tag == self._skip[-1]:
                self._skip.pop()
            return
        if tag in {"main", "article"}:
            self._main = max(0, self._main - 1)
        if tag == "title":
            self._in_title = False
        if tag == "a" and self._anchor:
            if len(self.links) < MAX_LINKS_PER_PAGE:
                self.links.append((self._anchor, _clean_text(" ".join(self._label))[:180]))
            self._anchor, self._label = "", []
        if tag in {"div", "p", "h1", "h2", "h3", "li", "tr", "pre", "blockquote"}:
            self._append("\n")

    def _append(self, text):
        self.text.append(text)
        if self._main:
            self.article.append(text)

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title.append(data)
        if self._anchor:
            self._label.append(data)
        self._append(data)


def _redirect_target(url: str) -> str:
    parts = urlsplit(urljoin("https://duckduckgo.com", url))
    host = (parts.hostname or "").lower()
    query = parse_qs(parts.query)
    if host == "duckduckgo.com" or host.endswith(".duckduckgo.com"):
        return query.get("uddg", [url])[0]
    if host in {"bing.com", "www.bing.com"} and parts.path.startswith("/ck/a"):
        encoded = query.get("u", [""])[0]
        if encoded.startswith("a1"):
            try:
                return base64.urlsafe_b64decode(encoded[2:] + "=" * (-len(encoded[2:]) % 4)).decode("utf8")
            except (ValueError, UnicodeError):
                return ""
    return url


class _SearchParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results, self._text = [], []
        self._href = ""
        self._snippet_depth = 0
        self._snippet_text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self._snippet_depth:
            if tag not in {"br", "img", "input", "meta", "link", "hr", "wbr"}:
                self._snippet_depth += 1
        elif "result__snippet" in (attrs.get("class") or "").split():
            self._snippet_depth, self._snippet_text = 1, []
        if tag == "a" and set((attrs.get("class") or "").split()) & {"result__a", "result-link"}:
            self._href, self._text = attrs.get("href") or "", []

    def handle_data(self, data):
        if self._snippet_depth:
            self._snippet_text.append(data)
        if self._href:
            self._text.append(data)

    def handle_endtag(self, tag):
        if self._snippet_depth:
            self._snippet_depth -= 1
            if not self._snippet_depth and self.results:
                self.results[-1]["snippet"] = _clean_text(" ".join(self._snippet_text))[:600]
        if tag == "a" and self._href:
            self.results.append({"url": _redirect_target(self._href),
                                 "title": _clean_text(" ".join(self._text))[:300], "snippet": ""})
            self._href = ""


def _query_sites(query: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Explicit query scope, not an application-wide source-domain allow-list."""
    include, exclude = [], []
    for negative, value in re.findall(r"(?<!\S)(-?)site:([^\s\"']+)", query, re.I):
        value = value.rstrip(",;)").lstrip(".")
        normalized = _canonical_url(value if "://" in value else "https://" + value)
        if normalized:
            parts = urlsplit(normalized)
            (exclude if negative else include).append((parts.hostname, parts.path.rstrip("/")))
    return include, exclude


def _matches_sites(url: str, sites) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return any((host == domain or host.endswith("." + domain)) and parts.path.startswith(path)
               for domain, path in sites)


def _search_relevance(row: dict, query: str) -> tuple[bool, float, str]:
    """Conservative lexical gate for index hits, NOT a semantic evidence verdict.

    Explicit site filters are checked separately. Do not treat URL/domain words
    alone as topical support, or popular homepages as evidence for every topic.
    Multilingual tokens are preserved; low recall is visible rather than padded.
    """
    query = re.sub(r"(?<!\S)-?(?:site|filetype):\S+", " ", query, flags=re.I)
    stop = {"a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "how",
            "in", "is", "it", "of", "on", "or", "the", "to", "with", "what", "which",
            "paper", "papers", "research", "study", "studies", "review", "survey"}
    tokenize = lambda value: set(re.findall(r"[^\W_]{2,}", str(value).casefold(), re.UNICODE))
    terms = tokenize(query) - stop
    if not terms:
        return True, 0.0, "scope_only_query"
    title = tokenize(row.get("title", ""))
    snippet = tokenize(row.get("snippet", ""))
    matched = terms & (title | snippet)
    minimum = 1 if len(terms) < 3 else 2
    if len(matched) < minimum:
        return False, 0.0, "insufficient_query_overlap"
    score = (2 * len(terms & title) + len(terms & snippet)) / (3 * len(terms))
    return True, round(score, 4), "lexical_match_not_evidence"


def search(query: str, *, max_results: int = 6, client: WebClient | None = None) -> tuple[list[dict], list[str]]:
    """Search indexes, with optional self-hosted SearXNG and keyless fallbacks."""
    check_content(query)
    query = str(query or "").strip()[:500]
    if not query:
        return [], ["empty query"]
    client = client or WebClient(seconds=45, max_requests=8)
    include_sites, exclude_sites = _query_sites(query)
    providers = []
    endpoint = os.environ.get("AI_LABS_SEARXNG_URL", "").strip()
    if endpoint:
        providers.append(("searxng", endpoint.rstrip("/") + "/search?" + urlencode({"q": query, "format": "json"})))
    providers.extend([
        ("duckduckgo", "https://html.duckduckgo.com/html/?" + urlencode({"q": query})),
        ("bing", "https://www.bing.com/search?" + urlencode({"q": query, "format": "rss"})),
    ])
    errors = []
    for engine, url in providers:
        client.check()
        try:
            response = client.get(url, robots=False, max_bytes=MAX_SEARCH_HTML)
            if response.status != 200:
                suffix = "_challenge_or_deferred" if response.status == 202 else ""
                raise ValueError(f"http_{response.status}{suffix}")
            if response.truncated:
                raise ValueError("search_response_too_large")
            if engine == "searxng":
                rows = json.loads(_decode(response)).get("results", [])
                rows = [{"title": r.get("title", ""), "url": r.get("url", ""),
                         "snippet": r.get("content", "")} for r in rows[:40] if isinstance(r, dict)]
            elif engine == "bing":
                root = ET.fromstring(response.data)
                rows = [{"url": item.findtext("link", ""), "title": item.findtext("title", ""),
                         "snippet": item.findtext("description", "")} for item in root.findall(".//item")]
            else:
                parser = _SearchParser()
                parser.feed(_decode(response))
                rows = parser.results
            output, seen = [], set()
            site_rejected, relevance_rejected = 0, 0
            for row in rows[:40]:
                target = _canonical_url(row.get("url", ""))
                if not target or target in seen:
                    continue
                seen.add(target)
                if ((include_sites and not _matches_sites(target, include_sites))
                        or (exclude_sites and _matches_sites(target, exclude_sites))):
                    site_rejected += 1
                    continue
                keep, score, reason = _search_relevance(row, query)
                if not keep:
                    relevance_rejected += 1
                    continue
                output.append({"url": target, "title": str(row.get("title") or target)[:300],
                               "snippet": str(row.get("snippet") or "")[:600], "search_engine": engine,
                               "relevance_score": score, "relevance_basis": reason,
                               "text_scope": "search_snippet", "evidence": False})
            output.sort(key=lambda item: -item["relevance_score"])
            if relevance_rejected:
                errors.append(f"{engine}: irrelevant_hits_filtered={relevance_rejected}")
            if output:
                return output[:max(1, min(max_results, 20))], errors
            if rows:
                status = "no_results_matching_site_filter" if site_rejected and not relevance_rejected else "no_relevant_results"
            else:
                body = _decode(response).casefold()
                status = "challenge_response" if any(marker in body for marker in (
                    "anomaly.js", "captcha", "verify you are human", "unusual traffic")) else "empty_index_results"
            errors.append(f"{engine}: {status}")
        except (ValueError, OSError, http.client.HTTPException, ET.ParseError) as exc:
            errors.append(f"{engine}: {type(exc).__name__}: {str(exc)[:100]}")
    return [], errors


@dataclass
class _Fetch:
    record: dict | None
    links: list[str]
    error: str = ""
    data: bytes = b""
    extension: str = ""
    link_labels: list[dict] = field(default_factory=list)


def fetch(url: str, *, client: WebClient | None = None) -> _Fetch:
    from .crew import CrewStopped
    from .budget import BudgetExhausted
    client = client or WebClient()
    try:
        response = client.get(url)
        if response.status != 200:
            return _Fetch(None, [], f"http_{response.status}")
        content_type = response.headers.get("content-type", "").lower().split(";", 1)[0].strip()
        extension = DATA_TYPES.get(content_type, "")
        suffix = "." + urlsplit(response.url).path.rsplit(".", 1)[-1].lower()
        if content_type in {"application/octet-stream", "text/plain"} and suffix in {".csv", ".tsv", ".json", ".jsonl"}:
            extension = suffix
        links, labels, title, authors, published = [], [], "", [], ""
        truncated = response.truncated
        if content_type == "application/pdf" or response.data[:5] == b"%PDF-":
            if truncated:
                return _Fetch(None, [], "pdf_exceeds_byte_limit")
            import fitz
            with fitz.open(stream=response.data, filetype="pdf") as document:
                parts, length = [], 0
                title = str((document.metadata or {}).get("title") or "")[:300]
                for page in document:
                    client.check()
                    parts.append(page.get_text()[:MAX_TEXT_CHARS - length])
                    length += len(parts[-1])
                    if length >= MAX_TEXT_CHARS or len(parts) >= MAX_PDF_PAGES:
                        truncated = True
                        break
                text = "\n\n".join(parts)
        elif "html" in content_type or (not content_type and response.data.lstrip().startswith(b"<")):
            parser = _PageParser()
            parser.feed(_decode(response))
            article = _clean_text("".join(parser.article))
            text = article if len(article.split()) >= 20 else _clean_text("".join(parser.text))
            title = " ".join(parser.meta.get("citation_title") or parser.meta.get("og:title") or parser.title)[:300]
            authors = parser.meta.get("citation_author") or parser.meta.get("author") or []
            for key in ("article:published_time", "citation_publication_date", "date", "datepublished"):
                raw = (parser.meta.get(key) or [""])[0]
                try:
                    published = date.fromisoformat(raw[:10].replace("/", "-")).isoformat()
                    break
                except ValueError:
                    pass
            for href, label in parser.links:
                target = _canonical_url(href, response.url)
                if target and target != response.url and target not in links:
                    links.append(target)
                    labels.append({"url": target, "title": label})
        elif content_type.startswith("text/") or extension or content_type in {"application/xml", "application/rss+xml"}:
            text = _decode(response)
            if not extension and content_type == "text/plain":
                extension = ".txt"
            if extension and truncated:
                return _Fetch(None, [], "dataset_exceeds_byte_limit")
        else:
            return _Fetch(None, [], f"unsupported_content_type:{content_type[:60]}")
        truncated = truncated or len(text) > MAX_TEXT_CHARS
        profile = {}
        if extension == ".json":
            value = json.loads(text)
            profile = {"format": "json", "top_level": type(value).__name__,
                       "items": len(value) if isinstance(value, (dict, list)) else None}
        elif extension in {".csv", ".tsv"}:
            reader = csv.reader(io.StringIO(text), delimiter="\t" if extension == ".tsv" else ",")
            header = next(reader, [])
            rows = sum(1 for _ in reader)
            profile = {"format": extension[1:], "columns": header[:40], "data_rows": rows}
        elif extension == ".jsonl":
            rows = 0
            for line in text.splitlines():
                if line.strip():
                    json.loads(line)
                    rows += 1
            profile = {"format": "jsonl", "data_rows": rows}
        text = text.strip()[:MAX_TEXT_CHARS]
        if re.match(r"^(?:just a moment|access denied|attention required|verify you are human|captcha)\b", title, re.I):
            return _Fetch(None, links, "blocked_or_dynamic_page", link_labels=labels)
        if not text or (not extension and len(text.split()) < 20):
            return _Fetch(None, links, "insufficient_text", link_labels=labels)
        digest = hashlib.sha256(text.encode("utf8")).hexdigest()
        record = {"id": "web-" + hashlib.sha256(response.url.encode()).hexdigest()[:20],
                  "source": "Web", "title": _clean_text(title) or response.url,
                  "url": response.url, "authors": authors, "published": published,
                  "abstract": text[:1200], "extended": text, "content_type": content_type,
                  "http_status": response.status, "retrieved_at": _now(), "content_sha256": digest,
                  "raw_sha256": hashlib.sha256(response.data).hexdigest(), "bytes": len(response.data),
                  "text_scope": "retrieved_excerpt" if truncated else "retrieved_page_text",
                  "truncated": truncated, "response_truncated": response.truncated,
                  "word_count": len(text.split()),
                  "data_profile": profile,
                  "kind": "web_dataset" if extension else "web_page"}
        return _Fetch(record, links, data=response.data, extension=extension, link_labels=labels)
    except (WebLimit, CrewStopped, BudgetExhausted):
        raise
    except (ValueError, OSError, http.client.HTTPException, ImportError, RuntimeError, csv.Error) as exc:
        return _Fetch(None, [], f"{type(exc).__name__}:{str(exc)[:160]}")


def discover(query: str, *, max_results: int = 6, max_pages: int = 5,
             max_depth: int = 1, stop=None) -> tuple[list[dict], list[str], dict]:
    """Convenience tool for a single bounded query; the controller uses search/fetch."""
    client = WebClient(stop=stop)
    records, errors = [], []
    audit = {"query": query, "started_at_utc": _now(), "search_results": [], "attempts": [],
             "policy": {"max_results": max_results, "max_pages": max_pages, "max_depth": max_depth}}
    results, errs = search(query, max_results=max_results, client=client)
    errors.extend(errs)
    audit["search_results"] = results
    queue = [(r["url"], 0, "search") for r in results]
    visited = set()
    while queue and len(visited) < max(1, min(max_pages, 20)):
        client.check()
        url, depth, parent = queue.pop(0)
        url = _canonical_url(url)
        if not url or url in visited:
            continue
        visited.add(url)
        result = fetch(url, client=client)
        audit["attempts"].append({"url": url, "parent": parent, "depth": depth,
                                  "status": "retrieved" if result.record else "skipped", "error": result.error})
        if result.error:
            errors.append(f"{url}: {result.error}")
        if result.record:
            records.append(dict(result.record, discovery_query=query, crawl_depth=depth, discovered_from=parent))
        if depth < max(0, min(max_depth, 2)):
            queue.extend((link, depth + 1, url) for link in result.links[:5] if link not in visited)
    audit.update(finished_at_utc=_now(), retrieved=len(records), visited=len(visited), http_requests=client.requests)
    return records, errors, audit
