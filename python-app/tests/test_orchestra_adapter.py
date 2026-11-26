import importlib.util,json,sys,shutil
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_canonical_table_rewritten_removed_duplicate():
    from tools.orchestra_worker.adapter import enforce_canonical_tables
    text='% LABS_TABLE_BEGIN t1\nwrong\n% LABS_TABLE_END t1'
    assert 'canonical' in enforce_canonical_tables(text,{'t1':'canonical'})
    for bad in [text+'\n'+text,'missing',text.replace('t1','other')]:
        with pytest.raises(ValueError):enforce_canonical_tables(bad,{'t1':'canonical'})

def test_upstream_source_hash_drift_rejected(tmp_path):
    from tools.orchestra_worker.adapter import verify_upstream
    root=Path(__file__).resolve().parents[1]/'tools/orchestra_worker/upstream'
    shutil.copytree(root,tmp_path/'upstream')
    verify_upstream(tmp_path/'upstream')
    (tmp_path/'upstream/methods/paper_writer.py').write_text('changed')
    with pytest.raises(ValueError):verify_upstream(tmp_path/'upstream')

def test_false_single_paper_return_cannot_complete(tmp_path,monkeypatch):
    from tools.orchestra_worker.adapter import validate_completion
    (tmp_path/'final_paper.pdf').write_bytes(b'stale')
    with pytest.raises(ValueError):validate_completion(False,tmp_path,{'outline','literature','sections','reflection','compile'})

def test_shims_keep_shapes_and_reject_direct_provider(tmp_path):
    from tools.orchestra_worker.adapter import model_shims
    class Client:
        def exchange(self,kind,payload):return {'text':'```json\n{"ok":true}\n```'}
    shims=model_shims(Client(),{'models':{'writer':'exact:free','reflection':'other:free'}},tmp_path)
    assert shims['text']('prompt','exact:free')['parsed_response']=={'ok':True}
    with pytest.raises(ValueError):shims['text']('prompt','gemini-native')
