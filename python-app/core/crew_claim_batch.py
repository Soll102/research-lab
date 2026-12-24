"""Validate claim decisions at the batch boundary without inventing model answers."""
from collections import Counter
import json
import re

_VERDICTS = {"supported", "contradicted", "uncertain"}


def review_status(claim, unresolved):
    if claim.get("assessment_status") == "no_eligible_evidence":
        return "Missing evidence"
    if claim.get("claim_ref") in unresolved:
        return "Not assessed"
    verdict = claim.get("verdict")
    if claim.get("grounded") is True and verdict in ("supported", "contradicted"):
        return verdict.capitalize()
    return "Uncertain"


def review_summary(audit, report):
    """Only show counts bound to the selected draft. Keep unassessed claims separate."""
    from .crew_protocol import digest
    if not isinstance(audit, dict) or not report or audit.get("report_sha256") != digest(report):
        return ""
    claims = audit.get("claims")
    unresolved = audit.get("unresolved", [])
    if (not isinstance(claims, list) or not claims or len(claims) != audit.get("assigned")
            or not isinstance(unresolved, list) or not all(isinstance(r, str) for r in unresolved)
            or not all(isinstance(c, dict) and isinstance(c.get("claim_ref"), str) for c in claims)):
        return ""
    pending = set(unresolved)
    refs = {c["claim_ref"] for c in claims}
    if (len(refs) != len(claims) or not pending <= refs or audit.get("assessed") != len(refs - pending)
            or any(c.get("assessment_status") == "no_eligible_evidence" and c["claim_ref"] not in pending
                   for c in claims)):
        return ""
    counts = Counter(review_status(c, pending) for c in claims)
    coverage = "complete" if audit.get("coverage_complete") is True and not pending else "incomplete"
    return (f"Claims assessed: {audit['assessed']}/{len(claims)} · coverage {coverage}\n"
            f"Supported: {counts['Supported']} · Contradicted: {counts['Contradicted']} · "
            f"Uncertain: {counts['Uncertain']}\nMissing evidence: {counts['Missing evidence']} · "
            f"Other unassessed: {counts['Not assessed']}")


def missing_evidence_reason(sources, cited, local):
    """Explain an empty allowed quote set without inferring a model verdict."""
    if local:
        return "No eligible quote for the cited observation or trial. Check the ID and approved records."
    if cited:
        return "No eligible quote for the cited paper. Check its reference number and available text."
    if not sources:
        return "No sources are available for this draft. Add evidence or narrow the claim."
    if all(source.get("kind") in {"imported_observation", "imported_trial_context"} for source in sources):
        return ("No explicit local evidence link. Cite the observation or trial for reported values. "
                "Identify calculations, interpretations and limitations separately.")
    return "No eligible passage was retrieved. Review the claim and its source links."


def inspect(raw, claim_addresses, quote_addresses, requirements, allowed, quote_citations, max_quotes):
    """Return individually bound checks and separate schema/quote repair diagnostics.

    Do not extract inner rows from malformed JSON or infer a row verdict from a
    top-level verdict. Unknown and duplicate IDs cannot supply any decision.
    """
    if isinstance(raw, str):
        raw = raw.strip()
        fenced = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", raw, re.I)
        try:
            raw = json.loads(fenced[1] if fenced else raw)
        except (ValueError, RecursionError):
            raw = None
    rows = raw.get("checks", raw.get("claim_checks")) if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return [], ["Return one valid JSON object with a checks array"], [], set()

    def resolve(row):
        ref = row.get("claim_ref") if isinstance(row, dict) else None
        return claim_addresses.get(ref, ref) if isinstance(ref, str) else None

    counts = Counter(resolve(row) for row in rows)
    checks, schema_errors, binding_errors = [], [], []
    if any(ref not in requirements for ref in counts):
        schema_errors.append("Unknown or missing claim_ref; use only this batch's assigned IDs")
    for alias, ref in claim_addresses.items():
        if counts[ref] != 1:
            problem = "Missing" if not counts[ref] else "Duplicate"
            schema_errors.append(f"{problem} check for {alias}")
    inverse = {ref: alias for alias, ref in claim_addresses.items()}
    for row in rows:
        ref = resolve(row)
        if ref not in requirements or counts[ref] != 1:
            continue
        alias = inverse[ref]
        verdict = row.get("verdict")
        if not isinstance(verdict, str) or verdict not in _VERDICTS:
            schema_errors.append(f"{alias} needs its own explicit verdict")
            continue
        quote = row.get("quote_ref")
        selected = row.get("quote_refs", [quote] if quote is not None else [])
        if (not isinstance(selected, list) or len(selected) > max_quotes
                or any(not isinstance(q, str) for q in selected) or len(set(selected)) != len(selected)):
            schema_errors.append(f"{alias} quote_refs must contain at most {max_quotes} distinct supplied quotation IDs")
            continue
        selected = [quote_addresses.get(q, q) for q in selected]
        if len(set(selected)) != len(selected) or any(q not in quote_citations for q in selected):
            schema_errors.append(f"{alias} has an unknown or duplicate quote_ref")
            continue
        if verdict == "supported" and not selected:
            schema_errors.append(f"{alias} supported checks require actual supplied quotation IDs")
            continue
        entry = {"claim_ref": ref, "quote_refs": selected, "verdict": verdict}
        outside = any(q not in allowed[ref] for q in selected)
        selected_sources = {quote_citations[q] for q in selected}
        missing = set(requirements[ref]) - selected_sources
        if outside or (verdict == "supported" and missing):
            entry.update(reported_model_verdict=verdict, verdict="uncertain", evidence_binding_issue=(
                f"Required citations {requirements[ref]}; selected quotation sources "
                f"{sorted(selected_sources, key=str)}; "
                + ("one or more quote anchors were not retrieved for this claim; " if outside else "")
                + (f"missing cited sources {sorted(missing)}." if missing else "claim-external quote evidence.")))
            if verdict == "supported":
                binding_errors.append(f"{alias} used incomplete or claim-external evidence")
        checks.append(entry)
    return checks, schema_errors, binding_errors, {ref for ref in requirements if counts[ref] > 1}
