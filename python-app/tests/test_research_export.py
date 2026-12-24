import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def project(root):
    from core.crew_latex import export_project
    from core.venue_profiles import resolve_profile
    export_project('# Draft\n\n## Abstract\n\nA limited research draft.',[],root,template='cvpr')
    return root,resolve_profile('cvpr-2027-review')


def fake_compile(spec,log=''):
    import fitz
    from core.research_project import sha
    out=Path(spec['output_stage']); document=fitz.open(); page=document.new_page()
    page.insert_text((72,72),'A bounded synthetic compilation fixture.')
    data=document.tobytes();document.close();(out/'main.pdf').write_bytes(data)
    (out/'compile.log').write_text(log,encoding='utf8')
    (out/'main.log').write_text(log,encoding='utf8')
    return {'status':'completed','returncode':0,'artifacts':[
        {'path':'main.pdf','absolute_path':str(out/'main.pdf'),'bytes':len(data),'sha256':sha(data)},
        {'path':'compile.log','absolute_path':str(out/'compile.log'),'bytes':len(log.encode()),'sha256':sha(log.encode())},
        {'path':'main.log','absolute_path':str(out/'main.log'),'bytes':len(log.encode()),'sha256':sha(log.encode())}]}


def test_resolved_first_pass_warning_is_not_an_unresolved_final_citation(tmp_path):
    from core.research_export import compile_draft
    from core.research_project import sha
    root,profile=project(tmp_path/'project')
    def runner(spec):
        result=fake_compile(spec)
        log='Package natbib Warning: Citation `known` on page 1 undefined\nOutput written on main.pdf\n'
        target=Path(spec['output_stage'])/'compile.log';target.write_bytes(log.encode())
        next(a for a in result['artifacts'] if a['path']=='compile.log').update(bytes=len(log.encode()),sha256=sha(log.encode()))
        return result
    result=compile_draft(root,profile,'sha256:'+'0'*64,runner=runner)
    assert result['status']=='compiled' and result['findings']==[]


def test_missing_final_pass_log_cannot_certify_compilation(tmp_path):
    from core.research_export import compile_draft
    root,profile=project(tmp_path/'project')
    def runner(spec):
        result=fake_compile(spec);result['artifacts']=[a for a in result['artifacts'] if a['path']!='main.log'];return result
    assert compile_draft(root,profile,'sha256:'+'0'*64,runner=runner)['status']=='failed'


def test_stale_pdf_never_turns_failure_into_success(tmp_path):
    from core.research_export import compile_draft
    root,profile=project(tmp_path/'project');(root/'main.pdf').write_bytes(b'stale')
    result=compile_draft(root,profile,'sha256:'+'0'*64,runner=lambda spec:{'status':'failed','returncode':1,'artifacts':[]})
    assert result['status']!='compiled' and result.get('pdf') is None
    assert (root/'main.pdf').read_bytes()==b'stale'


def test_fresh_compile_keeps_unknown_rules_and_layout_findings(tmp_path):
    from core.research_export import compile_draft
    root,profile=project(tmp_path/'project')
    result=compile_draft(root,profile,'sha256:'+'0'*64,runner=lambda s:fake_compile(s,'Overfull \\hbox (3.0pt too wide)'))
    assert result['status']=='compiled' and result['pages']==1 and result['rules_status']=='rules_unverified'
    assert result['layout_findings'] and result['publication_ready'] is False


@pytest.mark.parametrize('failure',['hash','citation','path','changed_source'])
def test_bad_compile_artifacts_cannot_certify_output(tmp_path,failure):
    from core.research_export import compile_draft
    root,profile=project(tmp_path/'project')
    def runner(spec):
        result=fake_compile(spec,'LaTeX Warning: Citation `unknown` undefined' if failure=='citation' else '')
        if failure=='hash':result['artifacts'][0]['sha256']='0'*64
        if failure=='path':result['artifacts'][0]['absolute_path']=str(root/'main.pdf')
        if failure=='changed_source':(root/'main.tex').write_text('Changed during compilation')
        return result
    result=compile_draft(root,profile,'sha256:'+'0'*64,runner=runner)
    assert result['status']!='compiled' and result['pdf'] is None


def test_public_package_requires_current_hash_grants_and_excludes_private_runtime(tmp_path):
    from core.research_export import compile_draft,publication_manifest,approve_submission
    from core import research_sharing as S
    root,profile=project(tmp_path/'project');(root/'private_prompt.txt').write_text('PRIVATE_CANARY')
    validation=compile_draft(root,profile,'sha256:'+'0'*64,runner=fake_compile)
    with pytest.raises(PermissionError):publication_manifest(root,validation,grants=S.empty_store(),recipient='public')
    grants=S.empty_store()
    for path,hash_value in {**validation['source_files'],'main.pdf':validation['pdf_sha256']}.items():
        grants=S.grant(grants,{'id':path,'kind':'manuscript_asset','sha256':hash_value},'public_export','public',
                       reviewer='Researcher',granted_at='2026-11-21T00:00:00Z')
    package=publication_manifest(root,validation,grants=grants,recipient='public')
    assert 'PRIVATE_CANARY' not in json.dumps(package) and not any('prompt' in p['path'] for p in package['files'])
    approval=approve_submission(package,reviewer='Researcher',approved_at='2026-11-21T00:00:00Z')
    assert approval['package_sha256']==package['sha256'] and approval['publication_ready'] is False
    revoked=S.revoke(grants,grants['grants'][0]['id'],revoked_at='2026-11-21T01:00:00Z')
    with pytest.raises(PermissionError):publication_manifest(root,validation,grants=revoked,recipient='public')
    (root/'main.tex').write_text('Changed after approval')
    with pytest.raises(ValueError):publication_manifest(root,validation,grants=grants,recipient='public')


