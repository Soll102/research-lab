"""Pinned upstream algorithm boundary adapters, executed only inside the worker.

Upstream agents/prompts are Copyright 2026 Google LLC, Apache-2.0. See NOTICE
and upstream/LICENSE. These local adapters are a declared adaptation, not upstream.
"""
from __future__ import annotations
import base64
import contextlib
import datetime as dt
import hashlib
import importlib
import json
from pathlib import Path
import re
import shutil
import sys
import threading
import time
import types

PIN='d9bae997e793a015ed38bb1605be9eb58c00284f'
MAX_TEXT=2*1024*1024
ADAPTATION_VERSION='labs-orchestra-3'
INTEGRITY_POLICY=('Report supplied observations as user-reported, not locally executed. '
    'Explicitly retain limitations, failed trials, unknown collection conditions and missing evidence. '
    'Do not claim novelty, statistical significance, causal effects or superiority unless the supplied evidence establishes it. '
    'Preserve all canonical LABS_TABLE markers in LaTeX comments only; do not discuss markers, validators or pipeline machinery in the article prose. '
    'Generated plotting is disabled: plotting_plan must be empty. Never invent figure files or refer to nonexistent figures. Use only explicitly supplied figures. '
    'TITLE_PENDING and every *_PENDING token are empty placeholders: replace them with evidence-grounded content, including a real title and abstract. Preserve the template preamble and bibliography commands, not placeholder text. '
    'Never invent measurements, error bars or experiments.')


def adapted_refinement_prompt(prompt):
    old='Never explicitly state a limitation.'
    if prompt.count(old)!=1:raise ValueError('Pinned refinement policy boundary changed')
    return prompt.replace(old,'Explicitly state material limitations and missing evidence without inventing new experiments.')


def normalized_cutoff(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}(?:-\d{2})?',value):
        raise ValueError('Explicit ISO research cutoff required')
    dt.date.fromisoformat(value+'-01' if len(value)==7 else value)
    return value


def source_before_cutoff(source,cutoff):
    limit=normalized_cutoff(cutoff)
    # Preserve known precision. Same-year/year-only sources cannot prove a
    # month/day cutoff, matching the native conservative source admission.
    published=str(source.get('publicationDate') or source.get('published') or source.get('year') or '')
    match=re.match(r'^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?',published)
    if not match:return False
    precision=10 if match[3] else 7 if match[2] else 4
    date=published[:precision]
    if precision>=7:
        try:normalized_cutoff(date)
        except ValueError:return False
    return date<=limit if precision>=len(limit) else date<limit[:precision]

def digest(data):return hashlib.sha256(data).hexdigest()

def contained(root,path):
    path=Path(path).absolute();root=Path(root).absolute()
    if not path.is_relative_to(root):raise ValueError('Worker path escaped owned root')
    current=root
    for part in path.relative_to(root).parts:
        current/=part
        if current.is_symlink():raise ValueError('Linked worker artifact')
    return path

def verify_upstream(root):
    manifest=json.loads((Path(__file__).parent/'upstream_manifest.json').read_text(encoding='utf8'))
    if manifest['upstream_pin']!=PIN:raise ValueError('Upstream pin mismatch')
    for name,expected in manifest['files'].items():
        path=contained(root,Path(root)/name)
        if digest(path.read_bytes())!=expected:raise ValueError('Upstream file identity changed: '+name)
    return manifest

def enforce_canonical_tables(tex,tables):
    pattern=re.compile(r'(?m)^% LABS_TABLE_BEGIN ([a-z0-9-]+)\s*\n[\s\S]*?^% LABS_TABLE_END \1[ \t]*$')
    matches=list(pattern.finditer(tex));ids=[m[1] for m in matches]
    if len(ids)!=len(set(ids)) or set(ids)!=set(tables):raise ValueError('Canonical table blocks missing/unknown/duplicated')
    if tex.count('% LABS_TABLE_BEGIN ')!=len(matches) or tex.count('% LABS_TABLE_END ')!=len(matches):raise ValueError('Malformed canonical table marker')
    return pattern.sub(lambda m:'% LABS_TABLE_BEGIN '+m[1]+'\n'+tables[m[1]]+'\n% LABS_TABLE_END '+m[1],tex)


def compilable_canonical_tables(tex,tables):
    tex=enforce_canonical_tables(tex,tables)
    # An internal marker occasionally leaks into prose. Escape only this known
    # literal; do not rewrite mathematical underscores or scientific wording.
    def escape_literals(line):
        if line.lstrip().startswith('%'):return line
        line=line.replace('LABS_TABLE',r'LABS\_TABLE')
        for literal in ('experimental_log.md','idea_sparse.md','citation_map.json'):
            line=line.replace(literal,literal.replace('_',r'\_'))
        return line
    return '\n'.join(escape_literals(line) for line in tex.split('\n'))


