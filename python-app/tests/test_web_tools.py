"""Agent web-tool contracts: exact excerpts, cache/resume and context budgets."""
import hashlib
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_web as W, crew_web_tools as V, crew_autonomous as A, workspace as WS
from core.crew import CrewStopped
from core.budget import BudgetExhausted


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: pytest.fail("External network in offline tool test"))


@pytest.fixture
def agent(tmp_path):
    def write(relative, content):
        return WS.atomic_write(WS._jail(relative, base=tmp_path), content.encode("utf8"))
    return SimpleNamespace(dir=tmp_path, question="Compare urban warming observations and limitations",
        budget_mode="eco", research_cutoff=None, local_inputs=[], _write=write,
        _check_stop=lambda: None, _log=lambda *a, **k: None)


def fetched(url="https://public.example/report", text=None):
    text = text or "Observed urban warming in a published research report. " * 200
    data = text.encode("utf8")
    return W._Fetch({"id": "web-" + hashlib.sha256(url.encode()).hexdigest()[:20],
        "url": url, "source": "Web", "title": "Public report", "extended": text,
        "abstract": text[:500], "content_sha256": hashlib.sha256(data).hexdigest(),
        "raw_sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "http_status": 200,
        "text_scope": "retrieved_page_text", "kind": "web_page"}, [])


def execute(discovery, **action):
    return discovery.call_tool(action)


def test_focused_read_retrieves_middle_with_exact_offsets():
    text = "Unrelated introduction. " * 250 + "Measured counterevidence: urban cooling was observed. " + "Further discussion. " * 200
    record = fetched(text=text).record
    view = V.read_source(record, focus="counterevidence", max_chars=500)
    assert "counterevidence" in view["excerpts"][0]["text"]
    assert view["excerpts"][0]["start"] > 4000
    for passage in view["excerpts"]:
        assert text[passage["start"]:passage["end"]] == passage["text"]
    assert view["bounded"] and view["focus_matched"]


def test_unicode_literal_find_is_paged_and_not_a_regex():
    text = "Số liệu: NHIỆT [1.2] rồi nhiệt [1.2] cuối cùng."
    record = fetched(text=text).record
    view = V.find_in_page(record, "nhiệt", limit=1)
    assert view["remaining_matches"] == 2 and view["next_offset"]
    match = view["matches"][0]
    assert text[match["match_start"]:match["match_end"]] == "NHIỆT"
    assert text[match["start"]:match["end"]] == match["text"]
    assert V.find_in_page(record, "nhiệt", offset=view["next_offset"])["remaining_matches"] == 1
    assert V.find_in_page(record, "[1.2]")["remaining_matches"] == 2
    assert V.find_in_page(record, ".*")["matches"] == []


def test_search_refs_resolve_and_cached_reads_allow_pagination(agent, monkeypatch):
    url = "https://public.example/report?long=" + "x" * 1000
    calls = []
    monkeypatch.setattr(W, "search", lambda *a, **k: ([{"url": url, "title": "Report", "snippet": "Observed warming"}], []))
    monkeypatch.setattr(W, "fetch", lambda target, **k: calls.append(target) or fetched(target))
    d = A.Discovery(agent, {}, {})
    found = execute(d, tool="search_web", query="warming")
    ref = found["results"][0]["ref"]
    first = execute(d, tool="read_url", ref=ref, max_chars=400)
    second = execute(d, tool="read_url", ref=ref, offset=first["next_offset"], max_chars=400)
    assert calls == [url] and d.state["page_count"] == 1
    assert second["cache_hit"] and second["excerpts"][0]["start"] == 400
    view = V.result_view(found)
    assert view["results"][0]["ref"] == ref and url not in V.dumps(view)
    assert A._key({"tool": "read_url", "url": url}) != A._key({"tool": "read_url", "url": url, "offset": 400})


def test_search_cache_reuses_case_and_whitespace_without_spending_query(agent, monkeypatch):
    calls = []
    monkeypatch.setattr(W, "search", lambda query, **k: calls.append(query) or ([], ["no results"]))
    d = A.Discovery(agent, {}, {})
    execute(d, tool="search_web", query="Urban   warming")
    second = execute(d, tool="search_web", query="urban warming")
    assert len(calls) == 1 and d.state["query_count"] == 1
    assert second["cache_hit"] and second["errors"] == ["no results"]


def test_failed_fetch_is_cached_even_for_a_different_read_selector(agent, monkeypatch):
    calls = []
    monkeypatch.setattr(W, "fetch", lambda url, **k: calls.append(url) or W._Fetch(None, [], "http_403"))
    d = A.Discovery(agent, {}, {})
    execute(d, tool="read_url", url="https://public.example/denied")
    second = execute(d, tool="read_url", url="https://public.example/denied", focus="results")
    assert len(calls) == 1 and d.state["page_count"] == 1
    assert second == {"error": "http_403", "cache_hit": True}


