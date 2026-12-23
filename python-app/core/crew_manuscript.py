"""Argument and comparison briefs shared by the Labs outline and section writer."""
from __future__ import annotations

import json
import re

VERSION = 6
EDITORIAL_POLICY = (
    "Build a coherent scientific narrative: question, evidence, mechanisms, conditional "
    "answer and limitations. Group related work by competing approaches and compare "
    "mechanism, data, metrics, controls, strengths and limitations within each theme. "
    "Explain how each cited study relates to the question; avoid a catalog of summaries. "
    "Do not claim superiority without comparable evaluation conditions or novelty "
    "without supporting literature. Call findings contradictory only when they concern the same outcome "
    "under comparable conditions and cannot both be true; different mechanisms, "
    "emphases, metrics or missing comparisons do not establish a contradiction. "
    "Infer a scaling trend only from matched measurements that vary the named factor; "
    "speedups on different tasks, models or hardware do not establish how speedup "
    "changes with sequence length. A literature synthesis is a contribution of "
    "analysis, not a new empirical method. Preserve honest limitations. Keep operational "
    "details in Methods and provenance artifacts; do not repeatedly narrate validators, "
    "quote matching, code reuse or source attribution in every paragraph. State attribution "
    "clearly once where needed, then use concise citations and precise natural prose. "
    "Treat the outline, earlier sections and citation-purpose notes as provisional "
    "interpretations, not evidence. Check factual statements against the supplied source "
    "text, including the subject and conditions of each claim. A statement about a "
    "baseline does not establish the same property for a new method. Distinguish "
    "arithmetic complexity, memory footprint, memory traffic and measured runtime; "
    "one does not establish the others. Do not supply remembered datasets, bounds, "
    "implementation details or causal explanations that the excerpts do not contain. "
    "Before each paper-based factual sentence, check privately that a supplied passage "
    "supports the entire sentence, including its subject, mechanism and conditions. "
    "An abstract-only source does not grant access to the full paper: familiar textbook "
    "details, equations and implementation procedures still need available source text. "
    "A title, method name or valid citation number is not that evidence. If only part "
    "of a sentence is supported, remove the unsupported part or explicitly state the "
    "evidence gap. Mark cross-source deductions as interpretation, not quoted findings. "
    "Mark a proposed decision rule as a hypothesis when its operating conditions "
    "were not evaluated. Evidence that does not establish a ranking cannot prove "
    "that a ranking or universal winner is impossible. State the narrower evidence "
    "gap. Each section must advance the argument rather than repeat the same "
    "definitions, scope notice and conditional recommendation."
)


def source_scopes(sources):
    """Expose exactly which source fields are available, without correctness labels."""
    return [{"citation": index, "source_id": source.get("id"),
             "scope": source.get("snapshot_scope") or (
                 "run_artifact" if source.get("kind") and source.get("path") else
                 "retrieved_excerpt" if source.get("extended") else
                 "abstract_only" if source.get("abstract") else "metadata_only"),
             "available_fields": [field for field in ("abstract", "extended") if source.get(field)]}
            for index, source in enumerate(sources, 1)]


def venue(crew):
    profile_id=(getattr(crew,'research_project',None) or {}).get('venue_profile')
    if not profile_id:return None
    from .venue_profiles import resolve_profile,profile_sha256
    resolved=resolve_profile(profile_id)
    return {'profile':resolved,'sha256':profile_sha256(resolved)}


