"""Bounded, format-honest review records and conservative engine matching."""
from __future__ import annotations
import json
from pathlib import Path
import re
from .research_project import sha,unlinked,read_record,canonical

def _read(path,limit):
    path=Path(path).absolute();unlinked(path.parent,path.name)
    if path.stat().st_size>limit:raise ValueError('Review document exceeds size limit')
    return path.read_bytes()

def _stop(should_stop):
    if should_stop and should_stop():raise InterruptedError('Saved document comparison stopped; partial files retained')

def extract_pdf_review(path,*,should_stop=None, page_break="\n\n"):
    import fitz
    data=_read(path,32*1024*1024);paragraphs=[];texts=[];size=0
    with fitz.open(stream=data,filetype='pdf') as doc:
        if doc.is_encrypted or not 1<=len(doc)<=64:raise ValueError('Unsupported PDF encryption/page count')
        count=len(doc)
        for i,page in enumerate(doc):
            _stop(should_stop)
            if page.rect.width*page.rect.height*4>16000000:raise ValueError('PDF rendered page would exceed pixel budget')
            text=page.get_text('text');size+=len(text.encode())
            if size>2*1024*1024:raise ValueError('PDF review text exceeds 2 MiB')
            texts.append(text.replace('\f', ' ') if page_break == '\f' else text)
            for j,part in enumerate(re.split(r'\n\s*\n',text)):
                if not part.strip():continue
                paragraphs.append({'id':f'page-{i+1}-paragraph-{j+1}','page':i+1,'paragraph':j+1,'text':part.strip(),'sha256':sha(part.strip().encode())})
    text=page_break.join(texts)
    record={'schema':1,'format':'pdf','document_sha256':sha(data),'text':text,'text_sha256':sha(text.encode()),'pages':count,'paragraphs':paragraphs,
            'extractor':{'name':'PyMuPDF','version':fitz.VersionBind,'policy':'text-v1'},
            'coverage':{'text':'extracted' if text.strip() else 'empty','visuals':'unassessed','reading_order':'not_independently_established'}}
    record['sha256']=sha(record);return record

def local_pdf_text(path):
    """Read a PDF into page-separated text without guessing OCR or a reading order."""
    try:
        record = extract_pdf_review(path, page_break="\f")
    except (RuntimeError, ImportError, OSError) as exc:
        raise ValueError("Cannot read this PDF. Choose an unlocked PDF with a text layer.") from exc
    text = record["text"].replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise ValueError("This PDF has no readable text. OCR is not available.")
    if len(text.encode()) > 2 * 1024 * 1024:
        raise ValueError("PDF review text exceeds 2 MiB.")
    return text, record["document_sha256"]


def doi_metadata(doi, title=""):
    """A local identifier is bibliography metadata, never a retrieved manuscript."""
    value = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", doi.strip(), flags=re.I).lower()
    if len(value) > 512 or not re.fullmatch(r"10\.[0-9]{4,9}/[-._;()/:a-z0-9]+", value):
        raise ValueError("Enter one DOI, such as 10.1234/example.")
    name = " ".join(title.split())
    if len(name) > 500:
        raise ValueError("The title must be 500 characters or less.")
    return canonical({"id": value, "doi": value, "title": name, "url": "https://doi.org/" + value})


def extract_tex_review(path):
    data=_read(path,2*1024*1024);text=data.decode('utf8');macros=re.findall(r'\\(?:newcommand|renewcommand|def|input|include|csname)\b',text)
    record={'schema':1,'format':'latex','document_sha256':sha(data),'text':text,'text_sha256':sha(data),
        'extractor':{'name':'literal-tex-lines','version':'1'},'paragraphs':[{'id':f'line-{i+1}','line':i+1,'text':line} for i,line in enumerate(text.splitlines())],
        'coverage':{'compiled':False,'unsupported_macros':sorted(set(macros)),'visuals':'unassessed','semantic_expansion':'unassessed'}}
    record['sha256']=sha(record);return record

def verify_engine_match(left,right):
    from .research_resources import resource_match
    fields=('materials','sources','venue','models','settings','review','resources','host','representation','extractor','compilation')
    mismatch=[]
    def known(v):
        if v is None or v=='' or v=={} or v==[]:return False
        if isinstance(v,dict):return all(known(x) for x in v.values())
        if isinstance(v,list):return all(known(x) for x in v)
        return True
    a=left.get('comparison_conditions',{});b=right.get('comparison_conditions',{})
    for f in fields:
        if f not in a or f not in b or not known(a[f]) or not known(b[f]) or a[f]!=b[f]:mismatch.append(f)
    if {left.get('engine'),right.get('engine')}!={'labs','paper_orchestra_adapted'}:mismatch.append('engine_treatment')
    if any(x.get('execution_status')!='complete' for x in (left,right)):mismatch.append('execution')
    if a.get('representation')!='pdf' or a.get('compilation')!='fresh_verified':mismatch.append('review_representation')
    return {'schema':1,'profile':'matched_engine_study','matched_engine_study_verified':not mismatch,'controlled_ablation_verified':False,
            'mismatch_codes':sorted(set(mismatch)),**resource_match(left.get('production_usage',{}),right.get('production_usage',{})),
            'coverage_limitations':['Extracted-text review does not assess diagrams or establish scientific validity.']}

