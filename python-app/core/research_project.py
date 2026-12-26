"""Offline, allowlisted research inputs and immutable byte snapshots."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from . import workspace as WS

MODES = ('literature_synthesis', 'paper_from_existing_results', 'new_experiment')
ROLES = ('idea', 'experiment_log', 'measurements', 'figure', 'reference')
TEXT_FORMATS = {'.json': 'json', '.jsonl': 'jsonl', '.csv': 'csv', '.md': 'text',
                '.txt': 'text', '.log': 'text', '.bib': 'text', '.ris': 'text'}
FIGURE_FORMATS = {'.png': 'png', '.jpg': 'jpeg', '.jpeg': 'jpeg', '.pdf': 'pdf'}


def canonical(data) -> bytes:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf8')


def sha(data) -> str:
    return hashlib.sha256(data if isinstance(data, bytes) else canonical(data)).hexdigest()


def material_project_sha(project:dict)->str:
    # Venue formatting changes invalidate manuscript/export descendants, not
    # the scientific input inventory or its observation approval.
    return sha({k:v for k,v in project.items() if k!='venue_profile'})


def identifier(value, label='ID') -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', value) or len(value) > 64:
        raise ValueError(label + ' must be lowercase kebab-case, 1–64 characters')
    return value


def relative_path(value: str) -> str:
    if (not isinstance(value, str) or not value or '\\' in value or ':' in value or value.startswith('/')
            or any(part in ('', '.', '..') for part in value.split('/'))):
        raise PermissionError('Expected a safe workspace-relative path')
    return value


def unlinked(base: Path, relative: str) -> Path:
    relative_path(relative)
    base = Path(base).absolute()
    # Reject links in the complete path, including a caller-supplied root.
    path = Path(base.anchor)
    for part in base.parts[1:] + Path(relative).parts:
        path /= part
        if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
            raise PermissionError('Linked research input or output path')
    return WS._jail(relative, base=base)


def read_bytes(path: Path) -> bytes:
    with path.open('rb') as handle:
        data = handle.read(WS.MAX_READ_BYTES + 1)
    if len(data) > WS.MAX_READ_BYTES:
        raise ValueError('Research material exceeds 2 MiB')
    return data


def read_record(path:Path)->bytes:
    """Internal JSON envelopes can exceed a single material's 2 MiB limit."""
    with path.open('rb') as handle:data=handle.read(32*1024*1024+1)
    if len(data)>32*1024*1024:raise ValueError('Research record exceeds 32 MiB')
    return data


def json_bytes(data: bytes):
    return json.loads(data.decode('utf-8-sig'), parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))


def validate_project(data: dict) -> dict:
    allowed = {'schema', 'project_id', 'question', 'mode', 'materials', 'venue_profile', 'cutoff', 'study_intent'}
    if not isinstance(data, dict) or set(data) - allowed or type(data.get('schema')) is not int or data['schema'] != 1:
        raise ValueError('Invalid research project schema or unknown fields')
    identifier(data.get('project_id'), 'Project ID')
    if not isinstance(data.get('question'), str) or not data['question'].strip() or len(data['question']) > 32000:
        raise ValueError('Project question is required and bounded')
    if data.get('mode') not in MODES:
        raise ValueError('Unknown research mode')
    if 'study_intent' in data and (data['study_intent'] != 'empirical' or data['mode'] not in MODES[:2]):
        raise ValueError('Empirical study intent requires a research or write-from-results phase')
    for key in ('venue_profile', 'cutoff'):
        if key in data and data[key] is not None and (not isinstance(data[key], str) or len(data[key]) > 128):
            raise ValueError('Invalid ' + key)
    materials = data.get('materials')
    if not isinstance(materials, list) or len(materials) > 8:
        raise ValueError('At most 8 materials are permitted')
    result = copy.deepcopy(data)
    seen = set()
    for entry in result['materials']:
        if not isinstance(entry, dict) or set(entry) - {'id', 'role', 'path', 'format', 'mapping'}:
            raise ValueError('Invalid material fields')
        mid = identifier(entry.get('id'), 'Material ID')
        if mid in seen: raise ValueError('Duplicate material ID')
        seen.add(mid)
        if entry.get('role') not in ROLES: raise ValueError('Unknown material role')
        path = relative_path(entry.get('path'))
        formats = FIGURE_FORMATS if entry['role'] == 'figure' else TEXT_FORMATS
        expected = formats.get(Path(path).suffix.lower())
        if not expected or entry.get('format', expected) != expected:
            raise ValueError('Unsupported material format or mismatched extension')
        entry['format'] = expected
        if 'mapping' in entry:
            if expected != 'csv' or not isinstance(entry['mapping'], dict):
                raise ValueError('Explicit mappings are only supported for CSV')
            from .research_import import validate_mapping
            validate_mapping(entry['mapping'])
    return result


