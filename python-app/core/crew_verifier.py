"""Citation Verifier (Idea 1) - Phase 2.

Multi-hop citation verification: check whether claims with [n] in the literature
are actually supported by paper [n].

Reduces hallucination: "Paper [3] shows nDCG 68.1→72.3" when paper [3] says no such thing.
"""
from __future__ import annotations

import json
import re
from typing import Any


def extract_claims(literature_md: str) -> list[dict[str, Any]]:
    """Extract all claims with a citation [n] from the literature markdown.
    
    Args:
        literature_md: Literature review markdown text
    
    Returns:
        List of {
            "claim": "full sentence with citation",
            "text": "claim text without citation",
            "citations": [1, 3, 5],  # paper indices
            "line_no": 10
        }
    """
    claims = []
    
    # Pattern: text with [n] or [n, m] or [n-m]
    # Examples: "Paper [3] shows..." or "Studies [1, 5, 7] demonstrate..." or "Recent work [2-4]"
    citation_pattern = re.compile(r'\[(\d+(?:[,\-]\s*\d+)*)\]')
    
    lines = literature_md.split('\n')
    for line_no, line in enumerate(lines, 1):
        line = line.strip()
        
        # Skip empty lines, headers, lists without citations
        if not line or line.startswith('#'):
            continue
        
        # Find all citations in this line
        matches = list(citation_pattern.finditer(line))
        if not matches:
            continue
        
        # Extract citation numbers
        cited_nums = []
        for m in matches:
            nums_str = m.group(1)
            # Handle ranges: [2-4] -> [2, 3, 4]
            if '-' in nums_str:
                parts = nums_str.split('-')
                try:
                    start, end = int(parts[0].strip()), int(parts[1].strip())
                    cited_nums.extend(range(start, end + 1))
                except (ValueError, IndexError):
                    pass
            # Handle lists: [1, 3, 5]
            elif ',' in nums_str:
                for part in nums_str.split(','):
                    try:
                        cited_nums.append(int(part.strip()))
                    except ValueError:
                        pass
            # Single number: [3]
            else:
                try:
                    cited_nums.append(int(nums_str.strip()))
                except ValueError:
                    pass
        
        if cited_nums:
            # Remove citations from text to get clean claim
            text_clean = citation_pattern.sub('', line).strip()
            
            claims.append({
                "claim": line,
                "text": text_clean,
                "citations": sorted(list(set(cited_nums))),
                "line_no": line_no
            })
    
    return claims


def verify_claim_batch(
    claims_batch: list[dict],
    papers: list[dict],
    crew,
    role: str = "verifier"
) -> list[dict[str, Any]]:
    """Verify one batch of claims with an LLM judge.
    
    Args:
        claims_batch: List of claims to verify (max 5 per batch)
        papers: Full list of papers with abstracts/extended text
        crew: Crew instance (for ask method)
        role: Role name for LLM call
    
    Returns:
        List of verification results: {
            "claim_index": 0,
            "verdict": "SUPPORTS" | "CONTRADICTS" | "NOT_MENTIONED",
            "reason": "explanation",
            "confidence": 0.0-1.0
        }
    """
    if not claims_batch:
        return []
    
    # Build verification prompt
    verif_items = []
    for i, claim_obj in enumerate(claims_batch):
        claim_text = claim_obj["text"]
        citations = claim_obj["citations"]
        
        # Get cited papers' content
        cited_papers = []
        for cite_num in citations:
            if 1 <= cite_num <= len(papers):
                paper = papers[cite_num - 1]
                # Use extended (fulltext) if available, else abstract
                content = paper.get("extended") or paper.get("abstract") or ""
                cited_papers.append({
                    "num": cite_num,
                    "title": paper.get("title", "")[:120],
                    "content": content[:1500]  # Limit to avoid context overflow
                })
        
        verif_items.append({
            "index": i,
            "claim": claim_text,
            "cited_papers": cited_papers
        })
    
    prompt = (
        "You are a citation verification judge. For each claim, check if the cited papers "
        "SUPPORT, CONTRADICT, or do NOT_MENTION the claim.\n\n"
        "Criteria:\n"
        "- SUPPORTS: Paper content directly confirms the claim (numbers, methods, results match)\n"
        "- CONTRADICTS: Paper content conflicts with the claim\n"
        "- NOT_MENTIONED: Paper doesn't discuss this specific claim\n\n"
        "Return JSON only:\n"
        '{"verifications": [{"claim_index": 0, "verdict": "SUPPORTS|CONTRADICTS|NOT_MENTIONED", '
        '"reason": "1 sentence", "confidence": 0.0-1.0}]}\n\n'
        f"Claims to verify:\n{json.dumps(verif_items, ensure_ascii=False, indent=2)}"
    )
    
    try:
        from . import crew as C
        ans = crew.ask(role, "verifier", [
            {"role": "system", "content": "You verify citations in research literature."},
            {"role": "user", "content": prompt}
        ], want_tokens=2000)
        
        result = C.extract_json(ans, {})
        return result.get("verifications", [])
    
    except Exception:
        # Fallback: assume all claims are valid if verifier fails
        return [
            {
                "claim_index": i,
                "verdict": "NOT_VERIFIED",
                "reason": "Verifier error",
                "confidence": 0.0
            }
            for i in range(len(claims_batch))
        ]


