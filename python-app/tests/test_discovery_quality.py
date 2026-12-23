"""Offline discovery quality and provenance regressions (no external traffic)."""
from pathlib import Path
from types import SimpleNamespace
import json
import socket
import sys
import xml.etree.ElementTree as ET

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import services as S, crew_web as W, crew_tools as T, crew_web_tools as V
from core import crew_autonomous as A, workspace as WS


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: pytest.fail("Unexpected external network"))
    monkeypatch.setattr(S, "_polite_arxiv", lambda: None)
    monkeypatch.delenv("AI_LABS_SEARXNG_URL", raising=False)


def paper(**kwargs):
    return dict(id="arxiv-2004.04906", source="arXiv", title="Dense Passage Retrieval for Open-Domain Question Answering",
                url="https://arxiv.org/abs/2004.04906", abstract="The abstract reports dense passage retrieval.", **kwargs)


def test_relevance_query_has_literal_terms_not_one_long_phrase(monkeypatch):
    calls=[]
    monkeypatch.setattr(S,"_arxiv_query",lambda q,*a,**k: calls.append(q) or [paper()])
    S.fetch_arxiv("dense passage retrieval open domain question answering",sort_by="relevance")
    assert len(calls)==1
    assert 'all:"dense" AND all:"passage" AND all:"retrieval"' in calls[0]
    assert 'all:"dense passage retrieval open domain question answering"' not in calls[0]


def test_fallback_is_bounded_original_terms_and_never_newest(monkeypatch):
    calls=[]
    monkeypatch.setattr(S,"_arxiv_query",lambda q,*a,**k: calls.append(q) or [])
    assert S.fetch_arxiv("dense passage retrieval open domain question answering evaluation",sort_by="relevance")==[]
    assert len(calls)==2
    assert calls[1].startswith('(all:"dense" AND all:"passage" AND all:"retrieval")')
    assert all("dense" in q for q in calls)


def test_a_thin_real_result_is_preserved(monkeypatch):
    calls=[]
    monkeypatch.setattr(S,"_arxiv_query",lambda q,*a,**k: calls.append(q) or [paper()])
    assert len(S.fetch_arxiv("dense passage retrieval quality",sort_by="relevance"))==1
    assert len(calls)==1


def test_provider_failure_never_broadens_topic(monkeypatch):
    calls=[]
    def bad(q,*a,**k):
        calls.append(q); raise requests.Timeout("provider timed out")
    monkeypatch.setattr(S,"_arxiv_query",bad)
    with pytest.raises(requests.Timeout):
        S.fetch_arxiv("dense passage retrieval research",sort_by="relevance")
    assert len(calls)==1


@pytest.mark.parametrize("text", ['FlashAttention "IO aware" attention', 'dense\\passage retrieval', 'dense" OR "attention'])
def test_free_text_delimiters_cannot_break_generated_query(monkeypatch,text):
    calls=[]
    monkeypatch.setattr(S,"_arxiv_query",lambda q,*a,**k: calls.append(q) or [])
    S.fetch_arxiv(text,sort_by="relevance",categories="")
    assert all('\\' not in q and q.count('"')%2==0 and ' OR ' not in q for q in calls)


def test_explicit_field_and_phrase_are_not_broadened(monkeypatch):
    calls=[]
    monkeypatch.setattr(S,"_arxiv_query",lambda q,*a,**k: calls.append(q) or [])
    S.fetch_arxiv('id:2004.04906',sort_by="relevance")
    S.fetch_arxiv('"dense passage retrieval"',sort_by="relevance",categories="")
    assert calls==['id:2004.04906','all:"dense passage retrieval"']


def test_auto_title_mode_preserved_but_all_three_queries_remain_on_topic(monkeypatch):
    calls=[]
    monkeypatch.setattr(S,"_arxiv_query",lambda q,*a,**k: calls.append(q) or [])
    S.fetch_arxiv("attention is all you need",categories="")
    assert calls[0]=='ti:"attention is all you need"'
    assert calls[1]=='all:"attention is all you need"'
    assert len(calls)==3 and "attention" in calls[2]


def test_query_term_budget_is_eight():
    assert len(S._arxiv_terms(" ".join("word"+str(i) for i in range(100))))==8


def response(body,status=200):
    r=requests.Response();r.status_code=status;r._content=body.encode();r.url="https://export.arxiv.org/api/query";return r


@pytest.mark.parametrize("body,status,reason",[
    ('<html>challenge</html>',200,'non_atom'),
    ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/api/errors</id><title>Error</title></entry></feed>',200,'api_error'),
    ('challenge',202,'unexpected_http_202')])
def test_non_result_responses_are_not_empty_success(body,status,reason):
    with pytest.raises(ValueError,match=reason):
        S._arxiv_query('all:"retrieval"',5,"relevance",http_get=lambda *a,**k: response(body,status))


def test_valid_empty_atom_is_empty_not_provider_failure():
    assert S._arxiv_query('all:"retrieval"',5,"relevance",http_get=lambda *a,**k: response('<feed xmlns="http://www.w3.org/2005/Atom"/>'))==[]


@pytest.mark.parametrize("row",[
    {"title":"YouTube","snippet":"Enjoy videos and music you love","url":"https://youtube.com/"},
    {"title":"Noam Chomsky","snippet":"Language and political history","url":"https://example.org/chomsky"},
    {"title":"Retrieval fun","snippet":"music video","url":"https://example.org/"}])
