"""Keep reviewed manuscript revisions only when evidence/structure do not degrade."""
from __future__ import annotations

import copy
import json
import math

from . import crew_article as ARTICLE, crew_protocol as P, crew_report_contract as C, crew_state as CS
from . import workspace as WS

FILES = ("08_report.md", "08f_validation.json", "08d_article_audit.json", "08d_claim_assignment.json",
         "08g_article_review.json", "peer_review.json", "source_use.json", "readiness.json")
SNAPSHOT = "context/refinement/before_revision.json"


def research_identity(crew):
    return P.digest({key:getattr(crew,key,None) for key in
        ('venue_profile','results_registry','research_approval','manuscript_contract')})


def rank(crew, context):
    checks = ARTICLE.article_checks(crew.report, crew.task_kind, C.registry(crew))
    structural = (len(checks["missing_sections"]) + len(checks["duplicate_sections"])
                  + len(checks["bad_citations"]) + len(checks["editorial_issues"])
                  + len(checks["duplicate_paragraphs"]) + int(not checks["english_only"]))
    audit = crew.article_audit or {}
    current = audit.get("report_sha256") == P.digest(crew.report) and audit.get("coverage_complete") is True
    score = (context.get("review") or {}).get("total")
    finite = type(score) in (int, float) and math.isfinite(score)
    contract=getattr(crew,'manuscript_contract',None)
    numeric=0
    if contract:
        from .manuscript_contract import check_numeric_bindings
        findings=check_numeric_bindings(crew.report,crew.results_registry,contract)
        numeric=sum(issue.get('severity')=='error' for issue in findings.get('issues',[]))+int(not findings.get('passed',False))
    return (numeric, structural, 0 if current else 1, int(audit.get("issues", 0)) if current else 0,
            -score if finite else 0)


def capture(crew, context):
    files = {}
    for name in FILES:
        path = WS._jail(name, base=crew.dir)
        if path.is_file():
            files[name] = path.read_text(encoding="utf8")
    record = {"report": crew.report, "report_sha256": P.digest(crew.report),
        "registry_sha256": P.digest(C.registry(crew)), "research_identity":research_identity(crew), "rank": rank(crew, context),
        "context": copy.deepcopy(context), "files": files,
        "crew": {key: copy.deepcopy(getattr(crew, key, None)) for key in
                 ("review", "validation", "article_audit", "cjk_found", "reviewer_feedback", "warnings")}}
    crew._write(SNAPSHOT, json.dumps(record, ensure_ascii=False, indent=2))


def select(crew, context):
    """Return True when the previous bound draft was restored. Never invent Accept."""
    old = CS.read_json(crew.dir, SNAPSHOT)
    if P.digest(C.registry(crew)) != old["registry_sha256"]:
        raise ValueError("Reference registry changed during manuscript refinement")
    if old.get('research_identity')!=research_identity(crew):
        raise ValueError('Research evidence or manuscript contract changed during refinement')
    candidate_sha = P.digest(crew.report)
    outcome = {"previous": old["report_sha256"], "candidate": candidate_sha,
               "previous_rank": old["rank"], "candidate_rank": rank(crew, context)}
    degraded = tuple(outcome["candidate_rank"]) > tuple(old["rank"])
    outcome["decision"] = "reverted" if degraded else "retained"
    if degraded:
        folder = f"context/refinement/rejected/{candidate_sha}"
        for name in FILES:
            path = WS._jail(name, base=crew.dir)
            if path.is_file():
                crew._write(folder + "/" + name, path.read_text(encoding="utf8"))
        crew._write(folder + "/review_context.json", json.dumps(context, ensure_ascii=False, indent=2))
        crew.report = old["report"]
        for key, value in old["crew"].items():
            setattr(crew, key, value)
        for name, content in old["files"].items():
            crew._write(name, content)
        for name in set(FILES) - set(old["files"]):
            path = WS._jail(name, base=crew.dir)
            if path.is_file():
                path.unlink()  # newly generated candidate-only artifact is already archived
        context.clear()
        context.update(old["context"])
    context["refinement_outcome"] = outcome
    crew._write("08i_refinement.json", json.dumps(outcome, ensure_ascii=False, indent=2))
    return degraded