def test_cache_and_local_find_survive_resume_without_a_fetch(agent, monkeypatch):
    url = "https://public.example/report"
    monkeypatch.setattr(W, "fetch", lambda *a, **k: fetched(url))
    d = A.Discovery(agent, {}, {})
    view = execute(d, tool="read_url", url=url)
    d.save()
    monkeypatch.setattr(W, "fetch", lambda *a, **k: pytest.fail("Refetched a frozen page"))
    resumed = A.Discovery(agent, {}, {})
    cached = execute(resumed, tool="read_url", ref=view["source"]["ref"], focus="warming")
    found = execute(resumed, tool="find_in_page", ref=view["source"]["ref"], query="warming")
    assert cached["cache_hit"] and found["matches"]
    assert resumed.state["page_count"] == 1


def test_unknown_ref_and_find_on_unread_page_do_not_fetch(agent, monkeypatch):
    monkeypatch.setattr(W, "fetch", lambda *a, **k: pytest.fail("Local tools fetched the network"))
    d = A.Discovery(agent, {}, {})
    assert execute(d, tool="read_url", ref="u999")["error"] == "unknown_ref"
    assert execute(d, tool="find_in_page", url="https://public.example/unread", query="warming")["error"] == "source_not_read"
    assert execute(d, tool="follow_links", url="https://public.example/unread")["error"] == "source_not_read"
    assert d.state["page_count"] == 0


def test_link_filter_and_pagination_work_locally_and_keep_full_inventory(agent, monkeypatch):
    result = fetched()
    result.link_labels = [{"url": f"https://public.example/data-{i}.csv", "title": f"Measurement data {i}"} for i in range(16)]
    result.link_labels += [{"url": "https://public.example/contact", "title": "Contact"}]
    monkeypatch.setattr(W, "fetch", lambda *a, **k: result)
    d = A.Discovery(agent, {}, {})
    read = execute(d, tool="read_url", url=result.record["url"])
    monkeypatch.setattr(W, "fetch", lambda *a, **k: pytest.fail("Following links fetched a target"))
    first = execute(d, tool="follow_links", ref=read["source"]["ref"], query="data", limit=8)
    second = execute(d, tool="follow_links", ref=read["source"]["ref"], query="data", offset=first["next_offset"], limit=8)
    assert first["total"] == 16 and second["next_offset"] is None
    assert first["links"][0]["ref"] != second["links"][0]["ref"]
    assert len(d.state["page_links"][result.record["url"]]) == 17


def test_collect_after_read_reuses_frozen_data_and_returns_profile(agent, monkeypatch):
    result = fetched("https://public.example/data.csv", "year,temp\n2025,1.3\n")
    result.data, result.extension = result.record["extended"].encode(), ".csv"
    result.record["data_profile"] = {"format": "csv", "columns": ["year", "temp"], "data_rows": 1}
    monkeypatch.setattr(W, "fetch", lambda *a, **k: result)
    d = A.Discovery(agent, {}, {})
    read = execute(d, tool="read_url", url=result.record["url"])
    monkeypatch.setattr(W, "fetch", lambda *a, **k: pytest.fail("Dataset downloaded twice"))
    collected = execute(d, tool="collect_data", ref=read["source"]["ref"])
    assert collected["cache_hit"] and collected["data_profile"]["data_rows"] == 1
    assert (agent.dir / collected["data_snapshot"]).read_bytes() == result.data


def test_cached_reads_still_honor_stop(agent, monkeypatch):
    monkeypatch.setattr(W, "fetch", lambda *a, **k: fetched())
    d = A.Discovery(agent, {}, {})
    execute(d, tool="read_url", url="https://public.example/report")
    agent._check_stop = lambda: (_ for _ in ()).throw(CrewStopped("Stop"))
    # The client binds the original callback, like a real Crew method whose
    # internal stop flag changes while the run is active.
    d.client.stop = agent._check_stop
    with pytest.raises(CrewStopped):
        execute(d, tool="read_url", url="https://public.example/report", offset=1200)


