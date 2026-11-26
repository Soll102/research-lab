import copy,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from orchestra_fixtures import engine_result

def test_matched_engine_is_not_native_ablation():
    from core.research_documents import verify_engine_match
    a=engine_result();b=engine_result(engine='paper_orchestra_adapted')
    r=verify_engine_match(a,b)
    assert r['matched_engine_study_verified'] and not r['controlled_ablation_verified']

def test_model_source_venue_drift_and_unknown_usage_separate():
    from core.research_documents import verify_engine_match
    a=engine_result();b=engine_result(engine='paper_orchestra_adapted')
    b['comparison_conditions']=copy.deepcopy(b['comparison_conditions']);b['comparison_conditions']['venue']='changed'
    b['production_usage']={'usage_complete':False,'actual_tokens':None}
    r=verify_engine_match(a,b)
    assert not r['matched_engine_study_verified'] and 'venue' in r['mismatch_codes'] and not r['actual_token_matched']
