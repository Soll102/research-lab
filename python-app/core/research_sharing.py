"""Explicit artifact permissions. Approval never implies sharing consent."""
from __future__ import annotations

import copy
import json
import re
import uuid

from .research_project import sha,material_project_sha
from .research_results import attribution, selected_rows, verify_approval

SCOPES = ('provider', 'human_review', 'public_export')


def empty_store(): return {'schema':1,'grants':[],'revocations':[]}


def branch_permissions(store, excluded):
    """Filter pre-restore permissions out of a branch without changing the live store."""
    validate_store(store)
    if not isinstance(excluded, (list, tuple)) or not all(isinstance(key, str) for key in excluded):
        raise ValueError("Invalid restored permission history")
    if not excluded:
        return store
    blocked = set(excluded)
    return {**store, "grants": [g for g in store["grants"] if g["id"] not in blocked],
            "revocations": [r for r in store["revocations"] if r["grant_id"] not in blocked]}


def validate_store(store):
    if (not isinstance(store,dict) or not {'schema','grants','revocations'} <= set(store)
            or set(store) - {'schema','grants','revocations','rev'}
            or store['schema'] != 1 or not isinstance(store['grants'],list)
            or not isinstance(store['revocations'],list)):
        raise ValueError('Invalid sharing store')
    if 'rev' in store and (type(store['rev']) is not int or store['rev'] < 0):
        raise ValueError('Invalid sharing store revision')
    ids = set()
    for record in store['grants']:
        if (not isinstance(record,dict) or record.get('id') in ids or not isinstance(record.get('id'),str)
                or record.get('scope') not in SCOPES or not isinstance(record.get('recipient'),str)
                or not record['recipient'] or type(record.get('allow_run_derivations')) is not bool):
            raise ValueError('Invalid or duplicate grant')
        _artifact(record.get('artifact'))
        attribution(record.get('reviewer'),record.get('granted_at'))
        ids.add(record['id'])
    for rev in store['revocations']:
        if not isinstance(rev,dict) or rev.get('grant_id') not in ids: raise ValueError('Unknown revoked grant')
        attribution('revocation',rev.get('revoked_at'))


def _artifact(artifact):
    if (not isinstance(artifact,dict) or set(artifact) != {'id','sha256','kind'}
            or not isinstance(artifact.get('id'),str) or not artifact['id']
            or not isinstance(artifact.get('kind'),str) or not artifact['kind']
            or not isinstance(artifact.get('sha256'),str) or not re.fullmatch('[a-f0-9]{64}',artifact['sha256'])):
        raise ValueError('Explicit artifact identity/hash/kind is required')


def artifact(kind, sid, value): return {'id':sid,'kind':kind,'sha256':sha(value)}


def grant(store: dict, artifact: dict, scope: str, recipient: str, *, reviewer: str,
          granted_at: str, allow_run_derivations: bool = False) -> dict:
    validate_store(store); _artifact(artifact); attribution(reviewer,granted_at)
    if scope not in SCOPES or not isinstance(recipient,str) or not recipient.strip() or len(recipient) > 200:
        raise ValueError('Sharing scope and exact recipient are required')
    if type(allow_run_derivations) is not bool: raise ValueError('Explicit derivation choice required')
    result = copy.deepcopy(store)
    result['grants'].append({'id':str(uuid.uuid4()),'artifact':copy.deepcopy(artifact),'scope':scope,
        'recipient':recipient,'reviewer':reviewer,'granted_at':granted_at,
        'allow_run_derivations':allow_run_derivations})
    return result


def revoke(store: dict, grant_id: str, *, revoked_at: str) -> dict:
    validate_store(store); attribution('revocation',revoked_at)
    if grant_id not in {g['id'] for g in store['grants']}: raise ValueError('Unknown grant')
    result = copy.deepcopy(store)
    if grant_id not in {r['grant_id'] for r in result['revocations']}:
        result['revocations'].append({'grant_id':grant_id,'revoked_at':revoked_at})
    return result


def _active(store, record, seen=None):
    seen = set() if seen is None else set(seen)
    if record['id'] in seen: return False
    seen.add(record['id'])
    if record['id'] in {r['grant_id'] for r in store['revocations']}: return False
    if 'run_grant_id' not in record: return True
    parent = next((g for g in store['grants'] if g['id'] == record['run_grant_id']),None)
    if (not parent or not parent['allow_run_derivations'] or not _active(store,parent,seen)
            or parent['scope'] != record['scope'] or parent['recipient'] != record['recipient']): return False
    return all(any(g['artifact']['sha256'] == h and g['scope'] == record['scope']
                   and g['recipient'] == record['recipient'] and _active(store,g,seen)
                   for g in store['grants']) for h in record.get('ancestor_hashes',[]))


