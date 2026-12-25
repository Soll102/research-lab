"""Focused offline checks for bounded autonomous web discovery."""
from pathlib import Path
import hashlib
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_web as W, crew_tools as T, crew_autonomous as A
from core import crew_literature as L, crew_graph as G, crew_state as CS, storage
from core.crew import Crew, CrewStopped


def test_public_url_rejects_internal_destinations():
    assert not W._public_url("http://127.0.0.1/private")
    assert not W._public_url("http://localhost:8080/private")
    assert not W._public_url("file:///C:/secret.txt")


def test_page_parser_keeps_article_text_and_bounded_links():
    parser = W._PageParser()
    parser.feed("""<html><head><title>Research page</title></head>
        <body><script>ignore()</script><article><h1>Heading</h1>
        <p>This is useful public research text with enough words for extraction.</p>
        <a href='https://example.org/next'>Read next</a></article></body></html>""")
    assert "Research page" in " ".join(parser.title)
    assert "useful public research text" in W._clean_text("".join(parser.text))
    assert parser.links == [("https://example.org/next", "Read next")]


def test_discover_is_bounded_and_records_receipt(monkeypatch):
    first = {"id": "web-one", "source": "Web", "title": "One", "url": "https://one.example/",
             "extended": "A source text with enough words for a bounded test.",
             "content_sha256": "a"}
    second = {"id": "web-two", "source": "Web", "title": "Two", "url": "https://two.example/",
              "extended": "Another source text with enough words for a bounded test.",
              "content_sha256": "b"}
    monkeypatch.setattr(W, "search", lambda *args, **kwargs: ([{"url": first["url"], "title": "One"}], []))
    monkeypatch.setattr(W, "fetch", lambda url, **kwargs:
                        W._Fetch(first if url == first["url"] else second,
                                  [second["url"]] if url == first["url"] else []))
    records, errors, receipt = W.discover("bounded query", max_results=2, max_pages=2, max_depth=1)
    assert [row["id"] for row in records] == ["web-one", "web-two"]
    assert not errors
    assert receipt["retrieved"] == 2
    assert receipt["attempts"][1]["parent"] == first["url"]


def test_tool_search_papers_web_lane_is_opt_in_for_low_level_callers(monkeypatch):
    for name in ("fetch_arxiv", "fetch_semantic_scholar_hot", "fetch_openalex_hot",
                 "fetch_hf_search", "fetch_crossref", "fetch_pubmed",
                 "fetch_europepmc", "fetch_doaj"):
        monkeypatch.setattr(T.services, name, lambda *args, **kwargs: [])
    page = {"id": "web-1", "source": "Web", "title": "Public page",
            "url": "https://example.org/page", "abstract": "A public page abstract.",
            "extended": "A public page excerpt with enough source text."}
    calls = []
    monkeypatch.setattr(T.crew_web, "discover",
                        lambda query, **kwargs: (calls.append(query) or ([page], [], {"query": query})))
    papers, errors = T.tool_search_papers("autonomous research", include_web=True,
                                         web_audit=[])
    assert [paper["source"] for paper in papers] == ["Web"]
    assert errors == []
    assert calls == ["autonomous research"]


