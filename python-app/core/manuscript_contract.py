"""Explicit scientific support and canonical asset contracts, not novelty proof."""
from __future__ import annotations

import copy
import json
import re

from . import research_results as R
from .research_project import identifier,sha
from .venue_profiles import profile_sha256

TABLE_PLACEHOLDER=re.compile(r'(?m)^<!-- labs-table:([a-z0-9-]+) -->[ \t]*$')
TABLE_BLOCK=re.compile(r'(?m)^<!-- labs-table:([a-z0-9-]+):start sha256:[a-f0-9]{64} -->\n[\s\S]*?^<!-- labs-table:\1:end -->[ \t]*$')
NUMBER=re.compile(r'(?<![\w.])[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?(?![\w.])')


def _ids(value,label):
    if not isinstance(value,list) or any(not isinstance(x,str) for x in value) or len(set(value))!=len(value):
        raise ValueError('Invalid '+label+' IDs')
    return value


def validate_contributions(entries:list[dict],source_ids:set[str],observation_ids:set[str])->dict:
    if not isinstance(entries,list) or len(entries)>100:raise ValueError('Invalid contribution list')
    normalized=[]; seen=set()
    for entry in entries:
        if not isinstance(entry,dict) or set(entry)-{'id','type','statement','source_ids','observation_ids','limitations'}:
            raise ValueError('Invalid contribution fields')
        sid=identifier(entry.get('id'),'Contribution ID')
        if sid in seen:raise ValueError('Duplicate contribution ID')
        seen.add(sid)
        kind=entry.get('type')
        if kind not in ('published_synthesis','empirical','hypothesis'):raise ValueError('Unknown contribution type')
        if not isinstance(entry.get('statement'),str) or not entry['statement'].strip():raise ValueError('Contribution statement required')
        sources=_ids(entry.get('source_ids',[]),'source'); obs=_ids(entry.get('observation_ids',[]),'observation')
        if set(sources)-source_ids or set(obs)-observation_ids:raise ValueError('Unbound contribution support ID')
        limits=entry.get('limitations')
        if not isinstance(limits,list) or not limits or any(not isinstance(x,str) or not x.strip() for x in limits):
            raise ValueError('Explicit contribution limitations required')
        if kind=='empirical' and not obs:raise ValueError('Empirical contribution requires approved observations')
        if kind=='published_synthesis' and not sources:raise ValueError('Published synthesis requires exact source IDs')
        normalized.append({**copy.deepcopy(entry),'source_ids':list(sources),'observation_ids':list(obs),
            'status':'proposed_hypothesis' if kind=='hypothesis' else 'support_bound',
            'novelty_established':False})
    result={'schema':1,'entries':normalized,'scope':'Support binding does not establish scientific validity or novelty.'}
    result['sha256']=sha(result); return result


def canonical_tables(registry:dict,approval:dict)->dict[str,str]:
    R.verify_approval(registry,approval,approval['inventory_sha256'])
    table=R.render_observations(registry,approval['selected_ids'])
    return {'results':table+'\n\nFull supplied decimal precision; no averaging, rounding or inferred error bars.\n\n'
            +'Supplied adverse trial scope (unselected numeric values excluded):\n'
            +json.dumps(approval['trial_context'],ensure_ascii=False,sort_keys=True)}


