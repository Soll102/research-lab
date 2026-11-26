"""Pinned style identity is distinct from independently verified venue rules."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from .research_project import sha,unlinked,read_bytes


def profile_sha256(profile:dict)->str:return sha(profile)


def resolve_profile(profile_id:str)->dict:
    assets=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[1]))/'assets/latex'
    profiles=json.loads(read_bytes(unlinked(assets,'venue_profiles.json')).decode('utf8'))
    if not isinstance(profile_id,str) or profile_id not in profiles:
        raise ValueError('Unknown venue profile; choose a pinned profile or generic')
    profile=profiles[profile_id]
    if profile.get('schema')!=1 or profile.get('id')!=profile_id:
        raise ValueError('Invalid venue profile')
    if profile.get('rules_status')=='rules_unverified':
        if profile.get('page_rule') is not None:raise ValueError('Unverified rules cannot declare a page limit')
    elif profile.get('rules_status')=='rules_verified':
        rule=profile.get('page_rule');sources=profile.get('rules_sources');review=profile.get('rules_review')
        if (not isinstance(rule,dict) or set(rule)!={'counting','max_pages'}
                or rule['counting'] not in ('total','body_excluding_references')
                or type(rule['max_pages']) is not int or not 1<=rule['max_pages']<=100
                or not isinstance(sources,list) or not sources or not isinstance(review,dict)):
            raise ValueError('Verified page rules require bound primary snapshots and human review')
        from .research_results import attribution
        attribution(review.get('reviewer'),review.get('approved_at'))
        if review.get('sources_sha256')!=sha(sources):raise ValueError('Page rule source review changed')
        for source in sources:
            if (not isinstance(source,dict) or set(source)!={'url','snapshot','sha256'}
                    or not isinstance(source['url'],str) or not source['url'].startswith('https://')
                    or sha(read_bytes(unlinked(assets,source['snapshot'])))!=source['sha256']):
                raise ValueError('Verified page rule source changed')
    else:raise ValueError('Unknown rule verification state')
    result={**profile,'conference_compliance':False,'style_files':[]}
    if profile['template'] is None:return result
    from .crew_latex import TEMPLATES
    if profile['template'] not in TEMPLATES:raise ValueError('Unsupported venue style')
    name=TEMPLATES[profile['template']][0]
    sources=json.loads(read_bytes(unlinked(assets,'sources.json')).decode('utf8'))
    metadata=sources[name]
    if sha(metadata)!=profile['source_record_sha256']:raise ValueError('Pinned style source identity changed')
    for item in metadata['files']:
        data=read_bytes(unlinked(assets,name+'/'+item['file']))
        if sha(data)!=item['sha256']:raise ValueError('Pinned venue style digest mismatch')
        result['style_files'].append({'path':name+'/'+item['file'],'sha256':item['sha256'],'source':item['url']})
    result['style_source']={'repository':metadata['repository'],'commit':metadata['commit']}
    return result
