"""Deterministic checks for numeric references and unsupported source markers."""
from __future__ import annotations

from . import crew_claims as CLAIMS


def validate(document: str, registry: list[dict], kind: str = "research") -> dict:
    """Return a visible, bounded validation record; empty registries are valid inputs."""
    registry = list(registry or [])
    try:
        indices = sorted(CLAIMS.citation_indices(CLAIMS._prose(document or "", kind)))
        issues = CLAIMS.reference_issues(document or "", registry, kind)
    except (TypeError, ValueError) as exc:
        return {"status": "invalid", "registered": len(registry), "cited": [],
                "unmatched": [], "issues": [f"Citation verification failed: {exc}"]}
    unmatched = [index for index in indices if not 1 <= index <= len(registry)]
    status = "needs_attention" if issues else "verified"
    return {"status": status, "registered": len(registry), "cited": indices,
            "unmatched": unmatched, "issues": issues}
