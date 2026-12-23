"""Tools for the Data Agent (and other nodes) — plain HTTP, does NOT cost reasoning quota.

The Data Agent has two bounded discovery lanes: structured academic/news APIs and
the autonomous public-web collector in ``crew_web``.  Web pages are data, not
instructions, and every retrieved page carries a URL, timestamp and content hash.

The 8 paper sources complement each other with no role overlap:
- arXiv: newest by topic (sort submittedDate/relevance).
- Semantic Scholar: filter by citation count (sort citationCount) — papers with weight.
- OpenAlex: 250M+ works, good at long natural-language questions, has abstracts rebuilt
  from an inverted index.
- HF Papers search: keyword search + community upvotes — papers getting attention.
- Crossref: broad academic metadata (DOI/venue/year), covers journals that preprints lack.
- PubMed: biomedical (full abstracts via efetch).
- Europe PMC: European biomedical, with abstracts + citation counts.
- DOAJ: open-access journals — strong on health/environment.
Dedupe via arXiv id (dropping the version suffix), DOI and normalized title, since the
same paper appears across 3-4 sources with different ids.
"""
from __future__ import annotations

import html as _html
from datetime import datetime, timezone
from hashlib import sha256
from urllib.parse import unquote, urljoin, urlsplit
import re
import threading
import time

import requests

from . import services
from . import crew_web

PAPER_PROVIDERS = ("arxiv", "semantic", "openalex", "hf", "crossref", "pubmed", "europepmc", "doaj")


_ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*/\d{7})(?:v\d+)?", re.I)
_ARXIV_LINK = re.compile(r"^https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/"
                         r"((?:\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*/\d{7})(?:v\d+)?)(?:\.pdf)?(?:[?#]|$)", re.I)


def _norm_arxiv(aid: str) -> str:
    return re.sub(r"v\d+$", "", (aid or "").lower().strip())


def _norm_title(title: str) -> str:
    return re.sub(r"[\W_]+", "", (title or "").casefold())


def _doi(value: str) -> str:
    value = unquote(str(value or "").strip()).lower()
    value = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", value)
    return value if re.fullmatch(r"10\.\d{4,9}/[^\s?#]+", value) else ""


def _identity(p: dict) -> tuple[str, str, bool]:
    field = str(p.get("arxiv_id") or "").strip().lower()
    # Some legacy imported rows use nonstandard local tokens. These are
    # conflict markers, not proof of an arXiv work or safe fetch target.
    link = _ARXIV_LINK.match(str(p.get("url") or ""))
    linked = link[1].lower() if link else ""
    direct_doi = _doi(p.get("doi"))
    url = str(p.get("url") or "")
    url_doi = _doi(urlsplit(url).path.lstrip("/")) if re.match(r"^https?://(?:dx\.)?doi\.org/", url, re.I) else ""
    doi = direct_doi or url_doi
    alias = doi.removeprefix("10.48550/arxiv.") if doi.startswith("10.48550/arxiv.") else ""
    aids = [aid for aid in (field, linked, alias) if aid]
    conflict = bool((direct_doi and url_doi and direct_doi != url_doi)
                    or len({_norm_arxiv(aid) for aid in aids}) > 1
                    or len({aid for aid in aids if re.search(r"v\d+$", aid)}) > 1)
    return field or linked or alias, doi, conflict


def _has_version(aid):
    return bool(re.search(r"v\d+$", aid))


def _provenance(text, scope, **fields):
    return dict(text_scope=scope, text_sha256=sha256(text.encode("utf8")).hexdigest(), **fields)


