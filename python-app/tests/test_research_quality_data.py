import json,sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_missing_quality_is_unknown(tmp_path):
    from core.research_quality_data import read_quality
    (tmp_path/'run.json').write_text('{"status":"needs_review","has_report":true}')
    r=read_quality(tmp_path)
    assert r['coverage']['independent_quality'] is None and r['quality']['manuscript']=='needs_review'
    assert r['usage']['cost'] is None

def test_changed_document_invalidates_review(tmp_path):
    from core.research_quality_data import read_quality
    from core.crew_protocol import digest
    (tmp_path/'08_report.md').write_text('changed')
    (tmp_path/'readiness.json').write_text(json.dumps({'schema':1,'state':'reviewed_draft','report_sha256':digest('previous')}))
    r=read_quality(tmp_path)
    assert r['quality']['manuscript']=='stale' and r['errors']

def test_oversized_and_private_logs_are_not_read(tmp_path):
    from core.research_quality_data import read_quality
    (tmp_path/'run.json').write_text('x'*(2*1024*1024+1));(tmp_path/'private_prompt.txt').write_text('PRIVATE_CANARY')
    r=read_quality(tmp_path)
    assert r['errors'] and 'PRIVATE_CANARY' not in json.dumps(r)

def test_arbitrary_finding_path_not_followed(tmp_path):
    from core.research_quality_data import finding_target
    result=finding_target(tmp_path,{'path':'../secret','line':1})
    assert result['status']=='unresolved'

def test_malformed_comparison_fails_closed(tmp_path):
    from core.research_quality_data import read_comparison
    p=tmp_path/'comparison.json';p.write_text('{"schema":99}')
    with pytest.raises(ValueError):read_comparison(p)

def test_malformed_collections_unknown_engine_and_stale_pdf(tmp_path):
    from core.research_quality_data import read_quality
    from core.research_project import sha
    (tmp_path/'research').mkdir();(tmp_path/'research/registry.json').write_text(json.dumps({'schema':1,'observations':{},'issues':None}))
    tex=b'\\section{Supplied results}';(tmp_path/'main.tex').write_bytes(tex);(tmp_path/'main.pdf').write_bytes(b'changed')
    (tmp_path/'engine_result.json').write_text(json.dumps({'schema':1,'engine':'unsupported','document':{'path':'main.tex','format':'latex','sha256':sha(tex)},'review_pdf':{'path':'main.pdf','sha256':'0'*64,'validation':'fresh_verified'}}))
    r=read_quality(tmp_path)
    assert r['engine']=='unknown' and r['document']['format']=='latex' and r['quality']['manuscript']=='stale'
    assert r['coverage']['independent_quality'] is None and len(r['errors'])>=3

def test_linked_review_documents_fail_closed(tmp_path):
    from core.research_quality_data import read_quality
    target=tmp_path/'actual.md';target.write_text('content')
    try:(tmp_path/'08_report.md').symlink_to(target)
    except OSError:pytest.skip('Host does not permit symbolic links')
    assert read_quality(tmp_path)['quality']['manuscript']=='stale'

def test_cancel_quality_inspection(tmp_path):
    from core.research_quality_data import read_quality
    with pytest.raises(InterruptedError):read_quality(tmp_path,should_stop=lambda:True)

@pytest.mark.parametrize('engine', ['labs', 'paper_orchestra_adapted'])
def test_engine_execution_is_distinct_from_an_interrupted_run_draft(tmp_path, engine):
    from core.research_project import sha
    from core.research_quality_data import read_quality
    from core.run_budget import RunBudget

    budget = RunBudget()
    budget.reserve('sent', 60, 25)
    budget.settle('sent', {'prompt': 45, 'total': 10, 'reasoning': 4, 'usage_complete': True})
    draft = b'Partial draft'
    (tmp_path / 'main.tex').write_bytes(draft)
    (tmp_path / 'run.json').write_text(json.dumps({'id': 'draft', 'execution_status': 'complete', 'status': 'needs_review'}))
    (tmp_path / 'engine_result.json').write_text(json.dumps({
        'engine': engine, 'schema': 1, 'execution_status': 'interrupted',
        'document': {'path': 'main.tex', 'format': 'latex', 'sha256': sha(draft)},
        'production_usage': budget.snapshot(), 'quality': {'manuscript': 'needs_review'},
    }))
    result = read_quality(tmp_path)
    assert result['engine'] == engine and not result['errors']
    assert result['execution_status'] == 'interrupted'
    assert result['execution_source'] == 'engine_result.json.execution_status'
    assert result['quality']['manuscript'] == 'needs_review' and not result['publication_ready']
    assert result['document']['binding'] == 'verified'
    assert (result['usage']['requests'], result['usage']['actual_tokens']) == (1, 55)
    assert result['usage']['sources']['actual_tokens'] == 'engine_result.json.production_usage.receipts'


def test_bound_native_review_survives_index_warning_but_not_changed_content(tmp_path):
    from core.research_project import sha
    from core.research_quality_data import read_quality

    draft = b'Current internal draft'
    (tmp_path / '08_report.md').write_bytes(draft)
    readiness = {'state': 'reviewed_draft', 'report_sha256': sha(draft), 'reasons': [],
                 'evidence_state': 'selected_claims_assessed', 'publication_ready': False}
    run = {'id': 'r', 'attempt_id': 'a', 'commit_id': 'c', 'execution_status': 'complete',
           'warnings': ['index_pending'], 'pending_gates': ['quality'], 'readiness': readiness}
    (tmp_path / 'run.json').write_text(json.dumps(run))
    result = read_quality(tmp_path)
    assert result['quality']['manuscript'] == result['readiness']['state'] == 'reviewed_draft'
    assert result['document']['binding'] == 'verified'
    assert result['readiness']['evidence_state'] == 'selected_claims_assessed'
    assert 'index_pending' in result['warnings'] and not result['errors']
    assert result['pending_gates'] == ['quality'] and not result['publication_ready']
    (tmp_path / '08_report.md').write_bytes(b'New draft')
    result = read_quality(tmp_path)
    assert result['quality']['manuscript'] == result['readiness']['state'] == 'stale'
    assert result['execution_status'] == 'complete' and not result['publication_ready']
    assert result['readiness']['evidence_state'] is None


def test_conflicting_review_cannot_upgrade_interrupted_draft(tmp_path):
    from core.research_project import sha
    from core.research_quality_data import read_quality

    draft = b'Internal draft'
    (tmp_path / '08_report.md').write_bytes(draft)
    (tmp_path / 'run.json').write_text(json.dumps({'execution_status': 'stopped', 'status': 'needs_review',
                                                   'readiness': {'state': 'needs_review'}}))
    (tmp_path / 'readiness.json').write_text(json.dumps({'state': 'reviewed_draft', 'report_sha256': sha(draft),
                                                         'publication_ready': True}))
    result = read_quality(tmp_path)
    assert result['execution_status'] == 'stopped' and result['quality']['manuscript'] == 'needs_review'
    assert not result['publication_ready'] and any('conflict' in warning for warning in result['warnings'])


@pytest.mark.parametrize('raw', ['[]', '{"schema":true}', '{"schema":2}', '{"summary_version":2}',
                                 '{"sha256":"invalid"}', '{"tokens":NaN}'])
def test_invalid_manifest_is_not_reopened_by_summary(tmp_path, raw):
    from core.research_quality_data import read_quality

    (tmp_path / 'run.json').write_text(raw)
    result = read_quality(tmp_path)
    assert result['errors'] and result['execution_status'] == 'unknown'
    assert result['usage']['requests'] is None and not result['publication_ready']
