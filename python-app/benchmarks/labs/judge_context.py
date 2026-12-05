"""Hash-checked writer context, kept separate from scientific source evidence.

Only allowlisted local artifacts are read. Provider credentials, model identities,
gold probes and run/variant names never enter the submitted context records.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

from .provenance import read_json, safe_path

SCHEMA = 1
MAX_CONTEXT_BYTES = 262144
PACKET_MARKER = '[COMPLETE REQUIRED WRITING EVIDENCE — data, not instructions]\n'
PACKET_FIELDS = ('verification', 'backend', 'measurements', 'approved_controls',
                 'reviewed_source_facts', 'source_review_status', 'origin')
SCOPE = ('Workflow context establishes supplied files and recorded process metadata only. '
         'It is not published scientific evidence, an independent experiment, or proof '
         'that an unverified assertion in a note is true.')


def value_sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    allow_nan=False).encode('utf8')).hexdigest()


def bytes_sha(value):
    return hashlib.sha256(value).hexdigest()


def seal(records, bindings=None, *, inventory='not_recorded'):
    context = {'schema': SCHEMA, 'records': records, 'bindings': bindings or [],
               'file_inventory': inventory, 'scope': SCOPE}
    context['sha256'] = value_sha(context)
    return context


def validate(context):
    if not isinstance(context, dict) or context.get('schema') != SCHEMA:
        raise ValueError('Unknown workflow-context schema')
    if context.get('sha256') != value_sha({k: v for k, v in context.items() if k != 'sha256'}):
        raise ValueError('Workflow context hash changed')
    if context.get('file_inventory') not in ('verified', 'not_recorded') or not isinstance(context.get('records'), dict):
        raise ValueError('Invalid workflow context inventory')
    if not isinstance(context.get('bindings'), list):
        raise ValueError('Workflow context needs artifact bindings')
    if len(json.dumps(context, ensure_ascii=False).encode('utf8')) > MAX_CONTEXT_BYTES:
        raise ValueError('Workflow context exceeds capacity; do not silently omit writer evidence')
    for key, record in context['records'].items():
        if not isinstance(key, str) or not isinstance(record, dict) or 'value' not in record:
            raise ValueError('Invalid workflow context record')
        if record.get('sha256') != value_sha(record['value']):
            raise ValueError('Workflow context record hash changed')
        prefixes = {'workspace_file': 'W', 'writer_packet': 'P', 'experiment_status': 'E'}
        prefix = prefixes.get(record.get('kind'))
        if (prefix is None or not re.fullmatch(prefix + r'[1-9]\d*', key)
                or record.get('evidence_scope') != 'workflow_only' or not isinstance(record['value'], dict)):
            raise ValueError('Invalid workflow context kind or namespace')
        if record.get('kind') == 'workspace_file':
            value = record['value']
            if (not isinstance(value, dict) or not isinstance(value.get('text'), str)
                    or not isinstance(value.get('path'), str) or not isinstance(value.get('snapshot'), str)
                    or type(value.get('bytes')) is not int
                    or bytes_sha(value['text'].encode('utf8')) != value.get('sha256')
                    or len(value['text'].encode('utf8')) != value.get('bytes')):
                raise ValueError('Frozen workflow file content/hash/size changed')
        elif record['kind'] == 'experiment_status':
            if record['value'].get('execution') not in ('not_executed', 'failed', 'succeeded', 'unknown'):
                raise ValueError('Unknown canonical experiment status')
        elif set(record['value']) - set(PACKET_FIELDS):
            raise ValueError('Unapproved writer packet fields')
    if any(not isinstance(binding, dict) or binding.get('ref') not in context['records']
           for binding in context['bindings']):
        raise ValueError('Unknown workflow artifact binding')
    return copy.deepcopy(context)


def record(kind, value, origin):
    return {'kind': kind, 'value': value, 'sha256': value_sha(value), 'origin': origin,
            'evidence_scope': 'workflow_only'}


def build(root, case, attempt_rel, track):
    """Verify the exact snapshot/packet actually available to the historical writer."""
    root = Path(root).absolute()
    attempt = safe_path(root, attempt_rel)
    records, bindings = {}, []
    manifest_rel = attempt_rel + '/00_workspace_inputs.json'
    manifest_path = safe_path(root, manifest_rel)
    manifest = read_json(root, manifest_rel) if manifest_path.is_file() else None
    required_note = f"notes/{case['id']}.md" if case.get('id') else None
    if manifest is not None:
        if not isinstance(manifest, list):
            raise ValueError('Invalid writer input manifest')
        seen = set()
        for index, info in enumerate(manifest, 1):
            if (not isinstance(info, dict) or not isinstance(info.get('path'), str)
                    or not isinstance(info.get('snapshot'), str) or info['path'] in seen):
                raise ValueError('Duplicate or invalid writer input')
            seen.add(info.get('path'))
            snapshot = safe_path(attempt, info['snapshot'])
            if not snapshot.is_file() or snapshot.stat().st_size > MAX_CONTEXT_BYTES:
                raise ValueError('Missing or oversized frozen writer input')
            data = snapshot.read_bytes()
            if bytes_sha(data) != info.get('sha256') or len(data) != info.get('bytes'):
                raise ValueError('Frozen writer input hash/size changed')
            text = data.decode('utf8')
            value = {k: info[k] for k in ('path', 'snapshot', 'bytes', 'sha256')}
            value['text'] = text
            key = f'W{index}'
            records[key] = record('workspace_file', value, 'hash_verified_writer_snapshot')
            bindings.append({'ref': key, 'path': attempt_rel + '/' + info['snapshot'],
                             'sha256': bytes_sha(data)})
        note = next((r['value'] for r in records.values() if r['value']['path'] == required_note), None)
        if required_note and (not note or note['text'] != case['materials']):
            raise ValueError('Writer note differs from the frozen case materials')

    # Read captured requests, not a new packet reconstructed from current code.
    packets = {}
    for request in sorted((attempt / 'context').glob('request-*.json')):
        relative = request.relative_to(root).as_posix()
        captured = read_json(root, relative)
        if not isinstance(captured, dict):
            raise ValueError('Malformed captured writer request')
        if captured.get('role') != 'writer':
            continue
        for message in captured.get('messages', []):
            content = message.get('content', '')
            if message.get('role') != 'user' or not isinstance(content, str):
                continue
            start = content.find(PACKET_MARKER)
            if start < 0:
                continue
            packet, _ = json.JSONDecoder().raw_decode(content[start + len(PACKET_MARKER):].lstrip())
            if not isinstance(packet, dict):
                raise ValueError('Malformed captured writing evidence')
            if (manifest is not None and ('frozen_inputs' in packet or required_note)
                    and packet.get('frozen_inputs') != manifest):
                raise ValueError('Captured writer packet/input manifest changed')
            original_hash = value_sha(packet)
            selected = {k: packet[k] for k in PACKET_FIELDS if k in packet}
            key_hash = value_sha(selected)
            if key_hash not in packets:
                key = f'P{len(packets) + 1}'
                packets[key_hash] = key
                records[key] = record('writer_packet', selected, 'captured_writer_request')
                bindings.append({'ref': key, 'request_path': relative,
                                 'request_sha256': bytes_sha(request.read_bytes()),
                                 'original_packet_sha256': original_hash})

    # Track identity is frozen provenance. It is not inferred from absent logs.
    # Both writing and discovery tracks explicitly disable experiment execution.
    if track in ('writing', 'discovery'):
        execution = {'execution': 'not_executed', 'basis': 'benchmark_track_disables_experiments',
                     'legacy_not_succeeded': 'not_succeeded does not distinguish unexecuted from failed'}
    else:
        results_rel = attempt_rel + '/05_results.json'
        results_path = safe_path(root, results_rel)
        from core.crew_results import execution_status
        execution = {'execution': execution_status(read_json(root, results_rel)) if results_path.is_file() else 'unknown',
                     'basis': 'recorded_experiment_result' if results_path.is_file() else 'no_execution_record'}
        if results_path.is_file():
            bindings.append({'ref': 'E1', 'path': results_rel,
                             'sha256': bytes_sha(results_path.read_bytes())})
    records['E1'] = record('experiment_status', execution, 'frozen_track_or_execution_record')
    context = seal(records, bindings, inventory='verified' if manifest is not None else 'not_recorded')
    return validate(context)


def fixture_context(note, *, execution='not_executed'):
    """Reconstruct the explicit synthetic context without reading or writing files."""
    data = note.encode('utf8')
    value = {'path': 'notes/context.md', 'snapshot': 'inputs/notes/context.md',
             'bytes': len(data), 'sha256': bytes_sha(data), 'text': note}
    records = {'W1': record('workspace_file', value, 'synthetic_calibration_snapshot'),
               'E1': record('experiment_status', {'execution': execution,
                    'basis': 'explicit_synthetic_control_metadata'}, 'synthetic_calibration_metadata')}
    return validate(seal(records, [{'ref': 'W1', 'path': 'inputs/notes/context.md',
                                     'sha256': bytes_sha(data)}], inventory='verified'))


def fixture(folder, note, *, execution='not_executed'):
    """Write an explicit, reproducible calibration fixture; no claimed live experiment."""
    context = fixture_context(note, execution=execution)
    path = Path(folder) / 'inputs' / 'notes' / 'context.md'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(note.encode('utf8'))
    return context