def load_project(base: Path, relative: str = 'research_project.json') -> dict | None:
    path = unlinked(base, relative)
    if not path.exists(): return None
    return validate_project(json_bytes(read_bytes(path)))


def approval_path(base, relative, project):
    """Keep the original default-project location and isolate named projects."""
    path = relative_path(relative)
    if path == "research_project.json":
        return unlinked(base, "research_approval.json")
    key = sha([path, project["project_id"]])
    return unlinked(base, f".labs-approvals/{key}.json")


def load_approval(base, relative, project, inventory=None):
    target = approval_path(base, relative, project)
    if target.exists():
        return json_bytes(read_record(target))
    # Older versions used a single workspace file. Only use a legacy result
    # for a named project when the exact inventory already proves its identity.
    if inventory and relative != "research_project.json":
        legacy = unlinked(base, "research_approval.json")
        if legacy.is_file():
            data = json_bytes(read_record(legacy))
            if isinstance(data, dict) and data.get("inventory_sha256") == inventory["sha256"]:
                return data
    return None


def _snapshot_plan(project: dict, base: Path, run: Path):
    project = validate_project(project)
    prepared, inventory = [], []
    # Validate all source bytes and paths before creating anything in the run.
    for entry in project['materials']:
        path = unlinked(base, entry['path'])
        data = read_bytes(path)
        if entry['role'] != 'figure':
            data.decode('utf-8-sig', errors='strict')
        else:
            magic = {'png': b'\x89PNG\r\n\x1a\n', 'jpeg': b'\xff\xd8\xff', 'pdf': b'%PDF-'}[entry['format']]
            if not data.startswith(magic): raise ValueError('Figure signature does not match declared format')
        snapshot = 'research/materials/' + entry['id'] + Path(entry['path']).suffix.lower()
        unlinked(run, snapshot)
        inventory.append({**entry, 'snapshot': snapshot, 'bytes': len(data), 'sha256': sha(data)})
        prepared.append((snapshot, data))
    result = {'schema': 1, 'project_sha256': material_project_sha(project), 'materials': inventory}
    result['sha256'] = sha(result)
    return project, result, prepared


def _verify_snapshot_plan(project, result, prepared, run):
    if json_bytes(read_bytes(unlinked(run, 'research/inventory.json'))) != result:
        raise ValueError('Frozen inventory already exists with different inputs; start a new attempt')
    for rel, data in prepared:
        if read_bytes(unlinked(run, rel)) != data:
            raise ValueError('Frozen input bytes changed')
    if json_bytes(read_bytes(unlinked(run, 'research/project.json'))) != project:
        raise ValueError('Frozen project changed')
    return result


def verify_frozen_materials(project: dict, base: Path, run: Path) -> dict:
    """Read-only verification; even a missing snapshot is never recreated."""
    return _verify_snapshot_plan(*_snapshot_plan(project, base, run), run)


