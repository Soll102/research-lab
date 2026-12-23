"""Offline regressions for citation identity, publication dates and excerpts."""
from hashlib import sha256
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_literature as L, crew_tools as T, crew_web_tools as W, services as S


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: pytest.fail("External network"))
    monkeypatch.setattr(T, "_AR5IV_GAP", 0)
    monkeypatch.setattr(S, "_polite_arxiv", lambda: None)


def doc(aid="", **overrides):
    return dict({"id": aid or "local-record", "title": "A longitudinal survey of urban heat islands",
                 "source": "arXiv", "authors": ["Author A"], "arxiv_id": aid,
                 "url": "https://arxiv.org/abs/" + aid if aid else "https://example.org/study",
                 "abstract": ""}, **overrides)


def test_same_title_different_arxiv_ids_never_share_abstract():
    a = doc("2501.10000v1")
    b = doc("2601.10000v1", authors=["Author B"], abstract="Observations from record B.")
    out = T.merge_papers([[a], [b]])
    assert len(out) == 2
    assert [(p["authors"], p["abstract"]) for p in out] == [
        (["Author A"], ""), (["Author B"], "Observations from record B.")]
    assert not T.paper_identity_matches(a, b)


def test_same_title_distinct_explicit_versions_not_bridged_by_unversioned_alias():
    a, b = doc("2501.10000v1"), doc("2501.10000v2")
    alias = doc("2501.10000", abstract="Abstract with unresolved version.")
    assert [p["arxiv_id"] for p in T.merge_papers([[a,b,alias]])] == [
        "2501.10000v1", "2501.10000v2", "2501.10000"]
    assert not T.paper_identity_matches(a,b)
    reverse = T.merge_papers([[alias,a,b]])
    assert {p["arxiv_id"] for p in reverse} == {"2501.10000", "2501.10000v1", "2501.10000v2"}


def test_weak_title_alone_does_not_merge_distinct_works():
    a = doc(id="similar-a")
    b = doc(id="similar-b", abstract="Different study with identical title.")
    assert len(T.merge_papers([[a,b]])) == 2


def test_explicit_doi_prioritizes_field_and_retains_text_origin_on_merge():
    a = doc(id="left", doi="doi:10.12345/SHARED")
    b = doc(id="right", source="OpenAlex", doi="https://doi.org/10.12345/shared",
            abstract="Correct text from the work's other record.",
            url="https://openalex.org/W800")
    merged = T.merge_papers([[a,b]])
    assert len(merged) == 1 and merged[0]["doi"] == "10.12345/shared"
    assert merged[0]["id"] == "left"
    assert merged[0]["abstract_provenance"]["source_record_id"] == "right"
    assert merged[0]["abstract_provenance"]["source_url"] == b["url"]


def test_conflicting_field_and_doi_link_are_explicitly_unresolved():
    a = doc(doi="10.12345/first", url="https://doi.org/10.12345/second")
    result = T.normalize_paper(a)
    assert result["identity_status"] == "unresolved"
    assert not T.paper_keys(result)


def test_unversioned_source_cannot_add_extended_text_to_pinned_version():
    a = doc("2501.10000v2")
    b = doc("2501.10000", abstract="Common abstract", extended="Version unclear")
    merged = T.merge_papers([[a,b]])
    assert len(merged) == 1 and merged[0]["abstract"] == "Common abstract"
    assert merged[0]["abstract_provenance"]["source_arxiv_id"] == "2501.10000"
    assert not merged[0].get("extended")


def test_abstract_lookup_abstains_on_wrong_version_or_prefix(monkeypatch):
    monkeypatch.setattr(S, "fetch_arxiv", lambda *a, **kw: [doc("2501.10000v10",abstract="v10")])
    assert T.tool_abstract("2501.10000v1") == ""
    assert T.tool_abstract("2501.10000") == "v10"


def _pub_xml(date):
    return """<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID>
    <Article><ArticleTitle>Urban heat survey</ArticleTitle><Journal><JournalIssue>
    <PubDate>"""+date+"""</PubDate></JournalIssue></Journal><Abstract>
    <AbstractText>Sample abstract.</AbstractText></Abstract></Article>
    </MedlineCitation></PubmedArticle></PubmedArticleSet>"""


