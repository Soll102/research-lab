"""Explicit formats and literal CSV mappings. Never execute supplied expressions."""
from __future__ import annotations

import copy
import csv
from decimal import Decimal
import io
import json
from pathlib import Path
import re

from .research_project import identifier, read_bytes, sha
from .research_results import FIELDS, issue


def _slug(value: str, fallback: str) -> str:
    cleaned = re.sub(r'[^a-z0-9]+', '-', (value or '').lower()).strip('-')[:64].strip('-')
    return cleaned or fallback


def infer_csv_mapping(data: bytes, *, dataset: str = 'imported') -> dict:
    """Infer an explicit column/literal mapping from a CSV header and sample rows."""
    text = data.decode('utf-8-sig', errors='strict')
    reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
    names = [n for n in (reader.fieldnames or ()) if isinstance(n, str) and n]
    if not names or len(set(names)) != len(names):
        raise ValueError('CSV requires unique non-empty column headers')
    sample_rows = []
    for row in reader:
        if None in row or any(v is None for v in row.values()):
            raise ValueError('CSV row width mismatch')
        sample_rows.append(row)
        if len(sample_rows) >= 1000:
            break

    by_lower = {name.strip().lower(): name for name in names}
    mapping: dict = {}
    for field in FIELDS - {'binding'}:
        if field in by_lower:
            mapping[field] = {'column': by_lower[field]}

    def _valid_unique_ids(col_name: str) -> bool:
        seen = set()
        for r in sample_rows:
            val = (r.get(col_name) or '').strip()
            try:
                identifier(val, 'id')
            except ValueError:
                return False
            if val in seen:
                return False
            seen.add(val)
        return bool(sample_rows)

    def _valid_ids(col_name: str) -> bool:
        for r in sample_rows:
            val = (r.get(col_name) or '').strip()
            try:
                identifier(val, 'run_id')
            except ValueError:
                return False
        return bool(sample_rows)

    if 'id' not in mapping:
        for alias in ('obs_id', 'observation_id', 'trial', 'trial_id', 'run_id', 'row_id', 'method'):
            col = by_lower.get(alias)
            if col and _valid_unique_ids(col):
                mapping['id'] = {'column': col}
                break
    if 'run_id' not in mapping:
        for alias in ('trial', 'trial_id', 'batch', 'run'):
            col = by_lower.get(alias)
            if col and _valid_ids(col):
                mapping['run_id'] = {'column': col}
                break
    if 'trial_status' not in mapping and 'status' in by_lower:
        mapping['trial_status'] = {'column': by_lower['status']}

    dataset_name = (dataset or 'imported').strip() or 'imported'
    exp_slug = _slug(dataset_name, 'exp-1')
    defaults = {
        'experiment_id': exp_slug,
        'run_id': 'run-1',
        'dataset': dataset_name,
        'split': 'default',
        'metric': 'value',
        'direction': 'higher',
        'aggregation': 'raw',
        'trial_status': 'succeeded',
    }
    for field, literal in defaults.items():
        if field not in mapping:
            mapping[field] = {'literal': literal}

    validate_mapping(mapping)
    return mapping


def validate_mapping(mapping):
    if not isinstance(mapping, dict) or set(mapping) - (FIELDS - {'binding'}): raise ValueError('Invalid CSV mapping fields')
    for value in mapping.values():
        if not isinstance(value, dict) or len(value) != 1 or not set(value) <= {'column', 'literal'}:
            raise ValueError('CSV mappings allow column or literal only')
        if 'column' in value and (not isinstance(value['column'], str) or not value['column']):
            raise ValueError('Column name is required')
        # Also rejects non-JSON configuration values, including NaN.
        sha(value)


def _exact_json(text):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ValueError('Duplicate JSON property')
            result[key] = value
        return result
    return json.loads(text, parse_float=Decimal, parse_int=int, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))


def _plain(value):
    if isinstance(value, Decimal): return str(value)
    if isinstance(value, dict): return {k:_plain(v) for k,v in value.items()}
    if isinstance(value, list): return [_plain(v) for v in value]
    return value


