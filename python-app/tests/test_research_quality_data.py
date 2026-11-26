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
