import json
from pathlib import Path


def observation(**overrides):
    return {'id': 'latency-1', 'experiment_id': 'exp-1', 'run_id': 'run-1',
            'method': 'Synthetic baseline', 'dataset': 'synthetic', 'split': 'test',
            'metric': 'latency', 'value': '0.125', 'unit': 's', 'direction': 'lower',
            'conditions': {'hardware': 'Synthetic CPU', 'software': 'fixture 1', 'model': None,
                           'precision': 'fp32', 'batch_size': 1, 'context_length': None, 'seed': 7},
            'trial_status': 'succeeded', 'reason': None, 'aggregation': 'raw',
            'binding': {'material_id': 'measurements', 'sha256': 'a' * 64,
                        'location': {'json_pointer': '/observations/0'}}, **overrides}


def project_fixture(base: Path) -> dict:
    (base / 'data').mkdir(exist_ok=True)
    row = observation()
    row.pop('binding')
    (base / 'data/trials.jsonl').write_text(json.dumps(row) + '\n', encoding='utf8')
    (base / 'idea.md').write_text('Compare the supplied latency results.', encoding='utf8')
    project = {'schema': 1, 'project_id': 'example', 'question': 'Compare latency observations',
               'mode': 'paper_from_existing_results', 'materials': [
                   {'id': 'idea', 'role': 'idea', 'path': 'idea.md'},
                   {'id': 'measurements', 'role': 'measurements', 'path': 'data/trials.jsonl'}]}
    (base / 'research_project.json').write_text(json.dumps(project), encoding='utf8')
    return project