def test_old_checkpoint_without_tool_caches_can_resume_local_reads(agent, monkeypatch):
    monkeypatch.setattr(W, "fetch", lambda *a, **k: fetched())
    d = A.Discovery(agent, {}, {})
    execute(d, tool="read_url", url="https://public.example/report")
    for key in ("search_cache", "fetch_cache", "page_links"):
        del d.state[key]
    for row in d.state["sources"] + d.state["frontier"]:
        row.pop("ref", None)
    d.save()
    monkeypatch.setattr(W, "fetch", lambda *a, **k: pytest.fail("Legacy snapshot refetched"))
    resumed = A.Discovery(agent, {}, {})
    assert execute(resumed, tool="read_url", ref=resumed.state["sources"][0]["ref"])["cache_hit"]


def test_a_read_enriches_an_api_abstract_without_losing_citation_identity(agent, monkeypatch):
    d = A.Discovery(agent, {}, {})
    d._source({"id": "doi:paper", "url": "https://public.example/paper", "source": "Crossref",
               "title": "Original paper title", "abstract": "Short API abstract"})
    monkeypatch.setattr(W, "fetch", lambda *a, **k: fetched("https://public.example/paper"))
    view = execute(d, tool="read_url", ref="s1")
    assert view["source_id"] == "doi:paper" and len(d.state["sources"]) == 1
    record = d.state["sources"][0]
    assert record["title"] == "Original paper title" and record["source"] == "Crossref"
    assert (agent.dir / record["snapshot"]).read_text(encoding="utf8") == record["extended"]


@pytest.mark.parametrize("item", [
    {"tool": "read_url", "url": "file:///private"},
    {"tool": "find_in_page", "ref": "u1"},
    {"tool": "unknown", "url": "https://public.example/"},
    {"tool": "read_url", "ref": "../secrets"},
])
def test_invalid_tool_arguments_are_rejected(item):
    assert V.actions({"actions": [item]}) == []


def test_model_selectors_cannot_expand_text_or_pagination_limits():
    action = V.actions({"actions": [{"tool": "read_url", "ref": "u1", "max_chars": 10**20,
                                      "offset": -9, "seconds": 100000}]})[0]
    assert action["max_chars"] == V.MAX_READ_CHARS and action["offset"] == 0
    assert "seconds" not in action


def test_public_tool_adapter_records_receipts_and_enforces_action_budget(agent, monkeypatch):
    monkeypatch.setattr(W, "fetch", lambda *a, **k: fetched())
    d = A.Discovery(agent, {}, {})
    d.limits["actions"] = 1
    first = execute(d, tool="read_url", url="https://public.example/report")
    assert first["source_id"]
    saved = json.loads((agent.dir / A.STATE_FILE).read_text(encoding="utf8"))
    assert saved["steps"][0]["result"]["source_id"] == first["source_id"]
    assert execute(d, tool="read_url", ref=first["source"]["ref"], offset=1200) == {"error": "action_limit"}
    assert len(d.state["steps"]) == 1


def test_unicode_result_budget_preserves_an_exact_readable_passage():
    text = "研究结果の観測温度 " * 1000
    view = V.result_view(V.read_source(fetched(text=text).record, max_chars=3000))
    assert len(V.dumps(view).encode("utf8")) <= V.MAX_RESULT_BYTES
    assert view["excerpts"]
    passage = view["excerpts"][0]
    assert text[passage["start"]:passage["end"]] == passage["text"]
    assert view["next_offset"] == passage["end"]


def test_capped_match_and_link_results_keep_the_continuation_cursor():
    query = "測" * 200
    text = ("prefix " + query + " end ") * 12
    original = V.find_in_page(fetched(text=text).record, query, limit=8)
    bounded = V.result_view(original)
    assert len(bounded["matches"]) < len(original["matches"])
    assert bounded["next_offset"] == bounded["matches"][-1]["match_end"]
    assert V.find_in_page(fetched(text=text).record, query, offset=bounded["next_offset"])["remaining_matches"] == 12 - len(bounded["matches"])
    links = [{"ref": f"u{i}", "url": f"https://public.example/{i}", "title": "測" * 140,
              "snippet": "測" * 180} for i in range(8)]
    page = V.result_view(V.link_page(links))
    assert len(page["links"]) < 8 and page["next_offset"] == len(page["links"])


