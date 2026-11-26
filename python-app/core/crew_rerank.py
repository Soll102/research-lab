"""Smart rerank (M2) — topic clustering + coverage-bonus prefilter + judge merged
with roles + stratified selection. Pure code except `judge_with_roles` (LLM).

Every function has an empty fallback and never raises to the caller.
"""
from __future__ import annotations

import math
import re

ROLES = ("foundation", "survey", "empirical", "theoretical", "critique")
CLUSTER_BONUS = 1.5


def cluster_papers(papers: list[dict], n_clusters: int = 5) -> dict:
    """Cluster papers by topic (TF-IDF title+abstract + KMeans).
    Returns {"labels": [...], "names": [...], "members": {cid: [pos]}}.
    Missing sklearn / papers < 3 / error → empty labels, caller skips the bonus."""
    empty = {"labels": [], "names": [], "members": {}}
    items = [p for p in (papers or []) if isinstance(p, dict)]
    if len(items) < 3:
        return dict(empty)
    try:
        import warnings
        from sklearn.cluster import KMeans
        from sklearn.feature_extraction.text import TfidfVectorizer
        texts = [((p.get("title") or "") + " " + (p.get("abstract") or ""))[:2000]
                 for p in items]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            vec = TfidfVectorizer(max_features=100, stop_words="english").fit_transform(texts)
            k = max(2, min(int(n_clusters or 5), len(items)))
            km = KMeans(n_clusters=k, n_init=10, random_state=42).fit(vec)
        labels = [int(x) for x in km.labels_]
        terms = list(TfidfVectorizer(max_features=100, stop_words="english")
                     .fit(texts).get_feature_names_out())
        names = []
        for cid in range(k):
            center = km.cluster_centers_[cid]
            top = sorted(range(len(terms)), key=lambda i: -center[i])[:3]
            names.append(" ".join(terms[i] for i in top) or f"cluster-{cid}")
        members: dict[int, list[int]] = {cid: [] for cid in range(k)}
        for pos, cid in enumerate(labels):
            members[cid].append(pos)
        return {"labels": labels, "names": names, "members": members}
    except Exception:
        return dict(empty)


def coverage_prefilter(papers: list[dict], keywords: str = "", top_n: int = 16,
                       pin_ids=()) -> list[dict]:
    """Old prefilter + cluster coverage bonus: the first paper of each cluster not yet
    represented in the top gets +CLUSTER_BONUS, then re-ranked and cut to top_n.
    Every output item gains `cluster_id` (-1 when clustering was not possible)."""
    from . import crew as _C
    items = [p for p in (papers or []) if isinstance(p, dict)]
    if not items:
        return []
    # score wider before adding the bonus — cutting first makes the bonus meaningless
    wide = _C.prefilter_candidates(items, keywords,
                                   top_n=max(int(top_n), len(items)),
                                   pin_ids=pin_ids)
    if not wide:
        return []
    try:
        cl = cluster_papers(wide, 5)
        labels = cl.get("labels") or []
    except Exception:
        labels = []
    if len(labels) != len(wide):
        for p in wide:
            p["cluster_id"] = -1
        return wide[: max(1, int(top_n))]
    seen: set[int] = set()
    for p, cid in zip(wide, labels):
        p["cluster_id"] = int(cid)
        if cid not in seen:
            seen.add(cid)
            try:
                p["pre_score"] = round(float(p.get("pre_score") or 0) + CLUSTER_BONUS, 2)
            except Exception:
                pass
    # pins (user seeds) go first, the rest by descending pre_score
    pins = {str(i) for i in (pin_ids or ()) if str(i) not in ("", "None")}
    head = [p for p in wide if str(p.get("id")) in pins]
    rest = sorted([p for p in wide if str(p.get("id")) not in pins],
                  key=lambda p: -(p.get("pre_score") or 0))
    return (head + rest)[: max(1, int(top_n))]


def extract_concepts_v2(roadmap: dict) -> list[str]:
    """Old concepts (capitalized) + lowercase 2-3 word noun phrases from
    subquestions/literature_focus (stopwords removed, length ≥ 6 characters)."""
    from . import crew_gap as _GAP
    try:
        base = list(_GAP.extract_concepts(roadmap or {}))
    except Exception:
        base = []
    try:
        from . import crew as _C
        stops = set(_C._STOPWORDS)
    except Exception:
        stops = set()
    texts = []
    for sq in ((roadmap or {}).get("subquestions") or [])[:5]:
        texts.append(str(sq or ""))
    texts.append(str((roadmap or {}).get("literature_focus") or ""))
    seen = {c.lower() for c in base}
    out = list(base)
    for text in texts:
        words = [w.strip(".,;:\"'()[]").lower() for w in text.split()]
        words = [w for w in words if w]
        for n in (2, 3):
            for i in range(len(words) - n + 1):
                gram = words[i:i + n]
                if any((w in stops) or len(w) < 2 for w in gram):
                    continue
                phrase = " ".join(gram)
                if len(phrase) < 6 or phrase in seen:
                    continue
                # skip phrases made entirely of short meaningless words
                if not any(len(w) > 3 for w in gram):
                    continue
                seen.add(phrase)
                out.append(phrase)
    return out


