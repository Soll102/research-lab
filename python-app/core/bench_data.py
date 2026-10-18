"""Benchmark + new-model data from Artificial Analysis and OpenRouter.

Two sources, two different jobs — measured 2026-10-18, do not assume they are
interchangeable:

* **Artificial Analysis** (`/api/v2/data/llms/models`) — 704 rows. Covers models
  that no provider serves yet: 268 of them carry an intelligence score but *no
  pricing at all*, which is exactly the "announced, not released" set. This is
  the only source that can answer "what is coming".
  Does **not** keep OpenRouter's `:free` suffix, so app models must be matched by
  base slug.

* **OpenRouter** (`/api/v1/benchmarks`, `/api/v1/datasets/rankings-daily`) — uses
  the API key the app already has, so it needs no new credential. But
  `/benchmarks` returns **zero** `:free` rows: every app model is absent from its
  top 100. `rankings-daily` does carry free models.

Two rules this module exists to enforce:

1. A missing score is ``None``, never ``0``. AA has no row for three of the
   app's free models; printing 0 there would read as "measured, terrible"
   instead of "never evaluated".
2. Attribution is carried through, not dropped. AA requires attribution and
   OpenRouter's data is CC BY 4.0.

Nothing here renders UI and nothing here raises on bad input — a broken feed
yields an empty list so a page still paints.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from . import storage

__all__ = [
    "normalize_aa", "aa_unreleased", "normalize_or_bench",
    "rankings_newest", "first_seen", "match_app_models",
    "strip_date_suffix", "fetch_aa", "fetch_or_bench", "fetch_or_rankings",
    "or_free_models", "model_news_cards", "related_coverage",
    "model_articles", "seen_hit_ids",
    "AA_ATTR", "OR_ATTR", "AA_MODEL_PAGE",
    "CACHE_AA", "CACHE_OR_BENCH", "CACHE_OR_RANK",
]

AA_ATTR = "Data: Artificial Analysis (artificialanalysis.ai)"
OR_ATTR = "Source: OpenRouter (openrouter.ai/rankings) · CC BY 4.0"

AA_URL = "https://artificialanalysis.ai/api/v2/data/llms/models"
OR_BENCH_URL = "https://openrouter.ai/api/v1/benchmarks"
OR_RANK_URL = "https://openrouter.ai/api/v1/datasets/rankings-daily"

CACHE_AA = "bench_aa_models"
CACHE_OR_BENCH = "bench_or_benchmarks"
CACHE_OR_RANK = "bench_or_rankings"

# AA publishes many indices; the composite one is the headline number.
_INDEX = "artificial_analysis_intelligence_index"
_TITLE = "Intelligence Index"

# `dots-3-note-preview-20260813` -> `dots-3-note-preview`, and the
# hyphenated form `gpt-4o-2024-05-13` -> `gpt-4o`. OpenRouter pins every model to
# an exact snapshot; the app tracks the rolling `:free` alias, so the two only
# line up once the trailing date is removed. Both spellings occur.
_DATE_TAIL = re.compile(r"(?:-\d{8}|-\d{4}-\d{2}-\d{2})$")


def strip_date_suffix(slug: str) -> str:
    s = str(slug or "")
    return _DATE_TAIL.sub("", s)


def _num(v):
    return v if isinstance(v, (int, float)) else None


def _has_price(row: dict) -> bool:
    """True when the provider actually sells this model today.

    AA reports speed by *running* the model, so a released model always has
    price and speed together. Empty pricing is the signal that a model exists
    on paper but is not publicly served.
    """
    price = row.get("pricing") or {}
    return any(isinstance(v, (int, float)) and v for v in price.values())


def _aa_row(row: dict) -> dict | None:
    score = _num((row.get("evaluations") or {}).get(_INDEX))
    if score is None:
        return None
    return {
        "name": row.get("name") or row.get("slug") or "",
        "slug": row.get("slug") or "",
        "creator": (row.get("model_creator") or {}).get("name") or "",
        "score": score,
        "benchmark": _TITLE,
        "released": str(row.get("release_date") or ""),
        "available": _has_price(row),
        "tok_s": _num(row.get("median_output_tokens_per_second")),
        "source": "aa",
        "attribution": AA_ATTR,
    }


def _rows(payload) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def normalize_aa(payload) -> list[dict]:
    """AA payload -> scored models, best first. Rows without a score are dropped."""
    out = [m for m in (_aa_row(r) for r in _rows(payload)) if m]
    out.sort(key=lambda m: -m["score"])
    return out


def aa_unreleased(payload) -> list[dict]:
    """Scored but not publicly sold — the "coming soon" set, newest first."""
    out = [m for m in (_aa_row(r) for r in _rows(payload)) if m]
    out = [m for m in out if not m["available"]]
    out.sort(key=lambda m: (m["released"], -m["score"]), reverse=True)
    return out


def normalize_or_bench(payload) -> list[dict]:
    """OpenRouter /benchmarks -> scored models, best first.

    Keeps the citation the endpoint hands us; CC BY 4.0 requires it and the
    provider spells out the exact wording.
    """
    meta = payload.get("meta") if isinstance(payload, dict) else None
    attribution = (meta or {}).get("citation") or OR_ATTR
    out = []
    for r in _rows(payload):
        score = _num(r.get("intelligence_index"))
        if score is None:
            score = _num(r.get("coding_index"))
            title = "Coding Index"
        else:
            title = _TITLE
        if score is None:
            continue
        slug = str(r.get("model_permaslug") or "")
        out.append({
            "name": r.get("display_name") or slug,
            "slug": slug,
            "creator": (slug.split("/")[0] if "/" in slug else ""),
            "score": score,
            "benchmark": title,
            "released": "",
            "available": True,
            "tok_s": None,
            "source": "or",
            "attribution": attribution,
        })
    out.sort(key=lambda m: -m["score"])
    return out


def first_seen(payload) -> dict[str, str]:
    """model permaslug -> earliest date it appears in the window."""
    out: dict[str, str] = {}
    for r in _rows(payload):
        slug = str(r.get("model_permaslug") or "")
        date = str(r.get("date") or "")
        if not slug or slug == "other" or not date:
            continue
        if slug not in out or date < out[slug]:
            out[slug] = date
    return out


_FREE_SUFFIX = ":free"          # 5 characters — easy to miscount


def _display_name(leaf: str) -> tuple[str, bool]:
    """`nemotron-3.5-super-vl-20261015:free` -> `nemotron-3.5-super-vl`, True."""
    is_free = leaf.endswith(_FREE_SUFFIX)
    base = leaf[:-len(_FREE_SUFFIX)] if is_free else leaf
    return strip_date_suffix(base), is_free


def rankings_newest(payload, limit: int = 40) -> list[dict]:
    """Models that entered the ranking window most recently, newest first."""
    totals: dict[str, int] = {}
    for r in _rows(payload):
        slug = str(r.get("model_permaslug") or "")
        if not slug:
            continue
        try:
            n = int(r.get("total_tokens") or 0)
        except (TypeError, ValueError):
            n = 0
        totals[slug] = max(totals.get(slug, 0), n)

    rows = []
    for slug, date in first_seen(payload).items():
        leaf = slug.split("/")[-1] if "/" in slug else slug
        name, is_free = _display_name(leaf)
        rows.append({
            "slug": slug,
            # the raw permaslug is unreadable in a list: strip the pinned date
            # and keep the free flag separate.
            "name": name,
            "free": is_free,
            "first_seen": date,
            "tokens": totals.get(slug, 0),
            "source": "or",
            "attribution": OR_ATTR,
        })
    rows.sort(key=lambda m: (m["first_seen"], m["tokens"]), reverse=True)
    return rows[:max(0, int(limit))]


def _norm(s: str) -> str:
    """Compare model names across the two providers' spelling conventions.

    AA rewrites dots to dashes (`nemotron-3-5-super-vl`) while the app tracks
    OpenRouter's own id (`nemotron-3.5-super-vl:free`). Exact comparison never
    matches, and only *most* of the app's models appear in AA at all, so an exact
    lookup would silently leave every row unscored.
    """
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def match_app_models(aa_rows: list[dict], model_ids) -> list[dict]:
    """The app's own free models, annotated with whatever AA knows.

    Every requested id always comes back. `score` is ``None`` when AA has never
    evaluated it — never 0, because "not measured" must not read as "scored 0".
    """
    # AA slugs are not self-consistent: some carry the vendor prefix and others
    # do not (`nvidia-nemotron-3-ultra-550b-a55b` vs `nemotron-3-5-super-vl`), and
    # dots become dashes. So an exact key misses whichever half it does not fit.
    # Anchoring on "AA slug ends with the app's model name" matches both shapes
    # while staying narrow, since the app's names are specific enough that a
    # short suffix cannot collide with an unrelated model.
    by_suffix: dict[str, list[dict]] = {}
    for m in aa_rows or []:
        base = strip_date_suffix(str(m.get("slug") or ""))
        n = _norm(base)
        if len(n) >= 8:
            by_suffix.setdefault(n, []).append(m)

    out = []
    for mid in model_ids or []:
        leaf = str(mid).split("/")[-1]
        if leaf.endswith(_FREE_SUFFIX):
            leaf = leaf[:-len(_FREE_SUFFIX)]
        key = _norm(strip_date_suffix(leaf))
        cands: list[dict] = []
        if len(key) >= 8:
            cands = [m for n, lst in by_suffix.items()
                     if n.endswith(key) for m in lst]
        # reasoning / non-reasoning variants normalize differently and collide
        # here; the strongest measurement is the useful answer.
        info = max(cands, key=lambda m: m["score"]) if cands else None
        out.append({
            "id": mid,
            "name": leaf,
            "score": info["score"] if info else None,
            "benchmark": info["benchmark"] if info else _TITLE,
            "tok_s": (info or {}).get("tok_s"),
            "available": info["available"] if info else None,
            "attribution": AA_ATTR,
        })
    out.sort(key=lambda r: (-(r["score"] or -1), r["name"]))
    return out


def attach_aa_scores(rows: list[dict], aa_rows: list[dict]) -> list[dict]:
    """Fill benchmark scores onto OpenRouter rows wherever AA knows the model.

    OpenRouter's rankings carry usage, not scores — so a "new models" panel built
    from them alone would have no chart at all. AA scores exactly the models a
    launch audience cares about, including ones no provider sells yet, so this is
    the join that makes the panel plottable. Rows stay `score: None` when AA has
    never measured them.
    """
    out = []
    for r in rows or []:
        slug = str(r.get("slug") or "")
        leaf = slug.split("/")[-1]
        if leaf.endswith(_FREE_SUFFIX):
            leaf = leaf[:-len(_FREE_SUFFIX)]
        hit = match_app_models(aa_rows, [leaf])
        info = hit[0] if hit else {}
        merged = dict(r)
        merged["score"] = info.get("score")
        merged["benchmark"] = info.get("benchmark") or ""
        merged["tok_s"] = info.get("tok_s")
        out.append(merged)
    return out


def or_free_models(aa_rows: list[dict], or_rank_payload, app_ids,
                   limit: int = 100) -> list[dict]:
    """OpenRouter's `:free` models in panel-row shape: app models first, then
    every other free model the daily rankings saw, newest/traffic first.

    The `/benchmarks` endpoint is deliberately not consulted: it returns
    **zero** `:free` rows, so it can only describe models this app cannot
    run. `rankings-daily` carries real traffic and the `:free` flag — that
    is the set. Scores come from AA wherever it knows the model, and stay
    ``None`` (never 0) when it does not.
    """
    app_rows = match_app_models(aa_rows, app_ids or [])
    app_keys: set[str] = set()
    for mid in app_ids or []:
        leaf = str(mid).split("/")[-1]
        if leaf.endswith(_FREE_SUFFIX):
            leaf = leaf[:-len(_FREE_SUFFIX)]
        k = _norm(strip_date_suffix(leaf))
        if len(k) >= 8:
            app_keys.add(k)

    free = [r for r in rankings_newest(or_rank_payload, limit=limit)
            if r.get("free")]
    scored = attach_aa_scores(free, aa_rows)

    out = []
    for r in app_rows:
        mid = str(r.get("id") or "")
        out.append({
            "name": r.get("name") or mid,
            "score": r.get("score"),
            "benchmark": r.get("benchmark") or _TITLE,
            "tok_s": r.get("tok_s"),
            "released": "",
            "creator": mid.split("/")[0] if "/" in mid else "",
            "tokens": 0,
            "available": r.get("available"),
            "attribution": AA_ATTR,
        })
    for r in scored:
        slug = str(r.get("slug") or "")
        leaf = slug.split("/")[-1]
        if leaf.endswith(_FREE_SUFFIX):
            leaf = leaf[:-len(_FREE_SUFFIX)]
        k = _norm(strip_date_suffix(leaf))
        # a rankings row for a model the app already lists above -> skip
        if len(k) >= 8 and any(key.endswith(k) or k.endswith(key)
                               for key in app_keys):
            continue
        out.append({
            "name": r.get("name") or leaf,
            "score": r.get("score"),
            "benchmark": r.get("benchmark") or "",
            "tok_s": r.get("tok_s"),
            "released": (f"first seen {r['first_seen']}"
                         if r.get("first_seen") else ""),
            "creator": slug.split("/")[0] if "/" in slug else "",
            "tokens": r.get("tokens") or 0,
            "available": True,
            "attribution": r.get("attribution") or OR_ATTR,
        })
    return out


# --------------------------------------------------------------------------- #
# new models as NEWS, not as a table
# --------------------------------------------------------------------------- #
# A leaderboard says which model scores highest; it says nothing about what
# *changed* or what is *coming*. These helpers turn the two feeds into news
# cards: one per announced-but-not-yet-served model (AA is the only source
# that has them), plus real articles about them.

AA_MODEL_PAGE = "https://artificialanalysis.ai/models/"


def model_news_cards(payload, limit: int = 80) -> list[dict]:
    """AA's announced-but-not-served models, as news cards (newest first).

    This is the only set in the app that answers "what is about to ship":
    AA evaluates a model the day it is announced, so these rows carry an
    intelligence index but *no pricing at all* — nobody sells them yet.
    Cards link to AA's model page; nothing here is a score table.
    """
    cards = []
    for m in aa_unreleased(payload):
        bits = []
        if m.get("creator"):
            bits.append(str(m["creator"]))
        bits.append("scored, not yet served by any provider")
        score = m.get("score")
        cards.append({
            "kind": "upcoming",
            "title": str(m.get("name") or "?"),
            "url": AA_MODEL_PAGE + str(m.get("slug") or ""),
            "source": "Artificial Analysis",
            "when": (f"announced {m['released']}"
                     if m.get("released") else "announced"),
            "score": score,
            "desc": " · ".join(bits),
        })
    return cards[:max(0, int(limit))]


def _norm_text(s: str) -> str:
    """Lowercase, keep [a-z0-9] only — the common spelling of names across
    HN titles, Dev.to titles and AA names ('nemotron-3-5-super-vl',
    'Nemotron 3.5 Super VL', 'NEMOTRON 3.5 super VL')."""
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _model_keys(name: str) -> list[str]:
    """Distinctive match keys for one model name.

    "Nemotron 3.5 Super VL" -> ["nemotron35supervl", "nemotron35"]: the full
    spelling plus family+version. Version digits stay inside the key so a
    story about Nemotron 3.0 never lights up a 3.5 card. Keys shorter than
    6 characters ("GPT-5" -> "gpt5") are dropped on purpose: they would
    match half the internet and bury the real articles.
    """
    toks = [re.sub(r"[^a-z0-9]", "", t)
            for t in re.split(r"[\s\-_/().,]+", str(name or "").lower())]
    toks = [t for t in toks if t]
    if not toks:
        return []
    keys: list[str] = []
    full = "".join(toks)
    if len(full) >= 6:
        keys.append(full)
    if len(toks) >= 2:
        fam = toks[0] + toks[1]
        if len(fam) >= 6 and fam not in keys:
            keys.append(fam)
    return keys


def _contains_key(norm_text: str, key: str) -> bool:
    """`key in norm_text`, with a digit boundary on both sides.

    Without the boundary, key "motif3" matches the title "Motif 3.5" and a
    Motif-3 card collects news about a different model.
    """
    start = 0
    while True:
        i = norm_text.find(key, start)
        if i < 0:
            return False
        before = norm_text[i - 1] if i > 0 else ""
        after = norm_text[i + len(key)] if i + len(key) < len(norm_text) else ""
        if not (before.isdigit() or after.isdigit()):
            return True
        start = i + 1


def related_coverage(cards: list[dict], news_items, limit: int = 40) -> list[dict]:
    """Articles from the feeds already in the app that mention an upcoming
    model — matched on model-name keys, not a keyword bag.

    Each matching article is returned once, annotated with the model it is
    about (`matched`), newest first. An article can mention three upcoming
    models; printing it three times would just be noise, so the first match
    wins and ties are broken by model order (newest announced first).
    """
    keys: list[tuple[str, str]] = []
    for c in cards or []:
        for k in _model_keys(c.get("title") or ""):
            keys.append((k, str(c.get("title") or "")))
    if not keys:
        return []
    seen: set = set()
    out = []
    for n in news_items or []:
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id") or n.get("url") or n.get("title") or "")
        if nid in seen:
            continue
        norm = _norm_text(f"{n.get('title') or ''} {n.get('desc') or ''}")
        hit = next((model for k, model in keys if _contains_key(norm, k)), None)
        if not hit:
            continue
        seen.add(nid)
        item = dict(n)
        item["matched"] = hit
        item.setdefault("kind", "news")
        out.append(item)
    out.sort(key=lambda x: str(x.get("published") or ""), reverse=True)
    return out[:max(0, int(limit))]


def _search_phrase(name: str) -> str:
    """AA display name -> HN search phrase: 'Claude Opus 5.5 (Max)' -> 'Claude Opus 5.5'."""
    return str(name or "").split("(")[0].strip()


def seen_hit_ids(rows: list[dict]) -> set:
    return {str(r.get("id") or r.get("url") or "") for r in rows or []}


# --------------------------------------------------------------------------- #
# network (cached, never raises)
# --------------------------------------------------------------------------- #
def _get(url: str, headers: dict, params: dict | None = None, timeout: int = 30):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError):
        return None


def _cached(cache_key: str, max_age_s: int, loader):
    hit = storage.get_cache(cache_key, max_age_s)
    if hit is not None:
        return hit
    fresh = loader()
    if fresh is None:
        # Keep the stale copy rather than blanking the page: yesterday's
        # ranking is still a truthful thing to show.
        return storage.get_cache(cache_key, 10 ** 9) or None
    storage.set_cache(cache_key, fresh)
    return fresh


def fetch_aa(max_age_s: int = 6 * 3600):
    """Raw AA payload, cached 6h. AA allows 1,000 requests/day."""
    key = storage.get_aa_key()
    if not key:
        return None
    return _cached(CACHE_AA, max_age_s, lambda: _get(
        AA_URL, {"x-api-key": key, "Accept": "application/json"}))


def fetch_or_bench(max_age_s: int = 12 * 3600):
    key = storage.get_api_key()
    if not key:
        return None
    return _cached(CACHE_OR_BENCH, max_age_s, lambda: _get(
        OR_BENCH_URL,
        {"Authorization": f"Bearer {key}", "Accept": "application/json"},
        {"source": "artificial-analysis", "max_results": 100}))


def fetch_or_rankings(max_age_s: int = 24 * 3600):
    key = storage.get_api_key()
    if not key:
        return None
    return _cached(CACHE_OR_RANK, max_age_s, lambda: _get(
        OR_RANK_URL, {"Authorization": f"Bearer {key}",
                      "Accept": "application/json"}))


def model_articles(payload, per_model: int = 5, max_models: int = 24,
                   max_age_s: int = 6 * 3600) -> list[dict]:
    """Real articles about the upcoming models, from Hacker News search.

    HN's top/new/best lists almost never carry model announcements, so the
    page cannot just reuse `win.news` — it has to *ask* by name. Algolia's
    search endpoint needs no API key; each model's results are cached 6h so
    a refresh never re-fires the same two dozen queries.

    Only names that carry a version digit become queries ("Claude Opus 5.5",
    "Motif 3"): a bare family name ("GPT", "Claude") returns hundreds of
    stories about models that already shipped, which is noise, not news.
    """
    from concurrent.futures import ThreadPoolExecutor

    from . import services

    phrases: list[str] = []
    for c in model_news_cards(payload, limit=200):
        phrase = _search_phrase(c.get("title") or "")
        if phrase and any(ch.isdigit() for ch in phrase) and phrase not in phrases:
            phrases.append(phrase)
    phrases = phrases[:max(0, int(max_models))]
    if not phrases:
        return []

    def one(phrase: str) -> tuple[str, list[dict]]:
        key = "bench_hn_" + _norm_text(phrase)[:40]

        def loader():
            # keep the stale copy on failure: yesterday's articles about an
            # upcoming model are still truthful today
            return services.fetch_hn_search(phrase, limit=per_model) or None

        return phrase, (_cached(key, max_age_s, loader) or [])

    rows: list[dict] = []
    seen: set = set()
    try:
        with ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(one, phrases))
    except Exception:
        results = []
    for phrase, hits in results:
        for h in hits or []:
            if not isinstance(h, dict):
                continue
            nid = str(h.get("id") or h.get("url") or "")
            if nid and nid not in seen:
                seen.add(nid)
                item = dict(h)
                item["kind"] = "news"
                item["matched"] = phrase
                rows.append(item)
    return rows