"""Structured Reasoning Chain (Ý tưởng 5) - Phase 3.

Tách Synthesizer thành: Structured Reasoning (JSON connections/patterns/gaps)
→ Reflection (validate connections, flag confidence thấp) → Prose (markdown
hiện tại). JSON trung gian giúp debug (nhìn là biết sai ở đâu) và có thể vẽ
knowledge graph trên UI sau này.

Chi phí: +2 requests. Chỉ bật ở premium mode.
"""
from __future__ import annotations

import json
from typing import Any


REASONING_SYS = (
    "Bạn trích xuất cấu trúc tri thức từ tài liệu nghiên cứu. CHỈ trả JSON:\n"
    '{"connections": [{"papers": [2, 5], "relationship": "...", '
    '"evidence": "...", "confidence": 0.0-1.0}], '
    '"patterns": [{"theme": "...", "supporting_papers": [1, 3], '
    '"counter_examples": [4]}], '
    '"knowledge_gaps": [{"gap": "...", "importance": "high|medium|low", '
    '"addressable": true}]}\n'
    "- connections: quan hệ giữa papers (mở rộng/phản bác/dùng chung phương pháp)\n"
    "- patterns: ý xuất hiện ở >=2 nguồn\n"
    "- knowledge_gaps: điều chưa paper nào làm\n")


def build_structured_reasoning(
    literature: str,
    data_text: str,
    roadmap: dict,
    crew,
) -> dict[str, Any]:
    """Bước 3A: sinh JSON reasoning. Fallback: cấu trúc rỗng (đi tiếp prose)."""
    from . import crew as C

    try:
        ans = crew.ask("synthesizer", "tong-hop-cao", [
            {"role": "system", "content": REASONING_SYS + C.JSON_RULES},
            {"role": "user", "content":
                f"Câu hỏi: {crew.question}\n\n"
                f"[ROADMAP]\n{json.dumps(roadmap or {}, ensure_ascii=False)[:2000]}\n\n"
                f"[RÀ SOÁT]\n{(literature or '')[:10000]}\n\n"
                f"[DỮ LIỆU]\n{(data_text or '')[:3000]}"},
        ], want_tokens=3500)
        data = C.extract_json(ans, {}) or {}
        if not isinstance(data, dict):
            raise ValueError("reasoning JSON lệch kiểu")
        for k in ("connections", "patterns", "knowledge_gaps"):
            if not isinstance(data.get(k), list):
                data[k] = []
        return data
    except Exception as e:  # noqa: BLE001
        crew._log("tong-hop-cao", "Structured reasoning fallback (đi tiếp prose)",
                  ok=True, note=str(e)[: 120])
        return {"connections": [], "patterns": [],
                "knowledge_gaps": [], "fallback": True}


def reflect_reasoning(
    reasoning: dict,
    paper_count: int,
    crew,
) -> dict[str, Any]:
    """Bước 3B: validate reasoning — loại connections trích paper không tồn tại,
    flag confidence < 0.6. Fallback: giữ nguyên reasoning."""
    if not reasoning or reasoning.get("fallback"):
        return {"validated": reasoning, "flags": ["reasoning fallback — bỏ qua reflection"]}
    flags: list[str] = []
    conns = []
    for c in (reasoning.get("connections") or []):
        if not isinstance(c, dict):
            continue
        cited = [n for n in (c.get("papers") or []) if isinstance(n, int)]
        bad = [n for n in cited if n < 1 or n > max(1, paper_count)]
        if bad:
            flags.append(f"connection trích paper không tồn tại {bad} — đã loại")
            cited = [n for n in cited if n not in bad]
            if not cited:
                continue
            c = dict(c, papers=cited)
        try:
            conf = float(c.get("confidence", 1.0))
        except (TypeError, ValueError):
            conf = 1.0
        if conf < 0.6:
            flags.append(f"low-confidence ({conf}): {str(c.get('relationship', ''))[: 80]}")
        conns.append(c)
    # Reflection LLM: chỉ xin ý kiến ngắn, không viết lại toàn bộ (tiết kiệm)
    note = ""
    if conns:
        try:
            from . import crew as C
            ans = crew.ask("reflection", "tong-hop-cao", [
                {"role": "system", "content":
                    "Bạn phản tư reasoning nghiên cứu. Đọc connections/patterns, "
                    "chỉ ra mâu thuẫn logic nếu có. CHỈ trả JSON: "
                    '{"issues": ["..."], "verdict": "sound|shaky"} ' + C.JSON_RULES},
                {"role": "user", "content":
                    json.dumps({"connections": conns[: 8],
                                "patterns": (reasoning.get("patterns") or [])[: 6]},
                               ensure_ascii=False)[: 4000]},
            ], want_tokens=1200)
            data = C.extract_json(ans, {}) or {}
            note = str(data.get("verdict", ""))
            for iss in (data.get("issues") or [])[: 5]:
                flags.append(f"reflection: {iss}"[: 200])
        except Exception as e:  # noqa: BLE001
            flags.append(f"reflection LLM fallback: {e}"[: 150])
    validated = dict(reasoning, connections=conns)
    return {"validated": validated, "flags": flags, "reflection_note": note}


def reasoning_context_text(validated: dict, flags: list[str]) -> str:
    """Chuyển validated JSON thành context chèn vào prompt prose synthesizer."""
    parts = []
    conns = (validated or {}).get("connections") or []
    if conns:
        parts.append("[LIÊN KẾT ĐÃ VALIDATE]")
        for c in conns[: 10]:
            parts.append(f"- papers {c.get('papers')}: {c.get('relationship', '')} "
                         f"(evidence: {str(c.get('evidence', ''))[: 150]})")
    pats = (validated or {}).get("patterns") or []
    if pats:
        parts.append("[PATTERN]")
        for p in pats[: 8]:
            if isinstance(p, dict):
                parts.append(f"- {p.get('theme', '')} (ủng hộ: {p.get('supporting_papers')})")
    gaps = (validated or {}).get("knowledge_gaps") or []
    if gaps:
        parts.append("[GAPS]")
        for g in gaps[: 6]:
            if isinstance(g, dict):
                parts.append(f"- {g.get('gap', '')} [{g.get('importance', '')}]")
    if flags:
        parts.append("[CẢNH BÁO REFLECTION]")
        for f in flags[: 6]:
            parts.append(f"- {f}")
    return "\n".join(parts)[: 5000]
