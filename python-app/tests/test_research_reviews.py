import json,sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def packet(root):
    from core.research_reviews import freeze_packet
    p=root/'review/case-1';p.mkdir(parents=True)
    (p/'A.md').write_text('Draft A');(p/'B.md').write_text('Draft B')
    (root/'review/decisions.json').write_text(json.dumps({'pairs':[{'id':'case-1','status':'ready','decision':None}]}))
    (root/'private').mkdir();(root/'private/mapping.json').write_text('{"engine":"PRIVATE_ENGINE"}')
    freeze_packet(root);return root

def test_human_decisions_are_hash_bound_append_only(tmp_path):
    from core.research_reviews import append_decision,review_history
    p=packet(tmp_path/'packet');store=tmp_path/'journal'
    first=append_decision(store,p,'case-1','A',reviewer='Test operator',notes='Scoped preference',decided_at='2026-11-21T00:00:00Z')
    second=append_decision(store,p,'case-1','tie',reviewer='Test operator',notes='Reconsidered',decided_at='2026-11-21T01:00:00Z')
    history=review_history(store,'case-1');assert history==[first,second] and second['previous_sha256']==first['sha256']
    (p/'review/case-1/B.md').write_text('Changed draft')
    with pytest.raises(ValueError):append_decision(store,p,'case-1','B',reviewer='Test operator',notes='',decided_at='2026-11-21T02:00:00Z')
    assert len(review_history(store,'case-1'))==2

def test_no_model_inferred_human_winner(tmp_path):
    from core.research_reviews import append_decision
    with pytest.raises(ValueError,match='decision'):append_decision(tmp_path,tmp_path,'case-1','model-winner',reviewer='Test operator',notes='',decided_at='2026-11-21T00:00:00Z')

def test_review_export_requires_current_grants_and_omits_operator_data(tmp_path):
    from core import research_reviews as R,research_sharing as S
    p=packet(tmp_path/'packet');grants=S.empty_store()
    with pytest.raises(PermissionError):R.export_review(p,tmp_path/'denied',grants=grants,recipient='reviewer@example.test')
    packet_record=json.loads((p/'packet.json').read_text())
    for name,h in packet_record['files'].items():grants=S.grant(grants,{'id':name,'kind':'review_asset','sha256':h},'human_review','reviewer@example.test',reviewer='Test operator',granted_at='2026-11-21T00:00:00Z')
    R.export_review(p,tmp_path/'blinded',grants=grants,recipient='reviewer@example.test')
    assert not (tmp_path/'blinded/private').exists()
    assert 'PRIVATE_ENGINE' not in ''.join(f.read_text() for f in (tmp_path/'blinded').rglob('*') if f.is_file())
    revoked=S.revoke(grants,grants['grants'][0]['id'],revoked_at='2026-11-21T01:00:00Z')
    with pytest.raises(PermissionError):R.export_review(p,tmp_path/'revoked',grants=revoked,recipient='reviewer@example.test')

def test_cancel_export_and_partial_draft_notes_are_unscored(tmp_path):
    from core.research_reviews import export_review,append_partial_note,review_history
    p=packet(tmp_path/'packet')
    with pytest.raises(InterruptedError):export_review(p,tmp_path/'cancelled',grants={},recipient='test',should_stop=lambda:True)
    assert not (tmp_path/'cancelled').exists()
    run=tmp_path/'partial';run.mkdir();(run/'08_report.md').write_text('Partial draft')
    first=append_partial_note(tmp_path/'journal',run,'case-1',reviewer='Test operator',notes='Incomplete method',decided_at='2026-11-21T00:00:00Z')
    (run/'08_report.md').write_text('Revised partial draft')
    second=append_partial_note(tmp_path/'journal',run,'case-1',reviewer='Test operator',notes='Still unscored',decided_at='2026-11-21T01:00:00Z')
    assert second['previous_sha256']==first['sha256'] and first['document_sha256']!=second['document_sha256']
    assert second['decision'] is None and review_history(tmp_path/'journal','case-1')==[]

def test_invalid_packet_never_commits_manifest(tmp_path):
    from core.research_reviews import freeze_packet
    p=tmp_path/'review/case-1';p.mkdir(parents=True)
    (p/'A.md').write_text('A');(p/'B.md').write_text('B')
    (tmp_path/'review/decisions.json').write_text(json.dumps({'pairs':[{'id':'case-1','status':'ready'}]}))
    (p/'A.sources.json').write_text('{"engine":"private"}')
    with pytest.raises(ValueError):freeze_packet(tmp_path)
    assert not (tmp_path/'packet.json').exists()