def bind_sections(outline:dict,contributions:dict,registry:dict,approval:dict,venue:dict)->dict:
    R.verify_approval(registry,approval,approval['inventory_sha256'])
    if contributions.get('sha256')!=sha({k:v for k,v in contributions.items() if k!='sha256'}):raise ValueError('Contribution contract changed')
    entries={c['id']:c for c in contributions['entries']}; tables=canonical_tables(registry,approval)
    selected=set(approval['selected_ids']); sections=[]; seen=set()
    figures=copy.deepcopy(outline.get('figures',{}))
    if not isinstance(figures,dict):raise ValueError('Invalid figure registry')
    for fid,figure in figures.items():
        identifier(fid,'Figure ID')
        if not isinstance(figure,dict) or figure.get('record_sha256')!=sha({k:v for k,v in figure.items() if k!='record_sha256'}):
            raise ValueError('Unbound figure lineage record')
        if figure.get('lineage_status')=='verified_render':
            if figure.get('registry_sha256')!=registry['sha256'] or set(figure.get('observation_hashes',{}))-selected:
                raise ValueError('Figure references unapproved measurements')
        elif figure.get('lineage_status')!='unverified_supplied':raise ValueError('Unknown figure lineage status')
    if not isinstance(outline.get('sections'),list):raise ValueError('Section plan required')
    for index,section in enumerate(outline['sections']):
        if not isinstance(section,dict) or not isinstance(section.get('title'),str):raise ValueError('Invalid section')
        sid=identifier(section.get('id',f'section-{index+1}'),'Section ID')
        if sid in seen:raise ValueError('Duplicate section ID')
        seen.add(sid)
        cids=_ids(section.get('contribution_ids',[]),'contribution')
        obs=_ids(section.get('observation_ids',[]),'observation')
        sources=_ids(section.get('source_ids',[]),'source')
        tids=_ids(section.get('table_ids',[]),'table'); fids=_ids(section.get('figure_ids',[]),'figure')
        known_sources=set(outline.get('source_ids',[])) | {x for c in entries.values() for x in c['source_ids']}
        if set(cids)-entries.keys() or set(obs)-selected or set(tids)-tables.keys() or set(sources)-known_sources:
            raise ValueError('Section references an unbound or unapproved support ID')
        if set(fids)-figures.keys():raise ValueError('Figure IDs require explicit validated figure records; no implicit figures')
        words=section.get('words',0)
        if type(words) is not int or words<0:raise ValueError('Invalid target space')
        sections.append({'id':sid,'title':section['title'],'contribution_ids':cids,'observation_ids':obs,
                         'source_ids':sources,'table_ids':tids,'figure_ids':fids,'target_words':words,
                         'scope':'Bound support; scientific validity remains subject to review.'})
    result={'schema':1,'registry_sha256':registry['sha256'],'approval_sha256':approval['sha256'],
            'venue_sha256':profile_sha256(venue),'contributions_sha256':contributions['sha256'],
            'selected_ids':list(approval['selected_ids']),'sections':sections,'tables':tables,'figures':figures,
            'abstract_order':'after_body','rounding':'full supplied decimal precision'}
    result['sha256']=sha(result); return result


