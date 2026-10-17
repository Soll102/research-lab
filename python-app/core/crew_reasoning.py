"""Structured Reasoning Chain (Idea 5) - Phase 3.

Split the Synthesizer into: Structured Reasoning (JSON connections/patterns/gaps)
→ Reflection (validate connections, flag low confidence) → Prose (the current
markdown). The intermediate JSON helps debugging (you can see where it went wrong) and
can draw a knowledge graph on the UI in the future.

Cost: +2 requests. Only enabled in premium mode.
"""
from __future__ import annotations

import json
from typing import Any


REASONING_SYS = (
    "You extract knowledge structure from research documents. Return JSON only:\n"
    '{"connections": [{"papers": [2, 5], "relationship": "...", '
    '"evidence": "...", "confidence": 0.0-1.0}], '
    '"patterns": [{"theme": "...", "supporting_papers": [1, 3], '
    '"counter_examples": [4]}], '
    '"knowledge_gaps": [{"gap": "...", "importance": "high|medium|low", '
    '"addressable": true}]}\n'
    "- connections: relations between papers (extends/refutes/shares method)\n"
    "- patterns: ideas appearing in >=2 sources\n"
    "- knowledge_gaps: things no paper has done\n")


def build_structured_reasoning(
    literature: str,
    data_text: str,
    roadmap: dict,
    crew,
) -> dict[str, Any]:
    """Step 3A: generate the reasoning JSON. Fallback: empty structure (continue with prose)."""
    from . import crew as C

    try:
        ans = crew.ask("synthesizer", "tong-hop-cao", [
            {"role": "system", "content": REASONING_SYS + C.JSON_RULES},
            {"role": "user", "content":
                f"Question: {crew.question}\n\n"
                f"[ROADMAP]\n{json.dumps(roadmap or {}, ensure_ascii=False)[:2000]}\n\n"
                f"[REVIEW]\n{(literature or '')[:10000]}\n\n"
                f"[DATA]\n{(data_text or '')[:3000]}"},
        ], want_tokens=3500)
        data = C.extract_json(ans, {}) or {}
        if not isinstance(data, dict):
            raise ValueError("reasoning JSON has the wrong shape")
        for k in ("connections", "patterns", "knowledge_gaps"):
            if not isinstance(data.get(k), list):
                data[k] = []
        return data
    except Exception as e:  # noqa: BLE001
        crew._log("tong-hop-cao", "Structured reasoning fallback (continuing with prose)",
                  ok=True, note=str(e)[: 120])
        return {"connections": [], "patterns": [],
                "knowledge_gaps": [], "fallback": True}


def reflect_reasoning(
    reasoning: dict,
    paper_count: int,
    crew,
) -> dict[str, Any]:
    """Step 3B: validate the reasoning — drop connections citing nonexistent papers,
    flag confidence < 0.6. Fallback: keep the reasoning as-is."""
    if not reasoning or reasoning.get("fallback"):
        return {"validated": reasoning, "flags": ["reasoning fallback — skipping reflection"]}
    flags: list[str] = []
    conns = []
    for c in (reasoning.get("connections") or []):
        if not isinstance(c, dict):
            continue
        cited = [n for n in (c.get("papers") or []) if isinstance(n, int)]
        bad = [n for n in cited if n < 1 or n > max(1, paper_count)]
        if bad:
            flags.append(f"connection cites nonexistent papers {bad} — dropped")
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
    # Reflection LLM: only ask for a short opinion, do not rewrite everything (saves tokens)
    note = ""
    if conns:
        try:
            from . import crew as C
            ans = crew.ask("reflection", "tong-hop-cao", [
                {"role": "system", "content":
                    "You reflect on research reasoning. Read connections/patterns, "
                    "point out logical contradictions if any. Return JSON only: "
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
    """Turn the validated JSON into context injected into the prose synthesizer prompt."""
    parts = []
    conns = (validated or {}).get("connections") or []
    if conns:
        parts.append("[VALIDATED CONNECTIONS]")
        for c in conns[: 10]:
            parts.append(f"- papers {c.get('papers')}: {c.get('relationship', '')} "
                         f"(evidence: {str(c.get('evidence', ''))[: 150]})")
    pats = (validated or {}).get("patterns") or []
    if pats:
        parts.append("[PATTERN]")
        for p in pats[: 8]:
            if isinstance(p, dict):
                parts.append(f"- {p.get('theme', '')} (support: {p.get('supporting_papers')})")
    gaps = (validated or {}).get("knowledge_gaps") or []
    if gaps:
        parts.append("[GAPS]")
        for g in gaps[: 6]:
            if isinstance(g, dict):
                parts.append(f"- {g.get('gap', '')} [{g.get('importance', '')}]")
    if flags:
        parts.append("[REFLECTION WARNINGS]")
        for f in flags[: 6]:
            parts.append(f"- {f}")
    return "\n".join(parts)[: 5000]
