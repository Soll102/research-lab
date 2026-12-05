"""4-layer citation verification (AutoResearchClaw stage 23 equivalent).

Layers, strongest first:
  1. arXiv id  — `services.arxiv_lookup` confirms the id exists
  2. DOI       — `services.crossref_lookup` resolves the DOI
  3. Title     — Semantic Scholar search, title similarity >= 0.85
  4. Source    — the paper carries a real URL from one of our search sources
     (all 8 sources are live APIs, so a URL means the record was actually returned)

A paper failing every layer is "unverified": it is reported, and — when it is not
cited in the body — removed from the References section. Cited unverified papers
stay (removing them would break [n] numbering) and get a warning instead.
"""
from __future__ import annotations

import difflib
import re

TRUSTED_SOURCES = {"arXiv", "Semantic Scholar", "OpenAlex", "HF", "Crossref",
                   "PubMed", "Europe PMC", "DOAJ"}
TITLE_MATCH = 0.85


def norm_title(t: str) -> str:
    s = (t or "").lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def title_similarity(a: str, b: str) -> float:
    na, nb = norm_title(a), norm_title(b)
    if not na or not nb:
        return 0.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def _arxiv_id_of(p: dict) -> str:
    aid = (p.get("arxiv_id") or "").strip()
    if aid:
        return aid
    url = (p.get("url") or "") + " " + (p.get("pdf_url") or "")
    m = re.search(r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5})(?:v\d+)?", url)
    return m.group(1) if m else ""


def verify_paper(p: dict, stop=None) -> dict:
    """Run the 4 layers for one paper. Network errors count as 'could not verify'."""
    from . import services as SV

    if p.get("source") == "Web":
        import hashlib
        text = p.get("extended") or ""
        retrieved = (p.get("identity_status") == "retrieved_web_content" and p.get("http_status") == 200
                     and text and hashlib.sha256(text.encode("utf8")).hexdigest() == p.get("content_sha256"))
        return {"status": "verified" if retrieved else "unverified", "layer": "web_snapshot" if retrieved else "none",
                "note": "Retrieved page identity only; publication and scientific claims remain unverified"}

    title = (p.get("title") or "").strip()
    aid = _arxiv_id_of(p)
    if aid:
        try:
            hit = SV.arxiv_lookup(aid)
        except Exception:
            hit = None
        if hit and title_similarity(hit.get("title") or "", title) >= 0.6:
            return {"status": "verified", "layer": "arxiv", "note": f"arXiv:{aid}"}
    doi = (p.get("doi") or "").strip()
    if doi:
        try:
            meta = SV.crossref_lookup(doi)
        except Exception:
            meta = None
        if meta and (not title or title_similarity(meta.get("title") or "", title) >= 0.6):
            return {"status": "verified", "layer": "doi", "note": f"doi:{doi}"}
    if title and len(title) >= 8:
        try:
            hit = SV.s2_title_lookup(title)
        except Exception:
            hit = None
        if hit and title_similarity(hit.get("title") or "", title) >= TITLE_MATCH:
            return {"status": "verified", "layer": "title",
                    "note": f"S2 match {(hit.get('year') or '?')}"}
    if (p.get("url") or "").strip() and (p.get("source") in TRUSTED_SOURCES):
        return {"status": "verified", "layer": "source",
                "note": f"returned by {p.get('source')}"}
    return {"status": "unverified", "layer": "none",
            "note": "no arXiv id, DOI, title match, or trusted source URL"}


def verify_papers(papers: list[dict], stop=None, limit: int = 12) -> list[dict]:
    """Verify up to `limit` papers (network-heavy; call after the run, not during)."""
    out = []
    for i, p in enumerate(papers or [], 1):
        if i > limit:
            break
        if stop is not None and stop():
            break
        if not isinstance(p, dict):
            continue
        r = verify_paper(p, stop=stop)
        out.append({"index": i, "title": (p.get("title") or "")[:120],
                    "source": p.get("source") or "", **r})
    return out


def audit(papers: list[dict], cited: list[int], stop=None) -> dict:
    """Verify papers and split them into verified / unverified."""
    rows = verify_papers(papers, stop=stop)
    by_layer: dict[str, int] = {}
    for r in rows:
        by_layer[r["layer"]] = by_layer.get(r["layer"], 0) + 1
    unverified = [r for r in rows if r["status"] == "unverified"]
    cited_set = {int(x) for x in (cited or [])}
    return {"checked": len(rows), "verified": len(rows) - len(unverified),
            "unverified": unverified, "by_layer": by_layer,
            "cited_unverified": [r["index"] for r in unverified
                                 if r["index"] in cited_set],
            "rows": rows}


def strip_unverified(report: str, audit_result: dict) -> tuple[str, list[int]]:
    """Remove reference lines for unverified AND uncited papers. Returns (report, removed)."""
    bad = {r["index"] for r in (audit_result.get("unverified") or [])}
    bad -= set(audit_result.get("cited_unverified") or [])
    if not bad:
        return report, []
    lines = report.split("\n")
    out, removed = [], []
    in_refs = False
    for ln in lines:
        low = ln.strip().lower()
        if low.startswith("## ") and ("reference" in low or "source" in low):
            in_refs = True
            out.append(ln)
            continue
        if in_refs and low.startswith("## "):
            in_refs = False
        if in_refs:
            m = re.match(r"^\s*\[(\d+)\]", ln)
            if m and int(m.group(1)) in bad:
                removed.append(int(m.group(1)))
                continue
        out.append(ln)
    return "\n".join(out), removed


def to_markdown(audit_result: dict) -> str:
    rows = audit_result.get("rows") or []
    lines = ["# Citation audit (4 layers: arXiv → DOI → title → source)", "",
             f"Checked **{audit_result.get('checked', 0)}** references · "
             f"verified **{audit_result.get('verified', 0)}** · "
             f"unverified **{len(audit_result.get('unverified') or [])}**", "",
             "| # | Title | Source | Status | Layer | Note |",
             "|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['index']} | {r['title'][:70]} | {r['source']} | "
                     f"{r['status']} | {r['layer']} | {r['note']} |")
    if audit_result.get("cited_unverified"):
        lines += ["", "Cited but unverified (kept to preserve [n] numbering — review manually): "
                  + ", ".join(f"[{i}]" for i in audit_result["cited_unverified"])]
    return "\n".join(lines) + "\n"