def test_planner_can_find_a_passage_then_read_more_with_ref_only(agent, monkeypatch):
    url = "https://public.example/report"
    text = "Background material. " * 300 + "Counterevidence: measured urban cooling. " + "Discussion. " * 100
    monkeypatch.setattr(W, "search", lambda *a, **k: ([{"url": url, "title": "Measurements"}], []))
    monkeypatch.setattr(W, "fetch", lambda *a, **k: fetched(url, text))
    decisions = iter([
        {"actions": [{"tool": "search_web", "query": "warming observations"}]},
        {"actions": [{"tool": "read_url", "ref": "u1", "focus": "counterevidence"}]},
        {"actions": [{"tool": "find_in_page", "ref": "u1", "query": "urban cooling"}]},
        {"complete": True, "gaps": []},
    ])
    prompts = []
    def ask(*args, **kwargs):
        prompts.append(json.loads(args[2][-1]["content"]))
        return json.dumps(next(decisions))
    agent.ask = ask
    state = A.run(agent, {}, {"queries": ["warming"]})
    assert len(state["steps"]) == 3 and state["page_count"] == 1
    assert "counterevidence" in V.dumps(prompts[2]["tool_results"]).lower()
    assert "urban cooling" in V.dumps(prompts[3]["tool_results"]).lower()
    assert state["stop_reason"] == "model_coverage_assessment"


def test_large_unicode_observation_has_a_whole_message_budget_and_keeps_sources_on_disk(agent):
    d = A.Discovery(agent, {}, {})
    for i in range(40):
        record = fetched(f"https://public.example/{i}", ("研究结果の観測温度 " + str(i) + " ") * 700).record
        d._source(record)
    d._frontier([{"url": f"https://public.example/unread/{i}", "title": "研究结果" * 100,
                  "snippet": "Additional observations " * 50} for i in range(80)])
    for i in range(8):
        d.state["steps"].append({"action": {"tool": "read_url", "url": f"https://public.example/{i}"},
            "result": V.read_source(d.state["sources"][i], max_chars=3000), "new_sources": 1})
    view = V.observation(d.state, "研究温度 " * 1000, {}, {"queries": ["研究温度 " * 100] * 8})
    assert len(V.dumps(view).encode("utf8")) <= V.MAX_OBSERVATION_BYTES
    assert view["context_bounded"] and view["available"]["sources"] == 40
    assert len(d.state["sources"]) == 40
    assert all((agent.dir / s["snapshot"]).is_file() for s in d.state["sources"])


def test_compact_observation_materially_reduces_repeated_source_and_receipt_text(agent):
    d = A.Discovery(agent, {}, {})
    for i in range(20):
        d._source(fetched(f"https://public.example/{i}", f"Measured result {i}. " * 1000).record)
    d._frontier([{"url": f"https://public.example/next/{i}", "title": "Observations",
                  "snippet": "Observed findings " * 30} for i in range(60)])
    old = {"sources": [{"id": s["id"], "title": s["title"], "url": s["url"], "source": s["source"],
                        "excerpt": s["extended"][:1200]} for s in d.state["sources"]],
           "frontier": d.state["frontier"][-60:], "recent_actions": []}
    compact = V.observation(d.state, agent.question, {}, {})
    assert len(V.dumps(compact)) < len(json.dumps(old, ensure_ascii=False)) * 0.4


def test_duckduckgo_snippets_survive_nested_markup():
    parser = W._SearchParser()
    parser.feed('<a class="result__a" href="https://public.example/report">Primary <b>observations</b></a>'
                '<a class="result__snippet" href="https://public.example/report">Published <b>measurements</b> and dates.</a>')
    assert parser.results[0]["snippet"] == "Published measurements and dates."


def academic(index, **overrides):
    return {"id": f"paper-{index}", "title": f"Retrieval study {index}", "source": "arXiv",
            "url": f"https://public.example/paper-{index}", "published": "2025-02-03",
            "abstract": f"Measured retrieval evidence and limitations for study {index}. " * 8,
            **overrides}


def test_catalog_exposes_all_tools_as_json_function_schemas():
    catalog = A.Discovery.list_tools()
    assert {row["function"]["name"] for row in catalog} == V.TOOLS
    assert "search_sources" in V.GUIDE
    json.dumps(catalog)
    paper = next(row["function"] for row in catalog if row["function"]["name"] == "search_papers")
    assert paper["parameters"]["required"] == ["query"]
    assert paper["parameters"]["additionalProperties"] is False
    assert set(paper["parameters"]["properties"]["sources"]["items"]["enum"]) == set(A.T.PAPER_PROVIDERS)
    paper["parameters"]["properties"].clear()
    assert A.Discovery.list_tools()[1]["function"]["parameters"]["properties"]


@pytest.mark.parametrize("action,expected", [
    ({"tool": "search_papers"}, "query"),
    ({"tool": "search_papers", "query": "retrieval", "sources": ["invented"]}, "sources"),
    ({"tool": "search_papers", "query": "retrieval", "year_from": 2026, "year_to": 2020}, "year_from"),
    ({"tool": "search_web", "query": "retrieval", "limit": "eight"}, "limit"),
    ({"tool": "read_url", "ref": "u1", "max_pages": 999}, "Unsupported"),
    ({"tool": []}, "catalog"),
])
def test_invalid_calls_explain_how_to_correct_arguments_without_spending_budget(agent, action, expected):
    d = A.Discovery(agent, {}, {})
    result = d.call_tool(action)
    assert result["error"] == "invalid_tool_arguments"
    assert expected in result["message"]
    assert not d.state["steps"] and d.state["query_count"] == d.state["page_count"] == 0