def test_irrelevant_generic_hits_rejected(row):
    assert not W._search_relevance(row,"dense passage retrieval open domain question answering")[0]


def test_relevant_primary_and_non_allowlisted_source_survive():
    for url in ["https://arxiv.org/abs/2004.04906","https://new-university.example/research"]:
        assert W._search_relevance({"title":"Dense Passage Retrieval","snippet":"Open-domain question answering", "url":url},"dense passage retrieval open domain question answering")[0]


def test_explicit_navigation_not_blanket_youtube_banned():
    assert W._search_relevance({"title":"YouTube","url":"https://youtube.com/"},"YouTube")[0]


def test_unicode_terms_remain_searchable():
    assert W._search_relevance({"title":"Chất lượng không khí Hà Nội","snippet":"Dữ liệu quan trắc"},"chất lượng không khí Hà Nội")[0]


class WebStub:
    def __init__(self, body): self.body=body; self.calls=[]
    def check(self): pass
    def get(self,url,**kwargs):
        self.calls.append(url)
        return W.Response(url,202,{},b'challenge') if "duckduckgo" in url else W.Response(url,200,{},self.body.encode())


def test_web_search_filters_ranks_before_limit_and_marks_not_evidence():
    xml='<rss><channel><item><title>YouTube</title><link>https://youtube.com/</link></item><item><title>Dense Retrieval</title><link>https://x.example/a</link></item><item><title>Dense Passage Retrieval</title><link>https://arxiv.org/abs/2004.04906</link><description>Open domain question answering</description></item></channel></rss>'
    rows,errors=W.search("dense passage retrieval open domain question answering",max_results=1,client=WebStub(xml))
    assert len(rows)==1 and "arxiv.org" in rows[0]["url"]
    assert rows[0]["evidence"] is False and rows[0]["text_scope"]=="search_snippet"
    assert any("irrelevant_hits_filtered" in e for e in errors)
    assert any("202" in e for e in errors)


def test_all_irrelevant_is_distinct_from_empty_or_challenge():
    client=WebStub('<rss><channel><item><title>YouTube</title><link>https://youtube.com</link></item></channel></rss>')
    rows,errors=W.search("dense passage retrieval",client=client)
    assert rows==[] and any("no_relevant_results" in e for e in errors)
    assert len(client.calls)==2


def test_provider_timestamp_only_after_successful_transport(monkeypatch):
    def fetch(*a,http_get=None,**k):
        http_get('https://export.arxiv.org/api/query')
        return [paper()]
    monkeypatch.setattr(S,"fetch_arxiv",fetch)
    rows,errors=T.tool_search_papers("dense passage retrieval",sources=["arxiv"],http_get=lambda *a,**k: response('ok'))
    assert not errors and rows[0]["retrieved_at"].endswith('+00:00')
    assert rows[0]["retrieval_scope"]=="provider_response_batch_completed"
    assert rows[0]["text_retrieved_at"]==rows[0]["retrieved_at"]
    monkeypatch.setattr(S,"fetch_arxiv",lambda *a,**k:[paper()])
    rows,_=T.tool_search_papers("dense passage retrieval",sources=["arxiv"])
    assert "retrieved_at" not in rows[0]  # imported/stubbed record, not an observed HTTP request


def test_metadata_has_no_excerpt_and_no_fabricated_time():
    p=paper();p['abstract']=''
    c=V.source_card(p,excerpt_chars=200)
    assert c['text_scope']=='metadata_only' and c['chars']==0
    assert c['evidence_scope']=='metadata_only_not_evidence' and 'excerpt' not in c and 'retrieved_at' not in c


def test_abstract_card_offsets_and_provenance_are_exact():
    p=paper(retrieved_at="2026-12-20T06:00:00+00:00", retrieval_scope="provider_response_batch_completed")
    c=V.source_card(p,excerpt_chars=80)
    assert c['excerpt']==p['abstract'][c['excerpt_start']:c['excerpt_end']]
    assert c['evidence_scope']=='retrieved_text_not_verified_claim'
    assert c['retrieved_at']==p['retrieved_at']


def test_merged_abstract_keeps_text_provider_provenance():
    p=paper();p['abstract']=''
    q=paper(text_source="openalex",text_retrieved_at="2026-12-20T06:00:00+00:00")
    merged=T.merge_papers([[p],[q]])[0]
    assert merged['source']=='arXiv' and merged['text_source']=='openalex'
    assert merged['text_retrieved_at']==q['text_retrieved_at']


def test_discovery_entry_point_never_ingests_filtered_homepage(tmp_path,monkeypatch):
    stub=WebStub('<rss><channel><item><title>YouTube</title><link>https://youtube.com/</link></item></channel></rss>')
    stub.requests=0
    agent=SimpleNamespace(dir=tmp_path,question="dense passage retrieval",budget_mode="eco",research_cutoff=None,
        _check_stop=lambda:None,_log=lambda *a,**k:None,
        _write=lambda name,text:WS.atomic_write(WS._jail(name,base=tmp_path),text.encode()))
    d=A.Discovery(agent,{},{});d.client=stub
    result=d.call_tool({"tool":"search_web","query":"dense passage retrieval"})
    assert not result['results'] and not d.state['frontier'] and not d.state['sources']
    again=d.call_tool({"tool":"search_web","query":"dense passage retrieval"})
    assert again['cache_hit'] and len(stub.calls)==2