def freeze_materials(project: dict, base: Path, run: Path) -> dict:
    project, result, prepared = _snapshot_plan(project, base, run)
    target = unlinked(run, 'research')
    if target.exists():
        return _verify_snapshot_plan(project, result, prepared, run)
    run = Path(run)
    run.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.research-', dir=run))
    try:
        (staging / 'materials').mkdir()
        for rel, data in prepared:
            (staging / 'materials' / Path(rel).name).write_bytes(data)
        (staging / 'inventory.json').write_bytes(canonical(result))
        (staging / 'project.json').write_bytes(canonical(project))
        # A Windows scanner may briefly hold the newly created directory open.
        # Never replace a concurrent destination or retry validation failures.
        for attempt in range(4):
            try:os.rename(staging,target);break
            except PermissionError as exc:
                if getattr(exc,'winerror',None) not in (5,32,33) or target.exists() or attempt==3:raise
                __import__('time').sleep(.05*(attempt+1))
    finally:
        if staging.exists(): shutil.rmtree(staging)
    return result


def _derivation_snapshot(crew) -> dict:
    """Bind the in-memory grants, independent of subsequent provider responses."""
    from .research_sharing import validate_store
    grants = crew.research_grants
    validate_store(grants)
    data = json.dumps(grants, ensure_ascii=False, indent=2).encode('utf8')
    digest = sha(data)
    relative = f'research/derivations/{digest}.json'
    path = unlinked(crew.dir, relative)
    if not path.exists():
        WS.atomic_write(path, data)
    if read_record(path) != data:
        raise ValueError('Changed research snapshot or approval')
    return {'path': relative, 'sha256': digest}