def normalize_paper(paper: dict) -> dict:
    """Canonicalize fields without labelling imported text as freshly retrieved."""
    from . import crew_metadata
    supplied_precision = paper.get("published_precision")
    paper = crew_metadata.normalize(paper)
    aid, doi, conflict = _identity(paper)
    if aid and not paper.get("arxiv_id") and _ARXIV_ID.fullmatch(aid):
        paper["arxiv_id"] = aid
    if doi:
        paper["doi"] = doi
    if conflict:
        paper["identity_status"] = "unresolved"
        paper["identity_conflict"] = True
    # Older adapters fabricated January 1 from a year. Do not silently
    # certify these cached values as exact unless precision was recorded.
    legacy = {"Crossref", "PubMed", "Europe PMC", "DOAJ"}
    if (not supplied_precision and paper.get("source") in legacy
            and re.fullmatch(r"[12]\d{3}-01-01", paper.get("published") or "")):
        paper["published_legacy"] = paper["published"]
        paper["published"] = paper["published"][:4]
        paper["published_precision"] = "year"
    text_keys = [key for key in ("extended", "full_text") if str(paper.get(key) or "").strip()]
    if text_keys:
        key = max(text_keys, key=lambda k: len(paper[k]))
        paper["extended"] = paper[key]
        if key == "full_text" or not isinstance(paper.get("extended_provenance"), dict):
            scope = "provided_fulltext" if key == "full_text" else (
                paper.get("text_scope") if paper.get("text_scope") in
                {"retrieved_excerpt", "retrieved_page_text", "provided_fulltext", "provided_excerpt"}
                else "provided_excerpt")
            fields = {"binding": "provided_record"}
            if paper.get("source") == "Web" and scope.startswith("retrieved_"):
                for field in ("retrieved_at", "raw_sha256"):
                    if paper.get(field):
                        fields[field] = paper[field]
                fields["source_url"] = paper.get("url")
                fields["binding"] = "saved_web_record"
            paper["extended_provenance"] = _provenance(paper["extended"], scope, **fields)
        paper.pop("full_text", None)
    return paper


def paper_keys(p: dict) -> list[str]:
    """Index keys for lookup, not permission to merge across conflicts."""
    aid, doi, conflict = _identity(p)
    if conflict or p.get("identity_conflict"):
        return []
    keys = []
    if aid and _ARXIV_ID.fullmatch(aid):
        keys.append("arxiv:" + _norm_arxiv(aid))
    if doi:
        keys.append("doi:" + doi)
    if p.get("source") == "Web":
        canonical = crew_web._canonical_url(p.get("url") or "")
        if canonical:
            keys.append("url:" + canonical)
        if p.get("content_sha256"):
            keys.append("content:" + p["content_sha256"])
    else:
        title = _norm_title(p.get("title") or "")
        if not keys and len(title) > 12:
            keys.append("title:" + title)
    return keys


def _match_papers(a: dict, b: dict) -> int:
    """Only a strong common key or matching weak provider record can link text."""
    aa, ad, ac = _identity(a)
    ba, bd, bc = _identity(b)
    if ac or bc or a.get("identity_conflict") or b.get("identity_conflict"):
        return 0
    if aa and ba and (_norm_arxiv(aa) != _norm_arxiv(ba)
                      or (aa != ba and _has_version(aa) and _has_version(ba))):
        return 0
    if ad and bd and ad != bd:
        return 0
    if ad and ad == bd:
        return 4
    if aa and ba and _ARXIV_ID.fullmatch(aa) and _ARXIV_ID.fullmatch(ba):
        return 4 if aa == ba else 3
    if a.get("source") == "Web" or b.get("source") == "Web":
        ka, kb = (set(paper_keys(row)) for row in (a, b))
        return 3 if any(k.startswith(("url:", "content:")) for k in ka & kb) else 0
    if a.get("id") and a["id"] == b.get("id") and a.get("source") == b.get("source"):
        return 2
    return 0


def paper_identity_conflicts(a: dict, b: dict) -> bool:
    aa, ad, ac = _identity(a)
    ba, bd, bc = _identity(b)
    return bool(ac or bc or a.get("identity_conflict") or b.get("identity_conflict")
                or (aa and ba and (_norm_arxiv(aa) != _norm_arxiv(ba)
                                   or (aa != ba and _has_version(aa) and _has_version(ba))))
                or (ad and bd and ad != bd))


def paper_identity_matches(a: dict, b: dict) -> bool:
    return a is b or _match_papers(a, b) > 0


