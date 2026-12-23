"""Development-only adapters for saved research benchmark assessments."""
from __future__ import annotations

import json
from pathlib import Path

from core import research_quality_data as native
from core.research_project import read_bytes, read_record, relative_path, sha, unlinked
from core.run_summary import ENGINES, read_run_summary


_ATTEMPT_IDENTITY = ('case_id', 'family', 'attempt_id', 'repeat_id', 'engine', 'variant', 'track')
_BENCHMARK_FIELDS = ('case_id', 'family', 'track', 'variant', 'repeat_id', 'completed', 'software_fidelity')
_OFFLINE_STATUSES = ('validated', 'detected_invalid', 'rejected_input')
_ENGINE_RESULT = 'engine_result.json'


def _unlinked(base, name):
    path = unlinked(base, name)
    # The jail resolves paths; don't accept an in-jail junction either, even
    # on Python versions where Path.is_junction() isn't available.
    if path != base / name:
        raise PermissionError('Linked or non-canonical research path')
    return path


def _checked_root(run):
    root = Path(run).absolute()
    if '..' in root.parts:
        raise PermissionError('Select the saved run without parent traversal')
    _unlinked(root.parent, root.name)
    if not root.is_dir():
        raise ValueError('Saved run directory required')
    return root


def _present(path):
    # A dangling marker must still be treated as present, without following it.
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _looks_like_attempt(root):
    return (any(_present(root / name) for name in ('row.json', 'engine-run', 'inputs-snapshot'))
            or (root.parent.name.startswith('repeat-') and root.name.startswith('attempt-')
                and _present(root / 'manifest.json')))


def _read_record(root, name):
    _unlinked(root, name)
    try:
        return native.read_json(root, name)
    except RecursionError as exc:
        raise ValueError('Malformed research record: ' + name) from exc


def _read_benchmark_record(root, name, *, require_hash=False):
    record = _read_record(root, name)
    # read_json checks schema type and any present hash against canonical bytes.
    # Unlike legacy native records, benchmark records require explicit schemas.
    if not record or 'schema' not in record or (require_hash and 'sha256' not in record):
        raise ValueError('Missing benchmark record, schema or required hash: ' + name)
    return record


def _attempt_row(root):
    row = _read_benchmark_record(root, 'row.json', require_hash=True)
    manifest = _read_benchmark_record(root, 'manifest.json', require_hash=True)
    if row.get('manifest_sha256') != manifest['sha256']:
        raise ValueError('Changed benchmark row/manifest binding')
    for key in _ATTEMPT_IDENTITY:
        kind = int if key == 'repeat_id' else str
        value = manifest.get(key)
        if type(value) is not kind or not value or type(row.get(key)) is not kind or row[key] != value:
            raise ValueError('Changed benchmark row/manifest identity: ' + key)
    if 'attempt_path' in row:
        # Historical results-relative metadata, not a locator. The selected
        # directory may have been renamed or moved as a standalone attempt.
        relative_path(row['attempt_path'])
    return row


def _engine_root(root, row):
    if row.get('engine_result') != 'engine-run/' + _ENGINE_RESULT:
        raise ValueError('Unknown benchmark engine location')
    run = _checked_root(root / 'engine-run')
    if _present(run / 'row.json'):
        raise ValueError('Nested benchmark attempt in engine-run')
    _unlinked(run, _ENGINE_RESULT)
    return run


def _check_engine(row, engine):
    status = engine.get('execution_status')
    if (engine.get('engine') not in ENGINES or
            engine.get('engine') != row.get('engine') or
            not isinstance(status, str) or not status or status != row.get('execution_status')):
        raise ValueError('Stale benchmark engine binding')
    # The engine can commit a draft before the benchmark finishes. A pending
    # row can't certify a score, but doesn't invalidate that engine result.
    if 'completed' in row and (type(row['completed']) is not bool or (row['completed'] and status != 'complete')):
        raise ValueError('Changed benchmark completion binding')


def _manuscript_path(run, document):
    if not isinstance(document, dict) or not isinstance(document.get('path'), str):
        raise ValueError('Missing benchmark manuscript binding')
    path = _unlinked(run, document['path'])
    if (document.get('format'), path.suffix) not in (('markdown', '.md'), ('latex', '.tex')):
        raise ValueError('Unsupported benchmark manuscript representation')
    return path


def _check_current_document(run, engine):
    document = engine.get('document')
    path = _manuscript_path(run, document)
    if not path.is_file() or sha(read_bytes(path)) != document.get('sha256'):
        raise ValueError('Stale benchmark manuscript')
    pdf = engine.get('review_pdf')
    if pdf is not None:
        if (not isinstance(pdf, dict) or pdf.get('validation') != 'fresh_verified' or
                not isinstance(pdf.get('path'), str)):
            raise ValueError('Unverified benchmark review PDF')
        pdf_path = _unlinked(run, pdf['path'])
        if (pdf_path.suffix.lower() != '.pdf' or not pdf_path.is_file() or
                sha(read_record(pdf_path)) != pdf.get('sha256')):
            raise ValueError('Stale benchmark review PDF')
    return document, pdf


