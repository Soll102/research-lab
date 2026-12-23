"""Built-in descriptive plot recipes; no supplied Python or inferred uncertainty."""
from __future__ import annotations

import io
import json
import math
from pathlib import Path

from . import research_results as R, workspace as WS
from .config import APP_DISPLAY_NAME
from .research_project import sha,unlinked,read_bytes

VERSION=1
X_UNITS={'seed':'seed','batch_size':'count','context_length':'tokens'}


def _plot_data(registry,approval,recipe):
    R.verify_approval(registry,approval,approval['inventory_sha256'])
    allowed={'kind','observation_ids','x_label','x_unit','y_label','y_unit','x_field','comparison'}
    if not isinstance(recipe,dict) or set(recipe)-allowed or recipe.get('kind') not in ('bar','line'):
        raise ValueError('Unsupported plot recipe; expressions, filters and error bars are not allowed')
    ids=recipe.get('observation_ids')
    if not isinstance(ids,list) or not ids or len(ids)>60 or len(set(ids))!=len(ids):
        raise ValueError('Select 1–60 unique observations explicitly')
    if set(ids)-set(approval['selected_ids']):raise ValueError('Plot contains unapproved observation IDs')
    rows=R.selected_rows(registry,ids)
    for name in ('x_label','x_unit','y_label','y_unit'):
        if not isinstance(recipe.get(name),str) or not recipe[name].strip() or len(recipe[name])>160:
            raise ValueError('Explicit bounded axis labels and units are required')
    if any(r['value'] is None or r['trial_status']!='succeeded' for r in rows):
        raise ValueError('A failed/excluded/null trial cannot be plotted as a measured numeric result')
    if any(not r.get('unit') or r['unit']!=recipe['y_unit'] for r in rows):raise ValueError('Mixed or incompatible units')
    if len({r['metric'] for r in rows})!=1:raise ValueError('Mixed metrics are not a comparable series')
    comparison=recipe.get('comparison',False)
    if type(comparison) is not bool:raise ValueError('Explicit comparison flag required')
    if comparison:
        # A shared unknown does not establish matched conditions.
        keys=[key for key in R.CONDITIONS if key not in ('seed',recipe.get('x_field'))]
        conditions=[tuple(r['conditions'][k] for k in keys) for r in rows]
        if len(set(conditions))!=1 or any(x is None for x in conditions[0]):
            raise ValueError('Declared comparison has unknown or incompatible collection conditions')
        if len({(r['dataset'],r['split']) for r in rows})!=1:raise ValueError('Different evaluation datasets/splits')
    values=[r['value'] for r in rows]
    if recipe['kind']=='line':
        field=recipe.get('x_field')
        if field not in X_UNITS or recipe['x_unit']!=X_UNITS[field]:raise ValueError('Line x axis must bind a known condition and unit')
        if any(r['conditions'][field] is None for r in rows):raise ValueError('Missing bound line x coordinate')
        x=[str(r['conditions'][field]) for r in rows]
        if len(set(x))!=len(x):raise ValueError('Repeated x values require an explicit statistical model, not implicit averaging')
        if [R.decimal_value(v) for v in x]!=sorted(R.decimal_value(v) for v in x):raise ValueError('Line observations must be explicitly ordered by x')
    else:
        if len(ids)>20:raise ValueError('Bar plots support at most 20 readable categories; select a smaller explicit view')
        if recipe['x_unit']!='category' or 'x_field' in recipe:raise ValueError('Bar x axis uses explicit observation categories')
        x=ids
    numbers=[float(R.decimal_value(v)) for v in values+(x if recipe['kind']=='line' else [])]
    if any(not math.isfinite(v) for v in numbers):raise ValueError('Plot magnitude exceeds finite rendering precision')
    return rows,x,values