def merge_papers(lists: list[list[dict]]) -> list[dict]:
    """Retain separate conflicts; never transfer text merely by shared title."""
    out = []
    for batch in lists:
        for item in batch or []:
            if not isinstance(item, dict) or not str(item.get("title") or "").strip():
                continue
            paper = normalize_paper(item)
            incoming, _, _ = _identity(paper)
            ranked = []
            for i, candidate in enumerate(out):
                previous, _, _ = _identity(candidate)
                # An unversioned representative must not absorb successive
                # explicit versions while retaining only their common base ID.
                if previous and not _has_version(previous) and _has_version(incoming):
                    continue
                if score := _match_papers(candidate, paper):
                    ranked.append((score, i))
            ranked.sort(key=lambda row: -row[0])
            # An unversioned alias may match several competing revisions.
            # It must not bridge them, nor arbitrarily attach its text to one.
            if not ranked or (len(ranked) > 1 and ranked[0][0] == ranked[1][0]):
                out.append(paper)
                continue
            current = out[ranked[0][1]]
            aa, _, _ = _identity(current)
            ba, _, _ = _identity(paper)
            version_match_for_extended = (aa == ba or not (_has_version(aa) or _has_version(ba)))
            for field, provenance in (("abstract", "abstract_provenance"), ("extended", "extended_provenance")):
                if current.get(field) or not paper.get(field) or (
                        field == "extended" and not version_match_for_extended):
                    continue
                current[field] = paper[field]
                origin = dict(paper.get(provenance) or _provenance(
                    paper[field], "abstract_only" if field == "abstract" else "provided_excerpt",
                    binding="provided_record"))
                origin["source_record_id"] = paper.get("id")
                if paper.get("url"):
                    origin.setdefault("source_url", paper["url"])
                if ba:
                    origin["source_arxiv_id"] = ba
                current[provenance] = origin
                if field == "abstract":
                    for name in ("text_source", "text_retrieved_at"):
                        if paper.get(name):
                            current[name] = paper[name]
            for name in ("pdf_url", "arxiv_id", "doi"):
                if not current.get(name) and paper.get(name):
                    current[name] = paper[name]
    return out


def _ascii_keywords(keywords: str) -> str:
    """A query variant of pure latin/number words only, for sources picky about
    non-ASCII input.

    Measured: Semantic Scholar returns EMPTY (no error) when the query contains
    accented text ("...reranker improve RAG dense retrieval which" → 0), while the
    condensed English version ("cross-encoder reranker") → 6 results.
    """
    words = [w for w in (keywords or "").split()
             if all((not c.isalpha()) or c.isascii() for c in w)]
    return " ".join(words)