def discussion_prose(section: str) -> str:
    """Retain interpretation, never model-written tables or earlier table bytes."""
    text = TABLE_BLOCK.sub("", section)
    text = TABLE_PLACEHOLDER.sub("", text)
    if "<!-- labs-table:" in text:
        raise ValueError("Malformed table marker in Results and Discussion")
    # Drop pipe tables with or without outer delimiters. Keep narrative on
    # either side, including explicit observation bindings for numeric checks.
    text = re.sub(r"(?im)<table\b[^>]*>[\s\S]*?</table\s*>", "", text)
    text = re.sub(r"(?m)^[^\n]*\|[^\n]*\n(?=[ \t|:-]*-{2,})[ \t|:-]+(?:\n[^\n]*\|[^\n]*)*", "", text)
    text = re.sub(r"(?m)^[ \t]*\|[^\n]*$", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def replace_bound_tables(document:str,tables:dict[str,str])->str:
    if not isinstance(document,str) or not isinstance(tables,dict):raise ValueError('Invalid table input')
    for sid,table in tables.items():
        identifier(sid,'Table ID')
        if not isinstance(table,str):raise ValueError('Invalid table content')
    seen=set()
    def block(sid):
        if sid not in tables or sid in seen:raise ValueError('Unknown or duplicate table binding')
        seen.add(sid)
        return '<!-- labs-table:'+sid+':start sha256:'+sha(tables[sid])+' -->\n'+tables[sid]+'\n<!-- labs-table:'+sid+':end -->'
    # Use opaque tokens so restored blocks cannot be mistaken for fresh placeholders.
    restored={}
    def restore(match):
        token='\x00BOUND_TABLE_'+str(len(restored))+'\x00'; restored[token]=block(match[1]); return token
    text=TABLE_BLOCK.sub(restore,document)
    text=TABLE_PLACEHOLDER.sub(lambda m:block(m[1]),text)
    # Any malformed/unknown leftover marker is an error, never an accepted table.
    if re.search(r'(?m)^<!-- labs-table:',TABLE_BLOCK.sub('',text)):
        raise ValueError('Malformed table marker')
    if set(tables)-seen:raise ValueError('Missing required table placeholder or bound table')
    for token,value in restored.items():text=text.replace(token,value)
    return text


_FIXED_METRIC = re.compile(
    r'\b(?:MSE|MAE|RMSE|R2|R\^2|mean squared error|mean absolute error|'
    r'root mean squared error|coefficient of determination|accuracy|loss)\b|R²', re.I)
_FIXED_ALIASES = {'mean squared error': 'mse', 'mean absolute error': 'mae',
                  'coefficient of determination': 'r2', 'r²': 'r2', 'r^2': 'r2'}
_FIXED_SUBJECT = {'baseline': 'Train-mean baseline', 'train-mean': 'Train-mean baseline',
                  'ordinary least squares': 'One-feature ordinary least squares',
                  'ols': 'One-feature ordinary least squares'}


def _fixed_prose(paragraph, clean, fixed, in_results, add):
    # Keep result prose auditable. Recommend the exact canonical table when a
    # comparison would need unsupported arithmetic or a complex paraphrase.
    metrics = {_FIXED_ALIASES.get(m[0].casefold(), m[0].casefold())
               for m in _FIXED_METRIC.finditer(clean)}
    prepared = _FIXED_METRIC.sub('metric', clean)
    for unit in sorted({str(r.get('unit') or '') for r in fixed.values()}, key=len, reverse=True):
        if unit:
            prepared = re.sub(r'(?<![\w])' + re.escape(unit) + r'(?![\w])', 'unit', prepared, flags=re.I)
    numbers = NUMBER.findall(prepared)
    ids = re.findall(r'\[observation:([a-z0-9-]+)\]', paragraph)
    chosen = [fixed[i] for i in ids if i in fixed]
    if not (chosen or (numbers and (in_results or metrics))):
        return None
    values = {r['value'] for r in chosen if r['value'] is not None and r['trial_status'] == 'succeeded'}
    if not chosen or len(chosen) != 1 or len(ids) != 1 or len(numbers) != 1 or set(numbers) != values:
        add('unresolved_fixed_experiment_value', paragraph)
        return False
    row = chosen[0]
    expected_metric = _FIXED_ALIASES.get(row['metric'].casefold(), row['metric'].casefold())
    if metrics != {expected_metric}:
        add('fixed_experiment_metric_mismatch', paragraph)
        return False
    unit = row['unit']
    unit_present = bool(re.search(r'(?<![\w])' + re.escape(unit) + r'(?![\w^])', clean, re.I))
    if (unit == 'dimensionless' and re.search(r'[%]|percent', clean, re.I)) or (
            unit != 'dimensionless' and not unit_present):
        add('fixed_experiment_unit_mismatch', paragraph)
        return False
    subjects = {name for token, name in _FIXED_SUBJECT.items()
                if re.search(r'\b' + re.escape(token) + r'\b', clean, re.I)}
    if subjects != {row['method']}:
        add('fixed_experiment_method_mismatch', paragraph)
        return False
    return True


def _measurement_spans(text: str):
    """An observation may cite only the preceding claim, even within a paragraph."""
    for paragraph in text.split('\n\n'):
        if '[observation:' not in paragraph:
            yield paragraph
            continue
        # Keep a group of adjacent markers together for joint comparisons.
        # Separating prose after a marker prevents a second measurement from
        # satisfying an earlier, incorrect citation (and vice versa).
        for sentence in re.split(r'(?<=[.!?;])\s+(?=[A-Za-z0-9(])', paragraph):
            if R.is_difference(sentence):
                yield sentence
                continue
            start = 0
            for group in re.finditer(r'\[observation:[a-z0-9-]+\](?:[ \t]*\[observation:[a-z0-9-]+\])*', sentence):
                yield sentence[start:group.end()]
                start = group.end()
            if start < len(sentence):
                yield sentence[start:]


_NUMBERED_LABEL = re.compile(r"(?<![\w.-])[a-z][a-z0-9-]*-[0-9]+(?![\w-]|\.\d)")


def _mask_cited_labels(text, ids, bank):
    """Keep offsets intact so the unit check still reads the original text."""
    labels = {bank[sid][key] for sid in ids if sid in bank for key in ("id", "run_id", "experiment_id")}
    return _NUMBERED_LABEL.sub(lambda m: "x" * len(m[0]) if m[0] in labels else m[0], text)


def _match_measurements(clean, ids, bank, add):
    """Match literal value/unit pairs once each, in the order of grouped markers."""
    remaining = list(NUMBER.finditer(_mask_cited_labels(clean, ids, bank)))
    previous = -1
    valid = True
    for sid in ids:
        row = bank.get(sid)
        if row is None:
            add("unapproved_observation", clean)
            valid = False
            continue
        # An unknown label still warrants review, but its suffix cannot prove a value.
        matches = [m for m in remaining if m.start() > previous and m[0] == row["value"]
                   and (m.start() == 0 or clean[m.start() - 1] != "-")]
        if not matches or row["trial_status"] != "succeeded":
            add("numeric_mismatch", clean)
            valid = False
            continue
        unit = row.get("unit")
        if unit:
            # Typeset quantities often use thin or non-breaking spaces.
            # Keep the unit on the same line and preserve the original offsets.
            suffix = re.compile(r"[ \t\u00a0\u2009\u202f]*" + re.escape(unit) + r"(?![\w/%^²³·])")
            matches = [m for m in matches if suffix.match(clean, m.end())]
            if not matches:
                add("unit_mismatch", clean)
                valid = False
                continue
        previous = matches[0].start()
        remaining.remove(matches[0])
    if remaining:
        add("unresolved_numeric_derivation", clean, "warning")
        valid = False
    return valid


_TRIAL_MARKER = re.compile(r'\[trial:(0|[1-9][0-9]{0,3})\](?![ \t]*\()', re.I | re.ASCII)


def check_numeric_bindings(document:str,registry:dict,contract:dict)->dict:
    R.verify_registry(registry)
    allowed=set(contract.get('selected_ids',[])); bank={r['id']:r for r in registry['observations'] if r['id'] in allowed}
    # Trial markers index approved groups, even when several observations share one group.
    trial_count = len({R.trial_group(row) for row in bank.values()})
    fixed={sid:r for sid,r in bank.items() if isinstance(r['binding']['location'].get('fixed_regression'),dict)}
    issues=[]; checked=0; detected=0
    def add(code,excerpt,severity='error'):
        issues.append({'code':code,'severity':severity,'excerpt':excerpt[:1000]})
    for match in TABLE_BLOCK.finditer(document):
        expected=contract.get('tables',{}).get(match[1])
        if expected is None or match.group()!=replace_bound_tables('<!-- labs-table:'+match[1]+' -->',{match[1]:expected}):
            add('canonical_table_drift',match.group())
        else:checked+=1
        detected+=1
    text=TABLE_BLOCK.sub('',document)
    for table in re.findall(r'(?m)^\|.*(?:\n\|.*)*',text):
        if NUMBER.search(table):add('unbound_numeric_table',table);detected+=1
    text=re.sub(r'(?m)^\|.*(?:\n\|.*)*','',text)
    for caption,path in re.findall(r'!\[([^\]]*)\]\(([^)]+)\)',text):
        figure=next((f for f in contract.get('figures',{}).values() if f.get('path')==path),None)
        if figure is None:add('unbound_figure',caption+' '+path)
        elif figure.get('lineage_status')!='verified_render':add('unverified_figure_lineage',caption,'warning')
        elif set(NUMBER.findall(caption))-set(figure.get('x_values',[]))-set(figure.get('y_values',[])):
            add('caption_numeric_mismatch',caption)
        detected+=1
    if fixed:
        text=re.sub(r'```[\s\S]*?```','',text)
        blocks=re.split(r'\n\s*\n|\n(?=#+\s)',text)
    else:
        text=re.sub(r'```[\s\S]*?```|(?m:^#+[^\n]*)','',text)
        blocks = _measurement_spans(text)
    # Track results headings before removing them. For fixed runs, do not
    # silently accept a new number anywhere in the Results section.
    scope=''
    for block in blocks:
        heading=re.match(r'(?m)^#+[^\n]*',block.lstrip())
        if heading:
            scope=heading[0].casefold()
        paragraph=re.sub(r'(?m)^#+[^\n]*','',block)
        if not fixed:
            difference = R.check_difference(paragraph, bank)
            if difference is not None:
                detected += 1
                if difference:
                    checked += 1
                else:
                    add("unverified_difference", paragraph)
                continue
        ids=re.findall(r'\[observation:([a-z0-9-]+)\]',paragraph)
        clean = _TRIAL_MARKER.sub(lambda m: ' ' if int(m[1]) < trial_count else m[0], paragraph)
        clean = re.sub(r'\[observation:[^\]]+\]|\[\d+(?:,\s*\d+)*\]', '', clean)
        check=None
        if fixed and not re.search(r'\b(?:references|bibliography|related work)\b',scope):
            check=_fixed_prose(paragraph,clean,fixed,bool(re.search(r'\bresults\b',scope)),add)
        if check is not None:
            detected+=1; checked+=int(check)
            continue
        numbers=NUMBER.findall(clean)
        if not numbers and not ids:continue
        detected+=1
        if not ids:
            add('unbound_numeric_claim',paragraph,'warning'); continue
        if _match_measurements(clean, ids, bank, add):
            checked += 1
    return {'schema':1,'report_sha256':sha(document.encode('utf8')),'registry_sha256':registry['sha256'],'detected':detected,'checked':checked,'unresolved':max(0,detected-checked),
            'passed':not any(i['severity']=='error' for i in issues),'issues':issues,'exhaustive':False,
            'scope':'Heuristic numeric/caption detection and literal binding; not exhaustive semantic or scientific verification.'}