@pytest.fixture
def crew(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    return Crew("Compare public observations of urban warming", "unused-test-key", out_dir=tmp_path / "run",
                workspace_base=tmp_path, autonomous_web=True, run_experiments=False,
                task_kind="research", budget_mode="eco")


def page(url="https://climate.example/report", text="Published observations describe urban warming trends. " * 8):
    return W._Fetch({"id": "web-" + hashlib.sha256(url.encode()).hexdigest()[:20], "source": "Web",
                     "title": "Observed urban warming", "url": url, "authors": [], "published": "2026-11-01",
                     "abstract": text[:500], "extended": text, "http_status": 200,
                     "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
                     "raw_sha256": hashlib.sha256(text.encode()).hexdigest(), "bytes": len(text.encode()),
                     "retrieved_at": "2026-12-05T00:00:00+00:00", "kind": "web_page"}, [])


def scripted(crew, decisions):
    seen = []
    def ask(role, stage, messages, **kwargs):
        seen.append(json.loads(messages[-1]["content"]))
        return json.dumps(next(decisions))
    crew.ask = ask
    return seen


def test_planner_observes_sources_and_researches_new_gaps(crew, monkeypatch):
    queries = []
    def search(query, **kwargs):
        queries.append(query)
        return [{"url": f"https://climate.example/{len(queries)}", "title": "Evidence"}], []
    monkeypatch.setattr(W, "search", search)
    monkeypatch.setattr(W, "fetch", lambda url, **kw: page(url, ("Measured " + url + " ") * 10))
    observed = scripted(crew, iter([
        {"actions": [{"tool": "search_web", "query": "urban warming evidence"}]},
        {"actions": [{"tool": "read_url", "url": "https://climate.example/1"}]},
        {"actions": [{"tool": "search_web", "query": "urban warming counterevidence"}], "gaps": ["Contrary findings"]},
        {"actions": [{"tool": "read_url", "url": "https://climate.example/2"}]},
        {"complete": True, "gaps": [], "reason": "Primary and contrary observations read"},
    ]))
    state = A.run(crew, {}, {"queries": ["urban warming"]})
    assert queries == ["urban warming evidence", "urban warming counterevidence"]
    assert len(state["steps"]) == 4 and len(state["sources"]) == 2
    assert observed[2]["sources"][0]["excerpt"].startswith("Measured")
    assert state["stop_reason"] == "model_coverage_assessment"
    assert state["gaps"] == []
    assert (crew.dir / state["sources"][0]["snapshot"]).is_file()


def test_stop_and_resume_keep_completed_tool_receipts(crew, monkeypatch):
    searches, fetches = [], []
    url = "https://climate.example/report"
    monkeypatch.setattr(W, "search", lambda query, **kwargs: (searches.append(query) or ([{"url": url}], [])))
    def interrupted(target, **kwargs):
        fetches.append(target)
        if len(fetches) == 1:
            raise CrewStopped("Stop")
        return page(target)
    monkeypatch.setattr(W, "fetch", interrupted)
    scripted(crew, iter([
        {"actions": [{"tool": "search_web", "query": "urban warming"}, {"tool": "read_url", "url": url}]},
    ]))
    with pytest.raises(CrewStopped):
        A.run(crew, {}, {"queries": ["urban warming"]})
    saved = json.loads((crew.dir / A.STATE_FILE).read_text())
    assert len(saved["steps"]) == 1 and saved["status"] == "running"
    assert saved["pending"][0]["tool"] == "read_url"
    scripted(crew, iter([{"complete": True, "gaps": []}]))
    result = A.run(crew, {}, {"queries": ["urban warming"]})
    assert searches == ["urban warming"]
    assert fetches == [url, url]  # Only the interrupted fetch is retried.
    assert len(result["sources"]) == 1


def test_modified_snapshot_is_rejected_before_resume(crew, monkeypatch):
    url = "https://climate.example/report"
    monkeypatch.setattr(W, "fetch", lambda *a, **k: page())
    scripted(crew, iter([{"actions": [{"tool": "read_url", "url": url}]}, {"complete": True, "gaps": []}]))
    state = A.run(crew, {}, {"queries": []})
    (crew.dir / state["sources"][0]["snapshot"]).write_text("modified")
    crew.ask = lambda *a, **k: pytest.fail("Model called before snapshot verification")
    with pytest.raises(ValueError, match="snapshot changed"):
        A.run(crew, {}, {"queries": []})


def test_search_snippet_alone_cannot_enter_evidence_pool(crew, monkeypatch):
    monkeypatch.setattr(W, "search", lambda *a, **k: ([{"url": "https://climate.example/report", "snippet": "Unverified"}], []))
    monkeypatch.setattr(W, "fetch", lambda *a, **k: W._Fetch(None, [], "http_403"))
    scripted(crew, iter([{"actions": [{"tool": "search_web", "query": "warming"}]}] + [{"complete": True}] * 20))
    state = A.run(crew, {}, {"queries": ["warming"]})
    assert state["sources"] == []
    assert state["stop_reason"] != "model_coverage_assessment"
    assert state["gaps"]


def test_collect_data_freezes_complete_bytes_for_local_analysis(crew, monkeypatch):
    data = b"year,temperature\n2024,1.2\n2025,1.3\n"
    result = page("https://climate.example/data.csv", data.decode())
    result.data, result.extension = data, ".csv"
    result.record["kind"] = "web_dataset"
    monkeypatch.setattr(W, "fetch", lambda *a, **k: result)
    scripted(crew, iter([{"actions": [{"tool": "collect_data", "url": result.record["url"]}]},
                         {"complete": True, "gaps": []}]))
    state = A.run(crew, {}, {"queries": []})
    snapshot = crew.local_inputs[0]
    assert (crew.dir / snapshot["snapshot"]).read_bytes() == data
    assert snapshot["sha256"] == hashlib.sha256(data).hexdigest()
    assert snapshot["provenance"] == "retrieved_public_data_unvalidated"
    assert state["sources"][0]["data_snapshot"] == snapshot["snapshot"]


def test_autonomous_dag_inventories_data_after_collection():
    nodes = G.nodes_for_kind("research", allow_code=False, autonomous=True)
    assert "literature" in next(node for node in nodes if node.name == "data").deps
    assert not any(node.name == "experiment" for node in nodes)


def test_autonomous_resume_option_survives_without_long_run(crew):
    CS.checkpoint(crew, {"question": crew.question}, completed_nodes=[])
    restored = CS.resume(crew.dir, "new-test-key")
    assert restored.autonomous_web and not restored.long_run and not restored.allow_run


def test_search_parses_nested_result_title_and_unwraps_redirect():
    parser = W._SearchParser()
    parser.feed('<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fpaper">'
                'A <b>primary</b> source</a>')
    assert parser.results[0]["url"] == "https://example.org/paper"
    assert "primary" in parser.results[0]["title"]


class FakeClient(W.WebClient):
    def __init__(self, replies):
        super().__init__()
        self.replies, self.seen = replies, []

    def _request(self, url, max_bytes):
        self.seen.append(url)
        self.requests += 1
        value = self.replies[url]
        return W.Response(url, value[0], value[1], value[2])


def test_robots_rules_are_evaluated_per_path():
    base = "https://public.example"
    client = FakeClient({base + "/robots.txt": (200, {}, b"User-agent: *\nDisallow: /private\n"),
                         base + "/allowed": (200, {}, b"allowed")})
    client.get(base + "/allowed")
    with pytest.raises(ValueError, match="robots_denied"):
        client.get(base + "/private")
    assert client.seen.count(base + "/robots.txt") == 1
    assert base + "/private" not in client.seen


def test_fetch_extracts_source_metadata_and_ignores_navigation():
    url = "https://public.example/report"
    html = (b'<title>Climate Report</title><meta property="article:published_time" content="2025-01-02T10:00:00Z">'
            b'<nav>Ignore navigation</nav><article><p>' + b'Observed source text. ' * 30 + b'</p>'
            b'<a href="/data.csv">Data</a></article>')
    client = FakeClient({"https://public.example/robots.txt": (404, {}, b""),
                         url: (200, {"content-type": "text/html"}, html)})
    result = W.fetch(url, client=client)
    assert result.record["published"] == "2025-01-02"
    assert "navigation" not in result.record["extended"]
    assert result.links == ["https://public.example/data.csv"]
    assert result.record["content_sha256"] == hashlib.sha256(result.record["extended"].encode()).hexdigest()


def test_pdf_and_non_text_downloads_cannot_be_misreported_as_sources():
    url = "https://public.example/download.exe"
    client = FakeClient({"https://public.example/robots.txt": (404, {}, b""),
                         url: (200, {"content-type": "application/octet-stream"}, b"MZbinary")})
    result = W.fetch(url, client=client)
    assert not result.record and result.error.startswith("unsupported_content_type")


def test_web_content_flows_into_selection_and_source_map(crew, monkeypatch):
    url = "https://climate.example/report"
    monkeypatch.setattr(W, "fetch", lambda *a, **k: page(url))
    scripted(crew, iter([
        {"themes": [{"name": "Observed warming", "queries": ["urban warming"]}]},
        {"actions": [{"tool": "read_url", "url": url}]},
        {"complete": True, "gaps": []},
    ]))
    from core import crew_rerank as RR, crew_evidence as E
    monkeypatch.setattr(RR, "judge_with_roles", lambda papers, *a: [{"id": papers[0]["id"], "score": 5}])
    crew.stage2_literature = lambda **kwargs: "Source-based synthesis"
    output = G.node_literature(crew, {})
    assert output["papers"] == 1 and output["discovery"]["actions"] == 1
    assert output["discovery"]["candidate_count"] == 1
    assert output["discovery"]["search_issue_count"] == 0
    mapped = L.current_map(crew)["entries"][0]
    assert mapped["identity_status"] == "retrieved_web_content"
    assert E.build_sources(crew)[0]["provenance"] == "retrieved_public_web_unvalidated"
    assert "Collected Public Sources" in G.node_data(crew, {})["data_text"]


def test_request_pins_validated_dns_answer_and_preserves_host(monkeypatch):
    connections, resolutions, requests = [], [], []
    class Transport:
        def settimeout(self, timeout):
            pass
    class RawResponse:
        status = 200
        def getheaders(self):
            return [("Content-Type", "text/plain")]
        def isclosed(self):
            return False
        def read1(self, size):
            return b""
    class Connection:
        def __init__(self, host, port, **kw):
            self.sock = None
        def request(self, method, path, headers):
            requests.append((path, headers))
        def getresponse(self):
            return RawResponse()
        def close(self):
            pass
    def resolve(host, port, **kw):
        resolutions.append(host)
        # A second resolution would be a rebinding attempt.
        return [(2, 1, 6, "", ("93.184.216.34" if len(resolutions) == 1 else "127.0.0.1", port))]
    monkeypatch.setattr(W.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(W.socket, "create_connection", lambda address, **kw: connections.append(address) or Transport())
    monkeypatch.setattr(W.http.client, "HTTPConnection", Connection)
    result = W.WebClient().get("http://public.example/report", robots=False)
    assert result.status == 200
    assert resolutions == ["public.example"]
    assert connections == [("93.184.216.34", 80)]
    assert requests[0][1]["Host"] == "public.example"


def test_redirect_cannot_open_private_address(monkeypatch):
    opened = []
    class Transport:
        def settimeout(self, timeout):
            pass
    class Connection:
        def __init__(self, *a, **k):
            self.sock = None
        def request(self, *a, **k):
            pass
        def getresponse(self):
            class Redirect:
                status = 302
                def getheaders(self):
                    return [("Location", "http://127.0.0.1/secret")]
            return Redirect()
        def close(self):
            pass
    monkeypatch.setattr(W.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 80))])
    monkeypatch.setattr(W.socket, "create_connection", lambda address, **kw: opened.append(address) or Transport())
    monkeypatch.setattr(W.http.client, "HTTPConnection", Connection)
    with pytest.raises(ValueError, match="blocked_non_public"):
        W.WebClient().get("http://public.example/report", robots=False)
    assert len(opened) == 1