def bind_project_outline(crew,outline,*,persist=True):
    if not getattr(crew,'has_approved_results',False):return None
    from . import crew_research,manuscript_contract as M,crew_report_contract as C
    from .venue_profiles import resolve_profile
    view=crew_research.refresh(crew)
    sources={p.get('id') or f'reference-{i}' for i,p in enumerate(C.registry(crew),1)}
    contributions=M.validate_contributions(outline.get('contributions',[]),sources,
                                          {r['id'] for r in view['observations']})
    sections=[]
    for index,section in enumerate(outline['sections']):
        row=dict(section); row['id']=str(row.get('id',f'section-{index+1}')).replace('_','-')
        row.setdefault('observation_ids',[]); row.setdefault('table_ids',[])
        if 'result' in row['title'].lower():
            row['table_ids']=['results']; row['observation_ids']=[r['id'] for r in view['observations']]
        sections.append(row)
    selected_venue=(venue(crew) or {}).get('profile') or resolve_profile('generic')
    contract=M.bind_sections({'sections':sections,'source_ids':sorted(sources)},contributions,
                            crew.results_registry,crew.research_approval,selected_venue)
    if persist:
        crew.manuscript_contract=contract
        crew._write('research/contributions.json',json.dumps(contributions,ensure_ascii=False,indent=2))
        crew._write('research/manuscript_contract.json',json.dumps(contract,ensure_ascii=False,indent=2))
    return contract


def story(outline, crew):
    raw = outline.get("research_story", {})
    raw = raw if isinstance(raw, dict) else {}
    empirical = bool((crew.results or {}).get("ran"))
    return {"schema": VERSION, "question": crew.question, 'venue':venue(crew),
        "contribution_type": ('approved_existing_results' if getattr(crew,'has_approved_results',False) else
                              "recorded_experiment" if empirical else "literature_synthesis"),
        "thesis": str(outline.get("thesis") or "")[:1600],
        "motivation": str(raw.get("motivation") or crew.question)[:1200],
        "answer": str(raw.get("answer") or outline.get("thesis") or "Answer only within the available evidence.")[:1600],
        "comparison_axes": [str(x)[:150] for x in raw.get("comparison_axes", []) if isinstance(x, str)][:6]
            if isinstance(raw.get("comparison_axes"), list) else [],
        "limitations": [str(x)[:300] for x in raw.get("limitations", []) if isinstance(x, str)][:6]
            if isinstance(raw.get("limitations"), list) else [],
        "scope": "An editorial proposal, not independent verification or proof of novelty."}


def brief(outline, section, crew):
    from . import crew_literature as L
    entries = L.current_map(crew)["entries"]
    indices = section.get("cites", [])
    entries = [e for e in entries if e["index"] in indices] if indices else entries
    return json.dumps({"story": outline.get("research_story") or story(outline, crew),
        "section": section["title"], "argument": section.get("argument"),
        "comparison_axes": ["mechanism", "data and metric", "controls", "tradeoffs", "source limitations"],
        "citation_purposes": entries,
        "section_task": section_task(section["title"]),
        "writing_task": "Use source-supported comparisons to develop this section's argument; do not reproduce this JSON."},
        ensure_ascii=False)


def section_task(title):
    """Different jobs for sections prevent the same mini-review in every part."""
    name = title.casefold()
    if name == "abstract":
        return "Summarize the completed body's supported answer and its principal limitation; add no new findings."
    if "introduction" in name:
        return "Establish the question, stakes and comparison framework; leave detailed source results to related work."
    if "overview" in name or "related work" in name:
        return "Group approaches by mechanism and compare their source-reported findings and evaluation settings."
    if "methodology" in name:
        return "Describe the synthesis actually performed; clearly label any proposed experiment as future work."
    if "analysis" in name or "comparison" in name or "discussion" in name:
        return "Develop cross-source reasoning, disagreements and conditional decisions without repeating the source summaries."
    if "limitation" in name:
        return "Identify specific uncertainties and how they restrict the answer; do not repeat the whole literature review."
    if "conclusion" in name:
        return "Answer the question within the evidence and identify the next discriminating test; introduce no new factual claims."
    return "Add the evidence or reasoning assigned to this section and connect it to the argument."


def literature_note_context(crew) -> bool:
    """User notes guide a synthesis but are not bibliographic sources."""
    return bool(getattr(crew, "task_kind", "") in ("survey", "paper", "research")
                and getattr(crew, "local_inputs", None)
                and not getattr(crew, "project_file", None)
                and not getattr(crew, "has_approved_results", False)
                and (crew.task_kind == "survey" or not getattr(crew, "run_experiments", False))
                and not (getattr(crew, "results", {}) or {}).get("ran"))


