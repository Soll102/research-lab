"""Real upstream import and transport-policy regressions found during live prep."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_real_upstream_graph_imports_without_provider_access():
    runner=Path(__file__).resolve().parents[1]/'tools/orchestra_worker/runner.py'
    result=subprocess.run([sys.executable,str(runner),'--verify-imports'],capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stderr


def test_limitation_policy_is_explicit_and_original_bytes_stay_verifiable():
    from tools.orchestra_worker.adapter import adapted_refinement_prompt,verify_upstream
    root=Path(__file__).resolve().parents[1]/'tools/orchestra_worker/upstream'
    verify_upstream(root)
    original=(root/'methods/prompts/content_refinement_agent.py').read_text(encoding='utf8')
    effective=adapted_refinement_prompt(original)
    assert 'Never explicitly state a limitation.' not in effective
    assert 'Explicitly state material limitations' in effective
    assert 'Never explicitly state a limitation.' in original
    with pytest.raises(ValueError):adapted_refinement_prompt('unexpected upstream')


@pytest.mark.parametrize('published,accepted', [('2025-01-30',True),('2025-01-31',True),('2025-02-01',False),('2026',False),('2025',False),('2024',True),('',False),('2025-01',False)])
def test_frozen_sources_respect_cutoff_and_date_precision(published,accepted):
    from tools.orchestra_worker.adapter import source_before_cutoff
    assert source_before_cutoff({'published':published},'2025-01-31') is accepted


def test_shim_forwards_generation_shape_and_allows_whole_paper(tmp_path):
    from tools.orchestra_worker.adapter import model_shims
    sent=[]
    class Client:
        def exchange(self,kind,payload):sent.append(payload);return {'text':'{"ok": true}'}
    shim=model_shims(Client(),{'models':{'writer':'exact:free','reflection':'other:free'}},tmp_path)
    shim['contents']('prompt','exact:free',generation_configs={'temperature':0.7,'max_output_tokens':24000,'response_mime_type':'application/json'})
    assert sent[-1]['max_tokens']==24000
    assert sent[-1]['generation_options']=={'temperature':0.7,'response_format':{'type':'json_object'}}
    assert 'Explicitly retain limitations' in sent[-1]['messages'][0]['content']
    shim['contents']('prompt','exact:free',generation_configs={'response_schema':{'type':'object','properties':{}}})
    assert sent[-1]['generation_options']['response_format']['type']=='json_schema'
    assert sent[-1]['max_tokens']==32768


@pytest.mark.parametrize('options',[{'model':'paid'},{'provider':{}},{'temperature':True},{'temperature':float('nan')},{'temperature':3},{'response_format':{'type':'text'}},{'response_format':{'type':'json_object','url':'https://invalid'}}])
def test_generation_options_fail_before_dispatch(options):
    from core.model_policy import generation_options
    with pytest.raises(ValueError):generation_options(options)


def test_real_post_preserves_zero_price_and_generation_settings(monkeypatch):
    from core import services
    from orchestra_fixtures import MODEL
    calls=[]
    monkeypatch.setattr(services.requests,'post',lambda *a,**k:calls.append(k))
    services._post([{'role':'user','content':'synthetic'}],'test-key',MODEL,24000,False,generation_options={'temperature':0.7})
    body=calls[0]['json']
    assert body['temperature']==0.7 and body['max_tokens']==24000
    assert body['provider']['max_price']['completion']==0 and body['provider']['require_parameters'] is True


def test_staged_cutoff_is_project_specific(tmp_path,monkeypatch):
    import orchestra_fixtures as F
    from core.orchestra_jobs import stage_orchestra_inputs
    original=F.project_fixture
    monkeypatch.setattr(F,'project_fixture',lambda base:{**original(base),'cutoff':'2025-01-31'})
    r=F.orchestra_request(tmp_path,execution_consent=True)
    stage_orchestra_inputs(r,tmp_path,tmp_path/'staged')
    job=json.loads((tmp_path/'staged/job.json').read_text())
    assert job['research_cutoff']=='2025-01-31' and job['max_output_tokens']==32768


def test_local_immutable_base_is_accepted_but_mutable_tag_is_not():
    from tools.research_worker.build_runtime import validate_lock
    lock={'schema':1,'status':'prepared','base_image':'sha256:'+'a'*64,'tools':{'python3':'Python 3.12','pdflatex':'pdfTeX','bibtex':'BibTeX'}}
    assert validate_lock(lock)==lock
    with pytest.raises(ValueError):validate_lock({**lock,'base_image':'python:latest'})


def test_small_real_pipe_request_is_answered_before_worker_exit(tmp_path,monkeypatch):
    from core import isolated_jobs as J
    from types import SimpleNamespace
    root=tmp_path/'job';(root/'inputs').mkdir(parents=True);(root/'outputs').mkdir()
    spec={'schema':1,'kind':'orchestra','job_id':'pipe-small','job_root':str(root),'input_stage':str(root/'inputs'),'output_stage':str(root/'outputs'),'image_digest':'sha256:'+'a'*64,'timeout_seconds':4}
    code=("import sys,json,pathlib\n"
          "print(json.dumps({'type':'request','kind':'progress','payload':{'stage':'import'}}),flush=True)\n"
          "reply=json.loads(sys.stdin.readline())\n"
          "assert reply['status']=='ok'\n"
          f"pathlib.Path({str(root/'outputs/manifest.json')!r}).write_text(json.dumps({{'schema':1,'status':'completed','returncode':0,'artifacts':[]}}))\n")
    monkeypatch.setattr(J,'docker_argv',lambda _:[sys.executable,'-u','-c',code])
    monkeypatch.setattr(J,'runtime_diagnostic',lambda _:{'available':True})
    monkeypatch.setattr(J.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=0,stderr=''))
    received=[]
    result=J.run_isolated(spec,on_message=lambda m:received.append(m) or {'status':'ok'})
    assert received and result['status']=='completed',result


def test_structural_repair_uses_second_accounted_exchange_without_relaxing_tables(tmp_path):
    from tools.orchestra_worker.adapter import model_shims,parse_latex
    sent=[]
    valid='\\documentclass{article}\n\\begin{document}\n\\begin{abstract}Scoped draft.\\end{abstract}\n% LABS_TABLE_BEGIN results\ncanonical\n% LABS_TABLE_END results\n\\end{document}'
    class Client:
        def exchange(self,kind,payload):
            sent.append(payload)
            return {'text':'missing markers' if len(sent)==1 else valid}
    shim=model_shims(Client(),{'models':{'writer':'exact:free','reflection':'other:free'},'tables':{'results':'canonical'}},tmp_path)
    result=shim['contents']('write','exact:free',result_parsing_func=parse_latex)
    assert len(sent)==2 and result['parsed_response']==valid
    assert sent[1]['messages'][-2]=={'role':'assistant','content':'missing markers'}


def test_internal_marker_literal_escape_preserves_math_and_canonical_comments():
    from tools.orchestra_worker.adapter import compilable_canonical_tables
    tex='\\begin{document}\nLABS_TABLE and $x_y$\n% LABS_TABLE_BEGIN results\nold\n% LABS_TABLE_END results\n\\end{document}'
    result=compilable_canonical_tables(tex,{'results':'canonical'})
    assert r'LABS\_TABLE and $x_y$' in result and '% LABS_TABLE_BEGIN results' in result
    result=compilable_canonical_tables(tex+'\nexperimental_log.md and '+r'experimental\_log.md',{'results':'canonical'})
    assert result.count(r'experimental\_log.md')==2


def test_disabled_plotting_cannot_invent_figure_files():
    from tools.orchestra_worker.adapter import validate_graphics
    with pytest.raises(ValueError,match='Unprovided figure'):validate_graphics(r'\includegraphics{figures/invented.png}',{})
    validate_graphics(r'\includegraphics[width=\linewidth]{figures/aaaaaaaaaaaa.png}',{'raw_materials/figures/aaaaaaaaaaaa.png':'hash'})


def test_excerpt_compatibility_does_not_discard_or_relabel_original_scope(tmp_path):
    app=Path(__file__).resolve().parents[1]
    code=f"""
import sys
sys.path.insert(0,{str(app)!r})
from tools.orchestra_worker.adapter import install_adapters
from pathlib import Path
source={{'id':'s1','title':'Supplied excerpt','year':2024,'extended':'Authentic bounded passage.','scope':'licensed_fulltext_excerpt'}}
class Client:
 def exchange(self,*a,**k):return [source]
install_adapters(Client(),{{'work_root':{str(tmp_path/'work')!r},'models':{{}},'tables':{{}}}},Path({str(app/'tools/orchestra_worker/upstream')!r}))
from utils.scholar_utils import s2_title_search
item=s2_title_search('Supplied excerpt')
assert 'not an abstract' in item['abstract'] and 'Authentic bounded passage.' in item['abstract']
assert item['scope']=='licensed_fulltext_excerpt' and item['venue']=='Venue not supplied'
assert 'abstract' not in source
"""
    result=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stderr
