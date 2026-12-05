import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_missing_humans_and_pending_cases_remain_missing():
    from benchmarks.research.report import summarize
    s=summarize([], [{'id':'case-1','family':'accuracy'}])
    assert s['coverage']['selected_cases']==1 and s['coverage']['missing_cases']==1
    assert s['human_review']['judged_pairs']==0 and s['human_review']['win_rate'] is None
    assert s['model_judgment']['mean_score'] is None and s['usage']['actual_tokens'] is None

def test_retries_repeats_and_failures_do_not_create_independent_cases():
    from benchmarks.research.report import summarize
    selected=[{'id':'case-1','family':'accuracy','selected_tracks':['writing'],'selected_repeats':[1,2],'selected_variants':['labs']}]
    rows=[{'case_id':'case-1','family':'accuracy','attempt_id':'failed-a','track':'writing','variant':'labs','repeat_id':1,'execution_status':'failed','completed':False},
          {'case_id':'case-1','family':'accuracy','attempt_id':'success-a','track':'writing','variant':'labs','repeat_id':1,'execution_status':'complete','completed':True},
          {'case_id':'case-1','family':'accuracy','attempt_id':'success-b','track':'writing','variant':'labs','repeat_id':2,'execution_status':'complete','completed':True}]
    s=summarize(rows,selected)
    assert s['coverage']['selected_cases']==1 and s['coverage']['attempts']==3 and s['coverage']['failed_attempts']==1
    assert len(s['families'])==1 and s['tracks']['writing']['expected_slots']==2

def test_equal_caps_do_not_imply_actual_token_match():
    from benchmarks.research.report import summarize
    def row(variant,tokens):return {'case_id':'c','family':'accuracy','attempt_id':variant,'track':'writing','variant':variant,'repeat_id':1,'completed':True,'execution_status':'complete',
        'production_usage':{'usage_complete':True,'actual_tokens':tokens,'over_budget':False,'max_tokens':100000,'max_requests':80,'requests':1}}
    s=summarize([row('labs',1000),row('single-pass',1800)],[{'id':'c','family':'accuracy'}])
    assert s['resources']['pairs'] and not s['resources']['pairs'][0]['actual_token_matched']

def test_resume_usage_not_double_charged_or_grading_hidden():
    from benchmarks.research.report import summarize
    rows=[{'case_id':'c','family':'accuracy','attempt_id':'a','track':'writing','variant':'labs','repeat_id':1,'execution_status':state,
           'production_usage':{'usage_complete':True,'actual_tokens':tokens,'requests':n},'grading_usage':{'usage_complete':True,'actual_tokens':30,'requests':1}}
          for state,tokens,n in [('interrupted',100,1),('complete',180,2)]]
    s=summarize(rows,[{'id':'c','family':'accuracy'}])
    assert s['usage']['actual_tokens']==180 and s['usage']['requests']==2 and s['grading_usage']['actual_tokens']==30
    assert s['coverage']['attempts']==2 and s['coverage']['fresh_attempts']==1 and s['coverage']['interrupted_attempts']==1

def test_human_revisions_count_one_current_pair(tmp_path):
    from benchmarks.research.report import summarize
    from core.research_reviews import append_decision
    from test_research_reviews import packet
    p=packet(tmp_path/'packet');store=tmp_path/'journal'
    for decision in ('A','tie'):append_decision(store,p,'case-1',decision,reviewer='Test operator',notes='Fixture only',decided_at='2026-11-21T00:00:00Z')
    s=summarize([],[],human_pairs=[(store,p,'case-1')])
    assert s['human_review']['judged_pairs']==1 and s['human_review']['votes']=={'tie':1} and s['human_review']['win_rate'] is None
    append_decision(store,p,'case-1','B',reviewer='Second test operator',notes='Independent fixture vote',decided_at='2026-11-21T01:00:00Z')
    s=summarize([],[],human_pairs=[(store,p,'case-1')])
    assert s['human_review']['judged_pairs']==1 and s['human_review']['human_pair_votes']==2 and s['human_review']['disagreement_pairs']==1

def test_missing_track_slots_and_independent_model_score_are_separate():
    from benchmarks.research.report import summarize
    selected=[{'id':'c','family':'accuracy','selected_tracks':['writing','pipeline'],'selected_repeats':[1,2]}]
    row={'case_id':'c','family':'accuracy','attempt_id':'a','track':'writing','variant':'labs','repeat_id':1,'completed':True,'execution_status':'complete',
         'independent_quality':{'rubric_version':3,'total':60},'judge_uses_distinct_model':False}
    s=summarize([row],selected)
    assert s['coverage']['expected_slots']==4 and s['coverage']['missing_slots']==3 and s['model_judgment']['mean_score']==60
    assert s['model_judgment']['distinct_model_slots']==0 and s['human_review']['judged_pairs']==0

def test_manifest_only_attempt_is_not_erased(tmp_path):
    import json
    from core.research_project import sha
    from benchmarks.research.report import collect_rows,summarize
    folder=tmp_path/'c/repeat-1/attempt-fixture';folder.mkdir(parents=True)
    manifest={'schema':1,'case_id':'c','family':'accuracy','repeat_id':1,'attempt_id':'attempt-fixture','engine':'labs','variant':'labs','track':'writing'};manifest['sha256']=sha(manifest)
    (folder/'manifest.json').write_text(json.dumps(manifest))
    rows=collect_rows(tmp_path);s=summarize(rows,[{'id':'c','family':'accuracy'}])
    assert len(rows)==1 and s['coverage']['interrupted_attempts']==1 and s['usage']['actual_tokens'] is None


def test_report_does_not_average_different_judge_rubrics_protocols_or_models():
    from benchmarks.research.report import summarize
    from benchmarks.labs.benchmark import RUBRIC_VERSION
    rows=[]
    for repeat,rubric,protocol,model in [(1,3,'old','a'),(2,RUBRIC_VERSION,'new','a'),
                                        (3,RUBRIC_VERSION,'changed','a'),(4,RUBRIC_VERSION,'new','b')]:
        rows.append({'case_id':'c','family':'accuracy','attempt_id':str(repeat),'track':'writing',
            'variant':'labs','repeat_id':repeat,'judge_model':model,'independent_quality':{
                'rubric_version':rubric,'assessment_protocol':{'system_sha256':protocol},'total':60}})
    quality=summarize(rows,[{'id':'c','family':'accuracy'}])['model_judgment']
    assert quality['judged_slots']==4 and quality['mean_score'] is None
    assert len(quality['score_groups'])==4