def tool_search_web(keywords: str, *, max_results: int = 6, max_pages: int = 5,
                    max_depth: int = 1, stop=None,
                    audit: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    """Search and collect public web pages without a hard-coded domain allow-list.

    The returned pages use the same source record shape as papers, so the existing
    relevance, evidence and manuscript stages can process them.  ``audit`` is an
    optional caller-owned list used to persist the per-query crawl receipt.
    """
    pages, errors, receipt = crew_web.discover(
        keywords, max_results=max_results, max_pages=max_pages,
        max_depth=max_depth, stop=stop)
    if audit is not None:
        audit.append(receipt)
    return pages, errors


def tool_search_papers(keywords: str, per_source: int = 6,
                       year_from: int = 2017, *, include_web: bool = False,
                       web_max_results: int = 5, web_max_pages: int = 4,
                       web_max_depth: int = 1, stop=None,
                       web_audit: list[dict] | None = None,
                       sources: list[str] | None = None, year_to: int = 0,
                       http_get=None) -> tuple[list[dict], list[str]]:
    """Search academic sources and optionally autonomous public web, then dedupe.

    `year_from` defaults to 2017 (the deep learning era), not a recent year —
    because a strict year filter would drop every foundational paper (RLHF 2017,
    DPO 2023...), and a survey missing foundational papers is not a survey. The
    filtering step (with scores + citations) balances recent vs classic on its own.
    `keywords` is the condensed keyword string (crew.keyword_query) — both OpenAlex
    and HF search handle pure keyword strings well. Semantic Scholar often 429s so
    each source is wrapped separately: one failing source does not break the run.
    Sources picky about non-ASCII (S2, Crossref, PubMed, Europe PMC, DOAJ) use the
    condensed latin variant (_ascii_keywords).  ``include_web`` is explicit so
    low-level callers and offline tests retain the old API-only behavior; the
    desktop CrewWorker enables it for autonomous Labs runs.
    """
    kw = (keywords or "").strip()
    if not kw:
        return [], ["empty query"]
    lat = _ascii_keywords(kw) or kw
    selected = set(PAPER_PROVIDERS if sources is None else sources)
    if not selected or not selected <= set(PAPER_PROVIDERS):
        raise ValueError("Unknown or empty academic provider selection")
    # Timestamp actual successful responses, not imported records, cache hits or
    # the later source registration time. Multi-response providers share a batch
    # completion timestamp; this is explicitly not a publication/full-text date.
    received = []
    def observed_get(url, **kwargs):
        response = (http_get or requests.get)(url, **kwargs)
        if getattr(response, "status_code", None) == 200:
            received.append(datetime.now(timezone.utc).isoformat())
        return response
    transport = {"http_get": observed_get}
    upper_year = {"year_to": year_to} if year_to else {}
    # Keep provider calls sequential.  A desktop run can already hold search
    # responses and bounded page text; overlapping eight providers multiplies
    # memory pressure and makes cancellation less predictable.
    providers = [
        ("arxiv", lambda: services.fetch_arxiv(kw, max_results=per_source, sort_by="relevance", **transport)),
        ("semantic", lambda: services.fetch_semantic_scholar_hot(lat, year_from, per_source, **upper_year, **transport)),
        ("openalex", lambda: services.fetch_openalex_hot(kw, year_from, per_source, **upper_year, **transport)),
        ("hf", lambda: services.fetch_hf_search(kw, per_source, **transport)),
        ("crossref", lambda: services.fetch_crossref(lat, per_source, **transport)),
        ("pubmed", lambda: services.fetch_pubmed(lat, per_source, **transport)),
        ("europepmc", lambda: services.fetch_europepmc(lat, per_source, **transport)),
        ("doaj", lambda: services.fetch_doaj(lat, per_source, **transport)),
    ]
    got: list[list[dict]] = []
    errors: list[str] = []
    from .crew import CrewStopped
    from .budget import BudgetExhausted
    for name, fetch in providers:
        if name not in selected:
            continue
        if stop:
            stop()
        try:
            received.clear()
            batch = fetch() or []
            if received:
                batch = [dict(p, retrieved_at=received[-1],
                              retrieval_scope="provider_response_batch_completed",
                              retrieval_provider=name,
                              text_retrieved_at=received[-1] if p.get("abstract") else None,
                              text_source=name if p.get("abstract") else None,
                              abstract_provenance=_provenance(
                                  p["abstract"], "abstract_only", retrieved_at=received[-1],
                                  source_url=p.get("url"), source_arxiv_id=p.get("arxiv_id"),
                                  provider=name, binding="provider_response_batch")
                              if p.get("abstract") else None)
                         for p in batch]
            got.append(batch)
        except (CrewStopped, BudgetExhausted, crew_web.WebLimit):
            raise
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e}")
    if include_web:
        try:
            web_pages, web_errors = tool_search_web(
                kw, max_results=web_max_results, max_pages=web_max_pages,
                max_depth=web_max_depth, stop=stop, audit=web_audit)
            got.append(web_pages)
            errors.extend(f"web: {error}" for error in web_errors)
        except (ValueError, OSError) as exc:
            errors.append(f"web: {type(exc).__name__}: {exc}")
    return merge_papers(got), errors


