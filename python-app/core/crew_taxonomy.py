"""Two-Stage Literature (Ý tưởng 2) - Phase 3.

Tách literature thành: Taxonomy (phân loại paper Core/Context/Methods/Contrast)
+ Deep Reader (đọc sâu top Core papers, trích claims/methods/results có số liệu).
Literature Synthesizer sau đó viết theo taxonomy, Core papers phải dùng số liệu
từ deep_read thay vì tóm tắt abstract nông.

Chi phí: +4 requests (1 taxonomy + 3 deep read). Chỉ bật ở premium mode.
"""
from __future__ import annotations

import json
from typing import Any


GROUPS = ("core", "context", "methods", "contrast")

GROUP_BUDGET = {"core": 3, "context": 3, "methods": 4, "contrast": 2}


def classify_papers(
    papers: list[dict],
    question: str,
    crew,
) -> dict[str, Any]:
    """Taxonomy Agent: phân loại papers thành 4 nhóm. Trả dict nhóm → [paper id].

    Fallback an toàn: gom hết vào core (giữ hành vi cũ — literature viết tuần tự).
    """
    from . import crew as C
    from . import crew_tools as T

    if not papers:
        return {"groups": {g: [] for g in GROUPS}, "note": "no papers"}
    brief = T.brief_papers(papers, 400, min(16, len(papers)))
    prompt_sys = (
        "Bạn phân loại tài liệu nghiên cứu thành 4 nhóm. CHỈ trả JSON:\n"
        '{"groups": {"core": [<id>], "context": [<id>], '
        '"methods": [<id>], "contrast": [<id>]}, "note": "1 câu"}\n'
        "- core: trả lời TRỰC TIẾP câu hỏi (tối đa 3) — KHÔNG được để rỗng "
        "khi có papers điểm cao, paper đúng chủ đề nhất phải vào core\n"
        "- context: bối cảnh nền (tối đa 3)\n"
        "- methods: kỹ thuật áp dụng được (tối đa 4)\n"
        "- contrast: so sánh/đối lập (tối đa 2)\n"
        "Dùng đúng trường \"id\" trong danh sách. " + C.JSON_RULES)
    try:
        ans = crew.ask("taxonomy", "tim-paper", [
            {"role": "system", "content": prompt_sys},
            {"role": "user", "content":
                f"Câu hỏi: {question}\n\nPapers:\n"
                f"{json.dumps(brief, ensure_ascii=False)}"},
        ], want_tokens=2000)
        data = C.extract_json(ans, {}) or {}
        groups = (data.get("groups") or {}) if isinstance(data, dict) else {}
        valid_ids = {str(p.get("id")) for p in papers}
        out: dict[str, list] = {g: [] for g in GROUPS}
        for g in GROUPS:
            for pid in (groups.get(g) or [])[: GROUP_BUDGET[g]]:
                if str(pid) in valid_ids and str(pid) not in sum(out.values(), []):
                    out[g].append(str(pid))
        # Paper nào chưa xếp → dồn vào context (không mất paper)
        assigned = {pid for lst in out.values() for pid in lst}
        for p in papers:
            pid = str(p.get("id"))
            if pid not in assigned and len(out["context"]) < GROUP_BUDGET["context"] + 4:
                out["context"].append(pid)
        return {"groups": out, "note": str(data.get("note", ""))[: 200]}
    except Exception as e:  # noqa: BLE001
        return {"groups": {"core": [str(p.get("id")) for p in papers[:3]],
                           "context": [str(p.get("id")) for p in papers[3:6]],
                           "methods": [str(p.get("id")) for p in papers[6:10]],
                           "contrast": []},
                "note": f"taxonomy fallback: {e}"[: 200]}


DEEP_READER_SYS = (
    "Bạn đọc sâu 1 paper nghiên cứu. Trích xuất CÓ CẤU TRÚC, số liệu giữ nguyên "
    "văn bản gốc (không làm tròn, không đổi đơn vị). CHỈ trả JSON:\n"
    '{"claims": [{"text": "...", "confidence": 0.0-1.0}], '
    '"methods": [{"name": "...", "params": "..."}], '
    '"results": [{"metric": "...", "value": "...", "condition": "..."}], '
    '"limitations": ["..."]}\n'
    "Không chắc thì confidence thấp, KHÔNG bịa số. ")