def _grading_input(row, document, pdf):
    grading = row.get('grading_input')
    if grading is None and row.get('independent_quality') is None:
        return None
    if not isinstance(grading, dict):
        raise ValueError('Missing benchmark grading input')
    if grading.get('representation') == 'pdf_extracted':
        current = pdf
    elif grading.get('representation') == 'markdown' and document['format'] == 'markdown':
        current = document
        if grading.get('text_sha256') != document['sha256']:
            raise ValueError('Stale benchmark grading text')
    else:
        raise ValueError('Unsupported assessment representation')
    if not current or grading.get('document_sha256') != current['sha256']:
        raise ValueError('Stale benchmark grading input')
    return grading


def _resolve_run(run):
    root = _checked_root(run)
    if not _looks_like_attempt(root):
        return root, None
    row = _attempt_row(root)
    run = _engine_root(root, row)
    engine = _read_benchmark_record(run, _ENGINE_RESULT)
    _check_engine(row, engine)
    document, pdf = _check_current_document(run, engine)
    _grading_input(row, document, pdf)
    saved = _read_record(run, 'run.json') or {}
    summary = read_run_summary({_ENGINE_RESULT: engine, 'run.json': saved,
                                'readiness.json': _read_record(run, 'readiness.json')},
                               document_sha256=document['sha256'])
    if summary.execution_status == 'unknown' or summary.readiness.state == 'stale':
        raise ValueError('Stale benchmark run or review binding')
    # Native inspection can ignore a stale run.json and show a warning. An
    # action must not silently choose between two different saved commits.
    for key in ('run_id', 'attempt_id', 'commit_id'):
        identity = saved.get(key) or (saved.get('id') if key == 'run_id' else None)
        if identity and identity != getattr(summary, key):
            raise ValueError('Stale benchmark engine run: ' + key)
    return run, engine


def resolve_run(run) -> Path:
    """Return the checked absolute root for core comparison and draft notes.

    A moved attempt resolves only its own engine-run, never its old attempt_path.
    A bound draft does not require finished grading. Offline attempts have no
    manuscript. Recheck per operation; this is not a snapshot or score validation.
    """
    path, _ = _resolve_run(run)
    return path


def read_quality(run, *, should_stop=None):
    root = _checked_root(run)
    if should_stop and should_stop():
        raise InterruptedError('Review inspection stopped')
    if not _looks_like_attempt(root):
        return native.read_quality(root, should_stop=should_stop)
    row = _attempt_row(root)
    if row.get('engine_result') is None and row.get('independent_quality') is None:
        out = _inputs_quality(root, row, should_stop)
    else:
        run = _engine_root(root, row)
        out = native.read_quality(run, should_stop=should_stop)
        if out.get('execution_source') != _ENGINE_RESULT + '.execution_status':
            raise ValueError('Missing or invalid benchmark engine result')
        _check_engine(row, out)
        if row.get('independent_quality') is not None:
            try:
                _attach_assessment(out, root, run, row, should_stop)
            except InterruptedError:
                raise
            except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError) as exc:
                out['errors'].append('Benchmark assessment unavailable: ' + str(exc))
    out['benchmark'] = {key: row.get(key) for key in _BENCHMARK_FIELDS}
    return out


def finding_target(run, finding):
    run, engine = _resolve_run(run)
    if engine is not None and isinstance(finding, dict) and not finding.get('observation_id'):
        source_id = finding.get('source_id')
        if source_id and not _unlinked(run, '01_papers.json').is_file():
            # Use the engine record we just verified; the native fallback would
            # read it again. Native observation/paper registry handling is unchanged.
            for index, source in enumerate(engine.get('source_map', [])):
                if source.get('id') == source_id:
                    return {'status': 'resolved', 'path': str(_unlinked(run, _ENGINE_RESULT)),
                            'location': {'json_pointer': f'/source_map/{index}'}, 'source_id': source_id}
            return {'status': 'unresolved', 'reason': 'No exact current observation/source anchor is available.'}
    return native.finding_target(run, finding)


def _inputs_quality(root, row, should_stop):
    status = row.get('execution_status')
    if status not in (*_OFFLINE_STATUSES, 'failed', 'interrupted'):
        raise ValueError('Unknown benchmark engine location')
    out = native.read_quality(_unlinked(root, 'inputs-snapshot'), should_stop=should_stop)
    out.update(execution_status=status, execution_source='row.json.execution_status', document=None)
    out.pop('review_pdf', None)
    out['quality']['measurements'] = 'not_human_approved'
    if status not in _OFFLINE_STATUSES:
        out['errors'].append('Benchmark engine result unavailable')
        return out
    findings = row.get('findings', [])
    if not isinstance(findings, list) or any(not isinstance(f, dict) for f in findings):
        raise ValueError('Malformed benchmark findings')
    out['findings'] = findings[:2000]
    usage = row.get('production_usage') or {}
    if usage.get('usage_complete') is True and type(usage.get('actual_tokens')) is int and usage['actual_tokens'] >= 0:
        out['usage'].update(actual_tokens=usage['actual_tokens'], requests=usage.get('requests'), usage_complete=True)
    return out


