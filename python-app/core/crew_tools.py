"""Tools for the Data Agent (and other nodes) — plain HTTP, does NOT cost reasoning quota.

The honest scope of the Data Agent in this app: only the free APIs already available
(8 paper sources + HN/Dev.to news + GitHub trending) and sklearn's bundled datasets.
NO general internet, NO downloading outside datasets — the data node's prompt must
state this limit clearly, otherwise the model will invent statistics.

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
import re
import threading
import time

import requests

from . import services


def _norm_arxiv(aid: str) -> str:
    """'2607.11933v2' -> '2607.11933'. The same paper across sources often drifts in
    version (v1/v2) — without normalizing, dedupe breaks."""
    return re.sub(r"v\d+$", "", (aid or "").lower().strip())


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (title or "").lower())


def normalize_paper(paper: dict) -> dict:
    """Copy source metadata and retain the richest supplied text alias.

    External callers commonly provide PDF text as ``full_text``. Normalize it
    once at the source boundary so every downstream role and evidence registry
    reads the same text through ``extended``. Explicit source content is never
    replaced by a shorter alias.
    """
    from . import crew_metadata
    paper = crew_metadata.normalize(paper)
    texts = [paper.get(key) for key in ("extended", "full_text")]
    texts = [text for text in texts if isinstance(text, str) and text.strip()]
    if texts:
        paper["extended"] = max(texts, key=len)
        paper.pop("full_text", None)  # avoid duplicating a complete paper in prompts
    if not paper.get("arxiv_id"):
        match = re.search(
            r"^https?://(?:www\.)?arxiv\.org/(?:abs|pdf|html)/"
            r"(\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+/\d{7}(?:v\d+)?)",
            str(paper.get("url") or ""), re.I)
        if match:
            paper["arxiv_id"] = match.group(1)
    return paper


def paper_keys(p: dict) -> list[str]:
    """The identity keys of a paper. Two records sharing ≥1 key are the same one."""
    keys: list[str] = []
    aid = _norm_arxiv(p.get("arxiv_id") or "")
    if aid:
        keys.append("arxiv:" + aid)
    doi = ""
    url = (p.get("url") or "").lower().strip()
    m = re.search(r"10\.\d{4,}/[^\s?#]+", url)
    if m:
        doi = m.group(0).rstrip(".,;)")
        keys.append("doi:" + doi)
    t = _norm_title(p.get("title") or "")
    if len(t) > 12:
        keys.append("title:" + t)
    return keys


def merge_papers(lists: list[list[dict]]) -> list[dict]:
    """Merge many paper lists, deduplicating. The first record wins (keeps its
    origin); but if a later record has an abstract the first lacks, fill it in —
    because digest/evidence live on abstracts."""
    pool: dict[str, dict] = {}
    order: list[str] = []

    def _put(p: dict) -> None:
        p = normalize_paper(p)
        keys = paper_keys(p)
        hit = next((k for k in keys if k in pool), "")
        if not hit:
            anchor = keys[0] if keys else f"noid:{len(order)}"
            pool[anchor] = dict(p)
            order.append(anchor)
            for k in keys[1:]:
                pool[k] = pool[anchor]
            return
        cur = pool[hit]
        if not (cur.get("abstract") or "") and (p.get("abstract") or ""):
            cur["abstract"] = p["abstract"]
        if not (cur.get("pdf_url") or "") and (p.get("pdf_url") or ""):
            cur["pdf_url"] = p["pdf_url"]
        if not cur.get("extended") and p.get("extended"):
            cur["extended"] = p["extended"]
        if not cur.get("arxiv_id") and p.get("arxiv_id"):
            cur["arxiv_id"] = p["arxiv_id"]
        for k in keys:
            pool[k] = cur

    for lst in lists:
        for p in lst or []:
            if isinstance(p, dict) and (p.get("title") or "").strip():
                _put(p)
    seen: set[str] = set()
    out = []
    for a in order:
        pid = id(pool[a])
        if pid not in seen:
            seen.add(pid)
            out.append(pool[a])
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


def tool_search_papers(keywords: str, per_source: int = 6,
                       year_from: int = 2017) -> tuple[list[dict], list[str]]:
    """Search all 8 paper sources, dedupe. Returns (papers, errors).

    `year_from` defaults to 2017 (the deep learning era), not a recent year —
    because a strict year filter would drop every foundational paper (RLHF 2017,
    DPO 2023...), and a survey missing foundational papers is not a survey. The
    filtering step (with scores + citations) balances recent vs classic on its own.
    `keywords` is the condensed keyword string (crew.keyword_query) — both OpenAlex
    and HF search handle pure keyword strings well. Semantic Scholar often 429s so
    each source is wrapped separately: one failing source does not break the run.
    Sources picky about non-ASCII (S2, Crossref, PubMed, Europe PMC, DOAJ) use the
    condensed latin variant (_ascii_keywords).
    """
    kw = (keywords or "").strip()
    if not kw:
        return [], ["empty query"]
    lat = _ascii_keywords(kw) or kw
    # These independent keyless lookups used to add eight network timeouts
    # together for every query. Keep provider order stable for deduplication,
    # while allowing a slow or unavailable provider to overlap the others.
    from concurrent.futures import ThreadPoolExecutor
    sources = [
        ("arxiv", lambda: services.fetch_arxiv(kw, max_results=per_source, sort_by="relevance")),
        ("semantic", lambda: services.fetch_semantic_scholar_hot(lat, year_from, per_source)),
        ("openalex", lambda: services.fetch_openalex_hot(kw, year_from, per_source)),
        ("hf", lambda: services.fetch_hf_search(kw, per_source)),
        ("crossref", lambda: services.fetch_crossref(lat, per_source)),
        ("pubmed", lambda: services.fetch_pubmed(lat, per_source)),
        ("europepmc", lambda: services.fetch_europepmc(lat, per_source)),
        ("doaj", lambda: services.fetch_doaj(lat, per_source)),
    ]
    got: list[list[dict]] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=len(sources), thread_name_prefix="paper-source") as pool:
        pending = [(name, pool.submit(fetch)) for name, fetch in sources]
        for name, future in pending:
            try:
                got.append(future.result() or [])
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}: {e}")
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
    if not aid:
        return ""
    try:
        ps = services.fetch_arxiv(f"id:{aid}", max_results=1, sort_by="relevance") or []
    except Exception:
        return ""
    for p in ps:
        if (p.get("arxiv_id") or "").lower().startswith(aid.lower()):
            return p.get("abstract") or ""
    return (ps[0].get("abstract") or "") if ps else ""


_AR5IV_GAP = 1.0
_ar5iv_lock = threading.Lock()
_ar5iv_last = [0.0]


def _strip_html(html: str) -> str:
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", _html.unescape(html)).strip()


def tool_fulltext(arxiv_id: str, max_chars: int = 18000) -> str:
    """Retrieve bounded section excerpts including methods, results and limits.

    Saved text is an excerpt, not a claim of full-paper coverage. Missing HTML
    returns an empty string so abstract-only scope remains visible.
    """
    # Preserve the requested paper version: table definitions can change
    # between revisions, particularly for a fixed numerical replication.
    aid = (arxiv_id or "").strip()
    if not aid:
        return ""
    with _ar5iv_lock:
        wait = _AR5IV_GAP - (time.monotonic() - _ar5iv_last[0])
    if wait > 0:
        time.sleep(wait)
    try:
        r = requests.get(f"https://ar5iv.org/html/{aid}", timeout=25,
                         headers={"User-Agent": "AI-Labs/1.0"})
        r.raise_for_status()
        html = r.text
    except Exception:
        return ""
    finally:
        with _ar5iv_lock:
            _ar5iv_last[0] = time.monotonic()
    sections: list[tuple[str, str]] = []
    for part in re.split(r"<section[^>]*>", html)[1:]:
        m = re.search(r"<h2[^>]*>(.*?)</h2>", part, re.S)
        title = _strip_html(m.group(1)) if m else ""
        txt = _strip_html(part)
        if len(txt) > 200:
            sections.append((title, txt))
    if not sections:
        return ""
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
    out = "\n\n".join(f"[{heading}; retrieved excerpt]\n{text[:share]}" for heading, text in unique)
    return out[:max_chars].strip()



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
