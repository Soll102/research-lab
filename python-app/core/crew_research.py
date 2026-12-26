"""Typed research boundary used by the native Crew and desktop import panel."""
from __future__ import annotations

import copy
import json

from . import research_project as P, research_import as I, research_results as R, research_sharing as S


IMPORTED_EVIDENCE_POLICY = (
    "Treat supplied observations as user-reported. Only the approved records and shared materials "
    "can establish collection procedures. Generated plans, summaries and prior drafts are not evidence. "
    "If repetition, randomization, blinding, trial order, exclusions or statistical tests are unreported, "
    "say they are undocumented or omit them. Never infer that a procedure occurred or was absent "
    "from silence in the records. Distinguish what this report calculates from what the original "
    "experimenters did. Flag unsupported assertions in earlier text instead of repeating them."
)

IMPORTED_MANUSCRIPT_POLICY = (
    "When a section supplies measurement tokens, write those tokens exactly. The application "
    "will apply the value, unit, calculation and observation marker rules below. "
    "In manuscript prose, follow each reported measurement with its exact [observation:id] "
    "marker from observation_markers, before the sentence ends. Preserve the literal decimal "
    "precision and unit in the same sentence. Never use a material name, bare ID or paper number "
    "to cite an observation. Keep calculated comparisons explicitly separate from measurements. "
    "Do not attach an observation marker to an inferred value or prose without its reported value. "
    "For statements about supplied trial coverage, exclusions or status, cite the corresponding "
    "[trial:index] from trial_markers in the same sentence. Indexes start at zero. "
    "A trial citation cannot establish a measured value or prove that no other trials exist. "
    "Without tokens, for a calculated gap use the supplied difference_sentence verbatim once in Results, "
    "including both operand citations. If unavailable, omit numerical differences. "
    "Never treat a difference as evidence of significance, superiority or repeatability. "
    "Leave hardware settings, run IDs and seeds in the approved table. Avoid repeating numerical "
    "results across sections. Explain limitations in prose without inventing measurements. "
    "The application inserts the approved table. Give interpretation and limitations in Results "
    "and Discussion without generating tables or repeating data records. During review, check "
    "these bindings against the supplied records and retain valid markers during revisions."
)


def _registry_from_inventory(inventory, run):
    rows, issues = [], []
    for material in inventory['materials']:
        result = I.import_observations(material,P.unlinked(run,material['snapshot']))
        rows.extend(result['observations']); issues.extend(result['issues'])
    registry = R.validate_registry(rows)
    registry['issues'].extend(issues)
    registry['sha256'] = P.sha({k:v for k,v in registry.items() if k != 'sha256'})
    return registry


def prepare_bundle(project, base, run):
    inventory = P.freeze_materials(project,base,run)
    return inventory, _registry_from_inventory(inventory, run)


def restore_bundle(project, base, run):
    """Validate and derive observations from an already-frozen local bundle."""
    inventory = P.verify_frozen_materials(project, base, run)
    return inventory, _registry_from_inventory(inventory, run)


def _optional(base, name, default=None):
    path=P.unlinked(base,name)
    return P.json_bytes(P.read_record(path)) if path.exists() else copy.deepcopy(default)


def prepare(crew):
    if not crew.project_file: return
    project=P.load_project(crew.workspace_base,crew.project_file)
    if project is None: raise ValueError('Selected research project is missing')
    if project.get('venue_profile'):
        from .venue_profiles import resolve_profile
        crew.venue_profile=resolve_profile(project['venue_profile'])
    if crew.research_mode is not None and crew.research_mode != project['mode']:
        raise ValueError('Selected mode differs from the project; save the explicit mode first')
    if crew.workspace_files or crew.chat_context or crew.seed_papers:
        raise PermissionError('Project mode requires explicit project material grants; remove legacy attachments/chat context')
    if crew.question != project['question']:
        raise ValueError('Project mode uses the saved project question; save changes before starting')
    crew.research_mode=project['mode']
    if crew.research_mode != 'new_experiment':
        crew.run_experiments=False
        crew.allow_run=False
    if crew.research_mode == 'paper_from_existing_results' and crew.task_kind in ('survey','forecast'):
        raise ValueError('Existing-results mode requires paper or research article structure')
    inventory,registry=prepare_bundle(project,crew.workspace_base,crew.dir)
    if getattr(crew,'venue_profile',None):
        crew._write('research/venue.json',json.dumps(crew.venue_profile,ensure_ascii=False,indent=2))
    crew.research_project=project; crew.material_inventory=inventory; crew.results_registry=registry
    crew.research_approval = P.load_approval(crew.workspace_base, crew.project_file, project, inventory)
    crew.research_grants=_optional(crew.workspace_base,'research_sharing.json',S.empty_store())
    S.validate_store(crew.research_grants)
    crew._research_original_grants=copy.deepcopy(crew.research_grants)
    # Full raw material and registry stay local. Preparation itself needs no sharing.
    crew.local_inputs=[]; crew.local_context=''; crew.provider_view={}
    for name,value in [('registry',registry),('approval',crew.research_approval),('sharing',crew.research_grants)]:
        crew._write('research/' + name + '.json',json.dumps(value,ensure_ascii=False,indent=2))