def validate_graphics(tex,files):
    allowed={'figures/'+Path(name).name for name in files if name.startswith('raw_materials/figures/') and Path(name).suffix.lower() in ('.png','.jpg','.jpeg','.pdf')}
    for name in re.findall(r'\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}',tex):
        if name.removeprefix('./') not in allowed:raise ValueError('Unprovided figure path: '+name[:160])

def parse_json(text):
    m=re.search(r'```json\s*([\s\S]*?)```',text)
    value=m[1].strip() if m else text.strip()
    return json.loads(value)

def parse_latex(text):
    m=re.search(r'```latex\s*([\s\S]*?)```',text)
    return m[1] if m else text

def parse_both(text):return json.dumps({'json':parse_json(text),'latex':parse_latex(text)})

def model_shims(client,job,work):
    local=threading.local();local.role='orchestra_writer'
    def pages(data):
        import fitz
        document=fitz.open(stream=data,filetype='pdf');out=[]
        try:
            if document.is_encrypted or not 1<=len(document)<=64:raise ValueError('Unsupported PDF scope')
            for page in document:
                if page.rect.width*page.rect.height>16000000:raise ValueError('PDF page pixel limit')
                image=page.get_pixmap(matrix=fitz.Matrix(1,1),alpha=False).tobytes('png')
                out.append({'type':'image_url','image_url':{'url':'data:image/png;base64,'+base64.b64encode(image).decode()}})
            return out
        finally:document.close()
    def part(value):
        if isinstance(value,str):return [{'type':'text','text':value}]
        if isinstance(value,dict) and value.get('mime_type')=='application/pdf':return pages(value['data'])
        if isinstance(value,dict) and value.get('mime_type') in ('image/png','image/jpeg'):
            return [{'type':'image_url','image_url':{'url':'data:'+value['mime_type']+';base64,'+base64.b64encode(value['data']).decode()}}]
        raise ValueError('Unsupported adapted multimodal part')
    def contents(contents,model_name,**kwargs):
        role=getattr(local,'role','orchestra_writer')
        expected=job['models']['reflection' if role=='orchestra_reflection' else 'writer']
        if model_name!=expected:raise ValueError('Direct/undeclared upstream model denied')
        config=kwargs.get('generation_configs') or {}
        if set(config)-{'system_instruction','temperature','max_output_tokens','response_mime_type','response_schema'}:raise ValueError('Unsupported generation/grounding configuration')
        chunks=[]
        for v in contents if isinstance(contents,list) else [contents]:chunks.extend(part(v))
        canonical_blocks='\n\n'.join('% LABS_TABLE_BEGIN '+key+'\n'+table+'\n% LABS_TABLE_END '+key for key,table in job.get('tables',{}).items())
        table_policy=('\nFor every FULL LaTeX response, include these exact complete canonical blocks once each, on separate lines inside the document body. Preserve the supplied template preamble.\n'+canonical_blocks) if canonical_blocks else ''
        messages=[{'role':'system','content':str(config.get('system_instruction') or '')+'\n\n'+INTEGRITY_POLICY+table_policy}]
        messages.append({'role':'user','content':chunks if any(p['type']=='image_url' for p in chunks) else '\n\n'.join(p['text'] for p in chunks)})
        options={}
        if 'temperature' in config:options['temperature']=config['temperature']
        mime=config.get('response_mime_type');schema=config.get('response_schema')
        if mime not in (None,'text/plain','application/json'):raise ValueError('Unsupported response MIME type')
        if schema is not None:
            schema=schema.model_json_schema() if hasattr(schema,'model_json_schema') else schema
            if not isinstance(schema,dict):raise ValueError('Unsupported response schema')
            options['response_format']={'type':'json_schema','json_schema':{'name':'orchestra_response','strict':True,'schema':schema}}
        elif mime=='application/json':options['response_format']={'type':'json_object'}
        maximum=job.get('max_output_tokens',32768)
        requested=config.get('max_output_tokens',8192 if role=='orchestra_outline' else 16384 if role=='orchestra_literature' else maximum)
        if type(maximum) is not int or not 1<=maximum<=65536 or type(requested) is not int or requested<1:raise ValueError('Invalid output limit')
        payload={'role':role,'model':model_name,'messages':messages,'max_tokens':min(requested,maximum)}
        if options:payload['generation_options']=options
        parser=kwargs.get('result_parsing_func',parse_json)
        if kwargs.get('return_json',True) is False and 'result_parsing_func' not in kwargs:parser=lambda s:s
        for attempt in range(2):
            response=client.exchange('model',payload);raw=response['text']
            try:
                parsed=parser(raw)
                if isinstance(parsed,str) and role in ('orchestra_writer','orchestra_reflection'):
                    both=json.loads(parsed) if parser is parse_both else None
                    tex=both['latex'] if both else parsed
                    if job.get('tables'):
                        tex=compilable_canonical_tables(tex,job['tables'])
                        if '\\end{document}' not in tex:raise ValueError('Full LaTeX document was truncated')
                    if re.search(r'\b[A-Z]+\\?_PENDING\b',tex):raise ValueError('Unfilled title/section placeholder')
                    if '\\begin{abstract}' not in tex:raise ValueError('Full manuscript requires the abstract environment')
                    validate_graphics(tex,job.get('files',{}))
                    parsed=json.dumps({**both,'latex':tex}) if both else tex
                return {'raw_response':raw,'parsed_response':parsed}
            except (ValueError,KeyError,TypeError) as exc:
                if attempt:raise
                payload={**payload,'messages':messages+[{'role':'assistant','content':raw},
                    {'role':'user','content':'The response failed structural validation: '+str(exc)[:500]+'. Return the complete corrected response in the originally requested format. Preserve canonical blocks exactly. Do not alter supplied measurements.'}]}
    def text(prompt,model_name,**kwargs):return contents([prompt],model_name,**kwargs)
    def images(prompt,images,model_name,**kwargs):
        values=[prompt]
        for name in images:
            path=contained(work,name)
            if path.stat().st_size>2*1024*1024:raise ValueError('Image limit exceeded')
            values.append({'data':path.read_bytes(),'mime_type':'image/png' if path.suffix.lower()=='.png' else 'image/jpeg'})
        return contents(values,model_name,**kwargs)
    return {'contents':contents,'text':text,'images':images,'local':local}

