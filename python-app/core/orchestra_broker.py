"""Ephemeral job-scoped pipe broker; credentials stay in the parent Crew."""
from __future__ import annotations
import copy
import json
import re
import threading
import time
from .research_engines import validate_engine_request
from .research_project import sha
from .model_policy import require_free_model,has_images
from . import research_sharing as S

ROLES={'orchestra_outline','orchestra_literature','orchestra_writer','orchestra_reflection'}
class OrchestraBroker:
    def __init__(self,request,crew,capability,*,should_stop=None,on_progress=None,current_grants=None):
        self.request=validate_engine_request(request);self.crew=crew
        if not request['execution_consent']:raise PermissionError('Engine execution consent required')
        if not isinstance(capability,str) or not capability or len(capability)>128:raise ValueError('Invalid ephemeral capability')
        self.capability=capability;self._redaction=capability;self._stop=threading.Event();self._external_stop=should_stop or (lambda:False)
        self.deadline=time.monotonic()+request['limits']['seconds'];self.seen=set();self._lock=threading.Lock();self._slots=threading.BoundedSemaphore(3)
        self.on_progress=on_progress;self.current_grants=current_grants or (lambda:request['grants']);self.actual_models=[]
        self.start_message={'type':'bootstrap','job_id':request['job_id'],'capability':capability}
        for role in ROLES:crew.role_models[role]=[request['models']['reflection' if role=='orchestra_reflection' else 'writer']]
        self.previous_guard=getattr(crew,'before_provider_dispatch',None)
        crew.should_stop=self.stopped
        crew.before_provider_dispatch=self.check_consent

    def stopped(self):return self._stop.is_set() or self._external_stop() or time.monotonic()>=self.deadline
    def cancel(self):self._stop.set()
    def close(self):
        self.cancel()  # retain the closed guard until every pending callback exits
        self.capability='';self.start_message=None
    def redact(self,text):return text.replace(self._redaction,'[redacted]')
    def check_consent(self):
        if self.stopped():raise PermissionError('Engine job stopped or deadline exhausted')
        r=self.request
        current=S.provider_projection(r['project'],r['inventory'],r['registry'],r['approval'],self.current_grants(),recipient='openrouter')
        if current!=r['projection']:raise PermissionError('Authorized input projection changed')
        store=self.current_grants()
        ancestors=[sha(r['project']),*[sha(row) for row in current['observations']],*[sha(t) for t in current['trial_context']],*[m['sha256'] for m in current['materials']]]
        for h in ancestors:
            if not any(g['artifact']['sha256']==h and g['scope']=='provider' and g['recipient']=='openrouter' and g['allow_run_derivations'] and S._active(store,g) for g in store['grants']):
                raise PermissionError('Explicit consent to reuse generated engine context is required')
        for artifact in r['artifacts']:S.require_grant(self.current_grants(),artifact['sha256'],'provider','openrouter')
    def __call__(self,message):return self.handle(message)
    def handle(self,message):
        reply={'schema':1,'job_id':self.request['job_id'],'request_id':message.get('request_id') if isinstance(message,dict) else None,'status':'denied'}
        acquired=False
        try:
            if not isinstance(message,dict) or set(message)!={'type','schema','job_id','request_id','capability','kind','payload'}:raise ValueError('Protocol fields')
            if message['type']!='request' or message['schema']!=1 or message['job_id']!=self.request['job_id'] or message['capability']!=self.capability:raise PermissionError('Job identity')
            nonce=message['request_id']
            if not isinstance(nonce,str) or not re.fullmatch('[A-Za-z0-9_-]{1,96}',nonce):raise ValueError('Request nonce')
            payload=message['payload'];kind=message['kind']
            if not isinstance(payload,dict) or len(json.dumps(payload,allow_nan=False).encode())>800000:raise ValueError('Payload bound')
            self.check_consent()
            if kind=='model':self._validate_model(payload)
            elif kind not in ('sources','fulltext','progress'):raise ValueError('Unsupported broker capability')
            with self._lock:
                if nonce in self.seen:raise PermissionError('Replayed request')
                if len(self.seen)>=4096:raise PermissionError('Protocol request limit')
                self.seen.add(nonce)
            acquired=self._slots.acquire(blocking=False)
            if not acquired:raise PermissionError('Broker concurrency limit')
            if kind=='model':
                model=payload['model'];role=payload['role']
                text=self.crew.ask(role,'orchestra',copy.deepcopy(payload['messages']),want_tokens=payload['max_tokens'],max_try=2,include_run_memory=False,include_workspace_context=False,
                    **({'generation_options':copy.deepcopy(payload['generation_options'])} if payload.get('generation_options') else {}))
                self.check_consent()
                save=getattr(self.crew,'_write',None)
                if callable(save):save('context/orchestra-response-'+nonce+'.txt',text)
                with self._lock:self.actual_models.append({'request_id':nonce,'role':role,'model':model,
                    'requested_generation_options':{**getattr(self.crew,'generation_options',{}),**copy.deepcopy(payload.get('generation_options',{}))},
                    'requested_max_output_tokens':payload['max_tokens']})
                reply.update(status='ok',result={'text':text},usage=self.crew.production_budget.snapshot())
            elif kind in ('sources','fulltext'):
                allowed={'query','source_id'}
                if set(payload)-allowed:raise ValueError('Frozen sources do not accept URLs/paths')
                sources=self.request['sources']
                if kind=='fulltext':sources=[s for s in sources if s['id']==payload.get('source_id')]
                elif payload.get('query'):
                    q=str(payload['query']).casefold();sources=[s for s in sources if q in s.get('title','').casefold()]
                reply.update(status='ok',result=copy.deepcopy(sources))
            else:
                if set(payload)-{'stage','status'} or any(not isinstance(v,str) or len(v)>100 for v in payload.values()):raise ValueError('Bounded progress required')
                if self.on_progress:self.on_progress(copy.deepcopy(payload))
                reply.update(status='ok',result=None)
        except Exception as exc:
            # Never serialize provider exceptions, raw payloads or the capability.
            reply.update(status='denied',error=type(exc).__name__)
        finally:
            if acquired:self._slots.release()
        return reply
    def _validate_model(self,p):
        if set(p)-{'role','model','messages','max_tokens','generation_options'} or not {'role','model','messages','max_tokens'}<=set(p) or p['role'] not in ROLES:raise ValueError('Broker role mismatch')
        from .model_policy import generation_options
        generation_options(p.get('generation_options'))
        expected=self.request['models']['reflection' if p['role']=='orchestra_reflection' else 'writer']
        if p['model']!=expected:raise ValueError('Undeclared model')
        messages=p['messages']
        if not isinstance(messages,list) or not 1<=len(messages)<=128:raise ValueError('Invalid model messages')
        for m in messages:
            if not isinstance(m,dict) or set(m)!={'role','content'} or m['role'] not in ('system','user','assistant'):raise ValueError('Invalid model message fields')
            if isinstance(m['content'],list):
                for part in m['content']:
                    if not isinstance(part,dict):raise ValueError('Invalid media')
                    if part.get('type')=='image_url':
                        url=part.get('image_url',{}).get('url','')
                        if not isinstance(url,str) or not url.startswith(('data:image/png;base64,','data:image/jpeg;base64,')):raise ValueError('Only inline staged media supported')
                    elif part.get('type')!='text' or not isinstance(part.get('text'),str):raise ValueError('Unsupported media')
            elif not isinstance(m['content'],str):raise ValueError('Invalid text')
        require_free_model(p['model'],vision=has_images(messages))
        if type(p['max_tokens']) is not int or not 1<=p['max_tokens']<=65536:raise ValueError('Output budget outside finite bound')
