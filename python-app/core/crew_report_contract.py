"""Run-bound source registry and editor-reviewed factual constraints.

This module checks identities and quotations; it never executes source material
or infers that an arbitrary quotation establishes a scientific interpretation.
"""
from __future__ import annotations

import hashlib
import json
import re

from . import crew_metadata as META, workspace as WS

FILE = "report_contract.json"


def digest(value):
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def bindings(crew):
    papers = [META.normalize(p) for p in getattr(crew, "papers", []) or []]
    return {
        "results_sha256": hashlib.sha256(WS._jail("05_results.json", base=crew.dir).read_bytes()).hexdigest(),
        "code_sha256": hashlib.sha256(WS._jail("04_experiment.py", base=crew.dir).read_bytes()).hexdigest(),
        "inputs_sha256": digest(getattr(crew, "local_inputs", []) or []),
        "papers_sha256": digest([{k: p.get(k) for k in ("id", "title", "url", "authors", "published", "year", "venue", "doi", "arxiv_id", "abstract", "extended", "source_document_id", "citation_status", "citation_source_format")}
                                 for p in papers]),
    }


def load(crew):
    base = getattr(crew, "dir", None)
    if base is None or not WS._jail(FILE, base=base).is_file():
        return {"sources": [], "facts": [], "status": "not_provided"}
    path = WS._jail(FILE, base=base)
    if path.stat().st_size > 262144:
        raise ValueError("Report contract exceeds capacity")
    value = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(value, dict) or value.get("schema") != 1 or value.get("bindings") != bindings(crew):
        raise ValueError("Report contract is invalid or stale; retain the draft and refresh its source review")
    papers = getattr(crew, "papers", []) or []
    sources, material = [], {}
    for i, p in enumerate(papers, 1):
        material[f"paper:{i}"] = p.get("extended") or p.get("abstract") or ""
    supplied_sources = value.get("sources", [])
    if not isinstance(supplied_sources, list) or len(supplied_sources) > 32:
        raise ValueError("Report contract supports at most 32 supplementary sources")
    source_ids = set()
    for source in supplied_sources:
        if not isinstance(source, dict):
            raise ValueError("Supplementary report source must be an object")
        source = META.normalize(source)
        if any(not isinstance(source.get(k), str) or not source[k].strip()
               for k in ("id", "title", "kind", "path", "sha256")):
            raise ValueError("Supplementary source needs complete identity, metadata and a file hash")
        if source["id"] in source_ids or source["id"].startswith(("paper:", "file:")):
            raise ValueError("Supplementary source ID duplicates or overrides a reserved identity")
        source_ids.add(source["id"])
        source_path = WS._jail(source["path"], base=base)
        raw = source_path.read_bytes()
        if len(raw) > WS.MAX_READ_BYTES or hashlib.sha256(raw).hexdigest() != source["sha256"]:
            raise ValueError(f"Supplementary report source changed: {source['id']}")
        source["text"] = raw.decode("utf8")
        source["citation"] = len(papers) + len(sources) + 1
        sources.append(source)
        material[source["id"]] = source["text"]
    facts = value.get("facts", [])
    if not isinstance(facts, list) or len(facts) > 100:
        raise ValueError("Report contract must contain at most 100 reviewed facts")
    seen = set()
    for fact in facts:
        if not isinstance(fact, dict) or not isinstance(fact.get("id"), str) or fact["id"] in seen:
            raise ValueError("Reviewed facts need unique IDs")
        seen.add(fact["id"])
        if not isinstance(fact.get("statement"), str) or not fact["statement"].strip() or not fact.get("anchors"):
            raise ValueError("Reviewed fact needs a statement and actual source anchors")
        if not isinstance(fact["anchors"], list):
            raise ValueError("Reviewed source anchors must be a list")
        for anchor in fact["anchors"]:
            if not isinstance(anchor, dict) or not isinstance(anchor.get("source"), str):
                raise ValueError("Reviewed source anchor must identify an actual source")
            key = anchor.get("source")
            if key and key.startswith("file:"):
                raw = WS._jail(key[5:], base=base).read_bytes()
                text = raw.decode("utf8")
                actual = hashlib.sha256(raw).hexdigest()
            else:
                text = material.get(key, "")
                actual = digest(text)
            quote = anchor.get("quote")
            if not isinstance(quote, str) or not quote or quote not in text or actual != anchor.get("sha256"):
                raise ValueError(f"Reviewed fact source anchor changed: {fact['id']}")
        for pattern in fact.get("reject_patterns", []):
            if not isinstance(pattern, str) or len(pattern) > 500:
                raise ValueError("Reviewed rejection pattern is invalid")
            re.compile(pattern)
        requirements = fact.get("section_requirements", [])
        if not isinstance(requirements,list) or len(requirements)>16:
            raise ValueError("Reviewed section requirements must be a bounded list")
        for requirement in requirements:
            if (not isinstance(requirement,dict) or not isinstance(requirement.get("section"),str)
                    or not requirement["section"].strip() or not isinstance(requirement.get("message"),str)
                    or not requirement["message"].strip()):
                raise ValueError("Section requirement needs an explicit scope and message")
            from .crew import REPORT_STRUCTURES
            known_sections={s["key"] for s in REPORT_STRUCTURES.get(getattr(crew,"task_kind","research"),REPORT_STRUCTURES["research"])}
            if requirement["section"] not in known_sections:
                raise ValueError("Section requirement names an unknown article scope")
            groups = requirement.get("pattern_groups")
            if (not isinstance(groups,list) or not groups or len(groups)>8
                    or any(not isinstance(g,list) or not g or len(g)>8 for g in groups)):
                raise ValueError("Section requirement needs bounded nonempty alternative-pattern groups")
            for pattern in [p for g in groups for p in g]:
                if not isinstance(pattern,str) or not pattern or len(pattern)>500:
                    raise ValueError("Required source pattern is invalid")
                re.compile(pattern)
    return {**value, "sources": sources, "status": "bound_source_review"}