def install_adapters(client,job,upstream_root):
    """Install stubs before any agent import; no stock SDK module executes."""
    manifest=verify_upstream(upstream_root);work=Path(job['work_root']);work.mkdir(parents=True,exist_ok=True)
    shims=model_shims(client,job,work);tables=job['tables'];completed=set();audit={'peer_reviews':0,'format_reviews':0}
    def module(name,attrs):
        m=types.ModuleType(name);m.__dict__.update(attrs);sys.modules[name]=m;return m
    def deny(*a,**k):raise ValueError('Direct SDK/network/generated plotting capability unavailable')
    # A small shape-compatible replacement, not google.genai. Native SDK clients
    # and grounded-search tools are intentionally unavailable.
    class Part:
        @staticmethod
        def from_text(*,text):return text
        @staticmethod
        def from_bytes(*,data,mime_type):return {'data':data,'mime_type':mime_type}
    class Tool:
        def __init__(self,**kw):self.unavailable=True
    typed=module('google.genai.types',{'Part':Part,'Tool':Tool,'GoogleSearch':Tool})
    google=module('google',{'__path__':[]});genai=module('google.genai',{'types':typed,'Client':deny});google.genai=genai
    gem={'call_gemini_with_contents':shims['contents'],'call_gemini_with_text_prompt':shims['text'],'call_gemini_with_images':shims['images'],
         'parse_gemini_json_results':parse_json,'parse_gemini_latex_results':parse_latex,'parse_gemini_json_latex_response':parse_both,'get_genai_client':deny}
    module('utils.gemini_utils',gem)
    module('utils.openai_utils',{'call_openai_models_with_text_prompt':deny,'call_openai_models_with_content':deny,'get_openai_client':deny})
    module('utils.llm_backend_utils',{'call_llm_with_text_prompt':shims['text'],'call_llm_with_images':shims['images'],'call_llm_with_pdf':deny})
    def source(title,*args,**kwargs):
        sources=client.exchange('sources',{'query':title})
        if not sources:return None
        s=sources[0]
        text=s.get('abstract')
        if not text and s.get('extended'):
            # Upstream calls its compatibility text slot "abstract". Explicitly
            # label the original scope; never claim an excerpt is an abstract.
            text='[SUPPLIED FULL-TEXT EXCERPT; not an abstract; scope: '+str(s.get('scope') or s.get('snapshot_scope') or 'bounded excerpt')+']\n'+s['extended']
        return {**s,'abstract':text or '', 'venue':s.get('venue') or 'Venue not supplied',
                'authors':[a if isinstance(a,dict) else {'name':a} for a in s.get('authors',[])],'publicationDate':s.get('publicationDate'),'year':s.get('year')}
    module('utils.scholar_utils',{'s2_title_search':source})
    def load_paper(pdf_path,num_pages=None,min_size=100):
        import fitz
        path=contained(work,pdf_path)
        with fitz.open(path) as doc:
            if len(doc)>64:raise ValueError('PDF page limit')
            text='\n'.join(page.get_text() for page in doc)
        if len(text.encode())>MAX_TEXT:raise ValueError('PDF extracted text limit')
        return text
    def render(pdf_path,output_dir,scale=2.0):
        import fitz
        path=contained(work,pdf_path);out=contained(work,output_dir);out.mkdir(parents=True,exist_ok=True);names=[]
        with fitz.open(path) as doc:
            if len(doc)>64:raise ValueError('PDF page limit')
            for i,page in enumerate(doc):
                if page.rect.width*page.rect.height>16000000:raise ValueError('PDF pixel limit')
                name=out/f'page-{i+1}.png';page.get_pixmap(matrix=fitz.Matrix(1,1),alpha=False).save(name);names.append(str(name))
        return names
    def compile_latex(cwd,pdf_file,texfile_name='template',timeout=30):
        from compile_tools import run_command
        cwd=contained(work,cwd);target=contained(work,pdf_file);tex=contained(work,cwd/(texfile_name+'.tex'))
        tex.write_text(compilable_canonical_tables(tex.read_text(encoding='utf8'),tables),encoding='utf8')
        old=cwd/(texfile_name+'.pdf')
        if old.exists():old.unlink()
        log=bytearray();deadline=min(job['deadline'],time.monotonic()+min(timeout,90))
        args=['pdflatex','-no-shell-escape','-halt-on-error','-interaction=nonstopmode','-file-line-error',texfile_name+'.tex']
        rc=run_command(args,cwd,deadline,log)
        aux=cwd/(texfile_name+'.aux')
        if rc==0 and aux.is_file() and '\\bibdata{' in aux.read_text(errors='replace'):rc=run_command(['bibtex',texfile_name],cwd,deadline,log)
        for _ in range(2):
            if rc==0:rc=run_command(args,cwd,deadline,log)
        logfile=cwd/(texfile_name+'.compile.log');logfile.write_bytes(log)
        final_log=cwd/(texfile_name+'.log')
        text=final_log.read_text(errors='replace') if final_log.is_file() else 'LaTeX Error: final pass log missing'
        if rc or not old.is_file() or re.search(r'Citation[^\n]*undefined|Undefined control sequence|LaTeX Error|Missing character|undefined references',text,re.I):
            if old.exists():old.unlink()
            raise ValueError('Fresh isolated compile/citations failed')
        if target!=old:shutil.copyfile(old,target)
        completed.add('compile');return True
    module('utils.pdf_utils',{'compile_latex':compile_latex,'load_paper':load_paper,'pdf_to_grid_images':render})
    sys.path.insert(0,str(upstream_root))
    # Override only the declared policy in memory, before importing the agent.
    # Vendored bytes and upstream hashes remain independently verifiable.
    prompts=importlib.import_module('methods.prompts.content_refinement_agent')
    prompts.content_refinement_agent_system_prompt=adapted_refinement_prompt(prompts.content_refinement_agent_system_prompt)
    agents = [
        (importlib.import_module('methods.agents.outline_agent'), 'OutlineAgent', 'orchestra_outline', 'outline'),
        (importlib.import_module('methods.agents.literature_review_agent'), 'HybridLiteratureAgent', 'orchestra_literature', 'literature'),
        (importlib.import_module('methods.agents.section_writing_agent'), 'SectionWritingAgent', 'orchestra_writer', 'sections'),
        (importlib.import_module('methods.agents.content_refinement_agent'), 'ContentRefinementAgent', 'orchestra_reflection', 'reflection'),
    ]
    for mod,cls_name,role,stage in agents:
        cls=getattr(mod,cls_name);original=cls.run
        def wrap(self,*args,_fn=original,_role=role,_stage=stage,**kwargs):
            shims['local'].role=_role
            value=_fn(self,*args,**kwargs)
            if _stage=='outline':
                path=contained(work,kwargs.get('output_filepath',args[4] if len(args)>4 else ''))
                plan=json.loads(path.read_text(encoding='utf8'))
                plan['plotting_plan']=[]  # this declared variant has no PlottingAgent
                path.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
            if _stage=='sections':
                path=contained(work,kwargs.get('output_path',args[0] if args else ''))
                path.write_text(compilable_canonical_tables(path.read_text(encoding='utf8'),tables),encoding='utf8')
            completed.add(_stage);return value
        cls.run=wrap
        if stage=='literature':
            # Upstream hard-codes a paid grounded model here; replace the whole
            # discovery boundary, preserving the remaining literature algorithm.
            def discover(self,task,outline,cutoff_date):
                return [{'title':s['title'],'year':s.get('year') or 0,'reason':'Frozen host source '+s['id']} for s in client.exchange('sources',{}) if source_before_cutoff(s,cutoff_date)]
            cls._discover_candidates=discover
            # Thread-pool calls need an explicit role, not parent thread-local state.
            mod.call_gemini_with_contents=lambda *a,**k: _literature_call(shims,*a,**k)
        if stage=='reflection':
            for method,key in [('_get_peer_review','peer_reviews'),('_get_formatting_review','format_reviews')]:
                fn=getattr(cls,method)
                def audited(self,*a,_fn=fn,_key=key,**k):
                    value=_fn(self,*a,**k)
                    result=value[0] if isinstance(value,tuple) else value
                    if not isinstance(result,dict) or result.get('Error') or (_key=='peer_reviews' and 'Overall' not in result):raise ValueError('Incomplete upstream reflection audit')
                    audit[_key]+=1;return value
                setattr(cls,method,audited)
    return {'manifest':manifest,'completed':completed,'audit':audit,'compile':compile_latex,'shims':shims}