def render_plot(registry:dict,approval:dict,recipe:dict,output:Path)->dict:
    rows,x,values=_plot_data(registry,approval,recipe)
    output=Path(output).absolute()
    if output.suffix.lower()!='.png':raise ValueError('Built-in plots output PNG only')
    path=unlinked(output.parent,output.name)
    sidecar=unlinked(output.parent,output.name+'.json')
    if path.exists() or sidecar.exists():raise ValueError('Choose a fresh plot path; prior figures are immutable')
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    import matplotlib
    figure=Figure(figsize=(max(6,min(12,len(rows)*0.65)),5.4),dpi=160)
    FigureCanvasAgg(figure)
    figure.subplots_adjust(left=0.14,right=0.98,top=0.88,bottom=0.28)
    ax=figure.subplots()
    ax.set_axisbelow(True); ax.grid(axis='y',color='#e2e5e9',linewidth=0.7)
    ax.spines[['top','right']].set_visible(False)
    y=[float(R.decimal_value(v)) for v in values]
    if recipe['kind']=='bar':
        pos=list(range(len(x))); ax.bar(pos,y,color='#3576a8',width=0.65)
        import textwrap
        labels=['\n'.join(textwrap.wrap(label,16)) for label in x]
        ax.set_xticks(pos,labels,rotation=30 if len(x)>5 else 0,ha='right' if len(x)>5 else 'center')
        lo,hi=min([0]+y),max([0]+y); pad=max((hi-lo)*0.08,0.01)
        ax.set_ylim(lo-pad if lo<0 else 0,hi+pad)
    else:
        ax.plot([float(R.decimal_value(v)) for v in x],y,color='#3576a8',marker='o',linewidth=1.8)
    ax.set_xlabel(recipe['x_label']+' ('+recipe['x_unit']+')',fontsize=11)
    ax.set_ylabel(recipe['y_label']+' ('+recipe['y_unit']+')',fontsize=11)
    ax.tick_params(labelsize=10)
    figure.suptitle('Descriptive supplied observations',fontsize=12)
    figure.text(0.02,0.025,'User reported; collection validity and repetition independence unverified.',fontsize=8,color='#555555')
    stream=io.BytesIO(); figure.savefig(stream,format='png',metadata={'Software':f'{APP_DISPLAY_NAME} fixed plot recipe 1'})
    data=stream.getvalue(); figure.clear()
    record={'schema':1,'recipe_version':VERSION,'renderer':{'name':'matplotlib','version':matplotlib.__version__},
        'path':output.name,'sha256':sha(data),'bytes':len(data),'registry_sha256':registry['sha256'],
        'approval_sha256':approval['sha256'],'recipe':json.loads(json.dumps(recipe)),
        'observation_hashes':{r['id']:sha(r) for r in rows},'x_values':x,'y_values':values,
        'filters':'explicit selected observation IDs only','rounding':'Full-precision decimal backing; float plotting coordinates.',
        'uncertainty':'none; error bars not inferred','lineage_status':'verified_render',
        'collection_validity':'not_independently_established','sharing':'local_only_by_default'}
    record['record_sha256']=sha(record)
    output.parent.mkdir(parents=True,exist_ok=True)
    WS.atomic_write(path,data)
    WS.atomic_write(sidecar,json.dumps(record,ensure_ascii=False,indent=2).encode('utf8'))
    return record


def validate_figure(record:dict,registry:dict,base:Path)->dict:
    if not isinstance(record,dict) or record.get('record_sha256')!=sha({k:v for k,v in record.items() if k!='record_sha256'}):
        raise ValueError('Changed figure lineage record')
    R.verify_registry(registry)
    if record.get('lineage_status')!='verified_render':
        return {'valid':False,'lineage_status':record.get('lineage_status'),'reason':'Supplied figure has no established data lineage'}
    if record.get('registry_sha256')!=registry['sha256']:raise ValueError('Figure registry identity changed')
    bank={r['id']:r for r in registry['observations']}
    if any(sid not in bank or sha(bank[sid])!=h for sid,h in record['observation_hashes'].items()):
        raise ValueError('Figure observation lineage changed')
    ids=record.get('recipe',{}).get('observation_ids',[])
    if not ids or set(ids)!=set(record['observation_hashes']):
        raise ValueError('Figure recipe selection differs from observation lineage')
    expected_x=ids if record['recipe']['kind']=='bar' else [str(bank[sid]['conditions'][record['recipe']['x_field']]) for sid in ids]
    if record.get('x_values')!=expected_x or record.get('y_values')!=[bank[sid]['value'] for sid in ids]:
        raise ValueError('Figure backing coordinates differ from observations')
    path=unlinked(base,record['path']); data=read_bytes(path)
    if sha(data)!=record['sha256'] or len(data)!=record['bytes']:raise ValueError('Figure output hash changed')
    sidecar=unlinked(base,record['path']+'.json')
    if json.loads(read_bytes(sidecar))!=record:raise ValueError('Figure sidecar changed')
    return {'valid':True,'lineage_status':'verified_render','collection_validity':'not_independently_established'}


def register_supplied_figure(material:dict,inventory:dict)->dict:
    if material.get('role')!='figure':raise ValueError('Explicit figure material required')
    match=next((m for m in inventory['materials'] if m['id']==material['id']),None)
    if match is None:raise ValueError('Figure not present in frozen inventory')
    record={'schema':1,'id':material['id'],'path':match['snapshot'],'sha256':match['sha256'],
            'lineage_status':'unverified_supplied','origin':'user_reported',
            'observation_hashes':{},'sharing':'local_only_by_default'}
    record['record_sha256']=sha(record);return record