def tool_news(query: str = "", limit: int = 10) -> list[dict]:
    """HackerNews/Dev.to stories already available in the app. Coarse keyword filter if given."""
    items: list[dict] = []
    try:
        items += services.fetch_hackernews("top", 25) or []
    except Exception:
        pass
    try:
        items += services.fetch_devto(20) or []
    except Exception:
        pass
    if query:
        words = [w.lower() for w in re.split(r"\s+", query.strip()) if len(w) > 2]
        items = [n for n in items
                 if any(w in (n.get("title", "") + " " + (n.get("desc") or "")).lower()
                        for w in words)]
    return items[: max(1, limit)]


def tool_trending(range_: str = "weekly", limit: int = 10) -> list[dict]:
    """Real GitHub trending repos (scrapes github.com/trending, with API fallback)."""
    try:
        return (services.fetch_trending(range_, "", limit) or [])[: max(1, limit)]
    except Exception:
        return []


def tool_abstract(arxiv_id: str) -> str:
    """Get the full abstract by arXiv id, for Evidence to verify citations.
    The arXiv API supports `id:` lookup so no new networking code is needed."""
    aid = (arxiv_id or "").strip()
    if not _ARXIV_ID.fullmatch(aid):
        return ""
    try:
        ps = services.fetch_arxiv(f"id:{aid}", max_results=1, sort_by="relevance") or []
    except Exception:
        return ""
    for p in ps:
        found = str(p.get("arxiv_id") or "").lower()
        if (found == aid.lower() if _has_version(aid) else _norm_arxiv(found) == _norm_arxiv(aid)):
            return p.get("abstract") or ""
    return ""


_AR5IV_GAP = 1.0
_ar5iv_lock = threading.Lock()
_ar5iv_last = [0.0]


def _strip_html(html: str) -> str:
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", _html.unescape(html)).strip()


def _document_id(url: str) -> str:
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.netloc not in {"ar5iv.org", "arxiv.org", "www.arxiv.org"}
                or not parts.path.startswith("/html/") or parts.query or parts.fragment):
            return ""
        candidate = parts.path.removeprefix("/html/")
        return candidate.lower() if _ARXIV_ID.fullmatch(candidate) else ""
    except ValueError:
        return ""