def test_paper_results_have_titles_refs_and_cached_pagination_after_resume(agent, monkeypatch):
    calls = []
    papers = [academic(i) for i in range(10)]
    monkeypatch.setattr(A.T, "tool_search_papers", lambda *a, **kw: calls.append(kw) or (papers, []))
    d = A.Discovery(agent, {}, {})
    first = execute(d, tool="search_papers", query="retrieval", sources=["arxiv"], limit=3)
    assert first["total"] == 10 and first["next_offset"] == 3
    assert first["sources"][0]["title"] == "Retrieval study 0"
    assert first["sources"][0]["ref"] and first["sources"][0]["excerpt"]
    assert first["source_ids"] == ["paper-0", "paper-1", "paper-2"]
    resumed = A.Discovery(agent, {}, {})
    next_page = execute(resumed, tool="search_papers", query="Retrieval", sources=["arxiv"],
                        offset=first["next_offset"], limit=3)
    assert next_page["cache_hit"] and next_page["next_offset"] == 6
    assert next_page["source_ids"] == ["paper-3", "paper-4", "paper-5"]
    assert len(calls) == resumed.state["query_count"] == 1


def test_year_filters_are_inclusive_and_exclude_unknown_dates(agent, monkeypatch):
    papers = [academic(0, published="2023"), academic(1, published="2025-12-31"),
              academic(2, published="2022"), academic(3, published="")]
    monkeypatch.setattr(A.T, "tool_search_papers", lambda *a, **kw: (papers, []))
    d = A.Discovery(agent, {}, {})
    view = execute(d, tool="search_papers", query="retrieval", year_from=2023, year_to=2025)
    assert view["source_ids"] == ["paper-0", "paper-1"]
    assert view["excluded_by_year"] == view["unknown_year"] == 1
    assert len(d.state["sources"]) == 2


def test_search_cache_does_not_mix_year_or_provider_filters(agent, monkeypatch):
    calls = []
    monkeypatch.setattr(A.T, "tool_search_papers", lambda *a, **kw: calls.append(kw) or ([academic(len(calls))], []))
    d = A.Discovery(agent, {}, {})
    for sources, year in ((["arxiv"], 2020), (["openalex"], 2020), (["arxiv"], 2024)):
        execute(d, tool="search_papers", query="retrieval", sources=sources, year_from=year)
    assert len(calls) == d.state["query_count"] == 3
    assert calls[0]["sources"] == ["arxiv"] and calls[2]["year_from"] == 2024


def test_metadata_only_papers_are_navigable_and_never_registered_as_evidence(agent, monkeypatch):
    monkeypatch.setattr(A.T, "tool_search_papers", lambda *a, **kw: ([academic(0, abstract="")], []))
    d = A.Discovery(agent, {}, {})
    view = execute(d, tool="search_papers", query="retrieval")
    card = view["sources"][0]
    assert card["ref"] and card["text_scope"] == "metadata_only" and card["chars"] == 0
    assert view["source_ids"] == [] and d.state["sources"] == []
    assert d._resolve({"ref": card["ref"]})["url"] == academic(0)["url"]


def test_source_search_recovers_older_refs_and_exact_middle_passages_without_http(agent, monkeypatch):
    d = A.Discovery(agent, {}, {})
    text = "Background. " * 500 + "Rarecounterexample: cooling measured in this cohort. " + "Discussion. " * 100
    first = d._source(fetched("https://public.example/older", text).record)
    for i in range(20):
        d._source(fetched(f"https://public.example/{i}", f"Other findings {i}. " * 30).record)
    assert first["id"] not in [s["id"] for s in d.state["sources"][-16:]]
    monkeypatch.setattr(W, "fetch", lambda *a, **k: pytest.fail("Local source search fetched HTTP"))
    view = execute(d, tool="search_sources", query="rarecounterexample")
    assert view["total"] == 1 and view["sources"][0]["ref"] == first["ref"]
    card = view["sources"][0]
    assert text[card["excerpt_start"]:card["excerpt_end"]] == card["excerpt"]
    assert card["excerpt_start"] > 4000
    resumed = A.Discovery(agent, {}, {})
    found = execute(resumed, tool="find_in_page", ref=card["ref"], query="cooling measured")
    assert found["matches"] and resumed.state["query_count"] == resumed.state["page_count"] == 0