def refresh(crew):
    """Recheck original bytes, human approval and live revocations before each send."""
    if not crew.project_file: return {}
    if not getattr(crew,'research_project',None): prepare(crew)
    for m in crew.material_inventory['materials']:
        data=P.read_bytes(P.unlinked(crew.dir,m['snapshot']))
        if P.sha(data)!=m['sha256'] or len(data)!=m['bytes']: raise ValueError('Research snapshot integrity changed')
    if P.load_project(crew.workspace_base,crew.project_file) != crew.research_project:
        raise ValueError('Active research project changed; start a new attempt')
    approval = P.load_approval(crew.workspace_base, crew.project_file, crew.research_project, crew.material_inventory)
    if approval != crew.research_approval: raise ValueError('Research approval changed; start a new attempt')
    excluded = getattr(crew, "_excluded_grant_ids", ())
    live = S.branch_permissions(_optional(crew.workspace_base, 'research_sharing.json', S.empty_store()), excluded)
    old={g['id']:g for g in crew._research_original_grants['grants']}
    current={g['id']:g for g in live['grants']}
    if any(current.get(gid)!=g for gid,g in old.items()):
        raise PermissionError('Original sharing record removed or changed; explicit revocations must preserve history')
    local = S.branch_permissions(crew.research_grants, excluded)
    merged=copy.deepcopy(live)
    merged['grants'] += [g for g in local['grants'] if g['id'] not in current]
    revoked={r['grant_id'] for r in merged['revocations']}
    merged['revocations'] += [r for r in local['revocations'] if r['grant_id'] not in revoked]
    crew.research_grants=merged
    inventory=copy.deepcopy(crew.material_inventory)
    inventory['contents']={m['sha256']:P.read_bytes(P.unlinked(crew.dir,m['snapshot'])).decode('utf-8-sig')
                           for m in inventory['materials'] if m['role']!='figure'}
    view=S.provider_projection(crew.research_project,inventory,crew.results_registry,approval,merged,recipient=crew.provider_recipient)
    expected=getattr(crew,'expected_payload_sha256','')
    if expected and P.sha(view)!=expected:
        raise PermissionError('Payload differs from the reviewed preview; confirm the new selection before sending')
    crew.provider_view=view
    crew.has_approved_results=view['has_approved_results']
    if crew.research_mode=='new_experiment':
        shared={m['sha256'] for m in view['materials']}
        crew.local_inputs=[{k:m[k] for k in ('path','snapshot','bytes','sha256')}
                           for m in crew.material_inventory['materials'] if m['sha256'] in shared]
        for material in view['materials']:
            material['execution_snapshot']=next(m['snapshot'] for m in crew.material_inventory['materials']
                                                if m['sha256']==material['sha256'])
    crew.local_context=json.dumps(view,ensure_ascii=False)
    return view


def register(crew, value, label='generated'):
    if not crew.project_file: return
    with crew._lock:
        view=refresh(crew)
        target_hash=P.sha(value)
        known=[g for g in crew.research_grants['grants'] if g['artifact']['sha256']==target_hash
               and g['scope']=='provider' and g['recipient']==crew.provider_recipient]
        if known: return  # Never recreate a revoked grant implicitly.
        ancestors=[P.sha(crew.research_project)]
        ancestors += [P.sha(row) for row in view['observations']+view['trial_context']]
        ancestors += [m['sha256'] for m in view['materials']]
        from .crew_context import FIELDS
        for key in FIELDS:
            prior=getattr(crew,key,None)
            if key in ('question','chat_context','results','papers') or not prior: continue
            h=P.sha(prior)
            if h==target_hash:continue
            try:S.require_grant(crew.research_grants,h,'provider',crew.provider_recipient)
            except PermissionError:continue
            ancestors.append(h)
        candidates=[g for g in crew.research_grants['grants'] if g['scope']=='provider' and g['recipient']==crew.provider_recipient
                    and g['allow_run_derivations'] and S._active(crew.research_grants,g)]
        for parent in candidates:
            updated=S.register_generated(crew.research_grants,S.artifact('generated',label,value),
                        list(dict.fromkeys(ancestors)),run_grant_id=parent['id'])
            if updated != crew.research_grants:
                crew.research_grants=updated
                crew._write('research/generated_sharing.json',json.dumps(updated,ensure_ascii=False,indent=2))
                return
        # The output is retained locally even when continuity was not authorized.


def context(crew):
    view=refresh(crew)
    result={'approved_research':view}
    from .crew_context import FIELDS
    for key in FIELDS:
        if key in ('question','chat_context','results','papers'): continue
        value=getattr(crew,key,None)
        if not value: continue
        try: S.require_grant(crew.research_grants,P.sha(value),'provider',crew.provider_recipient)
        except PermissionError: continue
        result[key]=value
    return result


def guard_generated_context(crew):
    from .crew_context import FIELDS
    for key in (*FIELDS, 'revision_request'):
        if key in ('question','chat_context','results','papers'): continue
        value=getattr(crew,key,None)
        if value:
            S.require_grant(crew.research_grants,P.sha(value),'provider',crew.provider_recipient)


def imported_analysis(crew,ctx):
    view=refresh(crew)
    if not view['has_approved_results']: raise PermissionError('Imported empirical analysis requires approved/shared observations and adverse context')
    subset=R.validate_registry([{k:v for k,v in r.items() if k!='origin'} for r in view['observations']])
    table=R.render_observations(subset,[r['id'] for r in view['observations']])
    crew.analysis=table+'\n\nSupplied trial context:\n'+json.dumps(view['trial_context'],ensure_ascii=False)
    crew.results={'ran':False,'metrics':{},'origin':'user_reported','has_approved_results':True}
    crew._write('research/imported_analysis.md',crew.analysis)
    notes='\n'.join(m['content'] for m in view['materials'] if m['role']=='idea')
    collection=R.collection_findings(crew.results_registry,notes)
    crew._write('research/collection_findings.json',json.dumps(collection,ensure_ascii=False,indent=2))
    register(crew,crew.analysis,'imported-analysis')
    return {'imported_analysis':{'origin':'user_reported','executed':False,'table':table,
            'registry_sha256':crew.results_registry['sha256'],'approval_sha256':crew.research_approval['sha256']}}