def verify_all_claims(
    literature_md: str,
    papers: list[dict],
    crew,
    batch_size: int = 5
) -> dict[str, Any]:
    """Verify all claims in the literature.
    
    Args:
        literature_md: Literature review markdown
        papers: List of papers
        crew: Crew instance
        batch_size: Number of claims per LLM call (default 5)
    
    Returns:
        {
            "total_claims": int,
            "verified": [list of verified claims],
            "contradicted": [list of contradicted claims],
            "not_mentioned": [list of claims without support],
            "not_verified": [list of claims that failed verification]
        }
    """
    claims = extract_claims(literature_md)
    
    if not claims:
        return {
            "total_claims": 0,
            "verified": [],
            "contradicted": [],
            "not_mentioned": [],
            "not_verified": []
        }
    
    # Batch verification
    all_results = []
    for i in range(0, len(claims), batch_size):
        crew._check_stop()
        batch = claims[i:i+batch_size]
        results = verify_claim_batch(batch, papers, crew, role="verifier")
        
        # Match results back to original claims
        for res in results:
            claim_idx = res.get("claim_index", 0)
            if 0 <= claim_idx < len(batch):
                original_claim = batch[claim_idx]
                all_results.append({
                    "claim": original_claim["claim"],
                    "text": original_claim["text"],
                    "citations": original_claim["citations"],
                    "line_no": original_claim["line_no"],
                    "verdict": res.get("verdict", "NOT_VERIFIED"),
                    "reason": res.get("reason", ""),
                    "confidence": res.get("confidence", 0.0)
                })
    
    # Categorize
    verified = [c for c in all_results if c["verdict"] == "SUPPORTS"]
    contradicted = [c for c in all_results if c["verdict"] == "CONTRADICTS"]
    not_mentioned = [c for c in all_results if c["verdict"] == "NOT_MENTIONED"]
    not_verified = [c for c in all_results if c["verdict"] == "NOT_VERIFIED"]
    
    return {
        "total_claims": len(claims),
        "verified": verified,
        "contradicted": contradicted,
        "not_mentioned": not_mentioned,
        "not_verified": not_verified,
        "verification_rate": len(verified) / len(claims) if claims else 0.0
    }


def format_verification_report(verif_result: dict) -> str:
    """Format the verification result as a markdown report."""
    lines = [
        "# Citation Verification Report",
        "",
        f"Total claims checked: {verif_result['total_claims']}",
        f"Verified (SUPPORTS): {len(verif_result['verified'])}",
        f"Contradicted: {len(verif_result['contradicted'])}",
        f"Not mentioned: {len(verif_result['not_mentioned'])}",
        f"Verification rate: {verif_result['verification_rate']*100:.1f}%",
        ""
    ]
    
    if verif_result["contradicted"]:
        lines.append("## ⚠️ Contradicted Claims (Possible Hallucinations)")
        for c in verif_result["contradicted"]:
            lines.append(f"- Line {c['line_no']}: {c['claim']}")
            lines.append(f"  - Reason: {c['reason']}")
        lines.append("")
    
    if verif_result["not_mentioned"]:
        lines.append("## ⚠️ Unsupported Claims")
        for c in verif_result["not_mentioned"][:10]:  # Show max 10
            lines.append(f"- Line {c['line_no']}: {c['text'][:100]}... (cites {c['citations']})")
            lines.append(f"  - Reason: {c['reason']}")
        if len(verif_result["not_mentioned"]) > 10:
            lines.append(f"... and {len(verif_result['not_mentioned']) - 10} more")
        lines.append("")
    
    if verif_result["verified"]:
        lines.append("## ✓ Verified Claims")
        lines.append(f"{len(verif_result['verified'])} claims verified successfully")
        lines.append("")
    
    return "\n".join(lines)
