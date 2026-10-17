"""Semantic Gap Detection (Idea 4) - Phase 1.

Detects concepts missing from the filtered paper set compared to the research roadmap,
then searches for TARGETED supplements with specific queries instead of a generic
"systematic review".

Entirely pure code (0 LLM requests), just text-matching analysis.
"""
from __future__ import annotations

import re
from typing import Any


def extract_concepts(roadmap: dict) -> list[str]:
    """Extract the core concepts from the Manager's roadmap JSON.
    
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
    
    Returns: List of core concepts that must be present in the papers.
    """
    concepts: list[str] = []
    
    # 1. Title - often contains core concepts
    title = str(roadmap.get("title", "")).strip()
    if title:
        # Extract technical terms: RAG, GPT-4, BERT, etc (capitalized)
        techs = re.findall(r'\b[A-Z][A-Za-z0-9\-\.+#]{2,}\b', title)
        concepts.extend(techs)
    
    # 2. Subquestions - sub-questions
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
    
    # 3. Literature focus - literature focus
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
    """Coverage analysis: which concepts the papers cover, which are missing.
    
    Args:
        concepts: List of core concepts from the roadmap
        papers: List of kept papers (with title, abstract)
    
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
        # Find papers mentioning this concept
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
    """Create targeted queries for the gaps.
    
    Args:
        gaps: List of concepts not yet covered
        question: The original question
        max_queries: Maximum number of queries
    
    Returns:
        List of search queries targeted at the gaps
    """
    if not gaps:
        return []
    
    queries: list[str] = []
    
    # Strategy 1: Combine the gap concept with main keywords from the question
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
            # "neural search evaluation metrics" if gap="evaluation metrics"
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
    """Decide whether to run gap-based expansion.
    
    Args:
        coverage: Output of coverage_analysis
        kept_count: Number of papers kept
        roadmap_items: Number of subquestions in the roadmap
        threshold: Minimum coverage rate (default 60%)
    
    Returns:
        True if we should expand (low coverage + gaps exist)
    """
    # Condition 1: coverage rate is low
    if coverage["coverage_rate"] >= threshold:
        return False
    
    # Condition 2: there are real gaps
    if not coverage["gaps"]:
        return False
    
    # Condition 3: kept papers are few relative to the roadmap
    # Ratio: kept/roadmap < 1.5 means thin coverage
    if roadmap_items > 0 and kept_count >= roadmap_items * 1.5:
        return False
    
    return True


def format_gap_report(coverage: dict[str, Any]) -> str:
    """Format the coverage analysis as a markdown report.
    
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
