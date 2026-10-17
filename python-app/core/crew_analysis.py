"""Lightweight analysis (M3) — batch metadata + timeline + cross-validation
+ deep read of the top core. At most 5 requests per paper-set; broken parse → empty,
the caller writes the literature from abstracts as before."""
from __future__ import annotations

import json as _json
import re

ANALYZER_SYS = (
    "You extract structured metadata for each paper. Return JSON only:\n"
    '{"papers": [{"idx": <ordinal number>, "type": "survey|empirical|theoretical", '
    '"contribution": "1 sentence", "methods": ["which dataset/metric was used"], '
    '"key_claims": ["at most 3 main claims"], '
    '"limitations": ["weaknesses the paper itself admits"]}]}\n'
    "When unsure use an empty string/array, do NOT invent numbers. ")


def _brief_for_meta(papers: list[dict]) -> list[dict]:
    out = []
    for i, p in enumerate(papers or [], 1):
        if not isinstance(p, dict):
            continue
        out.append({
            "idx": i,
            "id": p.get("id"),
            "title": (p.get("title") or "")[:180],
            "year": (p.get("published") or "")[:4],
            "abstract": (p.get("abstract") or "")[:600],
        })
    return out


def extract_metadata_batch(papers: list[dict], crew) -> list[dict]:
    """1 request for at most 20 papers. Returns list {idx, id, type, contribution,
    methods, key_claims, limitations}. Broken parse / empty → [].
    Skip papers with neither abstract nor extended: extracting from a bare title is
    inviting the LLM to invent contributions."""
    from . import crew as _C
    items = [p for p in (papers or []) if isinstance(p, dict)
             and ((p.get("abstract") or "").strip()
                  or (p.get("extended") or "").strip())][:20]
    if not items or crew is None:
        return []
    brief = _brief_for_meta(items)
    try:
        ans = crew.ask("analyzer", "tim-paper", [
            {"role": "system", "content": ANALYZER_SYS + _C.JSON_RULES},
            {"role": "user", "content":
                f"Extract metadata for {len(brief)} papers:\n"
                f"{_json.dumps(brief, ensure_ascii=False)}"},
        ], want_tokens=3000 if len(brief) <= 8 else 5000)
        data = _C.extract_json(ans, {}) or {}
        rows = data.get("papers") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return []
    except Exception:
        return []
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        try:
            i = int(r.get("idx"))
        except Exception:
            continue
        if not 1 <= i <= len(items):
            continue
        t = str(r.get("type") or "").lower().strip()
        if t not in ("survey", "empirical", "theoretical"):
            t = "empirical"
        out.append({
            "idx": i,
            "id": items[i - 1].get("id"),
            "type": t,
            "contribution": str(r.get("contribution") or "")[:300],
            "methods": [str(m)[:120] for m in (r.get("methods") or [])[:6]
                        if isinstance(m, str) or m],
            "key_claims": [str(c)[:300] for c in (r.get("key_claims") or [])[:3]],
            "limitations": [str(c)[:200] for c in (r.get("limitations") or [])[:3]],
        })
    return out


def build_timeline(papers: list[dict]) -> dict:
    """Pure code: group ids by year → narrative early/maturity/recent."""
    years: dict[str, list] = {}
    for p in papers or []:
        if not isinstance(p, dict):
            continue
        m = re.search(r"(19|20)\d{2}", str(p.get("published") or ""))
        y = m.group(0) if m else "?"
        years.setdefault(y, []).append(p.get("id"))
    def _era(y: str) -> str:
        try:
            n = int(y)
        except Exception:
            return "unknown"
        return "early" if n <= 2019 else ("maturity" if n <= 2023 else "recent")
    eras = sorted({_era(y) for y in years if y != "?"})
    narrative = " → ".join(eras) if eras else "unknown"
    return {"years": years, "narrative": narrative}


VALIDATE_SYS = (
    "You cross-check claims from multiple papers. Return JSON only:\n"
    '{"consensus": ["claims ≥2 papers support"], '
    '"controversial": ["claims papers contradict each other on"], '
    '"single_source": ["claims only 1 paper mentions"]}\n'
    "Each item ≤200 characters, at most 8 items per kind. ")


def cross_validate_claims(metadata: list[dict], crew) -> dict:
    """1 request. Broken parse / empty → 3 empty lists."""
    from . import crew as _C
    empty = {"consensus": [], "controversial": [], "single_source": []}
    claims = []
    for m in metadata or []:
        if isinstance(m, dict):
            claims += [str(c)[:200] for c in (m.get("key_claims") or [])[:3] if c]
    if not claims or crew is None:
        return dict(empty)
    try:
        ans = crew.ask("analyzer", "tim-paper", [
            {"role": "system", "content": VALIDATE_SYS + _C.JSON_RULES},
            {"role": "user", "content":
                f"Cross-check the following {len(claims)} claims, marking which "
                f"are in consensus / contradictory / single-source:\n"
                + "\n".join(f"- {c}" for c in claims[:24])},
        ], want_tokens=2500)
        data = _C.extract_json(ans, {}) or {}
        if not isinstance(data, dict):
            return dict(empty)
    except Exception:
        return dict(empty)
    out = dict(empty)
    for k in out:
        v = data.get(k)
        if isinstance(v, list):
            out[k] = [str(x)[:200] for x in v[:8]]
    return out


def deep_read_tops(papers: list[dict], roles_or_taxonomy, crew,
                   top_n: int = 3) -> list[dict]:
    """Deep read the top papers by (-score, -citations). Skip papers with neither
    abstract nor extended (deep reading needs text). `roles_or_taxonomy` keeps the
    interface stable (a later phase prioritizes core); currently unused for filtering.
    A broken paper → skipped, no raise."""
    from . import crew_taxonomy as _TAX
    ranked = sorted([p for p in (papers or []) if isinstance(p, dict)],
                    key=lambda p: (-int(p.get("score") or 0),
                                   -int(p.get("citations") or 0)))
    out = []
    for p in ranked[: max(1, int(top_n))]:
        try:
            if crew is not None and hasattr(crew, "_check_stop"):
                crew._check_stop()
        except Exception:
            break
        if not ((p.get("abstract") or "").strip() or (p.get("extended") or "").strip()):
            continue
        try:
            reading = _TAX.deep_read_paper(p, crew)
        except Exception:
            continue
        reading["paper_id"] = str(p.get("id"))
        reading["title"] = (p.get("title") or "")[:150]
        out.append(reading)
    return out