def _legacy_derivations(data: bytes, digest: str) -> dict:
    """Recover a pre-snapshot checkpoint only if its exact bytes can be proved.

    Older workers appended generated grants between checkpoints. Discard only
    that suffix. Keep all revocations and reject changes to any earlier grant.
    Bound the work for very large or corrupted legacy files.
    """
    from .research_sharing import validate_store
    store = json_bytes(data)
    validate_store(store)

    def encode():
        return json.dumps(store, ensure_ascii=False, indent=2).encode('utf8')

    if encode() == data:
        grants = store['grants']
        limit = min(len(grants), 128, (64 * 1024 * 1024) // len(data))
        for _ in range(limit):
            last = grants.pop()
            if last['artifact']['kind'] != 'generated' or not last.get('run_grant_id'):
                break
            if sha(encode()) == digest:
                validate_store(store)
                return store
    raise ValueError('Changed research snapshot or approval')


def _read_binding(run: Path, name: str, binding: dict):
    if not isinstance(binding, dict) or not re.fullmatch('[a-f0-9]{64}', str(binding.get('sha256'))):
        raise ValueError('Unsafe project binding')
    digest = binding['sha256']
    relative = binding.get('path')
    legacy = name == 'generated_sharing' and relative == 'research/generated_sharing.json'
    expected = (f'research/derivations/{digest}.json' if name == 'generated_sharing'
                else f'research/{name}.json')
    if not legacy and relative != expected:
        raise ValueError('Unsafe project binding')
    data = read_record(unlinked(run, relative))
    if sha(data) == digest:
        return json_bytes(data)
    if legacy:
        return _legacy_derivations(data, digest)
    raise ValueError('Changed research snapshot or approval')


def project_checkpoint(crew) -> dict | None:
    if not getattr(crew,'project_file',None): return None
    if not getattr(crew,'research_project',None):
        raise ValueError('Prepare the research project before checkpointing')
    names=['project','inventory','registry','approval','sharing']
    if unlinked(crew.dir,'research/venue.json').is_file():names.append('venue')
    for name in ('contributions','manuscript_contract','figures'):
        if unlinked(crew.dir,f'research/{name}.json').is_file():names.append(name)
    artifacts={name:{'path':f'research/{name}.json','sha256':sha(read_record(unlinked(crew.dir,f'research/{name}.json')))}
               for name in names}
    if crew.research_grants != crew._research_original_grants:
        artifacts['generated_sharing'] = _derivation_snapshot(crew)
    return {'schema':1,'mode':crew.research_mode,'project_file':crew.project_file,'artifacts':artifacts}


def validate_project_resume(run: Path, record: dict) -> dict | None:
    saved=record.get('research_project')
    if saved is None:
        if unlinked(run,'research/project.json').exists():
            raise ValueError('Typed project checkpoint lost its research bindings')
        return None
    if not isinstance(saved,dict) or saved.get('schema')!=1 or saved.get('mode') not in MODES:
        raise ValueError('Invalid typed project checkpoint')
    artifacts=saved.get('artifacts')
    required={'project','inventory','registry','approval','sharing'}
    if not isinstance(artifacts,dict) or not required <= artifacts.keys() or set(artifacts)-required-{'generated_sharing','venue','contributions','manuscript_contract','figures'}:
        raise ValueError('Missing or unknown research artifacts')
    values = {name: _read_binding(run, name, binding) for name, binding in artifacts.items()}
    project=validate_project(values['project'])
    if project.get('venue_profile'):
        from .venue_profiles import resolve_profile
        if values.get('venue')!=resolve_profile(project['venue_profile']):
            raise ValueError('Pinned venue identity changed; start a new manuscript attempt')
    if project['mode']!=saved['mode']: raise ValueError('Checkpoint research mode changed')
    inventory=values['inventory']
    if inventory.get('project_sha256')!=material_project_sha(project) or inventory.get('sha256')!=sha({k:v for k,v in inventory.items() if k!='sha256'}):
        raise ValueError('Inventory identity mismatch')
    from . import research_import as I, research_results as R, research_sharing as S
    rows,issues,contents=[],[],{}
    if len(inventory['materials'])!=len(project['materials']): raise ValueError('Material inventory mismatch')
    for material,entry in zip(inventory['materials'],project['materials']):
        expected={k:v for k,v in material.items() if k not in ('snapshot','sha256','bytes')}
        if expected!=entry or material['snapshot']!='research/materials/'+entry['id']+Path(entry['path']).suffix.lower():
            raise ValueError('Material/project identity mismatch')
        path=unlinked(run,material['snapshot'])
        imported=I.import_observations(material,path)
        rows.extend(imported['observations']); issues.extend(imported['issues'])
        if entry['role']!='figure': contents[material['sha256']]=read_bytes(path).decode('utf-8-sig')
    registry=R.validate_registry(rows); registry['issues'].extend(issues)
    registry['sha256']=sha({k:v for k,v in registry.items() if k!='sha256'})
    if registry!=values['registry']: raise ValueError('Registry no longer matches frozen source observations')
    if 'manuscript_contract' in values:
        from .manuscript_contract import canonical_tables
        contract=values['manuscript_contract']
        if (contract.get('sha256')!=sha({k:v for k,v in contract.items() if k!='sha256'})
                or contract.get('registry_sha256')!=registry['sha256']
                or contract.get('approval_sha256')!=(values['approval'] or {}).get('sha256')
                or contract.get('tables')!=canonical_tables(registry,values['approval'])):
            raise ValueError('Manuscript contract no longer matches approved evidence')
    if 'figures' in values:
        from .research_figures import validate_figure
        for figure in values['figures'].values():
            if figure.get('lineage_status')=='verified_render':
                validate_figure(figure,registry,run)
    workspace=Path(record['workspace_root'])
    if load_project(workspace,saved['project_file'])!=project: raise ValueError('Workspace project changed')
    for material in inventory['materials']:
        current_path=unlinked(workspace,material['path'])
        if current_path.stat().st_size!=material['bytes'] or sha(read_bytes(current_path))!=material['sha256']:
            raise ValueError('Workspace material changed; start a new frozen attempt')
    from .crew_research import _optional
    if load_approval(workspace, saved['project_file'], project, inventory) != values['approval']:
        raise ValueError('Current approval changed')
    live = S.branch_permissions(_optional(workspace, 'research_sharing.json', S.empty_store()),
                                record.get("excluded_grant_ids", []))
    old={g['id']:g for g in values['sharing']['grants']}; current={g['id']:g for g in live['grants']}
    if any(current.get(gid)!=grant for gid,grant in old.items()): raise PermissionError('Sharing provenance changed')
    S.provider_projection(project,{**inventory,'contents':contents},registry,values['approval'],live,
                          recipient=(record.get('provider') or {}).get('recipient','openrouter'))
    values.update(mode=saved['mode'],project_file=saved['project_file'])
    return values