def test_local_source_listing_is_paged_and_keeps_public_refs(agent):
    d = A.Discovery(agent, {}, {})
    for i in range(6):
        d._source(fetched(f"https://public.example/{i}", f"Unique evidence {i}. " * 20).record)
    first = execute(d, tool="search_sources", limit=3)
    second = execute(d, tool="search_sources", offset=first["next_offset"], limit=3)
    assert first["total"] == 6 and second["next_offset"] is None
    assert not {s["ref"] for s in first["sources"]} & {s["ref"] for s in second["sources"]}
    assert d.state["query_count"] == 0


def test_web_search_pagination_reuses_one_network_search(agent, monkeypatch):
    calls = []
    monkeypatch.setattr(W, "search", lambda *a, **k: calls.append(1) or (
        [{"url": f"https://public.example/{i}", "title": f"Result {i}"} for i in range(7)], []))
    d = A.Discovery(agent, {}, {})
    first = execute(d, tool="search_web", query='site:public.example "measured results"', limit=3)
    second = execute(d, tool="search_web", query='site:public.example "measured results"',
                     offset=first["next_offset"], limit=3)
    assert first["total"] == 7 and second["cache_hit"] and second["next_offset"] == 6
    assert len(calls) == d.state["query_count"] == 1


def test_unicode_paper_cards_can_be_paged_without_losing_trimmed_results(agent, monkeypatch):
    papers = [academic(i, title="観測結果" * 50, abstract=f"研究 {i} " * 300) for i in range(12)]
    monkeypatch.setattr(A.T, "tool_search_papers", lambda *a, **kw: (papers, []))
    d = A.Discovery(agent, {}, {})
    offset, ids = 0, []
    while offset is not None:
        view = execute(d, tool="search_papers", query="研究", offset=offset)
        assert len(V.dumps(view).encode("utf8")) <= V.MAX_RESULT_BYTES
        ids.extend(view["source_ids"])
        for card in view["sources"]:
            original = next(p for p in papers if p["id"] == card["id"])["abstract"]
            assert original[card["excerpt_start"]:card["excerpt_end"]] == card["excerpt"]
        offset = view["next_offset"]
    assert ids == [p["id"] for p in papers] and d.state["query_count"] == 1


def test_literal_find_preserves_spaces_and_newlines_through_dispatch(agent, monkeypatch):
    text = "Background evidence. " * 30 + "split  by\ncohort" + " More evidence." * 30
    monkeypatch.setattr(W, "fetch", lambda *a, **kw: fetched(text=text))
    d = A.Discovery(agent, {}, {})
    read = execute(d, tool="read_url", url="https://public.example/report")
    found = execute(d, tool="find_in_page", ref=read["source"]["ref"], query="split  by\ncohort")
    hit = found["matches"][0]
    assert text[hit["match_start"]:hit["match_end"]] == "split  by\ncohort"


def test_collecting_html_is_an_explained_failure_and_reuses_the_page_cache(agent, monkeypatch):
    calls = []
    monkeypatch.setattr(W, "fetch", lambda *a, **kw: calls.append(1) or fetched())
    d = A.Discovery(agent, {}, {})
    read = execute(d, tool="read_url", url="https://public.example/report")
    collected = execute(d, tool="collect_data", ref=read["source"]["ref"])
    assert collected["error"] == "data_file_required" and collected["collected"] is False
    assert "follow_links" in collected["hint"] and "data_snapshot" not in collected
    assert len(calls) == d.state["page_count"] == 1
    assert A._key({"tool": "read_url", "url": "https://public.example/report"}) != A._key(
        {"tool": "collect_data", "url": "https://public.example/report"})


def test_redirected_source_ref_keeps_links_and_does_not_refetch(agent, monkeypatch):
    result = fetched("https://public.example/final")
    result.link_labels = [{"url": "https://public.example/data.csv", "title": "Data"}]
    calls = []
    monkeypatch.setattr(W, "fetch", lambda *a, **kw: calls.append(1) or result)
    d = A.Discovery(agent, {}, {})
    read = execute(d, tool="read_url", url="https://public.example/redirect")
    ref = read["source"]["ref"]
    links = execute(d, tool="follow_links", ref=ref)
    assert links["links"][0]["title"] == "Data"
    assert execute(d, tool="read_url", ref=ref)["cache_hit"]
    assert len(calls) == d.state["page_count"] == 1


