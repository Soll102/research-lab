"""Lightweight analysis (M3) — metadata batch + timeline + cross-validation
+ deep read top core. 5 requests/paper-set tối đa; parse hỏng → rỗng, caller
viết literature từ abstract như cũ."""
from __future__ import annotations

import json as _json
import re

ANALYZER_SYS = (
    "Bạn trích xuất metadata có cấu trúc cho từng paper. CHỈ trả JSON:\n"
    '{"papers": [{"idx": <số thứ tự>, "type": "survey|empirical|theoretical", '
    '"contribution": "1 câu", "methods": ["dataset/metric nào được dùng"], '
    '"key_claims": ["tối đa 3 khẳng định chính"], '
    '"limitations": ["điểm yếu paper tự nhận"]}]}\n'
    "Không chắc thì để chuỗi rỗng/mảng rỗng, KHÔNG bịa số. ")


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
    """1 request cho tối đa 20 papers. Trả list {idx, id, type, contribution,
    methods, key_claims, limitations}. Parse hỏng / rỗng → [].
    Bỏ paper không abstract lẫn extended: trích từ mỗi title trần là mời LLM
    bịa contribution."""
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
                f"Trích xuất metadata cho {len(brief)} papers:\n"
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
    """Pure code: group id theo năm → narrative early/maturity/recent."""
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
    "Bạn đối chiếu các khẳng định từ nhiều papers. CHỈ trả JSON:\n"
    '{"consensus": ["khẳng định ≥2 papers cùng ủng hộ"], '
    '"controversial": ["khẳng định các papers mâu thuẫn nhau"], '
    '"single_source": ["khẳng định chỉ 1 paper nhắc"]}\n'
    "Mỗi mục ≤200 ký tự, tối đa 8 mục mỗi loại. ")


def cross_validate_claims(metadata: list[dict], crew) -> dict:
    """1 request. Parse hỏng / rỗng → 3 list rỗng."""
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
                f"Đối chiếu {len(claims)} khẳng định sau, ghi rõ afferm nào "
                f"đồng thuận/mâu thuẫn/đơn lẻ:\n"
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
    """Deep read top papers theo (-score, -citations). Bỏ paper không có
    abstract lẫn extended (đọc sâu cần chữ). `roles_or_taxonomy` giữ cho
    interface ổn định (phase sau ưu tiên core), hiện chưa dùng để lọc.
    Từng paper hỏng → bỏ qua, không raise."""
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
