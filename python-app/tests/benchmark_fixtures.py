"""Schema-2 benchmark bundles made exclusively from frozen local inputs."""
import copy
import json
from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from benchmarks.labs import benchmark as BENCH
from benchmarks.labs.provenance import generation_identity, identity_sha256
from core.run_budget import RunBudget


def saved_run(root: Path, *, track='writing', variant='labs', report=None) -> Path:
    suite, sources, identities = BENCH.dataset()
    selected = [c for c in suite['cases'] if c['id'].startswith('attention-')]
    config = {'model': 'nvidia/nemotron-3.5-super-vl:free', 'words': 3000, 'requests': 80,
              'max_tokens': 100000, 'step_seconds': 90, 'minutes': 15}
    generation = generation_identity(APP, APP / 'benchmarks/labs/benchmark.py', config)
    gh = identity_sha256(generation)
    manifest = {'schema': 2, 'suite': suite['name'], 'suite_version': suite['version'],
                'dataset': identities, 'track': track, 'variant': variant, 'production_config': config,
                'config': {**config, 'judge_model': None}, 'generation': generation,
                'generation_sha256': gh, 'case_ids': [c['id'] for c in selected], 'suite_status': 'complete'}
    for name in identities:
        (root / 'inputs').mkdir(parents=True, exist_ok=True)
        (root / 'inputs' / name).write_bytes((BENCH.DATA / name).read_bytes())
    rows = []
    for case in selected:
        relative = 'cases/' + case['id']
        papers = [copy.deepcopy(sources[s]) for s in case['provided_sources']]
        if report is None:
            report = '# Draft\n\n## Introduction\n\nAttention has distinct computation and approximation costs [1].\n'
        metrics = BENCH.evaluate(case, report, papers, 'draft_written', track)
        if track == 'pipeline':
            metrics['execution_status'] = 'complete'
        ledger = RunBudget()
        ledger.reserve('fixture', 100, 100)
        ledger.settle('fixture', {'prompt': 80, 'total': 80, 'usage_complete': True})
        report_hash = BENCH.digest(report)
        paper_hash = BENCH.digest(json.dumps(papers, sort_keys=True, ensure_ascii=False))
        receipt = {'schema': 1, 'case_id': case['id'], 'generation_sha256': gh,
                   'attempt_rel': relative, 'status': 'draft_written', 'execution_status': 'complete',
                   'report_sha256': report_hash, 'papers_sha256': paper_hash,
                   'production_usage': ledger.snapshot()}
        row = {'id': case['id'], 'metrics': metrics, 'calls': 1, 'tokens': 160, 'error': '',
               'models': [config['model']], 'elapsed_seconds': 1, 'report_sha256': report_hash,
               'papers_sha256': paper_hash, 'generation_sha256': gh, 'attempt_rel': relative,
               'execution_receipt': receipt, 'execution_receipt_sha256': identity_sha256(receipt),
               'production_usage': ledger.snapshot()}
        BENCH.write(root / relative / 'benchmark_report.md', report)
        BENCH.write(root / relative / 'benchmark_papers.json', papers)
        BENCH.write(root / relative / 'execution_receipt.json', receipt)
        BENCH.write(root / relative / 'evaluation.json', row)
        rows.append(row)
    BENCH.write(root / 'manifest.json', manifest)
    BENCH.publish(root, manifest, rows)
    return root
