"""Semantic Gap Detection (Ý tưởng 4) - Phase 1.

Phát hiện các khái niệm thiếu trong tập papers đã lọc so với roadmap nghiên cứu,
sau đó tra bổ sung TARGET với queries cụ thể thay vì generic "systematic review".

Hoàn toàn pure code (0 requests LLM), chỉ phân tích text matching.
"""
from __future__ import annotations

import re
from typing import Any


def extract_concepts(roadmap: dict) -> list[str]:
    """Rút các khái niệm cốt lõi từ roadmap JSON của Manager.
    
    Roadmap structure (actual from crew_graph.py):
    {
        "title": "...",
        "subquestions": ["...", "..."],
        "literature_focus": "...",
        "data_needs": ["..."],
        "experiment_spec": {
            "hypothesis": "...",
            "method": "...",
            "metric": "...",
            ...
        }
    }
    
    Returns: List of core concepts cần phải có trong papers.
    """
    concepts: list[str] = []
    
    # 1. Title - often contains core concepts
    title = str(roadmap.get("title", "")).strip()
    if title:
        # Extract technical terms: RAG, GPT-4, BERT, etc (capitalized)
        techs = re.findall(r'\b[A-Z][A-Za-z0-9\-\.+#]{2,}\b', title)
        concepts.extend(techs)
    
    # 2. Subquestions - câu hỏi con
    for subq in roadmap.get("subquestions", []):
        if not subq:
            continue
        words = str(subq).strip()
        # Extract technical terms
        techs = re.findall(r'\b[A-Z][A-Za-z0-9\-\.+#]{2,}\b', words)
        concepts.extend(techs)
        # Extract quoted terms "term"
        quoted = re.findall(r'"([^"]+)"', words)
        concepts.extend(quoted)
    
    # 3. Literature focus - trọng tâm literature
    lit_focus = str(roadmap.get("literature_focus", "")).strip()
    if lit_focus:
        # Split by comma/semicolon and extract key phrases
        parts = re.split(r'[,;]', lit_focus)
        for part in parts:
            part = part.strip()
            if len(part) > 5:
                # Extract capitalized terms
                techs = re.findall(r'\b[A-Z][A-Za-z0-9\-\.+#]{2,}\b', part)
                concepts.extend(techs)
    
    # 4. Experiment spec - method, metric
    exp_spec = roadmap.get("experiment_spec", {})
    if isinstance(exp_spec, dict):
        for key in ["method", "metric", "baseline"]:
            val = str(exp_spec.get(key, "")).strip()
            if val:
                techs = re.findall(r'\b[A-Z][A-Za-z0-9\-\.+#]{2,}\b', val)
                concepts.extend(techs)
    
    # Deduplicate + normalize
    seen = set()
    normalized = []
    for c in concepts:
        # Normalize: lowercase, strip spaces
        norm = c.lower().strip()
        # Skip too short (likely noise)
        if len(norm) < 3:
            continue
        # Skip common words
        if norm in {"the", "and", "for", "with", "from", "this", "that", "how", "why",
                    "what", "when", "where", "which", "research", "study", "paper"}:
            continue
        if norm not in seen:
            seen.add(norm)
            normalized.append(c.strip())  # Keep original case for display
    
    return normalized


def coverage_analysis(concepts: list[str], papers: list[dict]) -> dict[str, Any]:
    """Phân tích coverage: concept nào được papers cover, concept nào thiếu.
    
    Args:
        concepts: List of core concepts từ roadmap
        papers: List of kept papers (có title, abstract)
    
    Returns:
        {
            "covered": {concept: [paper_indices]},
            "gaps": [concept],
            "coverage_rate": float (0-1)
        }
    """
    covered: dict[str, list[int]] = {}
    gaps: list[str] = []
    
    for concept in concepts:
        # Tìm papers mention concept này
        # Check trong title + abstract + why (judge output)
        matches: list[int] = []
        concept_lower = concept.lower()
        
        for i, paper in enumerate(papers):
            text = " ".join([
                str(paper.get("title", "")),
                str(paper.get("abstract", "")),
                str(paper.get("why", "")),
                str(paper.get("claim", ""))
            ]).lower()
            
            # Fuzzy match: concept words appear in text
            concept_words = concept_lower.split()
            # All words must appear (may not be consecutive)
            if all(w in text for w in concept_words if len(w) > 2):
                matches.append(i)
        
        if matches:
            covered[concept] = matches
        else:
            gaps.append(concept)
    
    coverage_rate = len(covered) / len(concepts) if concepts else 1.0
    
    return {
        "covered": covered,
        "gaps": gaps,
        "coverage_rate": coverage_rate,
        "total_concepts": len(concepts),
        "covered_concepts": len(covered),
    }


def gap_queries(gaps: list[str], question: str, max_queries: int = 2) -> list[str]:
    """Tạo targeted queries cho các gaps.
    
    Args:
        gaps: List of concepts chưa được cover
        question: Câu hỏi gốc
        max_queries: Số queries tối đa
    
    Returns:
        List of search queries targeted vào gaps
    """
    if not gaps:
        return []
    
    queries: list[str] = []
    
    # Strategy 1: Kết hợp gap concept với main keywords từ question
    question_lower = question.lower()
    # Extract main topic from question
    # "Research the evolution of LLMs" -> main = "LLMs", "evolution"
    main_words = []
    for word in question.split():
        # Keep technical terms + important verbs
        if len(word) > 4 and word[0].isupper():
            main_words.append(word)
    
    # Combine top gaps with main topic
    for gap in gaps[:max_queries]:
        if main_words:
            # "neural search evaluation metrics" nếu gap="evaluation metrics"
            query = f"{gap} {' '.join(main_words[:2])}"
        else:
            # Fallback: gap + generic research term
            query = f"{gap} research"
        queries.append(query.strip())
    
    return queries[:max_queries]


def should_expand(
    coverage: dict[str, Any],
    kept_count: int,
    roadmap_items: int,
    threshold: float = 0.6
) -> bool:
    """Quyết định có nên chạy gap-based expansion không.
    
    Args:
        coverage: Output của coverage_analysis
        kept_count: Số papers đã giữ
        roadmap_items: Số subquestions trong roadmap
        threshold: Coverage rate tối thiểu (default 60%)
    
    Returns:
        True nếu nên expand (coverage thấp + có gaps)
    """
    # Điều kiện 1: Coverage rate thấp
    if coverage["coverage_rate"] >= threshold:
        return False
    
    # Điều kiện 2: Có gaps thực sự
    if not coverage["gaps"]:
        return False
    
    # Điều kiện 3: Kept papers ít so với roadmap
    # Ratio: kept/roadmap < 1.5 means thin coverage
    if roadmap_items > 0 and kept_count >= roadmap_items * 1.5:
        return False
    
    return True


def format_gap_report(coverage: dict[str, Any]) -> str:
    """Format coverage analysis thành markdown report.
    
    For logging/debugging purposes.
    """
    lines = [
        f"# Semantic Gap Analysis",
        f"",
        f"Coverage: {coverage['covered_concepts']}/{coverage['total_concepts']} "
        f"({coverage['coverage_rate']*100:.1f}%)",
        f"",
    ]
    
    if coverage["covered"]:
        lines.append("## Covered Concepts")
        for concept, papers in coverage["covered"].items():
            lines.append(f"- **{concept}**: papers {papers}")
        lines.append("")
    
    if coverage["gaps"]:
        lines.append("## Missing Concepts (Gaps)")
        for gap in coverage["gaps"]:
            lines.append(f"- {gap}")
        lines.append("")
    
    return "\n".join(lines)