@pytest.mark.parametrize("date,expected,precision,accepted", [
    ("<Year>2026</Year>", "2026", "year", False),
    ("<Year>2026</Year><Month>Jan</Month>", "2026-01", "month", False),
    ("<Year>2026</Year><Month>Jan</Month><Day>1</Day>", "2026-01-01", "day", True),
    ("<Year>2026</Year><Month>Jan</Month><Day>3</Day>", "2026-01-03", "day", False),
])
def test_pubmed_parts_do_not_invent_exact_dates(date, expected,precision,accepted):
    record = S._parse_pubmed_xml(_pub_xml(date))[0]
    assert (record["published"], record["published_precision"]) == (expected,precision)
    assert T.normalize_paper(record)["published"] == expected
    assert L.eligible(record,"2026-01-02")[0] is accepted


def test_legacy_fabricated_jan1_is_conservative_without_downgrading_observed_exact_date():
    raw = doc(source="PubMed", published="2026-01-01", abstract="Some abstract")
    p = T.normalize_paper(raw)
    assert p["published"] == "2026" and p["published_legacy"] == raw["published"]
    assert not L.eligible(p,"2026-01-02")[0]
    fresh = T.normalize_paper(dict(raw,published_precision="day"))
    assert fresh["published"] == "2026-01-01" and L.eligible(fresh,"2026-01-02")[0]


@pytest.mark.parametrize("contents", ["<broken>", "<html>Not a PubMed result</html>",
                                      "<PubmedArticleSet><ERROR>temporary</ERROR></PubmedArticleSet>"])
def test_pubmed_provider_failure_is_distinct_from_empty(contents):
    with pytest.raises(ValueError, match="pubmed_"):
        S._parse_pubmed_xml(contents)
    assert S._parse_pubmed_xml("<PubmedArticleSet />") == []


def feed(payload):
    return SimpleNamespace(status_code=200, json=lambda:payload, raise_for_status=lambda:None)


def test_other_providers_retain_dates_at_actual_precision():
    cr = S.fetch_crossref("urban heat",http_get=lambda *a,**kw:feed({"message":{"items":[
        {"DOI":"10.12345/m","title":["Study M"],"published":{"date-parts":[[2025,11]]}},
        {"DOI":"10.12345/d","title":["Study D"],"published":{"date-parts":[[2025,11,7]]}},
    ]}}))
    ep = S.fetch_europepmc("heat",http_get=lambda *a,**kw:feed({"resultList":{"result":[
        {"title":"Study E","pubYear":"2026","firstPublicationDate":"2026-04-23"}]}}))
    dj = S.fetch_doaj("heat",http_get=lambda *a,**kw:feed({"results":[
        {"bibjson":{"title":"Study J","year":2026,"month":3}}]}))
    assert [p["published"] for p in cr+ep+dj] == ["2025-11","2025-11-07","2026-04-23","2026-03"]


def fake_document(url, content=None, status=200):
    raw = content or ("<section><h2>Methods</h2>" + "Measured occurrence. "*40 + "</section>").encode()
    return SimpleNamespace(status_code=status, headers={"Content-Type":"text/html"},
             iter_content=lambda **k:[raw], url=url, raise_for_status=lambda:None, close=lambda:None),raw


def test_excerpt_carries_exact_acquisition_receipt_and_never_claims_full_text():
    url = "https://ar5iv.org/html/2501.10000v2"
    r,raw = fake_document(url)
    row = T.tool_fulltext_record("2501.10000v2", http_get=lambda *a,**kw:r)
    found = row["provenance"]
    assert found["text_scope"] == "retrieved_excerpt"
    assert found["resolved_version"] == "2501.10000v2" and found["source_url"] == url
    assert found["response_sha256"] == sha256(raw).hexdigest()
    assert found["text_sha256"] == sha256(row["text"].encode()).hexdigest()
    paper = T.normalize_paper(doc("2501.10000v2", extended=row["text"],extended_provenance=found))
    assert L.citation_map([paper], {})["entries"][0]["text_scope"] == "retrieved_excerpt"
    card = W.source_card(paper,excerpt_chars=160)
    assert card["text_scope"] == "retrieved_excerpt"
    assert card["text_provenance"]["text_sha256"] == found["text_sha256"]
    assert card["excerpt"] == row["text"][card["excerpt_start"]:card["excerpt_end"]]


def test_wrong_version_response_cannot_be_attached():
    r,_ = fake_document("https://ar5iv.org/html/2501.10000v3")
    with pytest.raises(ValueError,match="identity_unresolved"):
        T.tool_fulltext_record("2501.10000v2", http_get=lambda *a,**kw:r)