def tool_fulltext_record(arxiv_id: str, max_chars: int = 18000, *, http_get=None, stop=None) -> dict | None:
    """Retrieve an excerpt with bounded bytes and a version-bound source receipt."""
    aid = str(arxiv_id or "").strip().lower()
    if not _ARXIV_ID.fullmatch(aid):
        return None
    url = f"https://ar5iv.org/html/{aid}"

    def matches(url):
        found = _document_id(url)
        return bool(found and (found == aid if _has_version(aid) else _norm_arxiv(found) == aid))

    for _ in range(2):
        if stop:
            stop()
        with _ar5iv_lock:
            wait = _AR5IV_GAP - (time.monotonic() - _ar5iv_last[0])
            if wait > 0:
                time.sleep(wait)
            _ar5iv_last[0] = time.monotonic()
        if stop:
            stop()
        response = (http_get or requests.get)(url, timeout=(5, 25), stream=True, allow_redirects=False,
                                              headers={"User-Agent": "AI-Labs/1.0"})
        try:
            status = getattr(response, "status_code", 200)
            if status in {301, 302, 303, 307, 308}:
                destination = urljoin(url, response.headers.get("Location", ""))
                if destination == url or not matches(destination):
                    raise ValueError("ar5iv_redirect_identity_unresolved")
                url = destination
                continue
            if status in {404, 410}:
                return None
            response.raise_for_status()
            if status != 200:
                raise ValueError(f"ar5iv_unexpected_http_{status}")
            final_url = getattr(response, "url", "") or url
            if not matches(final_url):
                raise ValueError("ar5iv_response_identity_unresolved")
            content_type = getattr(response, "headers", {}).get("Content-Type", "").lower()
            if content_type and not any(fmt in content_type for fmt in ("text/html", "application/xhtml")):
                raise ValueError("ar5iv_non_html_response")
            stream = getattr(response, "iter_content", None)
            raw = bytearray()
            for chunk in (stream(chunk_size=32_768) if stream else [response.text.encode("utf8")]):
                if stop:
                    stop()
                if len(raw) + len(chunk) > crew_web.MAX_RESPONSE_BYTES:
                    raise ValueError("ar5iv_response_exceeds_byte_limit")
                raw.extend(chunk)
            html = bytes(raw).decode("utf8", errors="replace")
            retrieved_at = datetime.now(timezone.utc).isoformat()
            break
        finally:
            if close := getattr(response, "close", None):
                close()
    else:
        raise ValueError("ar5iv_redirect_limit")
    sections: list[tuple[str, str]] = []
    for part in re.split(r"<section[^>]*>", html)[1:]:
        m = re.search(r"<h2[^>]*>(.*?)</h2>", part, re.S)
        title = _strip_html(m.group(1)) if m else ""
        txt = _strip_html(part)
        if len(txt) > 200:
            sections.append((title, txt))
    if not sections:
        return None
    # Preserve methods, evaluations and limitations instead of retaining only
    # the opening and conclusion. Keep a fair share for each available section.
    important = ("method", "approach", "experiment", "evaluat", "result", "limitation", "discuss", "conclu", "intro")
    selected = [(h, t) for h, t in sections if any(key in h.lower() for key in important)] or sections
    unique, seen = [], set()
    for heading, text in selected:
        fingerprint = text[:300]
        if fingerprint not in seen:
            unique.append((heading or "Untitled section", text))
            seen.add(fingerprint)
    max_chars = max(0, int(max_chars))
    share = max(0, max_chars // max(1, len(unique)) - 100)
    text = "\n\n".join(section[:share] for _, section in unique)[:max_chars].strip()
    if not text:
        return None
    resolved = _document_id(final_url)
    return {"text": text,
            "provenance": _provenance(text, "retrieved_excerpt", source_url=final_url,
                requested_version=aid, resolved_version=resolved,
                response_sha256=sha256(raw).hexdigest(), retrieved_at=retrieved_at,
                binding="provider_document_url")}


def tool_fulltext(arxiv_id: str, max_chars: int = 18000) -> str:
    """Compatibility adapter: old callers receive text; literature uses receipt."""
    try:
        result = tool_fulltext_record(arxiv_id, max_chars)
    except (ValueError, OSError, requests.RequestException):
        return ""
    return result["text"] if result else ""


def brief_papers(papers: list[dict], abstract_chars: int = 500,
                 max_items: int = 16, extended_chars: int = 1200) -> list[dict]:
    """Condense the paper list into a digest for the model to read (character limits so
    it fits the context of even a 32k model). Papers with `extended` (full-text excerpt)
    include it — that is the main citation source for Evidence, since abstracts are too
    short to verify details."""
    out = []
    for i, p in enumerate((papers or [])[: max_items], 1):
        out.append({
            "idx": i,
            "id": p.get("id"),
            "title": (p.get("title") or "")[: 180],
            "authors": (p.get("authors") or [])[: 4],
            "year": (p.get("published") or "")[: 4],
            "citations": p.get("citations", 0),
            "venue": p.get("venue", ""),
            "url": p.get("url", ""),
            "abstract": (p.get("abstract") or "")[: abstract_chars],
            "extended": (p.get("extended") or "")[: extended_chars],
        })
    return out


def tool_workspace_files(action: str = "list", path: str = "", content: str = "",
                         *, base=None, overwrite: bool = False) -> dict:
    """Local file I/O, no inference quota. Writes create files unless approved."""
    from . import workspace as WS
    if action == "list":
        return {"files": WS.list_files(path, base=base)}
    if action == "read":
        text = WS.read_text(path, base=base)
        return {"path": path, "content": text[:60000], "truncated": len(text) > 60000}
    if action == "write":
        p = WS.write_text(path, content, base=base, overwrite=overwrite)
        return {"path": path, "written": True, "bytes": p.stat().st_size}
    raise ValueError(f"Unknown workspace action: {action}")