def import_observations(material: dict, snapshot: Path, mapping: dict | None = None) -> dict:
    data = read_bytes(Path(snapshot))
    if sha(data) != material.get('sha256') or len(data) != material.get('bytes'):
        raise ValueError('Material integrity mismatch')
    fmt = material.get('format')
    if mapping is not None: validate_mapping(mapping)
    # Reference bytes retain their inventory identity, but their JSON/CSV syntax
    # belongs to citation ingestion, including when rebuilding a saved registry.
    if material.get('role') == 'reference':
        return {'schema':1,'observations':[],'issues':[]}
    if fmt in ('png','jpeg','pdf'):
        return {'schema':1,'observations':[],'issues':[]}
    try: text = data.decode('utf-8-sig', errors='strict')
    except UnicodeError:
        return {'schema':1,'observations':[],'issues':[issue('invalid_encoding', material_id=material['id'])]}
    rows, locations = [], []
    line = None
    try:
        if fmt == 'json':
            obj = _exact_json(text)
            from . import fixed_regression_handoff as fixed
            if isinstance(obj, dict) and obj.get('kind') == fixed.KIND:
                if material.get('role') != 'measurements':
                    raise ValueError('Fixed regression handoff requires the measurements role')
                pairs = fixed.observations(obj)
                rows, locations = zip(*pairs)
            else:
                if not isinstance(obj, dict) or set(obj) != {'observations'} or not isinstance(obj['observations'], list):
                    raise ValueError('JSON requires an observations list')
                rows = obj['observations']; locations = [{'json_pointer':f'/observations/{i}'} for i in range(len(rows))]
        elif fmt == 'jsonl':
            for line, content in enumerate(text.splitlines(), 1):
                if content.strip():
                    rows.append(_exact_json(content)); locations.append({'line':line,'json_pointer':''})
        elif fmt == 'csv':
            mapping = mapping if mapping is not None else material.get('mapping')
            if not mapping:
                return {'schema':1,'observations':[],'issues':[issue('mapping_required', material_id=material['id'])]}
            validate_mapping(mapping)
            reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
            names = reader.fieldnames
            if not names or len(set(names)) != len(names): raise ValueError('Missing/duplicate CSV columns')
            for source in reader:
                if None in source or any(v is None for v in source.values()): raise ValueError('CSV row width mismatch')
                row, columns = {}, {}
                for field, spec in mapping.items():
                    if 'column' in spec:
                        col = spec['column']
                        if col not in source: raise ValueError('Mapped column is absent')
                        value = source[col]
                        if field == 'conditions': value = _exact_json(value)
                        elif field in ('value','reason','unit') and value == '': value = None
                        row[field] = value; columns[field] = {'name':col,'index':names.index(col)+1}
                    else: row[field] = copy.deepcopy(spec['literal'])
                rows.append(row); locations.append({'row':reader.line_num,'columns':columns})
                if len(rows) > 1000: raise ValueError('Observation limit exceeds 1000')
        else:
            return {'schema':1,'observations':[],'issues':[issue('unstructured_reported', severity='warning', material_id=material['id'])]}
        if len(rows) > 1000: raise ValueError('Observation limit exceeds 1000')
        for row, location in zip(rows, locations):
            if not isinstance(row, dict): raise ValueError('Observation must be an object')
            if 'binding' in row: raise ValueError('Imported rows cannot override source bindings')
            row['binding'] = {'material_id':material['id'], 'sha256':material['sha256'], 'location':location}
    except (ValueError, csv.Error, TypeError, OverflowError) as exc:
        location = {'line': line or getattr(exc, 'lineno', None), 'column': getattr(exc,'colno',None)}
        return {'schema':1,'observations':[],'issues':[issue('parse_error', material_id=material['id'],
                 location=location, message=str(exc))]}
    return {'schema':1,'observations':_plain(rows),'issues':[]}