def deep_read_paper(paper: dict, crew) -> dict[str, Any]:
    """Đọc sâu 1 paper (abstract + extended fulltext). Fallback: claims rỗng."""
    from . import crew as C

    content = ((paper.get("extended") or "") + "\n" + (paper.get("abstract") or ""))[: 6000]
    try:
        ans = crew.ask("deep_reader", "tim-paper", [
            {"role": "system", "content": DEEP_READER_SYS + C.JSON_RULES},
            {"role": "user", "content":
                f"Tiêu đề: {paper.get('title', '')[: 200]}\n\nNội dung:\n{content}"},
        ], want_tokens=2500)
        data = C.extract_json(ans, {}) or {}
        if not isinstance(data, dict):
            raise ValueError("deep_read JSON lệch kiểu")
        for k in ("claims", "methods", "results", "limitations"):
            if not isinstance(data.get(k), list):
                data[k] = []
        return data
    except Exception as e:  # noqa: BLE001
        return {"claims": [], "methods": [], "results": [],
                "limitations": [f"deep_read fallback: {e}"[: 150]]}


def ensure_core(papers: list[dict], taxonomy: dict, top_n: int = 3) -> dict:
    """Lưới an toàn pure-code: model phân loại hay để CORE rỗng (gặp thật ở lượt
    quantization: GPTQ/AWQ rõ ràng là core mà nhóm core = []). Khi đó lấy top
    theo score overall đưa vào core (và gỡ khỏi nhóm cũ để không trùng).

    Trả taxonomy đã sửa (mutate + return cùng object). 0 requests.
    """
    groups = (taxonomy.get("groups") or {}) if isinstance(taxonomy, dict) else {}
    core = list(groups.get("core") or [])
    if core:
        return taxonomy
    ranked = sorted(papers or [], key=lambda p: -int((p or {}).get("score") or 0))
    fill = []
    for p in ranked[: max(1, top_n)]:
        pid = str((p or {}).get("id") or "")
        if pid and pid not in fill:
            fill.append(pid)
    if not fill:
        return taxonomy
    for g in GROUPS:
        if g == "core":
            continue
        groups[g] = [pid for pid in (groups.get(g) or []) if pid not in set(fill)]
    groups["core"] = fill
    taxonomy["groups"] = groups
    note = str(taxonomy.get("note") or "")
    taxonomy["note"] = (note + " [auto-fill core: model để trống]").strip()
    return taxonomy


def deep_read_core_papers(
    papers: list[dict],
    taxonomy: dict,
    crew,
    top_n: int = 3,
) -> list[dict]:
    """Chạy deep reader cho top core papers. Trả list kèm paper_id."""
    core_ids = ((taxonomy or {}).get("groups") or {}).get("core") or []
    by_id = {str(p.get("id")): p for p in papers}
    targets = [by_id[pid] for pid in core_ids[:top_n] if pid in by_id]
    if not targets:
        # Fallback: top papers theo score
        ranked = sorted(papers, key=lambda p: -int(p.get("score") or 0))
        targets = ranked[:top_n]
    out = []
    for p in targets:
        crew._check_stop()
        reading = deep_read_paper(p, crew)
        reading["paper_id"] = str(p.get("id"))
        reading["title"] = (p.get("title") or "")[: 150]
        out.append(reading)
    return out


def format_taxonomy_report(taxonomy: dict, deep_reads: list[dict]) -> str:
    """Artifact đọc được cho UI: taxonomy + deep reads tóm tắt."""
    lines = ["# Taxonomy & Deep Reading", ""]
    groups = (taxonomy or {}).get("groups") or {}
    for g in GROUPS:
        ids = groups.get(g) or []
        lines.append(f"## {g.upper()} ({len(ids)})")
        for pid in ids:
            lines.append(f"- {pid}")
        lines.append("")
    if deep_reads:
        lines.append("## Deep reads")
        for dr in deep_reads:
            lines.append(f"### {dr.get('title', '')[: 100]}")
            for r in (dr.get("results") or [])[: 5]:
                lines.append(f"- {r.get('metric', '?')}: {r.get('value', '?')} "
                             f"({r.get('condition', '')})")
            for lim in (dr.get("limitations") or [])[: 3]:
                lines.append(f"  - Hạn chế: {lim}")
            lines.append("")
    return "\n".join(lines)
