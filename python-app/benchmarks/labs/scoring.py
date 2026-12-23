"""Versioned diagnostics that never repair or upgrade production evidence."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .provenance import preflight_run, read_json, file_sha, identity_sha256, safe_path


def citation_diagnostics(indices: set[int], papers: list[dict], required: list[str], relevant: list[str]) -> dict:
    from .benchmark import citation_scores
    bad = sorted(n for n in indices if type(n) is not int or not 1 <= n <= len(papers))
    found = {papers[n - 1]['id'] for n in indices if type(n) is int and 1 <= n <= len(papers)}
    score = citation_scores(found, required, relevant)
    count = len(found) + len(bad)
    if count:
        score['precision'] = len(found & set(relevant)) / count
        precision, recall = score['precision'], score['must_cite_recall']
        score['f1'] = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {**score, 'bad_indices': bad,
            'precision_denominator': count, 'recall_denominator': len(required),
            'relevant_cited': len(found & set(relevant)),
            'required_cited': len(found & set(required))}


def rescore_run(root: Path) -> dict:
    from . import benchmark as B
    root = Path(root).absolute()
    validated = preflight_run(root, allow_legacy=True)
    verified = validated.pop('_preflight')['generation_verified']
    before = copy.deepcopy(validated)
    result = copy.deepcopy(validated)
    suite = B.dataset(root / 'inputs')[0]
    cases = {c['id']: c for c in suite['cases']}
    for row in result['cases']:
        base = root / 'cases' / row['id']
        report = (base / 'benchmark_report.md').read_text(encoding='utf8')
        papers = read_json(root, f"cases/{row['id']}/benchmark_papers.json")
        frozen = row.get('execution_receipt', {}) if verified else {}
        attempt = safe_path(root, row['attempt_rel']) if verified else None
        metrics = B.evaluate(cases[row['id']], report, papers,
                             frozen.get('status', row['metrics']['status']), result['manifest']['track'],
                             attempt_dir=attempt)
        metrics['execution_verified'] = verified
        if result['manifest']['track'] == 'pipeline':
            metrics['execution_status'] = frozen.get('execution_status', 'unknown')
            metrics['completed'] &= metrics['execution_status'] == 'complete'
        metrics['completed'] &= verified
        judged = row['metrics'].get('independent_quality')
        if (isinstance(judged, dict) and judged.get('report_sha256') == row['report_sha256']
                and judged.get('papers_sha256') == row['papers_sha256']
                and judged.get('rubric_version') == B.RUBRIC_VERSION):
            metrics['independent_quality'] = judged
        elif judged is not None:
            metrics['judge_invalidated'] = 'Stale or unbound manuscript/registry/rubric assessment'
        row['metrics'] = metrics
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid4().hex[:8]
    relative = 'assessments/' + stamp
    result['scoring'] = {'schema': 1, 'version': 2, 'scorer_sha256': file_sha(Path(__file__)),
                         'assessment_rel': relative, 'created_utc': stamp,
                         'prior_results_sha256': identity_sha256(before)}
    # Immutable history is durable before replacing the convenient current view.
    B.write(root / relative / 'prior_results.json', before)
    selected = result['manifest']['case_ids']
    citation_selected = sum(bool(cases[sid]['must_cite']) for sid in selected)
    result['summary'] = B.aggregate(result['cases'], selected=len(selected), citation_selected=citation_selected)
    B.write(root / relative / 'assessment.json', result)
    B.publish(root, result['manifest'], result['cases'], scoring=result['scoring'],
              citation_selected=citation_selected)
    return result