def planning_text(crew, text: str) -> str:
    """Remove copied note markers from generated planning prose only.

    Source text, frozen manifests, registered artifacts and draft output must
    remain exact. Avoid teaching the writer the invalid citation by example.
    """
    if not literature_note_context(crew):
        return text
    for i, entry in enumerate(crew.local_inputs, 1):
        for name in (entry.get("path"), entry.get("snapshot"), f"W{i}"):
            if name:
                marker = f"[{name}]"
                text = re.sub(r" +" + re.escape(marker) + r"(?=[.,;:])", "", text)
                text = text.replace(marker, "")
    return text


def writing_sources(crew, sources):
    """Unnumbered notes already travel separately from published evidence."""
    if not literature_note_context(crew):
        return sources
    return [s for s in sources if s.get("kind") != "workspace" or s.get("paper_idx") is not None]


_RESULT_VALUE = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?\s*(?:[%×]|x\b|times\b)", re.I)


def survey_focus(title: str, accepted: list[str]) -> str:
    """Carry a bounded result inventory even when the prose window rolls off."""
    focus = section_task(title)
    if title.casefold() == "abstract":
        return focus
    seen = dict.fromkeys(m.group() for part in accepted for m in _RESULT_VALUE.finditer(part))
    if seen:
        focus += (" Measurements already used in the body: " + ", ".join(list(seen)[:24])
                  + ". Interpret them without listing them again. These values are not evidence.")
    if re.search(r"introduction|methodology|limitations?|conclusion", title, re.I):
        focus += " Keep detailed numerical results in the evidence comparison."
    return focus


# Experimental only: opt in from a controlled runner; not enabled by the UI.
# crew.writer_goal_contract = {"enabled": True, "required_questions": [
#     {"id": "Q1", "question": "Which outcome is measured?",
#      "owner_section": "3. Analysis and Comparison",
#      "deliverable": "Distinguish the outcome from intermediate metrics."}]}
# Requirements must be explicit in the original task, not answers or new facts.
def goal_contract(crew, section_titles):
    """Validate an explicit question/section matrix; never infer user requirements.

    Absent or disabled leaves existing prompts/checkpoints unchanged. This is a
    trial interface, not a claim of better writing or semantic task completion.
    """
    from .crew_task_validation import prepare_goal_contract
    raw = getattr(crew, "writer_goal_contract", None)
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("writer_goal_contract must be an explicit configuration object")
    if raw.get("enabled") is False:
        return None
    if raw.get("enabled") is not True:
        raise ValueError("writer_goal_contract requires enabled=true or enabled=false")
    return prepare_goal_contract(crew.question, raw.get("required_questions"), section_titles)


def goal_brief(contract, section_title):
    """Route each question to one owner, without precomputing an answer."""
    if contract is None:
        return ""
    owned = [row for row in contract["required_questions"] if row["owner_section"] == section_title]
    return json.dumps({
        "section": section_title,
        "owned_deliverables": owned,
        "other_question_owners": [{"id": row["id"], "question": row["question"], "owner_section": row["owner_section"]}
                                  for row in contract["required_questions"]
                                  if row["owner_section"] != section_title],
        "instructions": (
            "This is a task-routing aid, not evidence or a verified answer. The original question controls. "
            "Develop this section's owned deliverables once. Other sections may connect to them, "
            "but should not repeat their full comparison or conclusion. Abstract/conclusion may "
            "briefly synthesize the completed body. For a source-dependent answer absent from the "
            "supplied text, state the specific unresolved question and missing evidence; do not invent "
            "a winner, treat non-reporting as a negative result, or replace the entire answer with caveats. "
            "For solvable calculations/extractions use the supplied task inputs. Label cross-source "
            "inferences and future tests as analysis/proposals, not reported findings. "
            "Do not print this routing matrix, its IDs, or self-assigned completion labels in the article.")},
        ensure_ascii=False)
