"""Immutable attributable human choices and separately consented blinded packets."""
from __future__ import annotations
from datetime import datetime,timezone
import json
from pathlib import Path
import re
import shutil
import tempfile
import threading
from .research_project import sha,canonical,unlinked,read_record,identifier
from .research_results import attribution
from . import research_sharing as S,workspace as WS

LOCK=threading.RLock()
FILE=re.compile(r'review/(?:[a-z0-9-]+/)?(?:(?:A|B)\.(?:md|pdf|review\.txt|review\.json|sources\.json|materials\.json)|context\.json|rubric\.json)')
PRIVATE_FIELDS={'gold','expected_codes','fulltext_probe','must_cite','relevant','engine','writer_model','reflection_model','workspace_root','api_key','reviewer','decided_at'}

def _json(data):return json.loads(data.decode('utf8'),parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite packet JSON')))
def _public_json(value):
    if isinstance(value,dict):
        if set(value)&PRIVATE_FIELDS:raise ValueError('Private operator/evaluator metadata in a blinded asset')
        for child in value.values():_public_json(child)
    elif isinstance(value,list):
        for child in value:_public_json(child)

def _asset(root,name):
    if not isinstance(name,str) or not FILE.fullmatch(name):raise ValueError('Non-allowlisted review asset')
    path=unlinked(root,name)
    if not path.is_file() or path.stat().st_size>(32*1024*1024 if path.suffix=='.pdf' else 2*1024*1024):raise ValueError('Review asset size/type limit')
    data=path.read_bytes()
    if path.suffix=='.json':_public_json(_json(data))
    return data

def _documents(root,pair,files):
    out={}
    for label in ('A','B'):
        candidates=[f'review/{pair}/{label}.pdf',f'review/{pair}/{label}.md',f'review/{pair}/{label}.review.txt',f'review/{label}.pdf',f'review/{label}.md',f'review/{label}.review.txt']
        name=next((n for n in candidates if n in files),None)
        if name is None:raise ValueError('Incomplete paired manuscript')
        out[label]=files[name]
    return out

def _check_packet(root,record,should_stop=None):
    if (not isinstance(record,dict) or set(record)-{'schema','pairs','files','sha256','scope'} or record.get('schema')!=1
            or record.get('sha256')!=sha({k:v for k,v in record.items() if k!='sha256'})):raise ValueError('Packet identity/schema changed')
    if not isinstance(record.get('files'),dict) or not 2<=len(record['files'])<=512:raise ValueError('Invalid packet file inventory')
    total=0
    for name,h in record['files'].items():
        if should_stop and should_stop():raise InterruptedError('Review packet stopped')
        data=_asset(root,name);total+=len(data)
        if sha(data)!=h:raise ValueError('Stale paired artifact hash')
    if total>64*1024*1024:raise ValueError('Review packet byte limit')
    if not isinstance(record.get('pairs'),list) or len(record['pairs'])>256:raise ValueError('Invalid packet pairs')
    seen=set()
    for pair in record['pairs']:
        if not isinstance(pair,dict):raise ValueError('Invalid packet pair')
        identifier(pair.get('id'),'Pair ID')
        if set(pair)!={'id','status','documents'} or pair['status']!='ready' or pair['id'] in seen:raise ValueError('Incomplete/duplicate packet pair')
        seen.add(pair['id'])
        if pair['documents']!=_documents(root,pair['id'],record['files']):raise ValueError('Paired document identity changed')
    if not seen:raise ValueError('No ready paired documents')
    if len(seen)>1 and any(n.startswith('review/A.') or n.startswith('review/B.') for n in record['files']):raise ValueError('Root documents cannot stand for multiple pairs')
    return record

def read_packet(root,*,should_stop=None):
    root=Path(root).absolute();unlinked(root.parent,root.name)
    return _check_packet(root,_json(read_record(unlinked(root,'packet.json'))),should_stop)

def freeze_packet(root,*,should_stop=None):
    root=Path(root).absolute();unlinked(root.parent,root.name)
    path=unlinked(root,'packet.json')
    if path.exists():return read_packet(root,should_stop=should_stop)
    decisions=_json(read_record(unlinked(root,'review/decisions.json')))
    pairs=[];files={}
    for index,p in enumerate((root/'review').rglob('*')):
        if should_stop and should_stop():raise InterruptedError('Review packet stopped')
        if index>=4096:raise ValueError('Review inventory entry limit')
        name=p.relative_to(root).as_posix()
        if p.is_file() and FILE.fullmatch(name):files[name]=sha(_asset(root,name))
    for pair in decisions.get('pairs',[]):
        if pair.get('status')=='ready':pairs.append({'id':identifier(pair['id']),'status':'ready','documents':_documents(root,pair['id'],files)})
    record={'schema':1,'pairs':pairs,'files':files,'scope':'Blinded artifacts; content/style may still indirectly reveal authorship.'};record['sha256']=sha(record)
    # Validate completely before creating the immutable inventory.
    _check_packet(root,record,should_stop)
    WS.atomic_write(path,canonical(record));return read_packet(root,should_stop=should_stop)

def review_history(store,case_id):
    identifier(case_id,'Case ID');store=Path(store).absolute();unlinked(store.parent,store.name)
    if not store.exists():return []
    events=[];previous=None
    for path in sorted(store.glob(case_id+'-*.json')):
        unlinked(store,path.name);event=_json(read_record(path))
        if (event.get('schema')!=1 or event.get('case_id')!=case_id or event.get('sequence')!=len(events)+1
                or event.get('previous_sha256')!=previous or event.get('sha256')!=sha({k:v for k,v in event.items() if k!='sha256'})
                or event.get('decision') not in ('A','tie','B')):raise ValueError('Human journal history changed')
        attribution(event.get('reviewer'),event.get('decided_at'));events.append(event);previous=event['sha256']
    return events

def append_decision(store,packet,case_id,decision,*,reviewer,notes,decided_at):
    if decision not in ('A','tie','B'):raise ValueError('Explicit human decision must be A, tie or B')
    identifier(case_id,'Case ID');attribution(reviewer,decided_at)
    if not isinstance(notes,str) or len(notes)>8000:raise ValueError('Bounded human notes required')
    with LOCK:
        bound=read_packet(packet);pair=next((p for p in bound['pairs'] if p['id']==case_id),None)
        if pair is None:raise ValueError('No current complete pair for this decision')
        history=review_history(store,case_id)
        event={'schema':1,'case_id':case_id,'sequence':len(history)+1,'previous_sha256':history[-1]['sha256'] if history else None,
            'packet_sha256':bound['sha256'],'documents':pair['documents'],'decision':decision,'reviewer':reviewer,'notes':notes,'decided_at':decided_at,
            'scope':'Attributable human preference; not publication acceptance or model-inferred judgment.'}
        event['sha256']=sha(event);store=Path(store).absolute();unlinked(store.parent,store.name);store.mkdir(parents=True,exist_ok=True)
        name=case_id+'-'+str(event['sequence']).zfill(6)+'.json';target=unlinked(store,name)
        # Exclusive create preserves previous decisions and detects competing writers.
        with target.open('xb') as handle:handle.write(canonical(event))
        return event

def export_review(packet,output,*,grants,recipient,current_grants=None,should_stop=None):
    packet=Path(packet).absolute();output=Path(output).absolute();unlinked(output.parent,output.name)
    if output.exists():raise ValueError('Fresh blinded export directory required')
    loader=current_grants or (lambda:grants);record=read_packet(packet,should_stop=should_stop)
    def check():
        if should_stop and should_stop():raise InterruptedError('Review export stopped')
        for h in record['files'].values():S.require_grant(loader(),h,'human_review',recipient)
        if read_packet(packet)!=record:raise ValueError('Packet changed while exporting')
    check();output.parent.mkdir(parents=True,exist_ok=True)
    staging=Path(tempfile.mkdtemp(prefix='.review-',dir=output.parent))
    try:
        for name,h in record['files'].items():
            if should_stop and should_stop():raise InterruptedError('Review export stopped')
            data=_asset(packet,name)
            if sha(data)!=h:raise ValueError('Queued review asset changed')
            target=unlinked(staging,name);target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
        (staging/'packet.json').write_bytes(canonical(record));check()
        if output.exists():raise ValueError('Blinded output was concurrently created')
        staging.rename(output)
    finally:
        if staging.exists():shutil.rmtree(staging)
    return {'schema':1,'path':str(output),'packet_sha256':record['sha256'],'files':record['files'],'reviewer_identities_included':False}

def append_partial_note(store,run,case_id,*,reviewer,notes,decided_at):
    """An attributable note on one exact draft. Never a scored A/B preference."""
    from .research_quality_data import read_quality
    identifier(case_id,'Case ID');attribution(reviewer,decided_at)
    if not isinstance(notes,str) or not notes.strip() or len(notes)>8000:raise ValueError('Bounded nonempty review notes required')
    run=Path(run).absolute();state=read_quality(run);document=state.get('document')
    if not document:raise ValueError('Current draft required for a bound unscored note')
    with LOCK:
        folder=unlinked(Path(store).absolute(),'partial-notes');folder.mkdir(parents=True,exist_ok=True)
        events=[];previous=None
        for path in sorted(folder.glob(case_id+'-*.json')):
            event=_json(read_record(unlinked(folder,path.name)))
            if (event.get('kind')!='unscored_draft_note' or event.get('case_id')!=case_id or event.get('sequence')!=len(events)+1 or event.get('previous_sha256')!=previous
                    or event.get('sha256')!=sha({k:v for k,v in event.items() if k!='sha256'})):raise ValueError('Draft note history changed')
            events.append(event);previous=event['sha256']
        event={'schema':1,'kind':'unscored_draft_note','case_id':case_id,'sequence':len(events)+1,'previous_sha256':previous,
               'document_sha256':document['sha256'],'format':document['format'],'reviewer':reviewer,'notes':notes,'decided_at':decided_at,'decision':None,
               'scope':'Unscored note on an exact draft; no complete pair, preference or human win rate is asserted.'}
        event['sha256']=sha(event)
        path=unlinked(folder,f"{case_id}-{event['sequence']:06d}.json")
        with path.open('xb') as f:f.write(canonical(event))
        return event