def test_default_compiler_does_not_fall_back_to_host(tmp_path,monkeypatch):
    from core import research_export as E,isolated_jobs as J
    root,profile=project(tmp_path/'project')
    monkeypatch.setattr(J,'runtime_diagnostic',lambda _: {'available':False,'status':'not_prepared'})
    result=E.compile_draft(root,profile,'sha256:'+'0'*64)
    assert result['status']=='unavailable' and result['pdf'] is None


def test_wsl_compile_checks_the_compiler_instead_of_the_experiment_image(tmp_path, monkeypatch):
    from core import research_export as E, isolated_jobs as J
    root, profile = project(tmp_path / "project")
    image = "sha256:" + "1" * 64
    checks = []

    def diagnostic(digest, *, runtime_backend, kind, should_stop):
        assert should_stop is None
        checks.append((digest, runtime_backend, kind))
        return {"available": False, "status": "not_prepared"}

    monkeypatch.setattr(J, "runtime_diagnostic", diagnostic)
    monkeypatch.setattr(J, "_mount_path", lambda path, backend: path)
    result = E.compile_draft(root, profile, image,
                             runner=lambda spec: J.run_isolated(dict(spec, runtime_backend="wsl-docker")))
    assert checks == [(image, "wsl-docker", "compile")]
    assert result["status"] == "unavailable" and result["pdf"] is None


def test_page_accounting_is_explicit_and_reference_boundary_is_not_guessed():
    from core.research_export import _page_compliance
    profile={'rules_status':'rules_verified','page_rule':{'counting':'total','max_pages':2}}
    assert _page_compliance(profile,['one','two','three'])['page_compliance']=='failed'
    profile['page_rule']['counting']='body_excluding_references'
    assert _page_compliance(profile,['one','two','References\nSources'])['counted_pages']==2
    assert _page_compliance(profile,['one','two','Body conclusion\nReferences\nSources'])['counted_pages']==3
    assert _page_compliance(profile,['one','no unique boundary'])['page_compliance']=='unknown'


def test_public_zip_rechecks_queued_grants_and_never_overwrites(tmp_path):
    from core.research_export import compile_draft,write_public_package
    from core import research_sharing as S
    root,profile=project(tmp_path/'project');validation=compile_draft(root,profile,'sha256:'+'0'*64,runner=fake_compile)
    grants=S.empty_store()
    for name,h in {**validation['source_files'],'main.pdf':validation['pdf_sha256']}.items():
        grants=S.grant(grants,{'id':name,'kind':'asset','sha256':h},'public_export','public',reviewer='Researcher',granted_at='2026-11-21T00:00:00Z')
    revoked=S.revoke(grants,grants['grants'][0]['id'],revoked_at='2026-11-21T01:00:00Z')
    sequence=iter([grants,revoked]);destination=tmp_path/'paper.zip'
    with pytest.raises(PermissionError):write_public_package(root,validation,grants=grants,recipient='public',destination=destination,current_grants=lambda:next(sequence))
    assert not destination.exists()
    result=write_public_package(root,validation,grants=grants,recipient='public',destination=destination)
    assert Path(result['path']).is_file()
    with pytest.raises(ValueError):write_public_package(root,validation,grants=grants,recipient='public',destination=destination)


def test_scientific_binding_blocks_rewritten_tables_and_stays_private(tmp_path):
    from core import research_export as E,manuscript_contract as M,research_results as R
    from core.crew_latex import export_project
    from core.venue_profiles import resolve_profile
    from research_fixtures import observation
    registry=R.validate_registry([observation()])
    approval=R.approve_registry(registry,['latency-1'],reviewer='Researcher',approved_at='2026-11-21T00:00:00Z',inventory_sha256='f'*64)
    contributions=M.validate_contributions([],set(),{'latency-1'})
    contract=M.bind_sections({'sections':[{'id':'results','title':'Results','table_ids':['results']}]},contributions,registry,approval,resolve_profile('cvpr-2027-review'))
    report=M.replace_bound_tables('# Draft\n\n## Results\n\n<!-- labs-table:results -->',contract['tables'])
    root=tmp_path/'source';export_project(report,[],root,template='cvpr')
    E.bind_scientific_export(root,report,registry,approval,contract)
    spec=E.compile_request(root,resolve_profile('cvpr-2027-review'),'sha256:'+'0'*64)
    assert not (Path(spec['input_stage'])/'project/scientific_binding.json').exists()
    with pytest.raises(ValueError,match='rewritten'):
        E.bind_scientific_export(root,report.replace('0.125','0.999'),registry,approval,contract)