def _resolve_scored(scored: list[dict], cand: list[dict]) -> list[dict]:
    """Match scored entries (1-based idx in cand order, or id) to full papers with
    score/why/claim/role attached. Unknown idx / no match → dropped (no guessing)."""
    out: list[dict] = []
    by_id = {}
    for p in cand:
        if isinstance(p, dict) and str(p.get("id") or ""):
            by_id.setdefault(str(p.get("id")), p)
    for it in scored or []:
        if not isinstance(it, dict):
            continue
        src = None
        pid = str(it.get("id") or "")
        if pid and pid in by_id:
            src = by_id[pid]
        else:
            try:
                i = int(it.get("idx"))
            except Exception:
                i = 0
            if 1 <= i <= len(cand) and isinstance(cand[i - 1], dict):
                src = cand[i - 1]
        if src is None:
            continue
        role = str(it.get("role") or "empirical").lower().strip()
        if role not in ROLES:
            role = "empirical"
        try:
            score = max(0, min(5, int(it.get("score", 4))))
        except Exception:
            score = 4
        merged = dict(src)
        merged["score"] = score
        merged["why"] = it.get("why", "")
        merged["claim"] = it.get("claim", "")
        merged["role"] = role
        if it.get("below_bar"):
            merged["below_bar"] = True
        out.append(merged)
    return out