@pytest.mark.parametrize("data,mime,extension,items", [
    (b'[{"temperature":1.2},{"temperature":1.3}]', "application/json", ".json", 2),
    (b"year,temp\n2024,1.2\n2025,1.3\n", "text/csv", ".csv", 2),
])
def test_structured_data_is_parsed_before_registration(data, mime, extension, items):
    url = "https://public.example/data" + extension
    client = FakeClient({"https://public.example/robots.txt": (404, {}, b""),
                         url: (200, {"content-type": mime}, data)})
    result = W.fetch(url, client=client)
    assert result.data == data and result.extension == extension
    profile = result.record["data_profile"]
    assert profile.get("items", profile.get("data_rows")) == items


def test_malformed_json_is_an_observed_error():
    url = "https://public.example/data.json"
    client = FakeClient({"https://public.example/robots.txt": (404, {}, b""),
                         url: (200, {"content-type": "application/json"}, b'{"unfinished":')})
    result = W.fetch(url, client=client)
    assert result.record is None and "JSONDecodeError" in result.error


def test_http_and_action_budgets_cannot_be_expanded_by_model(crew, monkeypatch):
    with pytest.raises(W.WebLimit, match="http_request_limit"):
        W.WebClient(max_requests=0).get("https://public.example/", robots=False)
    monkeypatch.setitem(A.LIMITS, "eco", {"actions": 3, "pages": 2, "queries": 1,
                                         "seconds": 30, "http_requests": 8})
    monkeypatch.setattr(W, "fetch", lambda *a, **kw: W._Fetch(None, [], "http_403"))
    scripted(crew, iter([{"actions": [{"tool": "read_url", "url": f"https://public.example/{i}",
                                      "max_pages": 100000}]} for i in range(10)]))
    state = A.run(crew, {}, {"queries": []})
    assert len(state["steps"]) == 3 and state["page_count"] == 2
    assert state["stop_reason"] == "action_limit" and state["gaps"]