def test_redirected_paper_read_enriches_the_original_id_and_ref(agent, monkeypatch):
    d = A.Discovery(agent, {}, {})
    original = d._source(academic(0, url="http://public.example/paper-0"))
    original_id, original_ref = original["id"], original["ref"]
    result = fetched("https://public.example/paper-0")
    monkeypatch.setattr(W, "fetch", lambda *a, **kw: result)
    view = execute(d, tool="read_url", ref=original_ref)
    assert view["source_id"] == original_id and view["source"]["ref"] == original_ref
    assert len(d.state["sources"]) == 1
    assert d.state["sources"][0]["url"] == result.record["url"]
    assert d.state["sources"][0]["title"] == "Retrieval study 0"


@pytest.mark.parametrize("failure", [CrewStopped, BudgetExhausted, W.WebLimit])
def test_cancellation_and_limits_inside_fetch_propagate(failure):
    client = W.WebClient()
    client.get = lambda *a, **kw: (_ for _ in ()).throw(failure("stop now"))
    with pytest.raises(failure, match="stop now"):
        W.fetch("https://public.example/report", client=client)


def test_academic_search_calls_only_selected_providers(agent, monkeypatch):
    seen = []
    for name in ("fetch_arxiv", "fetch_semantic_scholar_hot", "fetch_openalex_hot", "fetch_hf_search",
                 "fetch_crossref", "fetch_pubmed", "fetch_europepmc", "fetch_doaj"):
        monkeypatch.setattr(A.T.services, name, lambda *a, **kw: pytest.fail("Unselected provider called"))
    monkeypatch.setattr(A.T.services, "fetch_openalex_hot", lambda query, year, limit, **kw:
                        seen.append((query, year, limit, kw)) or [academic(0)])
    view = execute(A.Discovery(agent, {}, {}), tool="search_papers", query="retrieval",
                   sources=["openalex"], year_from=2023, year_to=2025)
    assert view["source_ids"] == ["paper-0"]
    assert seen[0][1:3] == (2023, 3) and seen[0][3]["year_to"] == 2025
    assert callable(seen[0][3]["http_get"])


def test_academic_http_is_counted_and_exhaustion_propagates(agent, monkeypatch):
    opened = []

    def request(client, url, max_bytes):
        opened.append(url)
        client.requests += 1
        return W.Response(url, 200, {"content-type": "application/json"}, b'{"results":[]}')

    d = A.Discovery(agent, {}, {})
    with monkeypatch.context() as transport:
        transport.setattr(W.WebClient, "_request", request)
        view = execute(d, tool="search_papers", query="retrieval models", sources=["openalex"])
    assert view["total"] == 0 and d.state["http_requests"] == 1
    assert "search=retrieval+models" in opened[0]
    # Exercise the real GET admission guard on the next search.
    d.client.max_requests = 1
    with pytest.raises(W.WebLimit, match="http_request_limit"):
        execute(d, tool="search_papers", query="other models", sources=["openalex"])
    assert d.state["http_requests"] == 1


def test_academic_rate_limit_skips_immediate_retry_and_reports_failure(agent, monkeypatch):
    def request(client, url, max_bytes):
        client.requests += 1
        return W.Response(url, 429, {"content-type": "application/json"}, b'{"error":"rate limited"}')

    monkeypatch.setattr(W.WebClient, "_request", request)
    monkeypatch.setattr(A.T.services.time, "sleep", lambda _: pytest.fail("Unexpected retry sleep"))
    d = A.Discovery(agent, {}, {})
    view = execute(d, tool="search_papers", query="retrieval", sources=["semantic"])
    assert d.state["http_requests"] == 1 and view["total"] == 0
    assert len(view["errors"]) == 1 and "429" in view["errors"][0]
    assert view["retrieval_status"] == "rate_limited" and not d.state["search_cache"]


@pytest.mark.parametrize("header,expected", [
    ("0", 100), (" 45 ", 145), (None, 160), ("garbage", 160),
    ("Thu, 01 Jan 1970 00:02:00 GMT", 120), ("Thu, 01 Jan 1970 00:01:00 GMT", 100),
])
def test_academic_retry_after_uses_seconds_or_absolute_time(header, expected):
    assert A._retry_at(header, 100) == expected