def test_provided_text_not_labelled_as_observed_retrieval():
    whole = T.normalize_paper(doc(full_text="User-supplied manuscript."))
    excerpt = T.normalize_paper(doc(extended="Unbound historical excerpt."))
    assert whole["extended_provenance"]["text_scope"] == "provided_fulltext"
    assert excerpt["extended_provenance"]["text_scope"] == "provided_excerpt"
    assert "retrieved_at" not in whole["extended_provenance"]


def test_saved_arxiv_topic_responses_replay_with_network_disabled():
    folder=Path(__file__).resolve().parents[2]/"output/discovery-quality-20261220"
    if not (folder/"live-results.json").is_file():
        pytest.skip("Historical GET receipts are local artifacts, not shipped fixtures")
    live=json.loads((folder/"live-results.json").read_text(encoding="utf8"))
    for number,run in enumerate(live["known_id_probes"]+live["topical_top5"],1):
        payload=(folder/f"http-{number:02}.response").read_bytes()
        response=requests.Response()
        response.status_code=200;response._content=payload
        parsed=S.fetch_arxiv(run["query"],max_results=5,sort_by="relevance",
                            http_get=lambda *a,**kw:response)
        assert parsed
        assert parsed[0]["arxiv_id"].split("v")[0] == run["expected_id"]



def test_valid_captured_provider_profile_crosses_mock_http_handoff(monkeypatch):
    import time
    from core import model_policy, providers
    cfg = providers.ProviderConfig("openrouter", "test-profile", "Test", "https://example.org", "unused")
    admissions, posts = [], []
    monkeypatch.setattr(model_policy, "authorize_chat_request",
                        lambda model, messages, provider_config, **kw: admissions.append(provider_config))
    response = SimpleNamespace(status_code=200, json=lambda:{"choices":[]},
                 text='{"choices":[]}', close=lambda:None)
    monkeypatch.setattr(S, "_post", lambda *a, **kw: posts.append(kw["provider_config"]) or response)
    S._complete_post([], "unused", "test-model", 16, "none", True, (1, 1),
                     time.monotonic()+3, None, {"http_attempts":0, "response_bytes":0}, provider_config=cfg)
    assert admissions == [cfg] and posts == [cfg]



def _agent(tmp_path):
    from core import workspace as WS
    return SimpleNamespace(dir=tmp_path, question="urban heat observations", budget_mode="eco",
        research_cutoff=None, _check_stop=lambda:None, _log=lambda *a,**kw:None,
        _write=lambda name,text:WS.atomic_write(WS._jail(name,base=tmp_path),text.encode()))


def test_transient_search_not_persisted_as_empty(tmp_path, monkeypatch):
    from core import crew_autonomous as A
    calls = []
    def search(*a,**kw):
        calls.append(1)
        return [], ["arxiv: connection timeout"] if len(calls) == 1 else []
    monkeypatch.setattr(T,"tool_search_papers",search)
    agent = _agent(tmp_path)
    query = {"tool":"search_papers","query":"urban heat"}
    d=A.Discovery(agent,{},{}); first=d.call_tool(query)
    assert first["retrieval_status"]=="transient_error"
    assert not d.state["search_cache"]
    d=A.Discovery(agent,{},{}); second=d.call_tool(query); third=d.call_tool(query)
    assert len(calls)==2 and second["retrieval_status"]=="empty"
    assert third["cache_hit"] and third["retrieval_status"]=="empty"


def test_challenge_not_labelled_empty_and_never_retries_same_index(tmp_path, monkeypatch):
    from core import crew_autonomous as A, crew_web as Web
    calls = []
    monkeypatch.setattr(Web,"search",lambda *a,**kw: calls.append(1) or (
        [], ["duckduckgo: http_202_challenge_or_deferred", "bing: no_relevant_results"]))
    d=A.Discovery(_agent(tmp_path),{},{})
    action={"tool":"search_web","query":"urban heat"}
    assert d.call_tool(action)["retrieval_status"]=="blocked_or_challenged"
    assert d.call_tool(action)["cache_hit"] and len(calls)==1


def test_discovery_keeps_identical_abstracts_under_conflicting_identities(tmp_path, monkeypatch):
    from core import crew_autonomous as A
    abstract = "This is identical abstract wording."
    monkeypatch.setattr(T,"tool_search_papers",lambda *a,**kw: (
        [doc("2501.10000v1",abstract=abstract),doc("2501.10001v1",abstract=abstract)],[]))
    d=A.Discovery(_agent(tmp_path),{},{})
    result=d.call_tool({"tool":"search_papers","query":"urban heat"})
    assert result["retrieval_status"]=="results"
    assert len(d.state["sources"])==2
