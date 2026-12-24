"""Benchmark data for the Benchmarks page: Artificial Analysis + OpenRouter.

Two sources, two different jobs — measured 2026-10-18, do not assume they are
interchangeable:

* **Artificial Analysis** (`/api/v2/language/models/free`) — paginated, Index v5.
  Covers models
  that no provider serves yet: 268 of them carry an intelligence score but *no
  pricing at all*, which is exactly the "announced, not released" set. This is
  the only source that can answer "what is coming".
  Does **not** keep OpenRouter's `:free` suffix, so app models must be matched by
  base slug.

* **OpenRouter** (`/api/v1/datasets/rankings-daily`) — uses the API key the app
  already has, so it needs no new credential. Its rows carry real traffic and
  the `:free` flag; the older `/benchmarks` endpoint returns **zero** `:free`
  rows (every app model is absent from its top 100), which is why the page is
  built from the rankings instead — see `or_free_models`.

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
import re
import urllib.error
import urllib.parse
import urllib.request

from . import storage

__all__ = [
    "normalize_aa", "aa_unreleased", "normalize_or_bench",
    "rankings_newest", "first_seen", "match_app_models",
    "strip_date_suffix", "fetch_aa", "fetch_or_bench", "fetch_or_rankings",
    "or_free_models",
    "AA_ATTR", "OR_ATTR",
    "CACHE_AA", "CACHE_OR_BENCH", "CACHE_OR_RANK",
]

AA_ATTR = "Data: Artificial Analysis (artificialanalysis.ai)"
OR_ATTR = "Source: OpenRouter (openrouter.ai/rankings) · CC BY 4.0"

AA_URL = "https://artificialanalysis.ai/api/v2/language/models/free"
OR_BENCH_URL = "https://openrouter.ai/api/v1/benchmarks"
OR_RANK_URL = "https://openrouter.ai/api/v1/datasets/rankings-daily"

CACHE_AA = "bench_aa_models_v5"
_AA_MAX_PAGES = 20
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


def _aa_row(row: dict, index_version=None) -> dict | None:
    score = _num((row.get("evaluations") or {}).get(_INDEX))
    if score is None:
        return None
    speed = _num((row.get("performance") or {}).get("median_output_tokens_per_second"))
    if speed is None:
        speed = _num(row.get("median_output_tokens_per_second"))
    out = {
        "name": row.get("name") or row.get("slug") or "",
        "slug": row.get("slug") or "",
        "creator": (row.get("model_creator") or {}).get("name") or "",
        "score": score,
        "benchmark": _TITLE,
        "released": str(row.get("release_date") or ""),
        "available": _has_price(row),
        "tok_s": speed,
        "source": "aa",
        "attribution": AA_ATTR,
    }
    if index_version is not None:
        out["index_version"] = index_version
    return out


def _rows(payload) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def normalize_aa(payload) -> list[dict]:
    """AA payload -> scored models, best first. Rows without a score are dropped."""
    version = payload.get("intelligence_index_version") if isinstance(payload, dict) else None
    out = [m for m in (_aa_row(r, version) for r in _rows(payload)) if m]
    out.sort(key=lambda m: -m["score"])
    return out


def aa_unreleased(payload) -> list[dict]:
    """Scored but not publicly sold — the "coming soon" set, newest first."""
    version = payload.get("intelligence_index_version") if isinstance(payload, dict) else None
    out = [m for m in (_aa_row(r, version) for r in _rows(payload)) if m]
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


def _cached(cache_key: str, max_age_s: int, loader, *, on_stale=None):
    hit = storage.get_cache(cache_key, max_age_s)
    if hit is not None:
        return hit
    fresh = loader()
    if fresh is None:
        # Keep the stale copy rather than blanking the page: yesterday's
        # ranking is still a truthful thing to show.
        from .local_cache import STALE_GRACE_SECONDS
        fallback = storage.get_cache(cache_key, STALE_GRACE_SECONDS)
        if fallback and on_stale:
            on_stale()
        return fallback or None
    storage.set_cache(cache_key, fresh)
    return fresh


def fetch_aa(max_age_s: int = 6 * 3600, *, on_stale=None):
    """Raw AA payload, cached 6h. AA allows 1,000 requests/day."""
    key = storage.get_aa_key()
    if not key:
        return None

    def load():
        headers = {"x-api-key": key, "Accept": "application/json"}
        result = None
        total_pages = None
        for page in range(1, _AA_MAX_PAGES + 1):
            payload = (_get(AA_URL, headers) if page == 1 else
                       _get(AA_URL, headers, {"page": page}))
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                return None
            pagination = payload.get("pagination")
            if not isinstance(pagination, dict):
                return None
            if result is None:
                total_pages = pagination.get("total_pages")
                if type(total_pages) is not int or not 1 <= total_pages <= _AA_MAX_PAGES:
                    return None
                result = dict(payload, data=[])
            if (pagination.get("page") != page
                    or pagination.get("total_pages") != total_pages
                    or pagination.get("has_more") is not (page < total_pages)
                    or payload.get("intelligence_index_version") != result.get("intelligence_index_version")):
                return None
            result["data"].extend(payload["data"])
            result["pagination"] = dict(pagination)
            if page == total_pages:
                return result
        return None

    return _cached(CACHE_AA, max_age_s, load, on_stale=on_stale)


def fetch_or_bench(max_age_s: int = 12 * 3600):
    if storage.get_api_provider() != "openrouter":
        return None
    key = storage.get_api_key()
    if not key:
        return None
    return _cached(CACHE_OR_BENCH, max_age_s, lambda: _get(
        OR_BENCH_URL,
        {"Authorization": f"Bearer {key}", "Accept": "application/json"},
        {"source": "artificial-analysis", "max_results": 100}))


def fetch_or_rankings(max_age_s: int = 24 * 3600):
    if storage.get_api_provider() != "openrouter":
        return None
    key = storage.get_api_key()
    if not key:
        return None
    return _cached(CACHE_OR_RANK, max_age_s, lambda: _get(
        OR_RANK_URL, {"Authorization": f"Bearer {key}",
                      "Accept": "application/json"}))
