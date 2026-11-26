"""Concurrent JSONL client. One reader correlates replies; stdout is protocol only."""
from __future__ import annotations
import json
import queue
import sys
import threading
from uuid import uuid4

class BrokerClient:
    def __init__(self,job_id,capability,*,reader=None,writer=None,timeout=90):
        self.job_id=job_id;self.capability=capability;self.reader=reader or sys.stdin;self.writer=writer or sys.stdout
        self.timeout=timeout;self.pending={};self.lock=threading.Lock();self.write_lock=threading.Lock();self.closed=False
        threading.Thread(target=self._read,daemon=True).start()
    def _read(self):
        try:
            while True:
                line=self.reader.readline()
                if not line:break
                if len(line.encode())>1024*1024:raise ValueError('Pipe response too large')
                value=json.loads(line)
                if value.get('schema')!=1 or value.get('job_id')!=self.job_id:raise ValueError('Pipe job mismatch')
                with self.lock:target=self.pending.get(value.get('request_id'))
                if target is None:raise ValueError('Unexpected pipe response')
                target.put_nowait(value)
        except Exception:pass
        finally:
            with self.lock:
                self.closed=True
                for target in self.pending.values():
                    try:target.put_nowait(None)
                    except queue.Full:pass
    def exchange(self,kind,payload):
        nonce=uuid4().hex;target=queue.Queue(maxsize=1)
        message={'type':'request','schema':1,'job_id':self.job_id,'request_id':nonce,'capability':self.capability,'kind':kind,'payload':payload}
        data=json.dumps(message,ensure_ascii=False,allow_nan=False)+'\n'
        if len(data.encode())>1024*1024:raise ValueError('Pipe request too large')
        with self.lock:
            if self.closed or len(self.pending)>=3:raise RuntimeError('Pipe closed or pending request limit')
            self.pending[nonce]=target
        try:
            with self.write_lock:self.writer.write(data);self.writer.flush()
            response=target.get(timeout=self.timeout)
            if response is None or response.get('status')!='ok':raise RuntimeError('Broker request denied or pipe closed')
            return response.get('result')
        finally:
            with self.lock:self.pending.pop(nonce,None)