def test_academic_cooldown_survives_resume_and_does_not_block_other_hosts(agent, monkeypatch):
    now = 100
    monkeypatch.setattr(A, "time", SimpleNamespace(monotonic=A.time.monotonic, time=lambda: now))
    opened = []

    def request(client, url, max_bytes):
        client.requests += 1
        opened.append(A.urlsplit(url).hostname)
        if len(opened) == 1:
            return W.Response(url, 429, {"retry-after": "30"}, b"")
        return W.Response(url, 200, {"content-type": "application/json"}, b'{"results":[],"data":[]}')

    monkeypatch.setattr(W.WebClient, "_request", request)
    action = dict(tool="search_papers", query="retrieval", sources=["openalex"])
    d = A.Discovery(agent, {}, {})
    assert execute(d, **action)["retrieval_status"] == "rate_limited"
    # An older checkpoint may have persisted the failed search as a cache hit.
    step = d.state["steps"][0]
    d.state["search_cache"][A._search_key(step["action"])] = step["result"]
    d.save()
    resumed = A.Discovery(agent, {}, {})
    assert not resumed.state["search_cache"]
    assert not resumed._can_retry_search(step)
    assert execute(resumed, **action)["retrieval_status"] == "rate_limited"
    assert resumed.state["query_count"] == resumed.state["http_requests"] == 1
    execute(resumed, **dict(action, sources=["semantic", "openalex"]))
    assert len(opened) == 2 and opened[0] != opened[1]
    now += 30
    agent.ask = lambda *a, **kw: json.dumps({"actions": [action]})
    assert resumed._decide()[0]["tool"] == "search_papers"
    assert execute(resumed, **action)["retrieval_status"] != "rate_limited"
    assert len(opened) == 3 and opened[0] == opened[2]
    assert resumed.state["http_requests"] == resumed.state["query_count"] == 3
    assert execute(resumed, **action)["cache_hit"]
    assert len(opened) == 3 and not resumed.state["academic_retry_at"]


@pytest.mark.parametrize("failure", [CrewStopped, BudgetExhausted, W.WebLimit])
def test_academic_provider_cannot_swallow_stop_or_budget(failure, monkeypatch):
    monkeypatch.setattr(A.T.services, "fetch_doaj", lambda *a, **kw: (_ for _ in ()).throw(failure("stop now")))
    with pytest.raises(failure, match="stop now"):
        A.T.tool_search_papers("retrieval", sources=["doaj"])


def test_planner_observes_feedback_about_ignored_unsupported_arguments(agent, monkeypatch):
    monkeypatch.setattr(W, "fetch", lambda *a, **kw: fetched())
    decisions = iter([{"actions": [{"tool": "read_url", "url": "https://public.example/report", "max_pages": 999}]},
                      {"complete": True}])
    prompts = []

    def ask(*args, **kwargs):
        prompts.append(json.loads(args[2][-1]["content"]))
        return json.dumps(next(decisions))

    agent.ask = ask
    A.run(agent, {}, {})
    assert "max_pages" in prompts[1]["tool_feedback"][0]


def test_http_final_chunk_does_not_touch_a_socket_already_closed_at_eof(monkeypatch):
    state = {"closed": False, "timeouts": 0}

    class Transport:
        def settimeout(self, timeout):
            if state["closed"]:
                raise OSError(10038, "An operation was attempted on something that is not a socket")
            state["timeouts"] += 1

    class Response:
        status = 200

        def getheaders(self):
            return [("Content-Type", "text/plain"), ("Content-Length", "4")]

        def isclosed(self):
            return state["closed"]

        def read1(self, size):
            state["closed"] = True
            return b"body"

    class Connection:
        def __init__(self, *args, **kwargs):
            self.sock = None

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(W, "_addresses", lambda *a: ["93.184.216.34"])
    monkeypatch.setattr(W.socket, "create_connection", lambda *a, **kw: Transport())
    monkeypatch.setattr(W.http.client, "HTTPConnection", Connection)
    response = W.WebClient().get("http://public.example/report", robots=False)
    assert response.data == b"body" and state["timeouts"] == 1


@pytest.mark.parametrize("query,expected", [
    ('site:arxiv.org "Attention Is All You Need"', ["https://arxiv.org/abs/1706.03762"]),
    ('attention -site:youtube.com', ["https://arxiv.org/abs/1706.03762"]),
    ('attention site:arxiv.org.evil.example', []),
])
def test_search_enforces_explicit_site_scope_when_a_backend_ignores_it(query, expected):
    class Client:
        def check(self):
            pass

        def get(self, url, **kwargs):
            if "duckduckgo" in url:
                return W.Response(url, 202, {}, b"challenge")
            return W.Response(url, 200, {}, b'<rss><channel>'
                b'<item><title>Attention music video</title><link>https://www.youtube.com/video</link></item>'
                b'<item><title>Attention Is All You Need</title><link>https://arxiv.org/abs/1706.03762</link></item>'
                b'</channel></rss>')

    rows, errors = W.search(query, client=Client())
    assert [r["url"] for r in rows] == expected
    assert any("202" in error for error in errors)
    if not expected:
        assert any("site_filter" in error for error in errors)