def _literature_call(shims,*args,**kwargs):
    shims['local'].role='orchestra_literature'
    return shims['contents'](*args,**kwargs)

def validate_completion(success,root,completed):
    if success is not True or not {'outline','literature','sections','reflection','compile'}<=set(completed):raise ValueError('False or incomplete upstream success')
    for name in ('final_paper.pdf','content_refinement_workdir/final_refined_paper.tex'):
        if not contained(root,Path(root)/name).is_file():raise ValueError('Fresh upstream result missing')

def run_upstream(job,upstream_root,output,client):
    root=Path(job['work_root']);state=install_adapters(client,job,upstream_root)
    writer=importlib.import_module('methods.paper_writer')
    with contextlib.redirect_stdout(sys.stderr):
        success=writer.write_single_paper(str(root),str(root/'template'),idea_filename='idea_sparse.md',experimental_log_filename='experimental_log.md',writer_model_name=job['models']['writer'],reflection_model_name=job['models']['reflection'],research_cutoff=normalized_cutoff(job['research_cutoff']))
    validate_completion(success,root,state['completed'])
    if not all(state['audit'].values()):raise ValueError('Required reflection/format audit unavailable')
    tex=root/'content_refinement_workdir/final_refined_paper.tex'
    # The upstream may copy a prior PDF after selecting current_tex. Recompile
    # the exact retained final source, never certify that stale copy.
    state['compile'](str(tex.parent),str(tex.with_suffix('.pdf')),'final_refined_paper',90)
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    for source,name in [(tex,'main.tex'),(tex.with_suffix('.pdf'),'main.pdf'),(tex.parent/'references.bib','references.bib'),(tex.parent/'final_refined_paper.compile.log','compile.log')]:
        shutil.copyfile(contained(root,source),output/name)
    for style in (root/'template').iterdir():
        if style.suffix in ('.sty','.bst'):shutil.copyfile(contained(root,style),output/style.name)
    figures=tex.parent/'figures'
    if figures.is_dir():
        for figure in figures.iterdir():
            if re.fullmatch(r'[a-f0-9]{12}\.(?:png|jpe?g|pdf)',figure.name):
                (output/'figures').mkdir(exist_ok=True);shutil.copyfile(contained(root,figure),output/'figures'/figure.name)
    citation=root/'literature_agent_output/citation_map.json'
    shutil.copyfile(citation,output/'citation_map.json')
    sources=json.loads((root/'sources.json').read_text(encoding='utf8'))
    mapping=json.loads(citation.read_text(encoding='utf8'));titles={s['title'].strip().casefold():s['id'] for s in sources}
    if any(v.get('title','').strip().casefold() not in titles for v in mapping.values()):raise ValueError('Citation identity outside frozen source registry')
    (output/'source_map.json').write_text(json.dumps({k:titles[v['title'].strip().casefold()] for k,v in mapping.items()}),encoding='utf8')
    return {'schema':1,'success':True,'completed_stages':sorted(state['completed']),'audit':state['audit'],'upstream_pin':PIN,
            'adaptation_version':ADAPTATION_VERSION,'research_cutoff':job['research_cutoff']}