def stratified_select(scored: list[dict], cand: list[dict], max_papers: int,
                      clusters: dict | None = None,
                      pin_ids=()) -> tuple[list[dict], list[dict]]:
    """Stratified selection: cap per source (reuse) + per role ≤ ceil(max/2) +
    per cluster ≥ 1 slot (when labels match the cand length). Returns (kept, dropped)
    in the same `scored_keep` schema."""
    from . import crew as _C
    max_papers = max(1, int(max_papers))
    resolved = _resolve_scored(scored, cand)
    pins = {str(i) for i in (pin_ids or ()) if str(i) not in ("", "None")}
    # Diversity can rearrange relevant sources, but must not promote a known
    # off-topic result just to fill a role, cluster, or minimum-count slot.
    rejected = [p for p in resolved
                if p["score"] < _C.KEEP_SCORE and str(p.get("id")) not in pins]
    resolved = [p for p in resolved
                if p["score"] >= _C.KEEP_SCORE or str(p.get("id")) in pins]
    if not resolved:
        return [], rejected
    cap = max(2, (max_papers + 1) // 2)
    kept, dropped = _C.scored_keep({"scored": [
        {"idx": i + 1, "score": p.get("score", 0), "source": p.get("source", "?"),
         "why": p.get("why", ""), "claim": p.get("claim", ""),
         "role": p.get("role", "empirical"), "_ptr": i}
        for i, p in enumerate(resolved)]}, max_papers, min_keep=0, max_per_source=cap)
    # point back to the full papers
    kept_p = [resolved[it["_ptr"]] for it in kept
              if isinstance(it.get("_ptr"), int) and 0 <= it["_ptr"] < len(resolved)]
    drop_p = [resolved[it["_ptr"]] for it in dropped
              if isinstance(it.get("_ptr"), int) and 0 <= it["_ptr"] < len(resolved)]
    for p in kept_p + drop_p:
        p.pop("_ptr", None)
    # enforce role diversity: any role over the cap must give its extra slot to a missing role.
    # Soft cap: when the pool is skewed (e.g. 11/12 empirical), a hard ceil(max/2) cut
    # would never have enough slots — widen the cap by exactly the slots left after
    # subtracting every paper not in the most common role (balanced pool → still ceil).
    from collections import Counter as _RC
    _rc = _RC(str(p.get("role") or "empirical") for p in resolved)
    _dom = max(_rc.values()) if _rc else 0
    role_cap = max(math.ceil(max_papers / 2),
                   max_papers - (len(resolved) - _dom), 1)
    kept_p, drop_p = _enforce_role_cap(kept_p, drop_p, role_cap, max_papers)
    kept_p, drop_p = _enforce_role_cover(kept_p, drop_p, resolved)
    # enforce cluster coverage (only when labels match the cand order)
    kept_p, drop_p = _enforce_cluster_cover(kept_p, drop_p, cand, clusters)
    # FINAL source cap (role refill can break scored_keep's cap — e.g. an all-arXiv
    # pool: refilling up to 4/4 from the same source both loses diversity and wrongly
    # disables the expansion mechanism when thin). The cap formula matches scored_keep.
    from . import crew as _C2
    try:
        kept_p, drop_p = _C2._apply_source_cap(
            kept_p, drop_p, max(2, (max_papers + 1) // 2), max_papers)
    except Exception:
        pass
    # final pin pass: seeds never drop, even when kept is already full
    kept_p, drop_p = _enforce_pins(kept_p, drop_p, pin_ids, max_papers)
    kept_p.sort(key=lambda p: -(p.get("score") or 0))
    return kept_p, drop_p + rejected


def _enforce_pins(kept: list[dict], dropped: list[dict], pin_ids,
                  max_papers: int) -> tuple[list[dict], list[dict]]:
    """Seeds (pins) never drop: any pin still in dropped is moved into kept,
    sacrificing the lowest-scoring NON-pin paper when full. Out of pins → done."""
    pins = {str(i) for i in (pin_ids or ()) if str(i) not in ("", "None")}
    if not pins:
        return kept, dropped
    kept_ids = {str(p.get("id")) for p in kept}
    for p in list(dropped):
        pid = str(p.get("id"))
        if pid not in pins or pid in kept_ids:
            continue
        if len(kept) >= max(1, int(max_papers)):
            victims = sorted([q for q in kept if str(q.get("id")) not in pins],
                             key=lambda q: q.get("score", 0))
            if not victims:
                continue
            v = victims[0]
            kept = [q for q in kept if id(q) != id(v)]
            dropped = dropped + [v]
        kept = kept + [p]
        dropped = [q for q in dropped if id(q) != id(p)]
        kept_ids.add(pid)
    return kept, dropped


def _enforce_role_cap(kept: list[dict], dropped: list[dict], cap: int,
                      max_papers: int) -> tuple[list[dict], list[dict]]:
    from collections import Counter as _Counter
    cnt = _Counter(str(p.get("role") or "empirical") for p in kept)
    for p in sorted(kept, key=lambda p: (p.get("score", 0),
                                         0 if p.get("below_bar") else 1)):
        r = str(p.get("role") or "empirical")
        if cnt[r] > cap:
            kept = [q for q in kept if id(q) != id(p)]
            dropped = dropped + [p]
            cnt[r] -= 1
    for p in sorted(dropped, key=lambda p: -p.get("score", 0)):
        if len(kept) >= max_papers:
            break
        r = str(p.get("role") or "empirical")
        if cnt[r] >= cap:
            continue
        kept = kept + [p]
        dropped = [q for q in dropped if id(q) != id(p)]
        cnt[r] += 1
    return kept, dropped


def _enforce_role_cover(kept: list[dict], dropped: list[dict],
                        resolved: list[dict]) -> tuple[list[dict], list[dict]]:
    """Any role present in the pool but missing from kept gets its highest-scoring
    paper added, sacrificing the lowest-scoring paper of the over-represented role
    (≥2 slots). If there is no donor, stop there (keep the count, do not force)."""
    from collections import Counter as _Counter
    have = {str(p.get("role") or "empirical") for p in kept}
    want = {str(p.get("role") or "empirical") for p in resolved} - have
    for r in sorted(want):
        cands_in = sorted([p for p in dropped
                           if str(p.get("role") or "empirical") == r],
                          key=lambda p: -p.get("score", 0))
        if not cands_in:
            continue
        cnt = _Counter(str(p.get("role") or "empirical") for p in kept)
        donor = None
        for p in sorted(kept, key=lambda p: p.get("score", 0)):
            if cnt.get(str(p.get("role") or "empirical"), 0) >= 2:
                donor = p
                break
        if donor is None:
            continue
        kept = [q for q in kept if id(q) != id(donor)] + [cands_in[0]]
        dropped = [q for q in dropped if id(q) != id(cands_in[0])] + [donor]
    kept.sort(key=lambda p: -(p.get("score") or 0))
    return kept, dropped


def _enforce_cluster_cover(kept: list[dict], dropped: list[dict],
                           cand: list[dict],
                           clusters: dict | None) -> tuple[list[dict], list[dict]]:
    """Every cluster ≥ 1 slot: swap the lowest-scoring paper of a cluster that already
    has ≥2 slots for the highest-scoring paper of a cluster with none. Labels must
    match the cand length and order — otherwise skip (no guessing)."""
    try:
        labels = (clusters or {}).get("labels") or []
    except Exception:
        labels = []
    if len(labels) != len(cand) or not kept:
        return kept, dropped
    # map kept/dropped back to clusters via paper id (labels match the cand order)
    by_key: dict[str, int] = {}
    for i, p in enumerate(cand):
        if isinstance(p, dict) and str(p.get("id") or ""):
            by_key[str(p.get("id"))] = labels[i] if i < len(labels) else -1

    def _cid(p: dict) -> int:
        return by_key.get(str(p.get("id") or ""), -1)

    from collections import Counter as _Counter
    cnt = _Counter(_cid(p) for p in kept if _cid(p) >= 0)
    all_cids = {c for c in (labels or []) if c >= 0}
    missing = [c for c in all_cids if cnt.get(c, 0) == 0]
    for c in missing:
        cands_in = sorted([p for p in dropped if _cid(p) == c],
                          key=lambda p: -p.get("score", 0))
        if not cands_in:
            continue
        # paper to sacrifice: lowest score from the over-represented cluster (≥2 slots)
        donor = None
        for p in sorted(kept, key=lambda p: p.get("score", 0)):
            if cnt.get(_cid(p), 0) >= 2:
                donor = p
                break
        if donor is None:
            continue
        kept = [q for q in kept if id(q) != id(donor)] + [cands_in[0]]
        dropped = [q for q in dropped if id(q) != id(cands_in[0])] + [donor]
        cnt[c] += 1
        cnt[_cid(donor)] -= 1
    kept.sort(key=lambda p: -(p.get("score") or 0))
    return kept, dropped


JUDGE_BATCH = 12

JUDGE_SYS = (
    "You filter research documents. SCORE each paper 0-5 by "
    "DIRECT relevance to the question (not the broad field):\n"
    "5 = answers the exact question; 4 = method/results immediately usable; "
    "3 = partially related (background/adjacent technique); "
    "2 = indirect (only shares keywords); 1 = same broad field; "
    "0 = completely off-topic.\n"
    "Also ASSIGN A ROLE to each paper: foundation (original concept/method), "
    "survey (overview), empirical (experiments/numbers), theoretical "
    "(mathematical analysis), critique (points out limitations).\n"
    "On score ties prefer NEWER papers (2023+) and papers with a clear venue/journal "
    "over preprints with no source. Every kept item MUST have "
    "a one-sentence \"why\".\n"
    "Score ALL items in the list, even when you think none qualify — the system "
    "does not retain off-topic papers to fill a paper-count target.\n"
    "Return JSON only: {\"scored\":[{\"idx\":<ordinal number>,"
    "\"score\":0-5,\"why\":\"reason, 1 sentence\","
    "\"claim\":\"main finding, 1 sentence\",\"role\":\"foundation|survey|"
    "empirical|theoretical|critique\"}]}")


def judge_with_roles(brief: list[dict], question: str, max_papers: int,
                     crew) -> list[dict]:
    """Judge scores + assigns roles in one prompt, batch 12 (0-5 + role).
    The brief carries global idx (like `brief_papers`) so batches simply concatenate,
    no offset. Missing/unknown role → "empirical". A failing batch yields an empty
    batch (caller falls back to prefilter), no raise."""
    from . import crew as _C
    import json as _json
    items = [b for b in (brief or []) if isinstance(b, dict)]
    if not items or crew is None:
        return []
    out: list[dict] = []
    n = max(1, int(JUDGE_BATCH))
    for bi in range(0, len(items), n):
        chunk = items[bi:bi + n]
        try:
            ans = crew.ask("extract", "tim-paper", [
                {"role": "system", "content": JUDGE_SYS + "\n" + _C.JSON_RULES},
                {"role": "user", "content":
                    f"Research question: {question}\n\n"
                    f"Paper list (batch {bi // n + 1} — score all {len(chunk)} items, "
                    f"keep at most {max_papers}):\n"
                    f"{_json.dumps(chunk, ensure_ascii=False)}"},
            ], want_tokens=2500)
            picks = _C.norm_keep(_C.extract_json(ans, {}) or {})
        except (_C.CrewStopped, _C.CrewRejected, _C.B.BudgetExhausted):
            raise
        except Exception:
            continue
        for it in picks:
            if not isinstance(it, dict):
                continue
            role = str(it.get("role") or "empirical").lower().strip()
            if role not in ROLES:
                role = "empirical"
            it["role"] = role
            out.append(it)
    return out
