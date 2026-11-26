"""Argument and comparison briefs shared by the Labs outline and section writer."""
from __future__ import annotations

import json

VERSION = 1
EDITORIAL_POLICY = (
    "Build a coherent scientific narrative: question, evidence, mechanisms, conditional "
    "answer and limitations. Group related work by competing approaches and compare "
    "mechanism, data, metrics, controls, strengths and limitations within each theme. "
    "Explain how each cited study relates to the question; avoid a catalog of summaries. "
    "Do not claim superiority without comparable evaluation conditions or novelty "
    "without supporting literature. A literature synthesis is a contribution of "
    "analysis, not a new empirical method. Preserve honest limitations. Keep operational "
    "details in Methods and provenance artifacts; do not repeatedly narrate validators, "
    "quote matching, code reuse or source attribution in every paragraph. State attribution "
    "clearly once where needed, then use concise citations and precise natural prose."
)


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
        "writing_task": "Use source-supported comparisons to develop this section's argument; do not reproduce this JSON."},
        ensure_ascii=False)