def require_grant(store: dict, artifact_sha256: str, scope: str, recipient: str) -> None:
    validate_store(store)
    if scope not in SCOPES: raise ValueError('Unknown sharing scope')
    if not any(g['artifact']['sha256'] == artifact_sha256 and g['scope'] == scope
               and g['recipient'] == recipient and _active(store,g) for g in store['grants']):
        raise PermissionError('Artifact is local-only, revoked, or not shared with this recipient/scope')


def require_derivation_grant(store: dict, recipient: str) -> None:
    """Match the live parent-grant requirement used by register_generated."""
    validate_store(store)
    if not any(g["scope"] == "provider" and g["recipient"] == recipient
               and g["allow_run_derivations"] and _active(store, g) for g in store["grants"]):
        raise PermissionError("Derived analysis stays local. Review the derived context permission "
                              "in Research materials → Sharing before using AI for this draft.")


def register_generated(store: dict, artifact: dict, ancestor_hashes: list[str], *, run_grant_id: str) -> dict:
    validate_store(store); _artifact(artifact)
    if not isinstance(ancestor_hashes,list) or not ancestor_hashes or len(set(ancestor_hashes)) != len(ancestor_hashes):
        raise ValueError('Explicit unique generated-artifact ancestors are required')
    parent = next((g for g in store['grants'] if g['id'] == run_grant_id),None)
    if not parent or not parent['allow_run_derivations'] or not _active(store,parent):
        return copy.deepcopy(store)
    try:
        for h in ancestor_hashes: require_grant(store,h,parent['scope'],parent['recipient'])
    except PermissionError: return copy.deepcopy(store)
    if artifact['sha256'] in ancestor_hashes: raise ValueError('Generated ancestry cannot be cyclic')
    result = grant(store,artifact,parent['scope'],parent['recipient'],reviewer=parent['reviewer'],
                   granted_at=parent['granted_at'],allow_run_derivations=True)
    result['grants'][-1].update(run_grant_id=run_grant_id,ancestor_hashes=list(ancestor_hashes))
    return result


def contains_local_fixed_csv(content) -> bool:
    """Recognize the typed bundle, without decoding its embedded source CSV."""
    if not isinstance(content,str) or not content.lstrip().startswith('{'):
        return False
    from .fixed_regression_handoff import KIND
    try:
        value=json.loads(content)
    except (ValueError,RecursionError):
        return False  # Ordinary material/schema handling remains separate.
    return isinstance(value,dict) and value.get('kind')==KIND


def provider_projection(project: dict, inventory: dict, registry: dict, approval: dict, grants: dict,
                        *, recipient: str) -> dict:
    validate_store(grants)
    if inventory.get('project_sha256') != material_project_sha(project): raise ValueError('Project/inventory mismatch')
    require_grant(grants,sha(project),'provider',recipient)
    view = {'schema':1,'mode':project['mode'],'question':project['question'],
            'materials':[],'observations':[],'trial_context':[],'has_approved_results':False,
            'origin':'user_reported','collection_validity':'not_independently_established'}
    for material in inventory['materials']:
        try: require_grant(grants,material['sha256'],'provider',recipient)
        except PermissionError: continue
        content = inventory.get('contents',{}).get(material['sha256'])
        if contains_local_fixed_csv(content):
            raise PermissionError(
                'A fixed-regression bundle contains the full source CSV and is local-only. '
                'Revoke its raw provider grant and share selected observations and required trial context instead.')
        if content is not None:
            view['materials'].append({'id':material['id'],'role':material['role'],
                                      'sha256':material['sha256'],'content':content})
    if project['mode'] == 'paper_from_existing_results' or approval is not None:
        verify_approval(registry,approval,inventory['sha256'])
        for row in selected_rows(registry,approval['selected_ids']):
            require_grant(grants,sha(row),'provider',recipient)
            view['observations'].append(copy.deepcopy(row))
        for context in approval['trial_context']:
            require_grant(grants,sha(context),'provider',recipient)
            view['trial_context'].append(copy.deepcopy(context))
        view['has_approved_results'] = bool(view['observations'])
    return view