def registry(crew):
    papers = [META.normalize(p) for p in getattr(crew, "papers", []) or []]
    return papers + load(crew)["sources"]


def observation_issues(crew, text):
    """Reject invalid measurement citations before caching model-written prose."""
    contract = getattr(crew, "manuscript_contract", None)
    if not contract or "[observation:" not in text:
        return []
    from . import manuscript_contract as manuscript
    result = manuscript.check_numeric_bindings(text, crew.results_registry, contract)
    advice = {
        "numeric_mismatch": "Cite an observation only beside its exact reported value and unit. "
                            "Remove measurement markers from setup, limitations and derived comparisons.",
        "unapproved_observation": "Use only the exact observation IDs from the approved records.",
        "unit_mismatch": "Keep the approved unit exactly as recorded immediately after its value.",
        "unverified_difference": "Use the supplied difference_sentence verbatim or omit the calculation.",
    }
    codes = dict.fromkeys(issue["code"] for issue in result["issues"] if issue["code"] in advice)
    return [f"{code}: {advice[code]}" for code in codes]


_PROCEDURE = r"(?:randomi[sz]ation|blinding)"
_PROCEDURE_ASSERTION = re.compile(
    rf"\b(?:trials?|runs?|participants?|experiments?)\s+(?:was|were)\s+(?:not\s+)?(?:randomi[sz]ed|blinded)\b"
    rf"|\b(?:used|applied|performed|employed)\s+(?:no\s+)?{_PROCEDURE}\b"
    rf"|\b{_PROCEDURE}(?:[, ]+(?:and |or )?[\w-]+){{0,8}}\s+(?:was|were)\s+"
    r"(?:not\s+)?(?:performed|used|applied|implemented|absent|omitted)\b",
    re.I,
)


def _procedures(text):
    return {name for name, pattern in (("randomization", r"\brandomi[sz]"), ("blinding", r"\bblind"))
            if re.search(pattern, text, re.I)}


def procedure_issues(crew, prose):
    """Flag categorical design claims in reports based on measurements alone."""
    if getattr(crew, "research_mode", None) != "paper_from_existing_results":
        return []
    view = getattr(crew, "provider_view", None) or {}
    if not view.get("observations"):
        return []
    shared = None
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", prose):
        match = _PROCEDURE_ASSERTION.search(sentence)
        if not match or re.search(r"\b(?:whether|if)\s+(?:the\s+)?$", sentence[:match.start()], re.I):
            continue
        # A procedure may be explicitly named in approved context. Leave such
        # claims to the source review. Never consult private workspace files.
        if shared is None:
            shared = _procedures(json.dumps([view.get(k, []) for k in
                                             ("observations", "trial_context", "materials")]))
        if _procedures(match.group()) - shared:
            return ["Randomization or blinding is undocumented in the supplied records. "
                    "Omit the assertion or describe the procedure as unknown."]
    return []


def issues(crew, text):
    from . import crew_claims as CLAIMS
    prose = CLAIMS._prose(text, getattr(crew, "task_kind", "research"), keep_inline=True)
    problems = observation_issues(crew, prose) + procedure_issues(crew, prose)
    for fact in load(crew)["facts"]:
        if any(re.search(pattern, prose, re.I | re.S) for pattern in fact.get("reject_patterns", [])):
            problems.append(f"Source-reviewed fact {fact['id']}: {fact['statement']}")
    if re.search(r"\b(?:claim|src)-[a-f0-9]{12,}\b", prose, re.I):
        problems.append("Do not emit internal claim/source IDs in article prose.")
    return problems


def requirement_issues(crew, text):
    """Check finished sections, not writer continuation fragments or sampled claims."""
    from . import crew_claims as CLAIMS, crew_revision as REVISION
    kind = getattr(crew,"task_kind","research")
    _, sections = REVISION.split_sections(text,kind)
    problems = []
    for fact in load(crew)["facts"]:
        for requirement in fact.get("section_requirements",[]):
            matching = [s["text"] for s in sections if s["id"]==requirement["section"]]
            if not matching:
                continue  # Missing article sections have their own structural gate.
            prose = CLAIMS._prose("\n\n".join(matching),kind,keep_inline=True)
            if any(not any(re.search(pattern,prose,re.I|re.S) for pattern in group)
                   for group in requirement["pattern_groups"]):
                problems.append(f"Source-reviewed requirement {fact['id']}: {requirement['message']}")
    return problems