def _matches_projection(projected, saved):
    return (projected and projected.get('binding') == 'verified'
            and {key: value for key, value in projected.items() if key != 'binding'} == saved)


def _attach_assessment(out, root, run, row, should_stop):
    """Expose a saved benchmark assessment only after revalidating its anchors."""
    if row.get('completed') is not True:
        raise ValueError('Unfinished benchmark row')
    document, pdf = out.get('document'), out.get('review_pdf')
    if (out['quality']['manuscript'] == 'stale' or not document or document.get('binding') != 'verified'):
        raise ValueError('Stale assessed manuscript')
    path = _manuscript_path(run, document)
    grading = _grading_input(row, document, pdf)
    if should_stop and should_stop():
        raise InterruptedError('Review inspection stopped')

    # Native Quality accepts a path, not decoded records. Only a score needs
    # a second read for raw source_map/approved_materials; recheck its bindings
    # against the projection before trusting it.
    engine = _read_benchmark_record(run, _ENGINE_RESULT)
    _check_engine(row, engine)
    if not _matches_projection(document, engine.get('document')):
        raise ValueError('Stale assessed manuscript')
    if ((pdf is not None or engine.get('review_pdf') is not None)
            and not _matches_projection(pdf, engine.get('review_pdf'))):
        raise ValueError('Stale assessed review PDF')

    from benchmarks.labs.benchmark import evidence_bank, judge_result, RUBRIC_VERSION, digest, assessment_protocol
    from benchmarks.labs.judge_context import validate as validate_context
    from core.crew_metadata import normalize
    from core.research_documents import extract_pdf_review

    if grading['representation'] == 'pdf_extracted':
        review = extract_pdf_review(_unlinked(run, pdf['path']), should_stop=should_stop)
        text, document_hash = review['text'], review['document_sha256']
    else:
        data = read_bytes(path)
        text, document_hash = data.decode('utf8'), sha(data)
    if grading['document_sha256'] != document_hash or grading.get('text_sha256') != sha(text.encode('utf8')):
        raise ValueError('Stale grading input')

    context = validate_context(row.get('grading_workflow_context'))
    # Verify captured bytes without parsing writer prompts into the dashboard.
    for binding in context['bindings']:
        if should_stop and should_stop():
            raise InterruptedError('Review inspection stopped')
        path = _unlinked(root, binding.get('path') or binding['request_path'])
        if sha(read_record(path)) != binding.get('sha256', binding.get('request_sha256')):
            raise ValueError('Changed grading workflow input')
    task = row.get('grading_task')
    if not isinstance(task, dict) or not isinstance(task.get('question'), str) or not isinstance(task.get('materials'), str):
        raise ValueError('Missing grading task binding')
    originals = row.get('grading_sources')
    source_map = engine.get('source_map', [])
    if (not isinstance(originals, list) or any(not isinstance(s, dict) for s in originals)
            or [s.get('id') for s in originals] != [s['id'] for s in source_map]):
        raise ValueError('Changed grading source order/identity')
    # Engine metadata may add a redundant year; source text/scope and
    # canonical bibliographic identities must still match frozen inputs.
    for original, current in zip(originals, source_map):
        a, b = normalize(original), normalize(current)
        if any(a.get(k) != b.get(k) for k in ('id', 'title', 'authors', 'published', 'url', 'arxiv_id', 'abstract', 'extended', 'snapshot_scope')):
            raise ValueError('Changed frozen grading source')
    sources = {s['id']: s for s in originals}
    materials = engine.get('approved_materials') or {}
    expected_bank = evidence_bank(text, sources, materials.get('observations', []) + materials.get('trial_context', []), context, task)
    if _read_record(root, row['grading_evidence_bank']) != expected_bank:
        raise ValueError('Changed assessment evidence bank')
    quality = row['independent_quality']
    validated = judge_result(json.dumps(quality), text, sources, expected_bank)
    if (type(quality.get('rubric_version')) is not int or quality['rubric_version'] != RUBRIC_VERSION
            or quality.get('total') != validated['total'] or quality.get('report_sha256') != validated['report_sha256']
            or quality.get('papers_sha256') != digest(json.dumps(source_map, sort_keys=True, ensure_ascii=False))
            or quality.get('assessment_protocol') != assessment_protocol(row.get('judge_model'))):
        raise ValueError('Changed assessment score/report/protocol binding')
    out['coverage'].update(independent_quality=quality, judged=1)