def test_quota_exhaustion_is_not_converted_to_search_failure(crew):
    from core.budget import BudgetExhausted
    crew.ask = lambda *a, **k: (_ for _ in ()).throw(BudgetExhausted("quota"))
    with pytest.raises(BudgetExhausted):
        A.run(crew, {}, {"queries": []})
    saved = json.loads((crew.dir / A.STATE_FILE).read_text())
    assert saved["status"] == "running"


def test_survey_gate_warns_before_writing_without_usable_text(crew):
    crew.article_quality = True
    crew.task_kind = "survey"
    crew.papers = []
    discovery = {"candidate_count": 3, "search_issue_count": 19,
                 "gaps": ["Sensitive query details should stay out of the summary"]}
    gate = G._gate_payload(crew, "literature", {"discovery": discovery})
    assert "0 papers kept" in gate["summary"]
    assert "3 candidates" in gate["summary"]
    assert "19 search issues" in gate["summary"]
    assert "evidence-gap brief" in gate["summary"]
    assert "Sensitive" not in gate["summary"]
    assert "01b_pool.json" in gate["artifacts"]
    legacy = G._gate_payload(crew, "literature", {"discovery": {"sources": 3}})
    assert "evidence-gap brief" in legacy["summary"]
    assert "candidates" not in legacy["summary"]
    crew.papers = [{"title": "Source", "abstract": "Published observations"}]
    assert "evidence-gap brief" not in G._gate_payload(crew, "literature", {})["summary"]
    crew.task_kind = "paper"
    crew.papers = []
    assert "evidence-gap brief" not in G._gate_payload(crew, "literature", {})["summary"]


def test_readiness_retains_collection_gaps(crew):
    from core import crew_protocol as P
    result = P.readiness(crew, {"verdict": "Accept", "review": {"must_fix": []},
                               "discovery": {"gaps": ["No independent measurement available"]}}, {"passed": True})
    assert result["state"] == "needs_review"
    assert any("independent measurement" in reason for reason in result["reasons"])
