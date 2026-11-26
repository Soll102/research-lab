"""Code-owned research contracts, search provenance and release decisions.

Model roles may propose interpretations; they cannot grant execution approval,
declare data provenance, or turn incomplete verification into a passed review.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone

WORKFLOW_VERSION = 3
SPEC_FIELDS = ("hypothesis", "method", "metric", "baseline", "data", "success")
CONTROL_FIELDS = ("split", "seeds", "leakage_prevention", "uncertainty", "failure_policy")
METHOD_SCORE_FIELDS = ("specific", "falsifiable", "cost", "novel")
ROLE_CONTRACTS = {
    "manager": "Own the question, subquestions and provisional scope; do not approve experiments.",
    "literature": "Own retrieved source snapshots and screening records; preserve conflicting findings.",
    "data": "Own contextual observations and attached inputs; news and popularity are not benchmark data.",
    "evidence": "Own exact claim/quote anchors; an anchor establishes provenance, not scientific validity.",
    "verify": "Own one verdict per assigned citation claim, including unresolved items.",
    "synthesizer": "Compare mechanisms and conditions; separate findings, contradictions and hypotheses.",
    "design": "Own the final protocol based on completed discovery, evidence and synthesis.",
    "critic": "Review the final method before execution; unresolved findings block code generation.",
    "experiment": "Execute only an approved protocol with current execution permission; retain actual code and inputs.",
    "analysis": "Interpret completed measurements with their provenance and limits; do not invent results.",
    "idea": "Propose future hypotheses separately from findings; do not claim novelty is established.",
    "writer": "Write from the evidence and approved protocol; preserve uncertainty and comparison conditions.",
    "reviewer": "Assess the article and complete every assigned final claim check; never default to Accept.",
}


def digest(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def empirical(crew) -> bool:
    if getattr(crew,'research_mode',None)=='paper_from_existing_results': return False
    return bool(crew.run_experiments and crew.task_kind not in {"survey", "forecast"})


def validate_spec(spec: dict) -> dict:
    """Return the canonical scientific fields, excluding model-owned governance.

    Raw model output is saved by the caller. Approval status, commentary and
    supplemental JSON fields do not become part of the executable method.
    """
    if not isinstance(spec, dict):
        raise ValueError("Experiment design must be an object")
    if any(not isinstance(spec.get(k), str) or not spec[k].strip() for k in SPEC_FIELDS):
        raise ValueError("Experiment design needs hypothesis, method, metric, baseline, data and success")
    controls = spec.get("controls")
    if not isinstance(controls, dict) or any(
        not isinstance(controls.get(k), str) or not controls[k].strip() for k in CONTROL_FIELDS
    ):
        raise ValueError("Experiment controls need split, seeds, leakage prevention, uncertainty and failure policy")
    return {**{key: spec[key].strip() for key in SPEC_FIELDS},
            "controls": {key: controls[key].strip() for key in CONTROL_FIELDS}}


def input_binding(crew) -> str:
    """Bind a reviewed design to the frozen inputs it was reviewed against."""
    return digest(list(getattr(crew, "local_inputs", [])))


def method_review(data: dict) -> dict:
    """Validate method judgments; repair arithmetic without strengthening a verdict.

    Models sometimes report the component mean as a total. Component scores are
    retained and summed by code. A corrected OK still needs a fresh, consistent
    review before it can authorize execution.
    """
    if not isinstance(data, dict):
        raise ValueError("Method review must be an object")
    scores = data.get("scores")
    if not isinstance(scores, dict) or any(
        type(scores.get(key)) not in (int, float) or not 0 <= scores[key] <= 5
        or not math.isfinite(scores[key]) for key in METHOD_SCORE_FIELDS
    ):
        raise ValueError("Method review needs four finite numeric scores from 0 to 5")
    reported = data.get("total")
    if type(reported) not in (int, float) or not 0 <= reported <= 20 or not math.isfinite(reported):
        raise ValueError("Method review total must be a finite number from 0 to 20")
    if data.get("verdict") not in ("OK", "REVISE", "REJECT"):
        raise ValueError("Method review verdict must be OK, REVISE or REJECT")
    issues = data.get("must_fix")
    if not isinstance(issues, list) or any(not isinstance(item, str) for item in issues):
        raise ValueError("Method review must_fix must be a list of strings")
    result = dict(data)
    total = sum(scores[key] for key in METHOD_SCORE_FIELDS)
    result["total"] = total
    if not math.isclose(reported, total, abs_tol=1e-9, rel_tol=0):
        result["reported_total"] = reported
        result["total_normalized"] = True
    return result


def save_search(crew, queries, candidates, *, errors=(), mode="model_assisted") -> dict:
    """Record observed decisions. Unreviewed exclusions remain explicitly unreviewed."""
    selected = {digest([p.get("id"), p.get("title"), p.get("url")]): p for p in crew.papers}
    records = []
    for p in candidates:
        key = digest([p.get("id"), p.get("title"), p.get("url")])
        kept = selected.get(key)
        records.append({
            "source_key": key, "id": p.get("id"), "title": p.get("title"), "url": p.get("url"),
            "provider": p.get("source"), "decision": "included" if kept else "not_selected",
            "reason": (kept or {}).get("why") or "No individual screening rationale recorded",
            "assessment": mode if kept else "not_individually_assessed",
            "abstract_sha256": digest((kept or p).get("abstract") or ""),
            "extended_sha256": digest((kept or p).get("extended") or ""),
            "source_scope": "retrieved_excerpt" if (kept or p).get("extended") else "abstract_only",
        })
    payload = {"schema": 1, "searched_at_utc": datetime.now(timezone.utc).isoformat(),
               "queries": list(queries), "errors": list(errors), "candidates": records,
               "selected": len(crew.papers),
               "scope": "Bounded discovery and narrative synthesis; not a systematic review or exhaustive search."}
    crew._write("search_log.json", json.dumps(payload, ensure_ascii=False, indent=2))
    return payload


def build(crew, ctx, spec) -> dict:
    from . import crew_evidence as E
    source_records = E.build_sources(crew)
    kind = "empirical_experiment" if empirical(crew) else (
        "conditional_forecast" if crew.task_kind == "forecast" else "narrative_synthesis")
    return {
        "schema": 1, "workflow_version": WORKFLOW_VERSION, "status": "proposed",
        "contribution_type": kind, "question": crew.question,
        "subquestions": (ctx.get("roadmap") or {}).get("subquestions", []),
        "protocol": spec, "execution_enabled": bool(empirical(crew) and crew.allow_run),
        "sources": [{k: s.get(k) for k in ("id", "kind", "paper_idx", "path", "sha256")}
                    for s in source_records],
        "source_digest": E.source_digest(source_records),
        "literature_sha256": digest(crew.literature or ""),
        "literature_plan_sha256": digest(ctx.get("literature_plan") or {}),
        "research_cutoff": getattr(crew, "research_cutoff", None),
        "synthesis_sha256": digest(ctx.get("synthesis") or ""),
        "input_snapshots": list(getattr(crew, "local_inputs", [])),
        "input_binding_sha256": input_binding(crew),
        "screening": {"inclusion": ["Relevance to the question and stated subquestions", "Retrievable source text"],
                      "exclusion": ["Duplicate source", "Outside bounded selection"],
                      "limits": "Relevance screening is model assisted; omitted candidates may remain unassessed.",
                      "record": "search_log.json"},
        "evidence_limits": ["Exact quotes establish provenance, not semantic or methodological validity.",
                            "Selected claim audits do not establish whole-article factual coverage.",
                            "Retrieved extended text may omit methods, tables or limitations.",
                            "Observed execution does not establish valid measurements or generalizability."],
        "roles": ROLE_CONTRACTS,
    }


def save(crew, protocol) -> dict:
    protocol = dict(protocol)
    protocol.pop("sha256", None)
    protocol["sha256"] = digest(protocol)
    crew._write("research_protocol.json", json.dumps(protocol, ensure_ascii=False, indent=2))
    return protocol


def execution_manifest(crew) -> dict:
    """Record observed inputs/code and their bounds, never infer which dataset code used."""
    result = crew.results or {}
    return {"schema": 1, "workflow_version": WORKFLOW_VERSION,
            "code_sha256": digest(crew.code or ""), "backend": result.get("backend"),
            "workdir": result.get("workdir"), "exit": result.get("exit"),
            "execution_succeeded": result.get("ran") is True,
            "input_snapshots": list(getattr(crew, "local_inputs", [])),
            "data_kind": result.get("data_kind", "unknown"),
            "provenance_status": "unverified",
            "scope": "Input availability is observed; actual dataset usage and external origin are unverified.",
            "metrics_sha256": digest(result.get("metrics") or {}),
            "code_conformance": getattr(crew, "code_conformance", None),
            "protocol_sha256": (getattr(crew, "research_protocol", None) or {}).get("sha256")}


def has_finite_measurement(value) -> bool:
    """Measurement tables may be nested; booleans and nonfinite values are not metrics."""
    if type(value) is int:
        return True
    if type(value) is float:
        return math.isfinite(value)
    if isinstance(value, dict):
        return any(has_finite_measurement(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(has_finite_measurement(item) for item in value)
    return False


def readiness(crew, ctx, checks) -> dict:
    audit = getattr(crew, "article_audit", None) or {}
    review = ctx.get("review") or {}
    score = review.get("total")
    score_ok = type(score) in (int, float) and 70 <= score <= 100
    reasons = []
    if getattr(crew,'research_mode',None)=='paper_from_existing_results':
        try:
            from . import crew_research
            view=crew_research.refresh(crew)
            if not view['has_approved_results']: reasons.append('No approved imported results')
        except (ValueError,PermissionError,OSError):
            reasons.append('Imported result integrity, approval or sharing no longer valid')
        path=crew.dir/'research/numeric_findings.json'
        if path.is_file():
            from .crew_state import read_json
            numeric=read_json(crew.dir,'research/numeric_findings.json')
            if not numeric.get('passed') or numeric.get('unresolved',1):
                reasons.append('Numeric/caption claims retain unresolved or adverse findings')
    if ctx.get("verdict") != "Accept" or not score_ok or review.get("must_fix"):
        reasons.append("Article review is incomplete, below threshold, or has unresolved findings")
    if not checks.get("passed"):
        reasons.append("Article validation or assigned claim checks have not passed")
    for issue in (ctx.get("task_validation") or {}).get("issues", []):
        reasons.append("Original task requirement unmet: " + issue)
    if ctx.get("revision_blocked"):
        reasons.append("Revision scope is unresolved")
    if empirical(crew) and (crew.results or {}).get("ran") is not True:
        reasons.append("Planned experiment has no successful execution")
    if empirical(crew):
        metrics = (crew.results or {}).get("metrics") or {}
        if not has_finite_measurement(metrics):
            reasons.append("Experiment has no finite quantitative measurements")
    return {"schema": 1, "workflow_version": WORKFLOW_VERSION,
            "state": "reviewed_draft" if not reasons else "needs_review",
            "reasons": reasons, "report_sha256": digest(crew.report or ""),
            "evidence_state": "selected_claims_assessed" if audit.get("coverage_complete") else "incomplete",
            "claim_scope": audit.get("scope", "No final claim audit"),
            "publication_ready": False,
            "scope": "An internal reviewed draft still needs independent scientific and editorial assessment."}
