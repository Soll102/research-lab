import json,sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_twelve_cases_six_families_and_separated_licensed_sources():
    from benchmarks.research.benchmark import load_dataset,DATA,production_input
    suite,sources,identity=load_dataset(DATA)
    assert len(suite['cases'])==12 and len({c['family'] for c in suite['cases']})==6
    licensed=[s for s in sources.values() if s.get('snapshot_scope')=='licensed_fulltext_excerpt']
    assert len(licensed)==2 and all(s['license']=='CC-BY-4.0' and s['extended'] for s in licensed)
    for case in suite['cases']:
        view=production_input(case,DATA)
        assert not {'gold','expected_codes','fulltext_probe'} & view.keys()
        assert 'EVALUATOR_ONLY' not in json.dumps(view)

def test_v1_inputs_are_unchanged():
    import hashlib
    root=Path(__file__).resolve().parents[1]/'benchmarks/labs/data'
    assert hashlib.sha256((root/'cases.json').read_bytes()).hexdigest()=='2b700a8c17fa90e1b07c2e3ef65825dbc8c684087361f0077f1b455cd1f7ec0c'
    assert hashlib.sha256((root/'corpus.json').read_bytes()).hexdigest()=='297b0908877a45002aa37bbbfb4f511a46952261473040bedf666c1a273b12b0'
