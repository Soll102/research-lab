"""Citation Verifier (Idea 1) - Phase 2.

Multi-hop citation verification: check whether claims with [n] in the literature
are actually supported by paper [n].

Reduces hallucination: "Paper [3] shows nDCG 68.1→72.3" when paper [3] says no such thing.
"""
from __future__ import annotations

import json
import re
from typing import Any
from . import crew as C, budget as B, crew_context as CC
from .crew_entailment import support_issue


def validate_batch(raw: str, count: int) -> list[dict]:
    data = C.extract_json(raw, {})
    rows = data.get("verifications") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError("Verifier must return exactly one result for every assigned claim_index")
    seen = set()
    for row in rows:
        idx = row.get("claim_index") if isinstance(row, dict) else None
        if type(idx) is not int or idx in seen or not 0 <= idx < count:
            raise ValueError("Verifier returned a duplicate or unknown claim_index")
        seen.add(idx)
        if (row.get("verdict") not in {"SUPPORTS", "CONTRADICTS", "NOT_MENTIONED"}
                or type(row.get("confidence")) not in (int, float) or not 0 <= row["confidence"] <= 1
                or not isinstance(row.get("reason"), str) or not row["reason"].strip()):
            raise ValueError("Verifier needs a verdict, nonempty reason and finite confidence in 0..1")
    return rows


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
                content, coverage = CC.select_context(
                    {"abstract": paper.get("abstract") or "", "extended": paper.get("extended") or ""},
                    claim_text, 4000)
                cited_papers.append({
                    "num": cite_num,
                    "title": paper.get("title", "")[:120],
                    "content": content, "retrieval_coverage": coverage,
                    "scope": "Supplied excerpts only; absent details may be outside the retrieved context"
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
        "Return exactly one verdict for EVERY assigned index, with no duplicates or extra indices. "
        "Open problems do not establish a solved capability. Silence in a sample does not prove "
        "absence across the corpus. A detail absent from the supplied excerpt is NOT_MENTIONED, "
        "not a claim about the entire paper.\n"
        f"Claims to verify:\n{json.dumps(verif_items, ensure_ascii=False, indent=2)}"
    )
    
    try:
        ans = crew.ask(role, "verifier", [
            {"role": "system", "content": "You verify citations in research literature."},
            {"role": "user", "content": prompt}
        ], want_tokens=2000, effort_override="none",
            response_validator=lambda raw: validate_batch(raw, len(claims_batch)),
            include_run_memory=False, include_workspace_context=False)
        
        result = C.extract_json(ans, {})
        rows = result.get("verifications", []) if isinstance(result, dict) else []
        for row in rows if isinstance(rows, list) else []:
            idx = row.get("claim_index") if isinstance(row, dict) else None
            if type(idx) is not int or not 0 <= idx < len(claims_batch) or row.get("verdict") != "SUPPORTS":
                continue
            item = verif_items[idx]
            evidence = [(p["num"], p["content"]) for p in item["cited_papers"] if p["content"].strip()]
            if set(claims_batch[idx]["citations"]) != {i for i, _ in evidence}:
                row.update(verdict="NOT_VERIFIED", reason="A cited source has no supplied text", confidence=0.0)
                continue
            issue = support_issue(item["claim"], evidence, range(1, len(papers) + 1))
            if issue and isinstance(row.get("reason"), str) and row["reason"].strip():
                row.update(verdict="NOT_MENTIONED", reason=issue, confidence=0.0,
                           model_verdict="SUPPORTS", entailment_issue=issue)
        return rows if isinstance(rows, list) else []
    
    except (C.CrewStopped, C.CrewError, B.BudgetExhausted):
        raise
    except Exception:
        # Failed verification is unresolved, never supported.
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
    batch_size: int = 5,
    max_claims: int | None = None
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
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")
    claims = extract_claims(literature_md)
    discovered_claims = len(claims)
    if max_claims is not None:
        claims = claims[:max(0, int(max_claims))]

    if not claims:
        return {
            "total_claims": 0,
            "verified": [],
            "contradicted": [],
            "not_mentioned": [],
            "not_verified": [], "verification_rate": 0.0,
            "discovered_claims": discovered_claims, "assessed": 0, "coverage_complete": False,
            "unselected_count": discovered_claims, "assignment_complete": False,
        }
    
    # Batch verification
    all_results = []
    for i in range(0, len(claims), batch_size):
        crew._check_stop()
        batch = claims[i:i+batch_size]
        from . import crew_protocol as P, crew_state as CS
        identity = P.digest({"version": 2, "batch": batch, "papers": papers, "role": "verifier"})
        cache = f"context/verifier_batches/{identity}.json"
        results = None
        if getattr(crew, "dir", None) is not None:
            try:
                saved = CS.read_json(crew.dir, cache)
                if saved.get("identity") == identity:
                    results = validate_batch(json.dumps({"verifications": saved.get("results")}), len(batch))
            except (OSError, ValueError):
                pass
        if results is None:
            results = verify_claim_batch(batch, papers, crew, role="verifier")
            try:
                validate_batch(json.dumps({"verifications": results}), len(batch))
            except ValueError:
                pass
            else:
                if getattr(crew, "dir", None) is not None:
                    crew._write(cache, json.dumps({"identity": identity, "results": results}, ensure_ascii=False, indent=2))
        
        # Exactly one well-typed verdict for each assigned index. Reject the
        # batch on unknown/duplicate IDs; missing answers remain unresolved.
        indexed, duplicate, malformed = {}, set(), False
        for res in results if isinstance(results, list) else []:
            idx = res.get("claim_index") if isinstance(res, dict) else None
            if type(idx) is not int or not 0 <= idx < len(batch):
                malformed = True
                continue
            if idx in indexed:
                duplicate.add(idx)
            indexed[idx] = res
        for claim_idx, original_claim in enumerate(batch):
            res = indexed.get(claim_idx) or {}
            confidence = res.get("confidence", 0.0)
            valid = (not malformed and not duplicate and
                     res.get("verdict") in ("SUPPORTS", "CONTRADICTS", "NOT_MENTIONED") and
                     type(confidence) in (int, float) and 0 <= confidence <= 1 and
                     isinstance(res.get("reason"), str) and bool(res["reason"].strip()))
            all_results.append({
                "claim": original_claim["claim"],
                "text": original_claim["text"],
                "citations": original_claim["citations"],
                "line_no": original_claim["line_no"],
                "verdict": res["verdict"] if valid else "NOT_VERIFIED",
                "reason": res.get("reason", "") if valid else "Missing, duplicate or invalid verification result",
                "confidence": confidence if valid else 0.0,
                **({"model_verdict": res["model_verdict"], "entailment_issue": res["entailment_issue"]}
                   if valid and res.get("entailment_issue") and res.get("model_verdict") else {})
            })
    
    # Categorize
    verified = [c for c in all_results if c["verdict"] == "SUPPORTS"]
    contradicted = [c for c in all_results if c["verdict"] == "CONTRADICTS"]
    not_mentioned = [c for c in all_results if c["verdict"] == "NOT_MENTIONED"]
    not_verified = [c for c in all_results if c["verdict"] == "NOT_VERIFIED"]
    
    return {
        "total_claims": len(claims),
        "discovered_claims": discovered_claims,
        "assessed": len(claims) - len(not_verified),
        "assignment_complete": not not_verified,
        "unselected_count": discovered_claims - len(claims),
        "coverage_complete": len(claims) == discovered_claims and not not_verified,
        "verified": verified,
        "contradicted": contradicted,
        "not_mentioned": not_mentioned,
        "not_verified": not_verified,
        "verification_rate": len(verified) / len(claims) if claims else 0.0
    }


def format_verification_report(verif_result: dict) -> str:
    """Format the verification result as a markdown report."""
    assigned = verif_result["total_claims"]
    discovered = verif_result.get("discovered_claims", assigned)
    assessed = verif_result.get("assessed", assigned - len(verif_result["not_verified"]))
    lines = [
        "# Citation Verification Report",
        "",
        f"Claims checked: {assessed}/{discovered} detected citation-bearing lines",
        f"Claims assigned: {assigned}; not selected: {discovered - assigned}",
        "Coverage counts assessments, not proof that a source supports a claim.",
        f"Unresolved: {len(verif_result['not_verified'])}",
        f"Verified (SUPPORTS): {len(verif_result['verified'])}",
        f"Contradicted: {len(verif_result['contradicted'])}",
        f"Not mentioned: {len(verif_result['not_mentioned'])}",
        f"Supported among assigned claims: {verif_result['verification_rate']*100:.1f}%",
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