def compare_engine_runs(left,right,output,*,should_stop=None):
    from .workspace import atomic_write
    roots=[Path(left).absolute(),Path(right).absolute()];loaded=[];blobs=[]
    output=Path(output).absolute();unlinked(output.parent,output.name)
    if output.exists():raise ValueError('Fresh comparison output required; preserve human decisions')
    for root in roots:
        _stop(should_stop)
        result=json.loads(read_record(unlinked(root,'engine_result.json')))
        if result.get('schema')!=1 or result.get('engine') not in ('labs','paper_orchestra_adapted'):raise ValueError('Invalid engine result')
        document=result.get('document') or {};source=_read(unlinked(root,document.get('path','missing')),2*1024*1024)
        if sha(source)!=document.get('sha256'):raise ValueError('Engine document identity changed')
        pdf_binding=result.get('review_pdf')
        if not isinstance(pdf_binding,dict):raise ValueError('Fresh validated PDF required for matched engine review')
        pdf_path=unlinked(root,pdf_binding['path']);review=extract_pdf_review(pdf_path,should_stop=should_stop)
        if review['document_sha256']!=pdf_binding['sha256']:raise ValueError('Engine review PDF changed')
        if pdf_binding.get('validation')!='fresh_verified':raise ValueError('Missing fresh compilation binding')
        # Actual extractor identity replaces any unverified claimed extractor.
        current={**result,'comparison_conditions':{**result.get('comparison_conditions',{}),'extractor':review['extractor'],'representation':'pdf'}}
        loaded.append(current);blobs.append((source,document['format'],_read(pdf_path,32*1024*1024),review))
    result=verify_engine_match(*loaded)
    # Counterbalance the single paired packet without exposing the assignment.
    if int(sha([entry['document']['sha256'] for entry in loaded])[0],16)%2:
        loaded.reverse();blobs.reverse();roots.reverse()
    output.mkdir(parents=True);private=output/'private';private.mkdir();(private/'originals').mkdir()
    for label,(source,kind,pdf,review),entry in zip(('A','B'),blobs,loaded):
        _stop(should_stop)
        folder=output/'review';folder.mkdir(exist_ok=True)
        atomic_write(private/'originals'/(label+('.tex' if kind=='latex' else '.md')),source)
        for name,data in [(label+'.pdf',pdf),(label+'.review.txt',review['text'].encode()),(label+'.review.json',canonical(review)),(label+'.sources.json',canonical(entry.get('source_map',[]))),(label+'.materials.json',canonical(entry.get('approved_materials',{})))]:atomic_write(folder/name,data)
    atomic_write(private/'mapping.json',canonical({'A':str(roots[0]),'B':str(roots[1])}))
    result.update(pairs=[{'id':'pair-1','status':'ready','decision':None}],representation='pdf',visuals='unassessed')
    _stop(should_stop)
    result['sha256']=sha(result);atomic_write(output/'comparison.json',canonical(result))
    packet={'schema':1,'pairs':[{'id':'pair-1','status':'ready','documents':{'A':blobs[0][3]['document_sha256'],'B':blobs[1][3]['document_sha256']}}],
        'files':{p.relative_to(output).as_posix():sha(p.read_bytes()) for p in sorted((output/'review').iterdir())}}
    packet['sha256']=sha(packet);atomic_write(output/'packet.json',canonical(packet));return result

def compare_source_runs(left,right,output,*,should_stop=None):
    """Explicit descriptive source review; literal TeX retains its audit gaps."""
    from .research_quality_data import read_quality
    from .workspace import atomic_write
    roots=[Path(left).absolute(),Path(right).absolute()];blobs=[]
    for root in roots:
        _stop(should_stop)
        state=read_quality(root);document=state.get('document')
        if not document:raise ValueError('A current saved manuscript is required for a paired source review')
        data=_read(unlinked(root,document['path']),2*1024*1024)
        if sha(data)!=document['sha256']:raise ValueError('Source document changed')
        papers=unlinked(root,'01_papers.json')
        sources=json.loads(_read(papers,2*1024*1024)) if papers.is_file() else []
        blobs.append((data,document['format'],sources))
    output=Path(output).absolute();unlinked(output.parent,output.name)
    if output.exists():raise ValueError('Fresh comparison directory required')
    if int(sha([sha(b[0]) for b in blobs])[0],16)%2:blobs.reverse();roots.reverse()
    (output/'review').mkdir(parents=True);(output/'private/originals').mkdir(parents=True)
    for label,(data,kind,sources) in zip(('A','B'),blobs):
        _stop(should_stop)
        atomic_write(output/'review'/(label+'.review.txt'),data)
        atomic_write(output/'review'/(label+'.review.json'),canonical({'schema':1,'format':kind,'document_sha256':sha(data),'coverage':{'visuals':'unassessed','semantic_expansion':'unassessed' if kind=='latex' else 'literal_markdown'}}))
        atomic_write(output/'review'/(label+'.sources.json'),canonical(sources))
        atomic_write(output/'private/originals'/(label+('.tex' if kind=='latex' else '.md')),data)
    atomic_write(output/'private/mapping.json',canonical(dict(zip(('A','B'),map(str,roots)))))
    packet={'schema':1,'pairs':[{'id':'pair-1','status':'ready','documents':dict(zip(('A','B'),[sha(b[0]) for b in blobs]))}],
        'files':{p.relative_to(output).as_posix():sha(p.read_bytes()) for p in (output/'review').iterdir()},
        'scope':'Descriptive literal source review; formats/visuals differ and content may reveal engine identity.'}
    _stop(should_stop)
    packet['sha256']=sha(packet);atomic_write(output/'packet.json',canonical(packet))
    result={'schema':1,'profile':'descriptive','representation':'literal_source_text','controlled_ablation_verified':False,'matched_engine_study_verified':False,
        'mismatch_codes':['unmatched_source_representation','unverified_production_conditions'],'actual_token_matched':False,'pairs':[{'id':'pair-1','status':'ready','decision':None}]}
    result['sha256']=sha(result);atomic_write(output/'comparison.json',canonical(result));return result
