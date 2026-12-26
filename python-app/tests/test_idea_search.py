"""Project literature search through real adapters with synthetic HTTP responses."""
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_imported_citations, idea_search as search, research_project as P, run_spec


def response(url, **kw):
    assert kw["allow_redirects"] is False
    assert set(kw["headers"]) == {"User-Agent"}
    title = "Measuring urban tree canopy"
    if "openalex" in url:
        data = {"results": [{"id": "https://openalex.org/W1", "title": title,
                             "doi": "https://doi.org/10.1000/example",
                             "abstract_inverted_index": {"Tree": [0], "canopy": [1]}},
                            {"id": "https://openalex.org/W9", "title": "Unrelated book"}]}
    else:
        data = {"message": {"items": [
            {"title": [title], "DOI": "10.1000/example"},
            {"title": ["Urban tree inventories"], "DOI": "10.1000/inventory"}]}}
    result = requests.Response()
    result.status_code = 200
    result._content = json.dumps(data).encode()
    result._content_consumed = True
    return result


@pytest.fixture
def project(tmp_path):
    item = dict(schema=1, project_id="trees", question="How to measure urban tree canopy?",
                mode="literature_synthesis", materials=[])
    (tmp_path / "trees.json").write_bytes(P.canonical(item))
    return tmp_path, "trees.json", item


def test_local_plan_bounds_and_unicode(monkeypatch):
    monkeypatch.setattr(requests, "get", Mock(side_effect=AssertionError("local only")))
    queries = search.suggest_queries("Đo độ che phủ của cây xanh trong đô thị")
    assert 2 <= len(set(queries)) <= 3
    assert any(not q.isascii() for q in queries)
    assert search.plan(["  Urban  trees ", "urban trees"], ["Crossref"]).queries == ("Urban trees",)
    for lines, providers in [(["   "], ["OpenAlex"]), (["trees"], []),
                             (["trees"], ["https://example.org"]), (["a", "b", "c", "d"], ["Crossref"]),
                             (["z" * 201], ["Crossref"])]:
        with pytest.raises(ValueError):
            search.plan(lines, providers)


def test_plan_to_source_bundle_reopens_without_resending(project, monkeypatch):
    send = Mock(side_effect=response)
    monkeypatch.setattr(requests, "get", send)
    job = search.ProjectSearch(*project)
    p = search.plan(["urban tree canopy"], search.PROVIDERS)
    state = job.run(p)
    assert state["status"] == "complete" and len(state["papers"]) == 2
    assert state["papers"][0]["abstract"] == "Tree canopy"
    assert send.call_count == 2
    assert send.call_args_list[0].kwargs["params"]["search"] == p.queries[0]
    assert send.call_args_list[1].kwargs["params"]["query.bibliographic"] == p.queries[0]
    assert search.ProjectSearch(*project).load() == state
    assert search.ProjectSearch(*project).run(p) == state
    assert send.call_count == 2
    path = job.reference_file(state["papers"])
    rows, fmt = crew_imported_citations.parse_material(path.read_text(encoding="utf8"))
    assert fmt == "json" and len(rows) == 2 and all(row["id"] for row in rows)
    assert P.load_project(*project[:2]) == project[2]


def test_stop_resume_and_stale_project(project, monkeypatch):
    send = Mock(side_effect=response)
    monkeypatch.setattr(requests, "get", send)
    p = search.plan(["urban canopy", "trees inventory"], search.PROVIDERS)
    state = search.ProjectSearch(*project).run(p, stopped=lambda: send.call_count == 1)
    assert state["status"] == "stopped" and send.call_count == 1
    job = search.ProjectSearch(*project)
    state = job.run(p)
    assert send.call_count == 4 and len(state["steps"]) == 4
    (project[0] / project[1]).write_bytes(P.canonical(dict(project[2], question="Changed")))
    with pytest.raises(ValueError):
        job.run(p, fresh=True)
    with pytest.raises(ValueError):
        job.reference_file(state["papers"])
    assert send.call_count == 4


def test_provider_failure_uses_remaining_budget_without_http_retries(project, monkeypatch):
    def fail_first(url, **kw):
        if "openalex" in url:
            raise requests.Timeout("private error text")
        return response(url, **kw)
    send = Mock(side_effect=fail_first)
    monkeypatch.setattr(requests, "get", send)
    job = search.ProjectSearch(*project)
    state = job.run(search.plan(["urban canopy"], search.PROVIDERS))
    assert state["status"] == "partial" and state["papers"]
    assert send.call_count == 2 and "private error" not in str(state)


def test_switched_workspace_aborts_before_next_send(project, monkeypatch):
    run_spec.initialize_workspace_identity(project[0])
    job = search.ProjectSearch(*project)
    def swap(url, **kw):
        marker = project[0] / run_spec.IDENTITY_FILE
        marker.write_bytes(run_spec.identity_bytes(run_spec.new_workspace_identity()))
        return response(url, **kw)
    send = Mock(side_effect=swap)
    monkeypatch.setattr(requests, "get", send)
    with pytest.raises(ValueError):
        job.run(search.plan(["trees"], search.PROVIDERS))
    assert send.call_count == 1


def test_no_automatic_replay_after_interruption(project, monkeypatch):
    send = Mock(side_effect=KeyboardInterrupt)
    monkeypatch.setattr(requests, "get", send)
    p = search.plan(["urban canopy"], search.PROVIDERS)
    with pytest.raises(KeyboardInterrupt):
        search.ProjectSearch(*project).run(p)
    send.side_effect = response
    state = search.ProjectSearch(*project).run(p)
    assert send.call_count == 2 and "crossref" in send.call_args.args[0]
    assert state["status"] == "partial" and len(state["steps"]) == 2


def test_early_completion_and_reference_provenance(project, monkeypatch):
    def full(url, **kw):
        r = response(url, **kw)
        r._content = json.dumps({"message": {"items": [
            {"title": [f"Urban canopy sample {i}"], "DOI": f"10.1000/{i}"} for i in range(12)
        ]}}).encode()
        return r
    send = Mock(side_effect=full)
    monkeypatch.setattr(requests, "get", send)
    job = search.ProjectSearch(*project)
    state = job.run(search.plan(["urban canopy", "urban canopy review"], ["Crossref"]))
    assert len(state["papers"]) == 10 and send.call_count == 1
    assert state["papers"][0]["id"] in state["steps"][0]["ids"]
    path = job.reference_file(state["papers"][:2])
    sources, _, issues = crew_imported_citations.collect({"materials": [
        {"id": "found", "role": "reference", "content": path.read_text(encoding="utf8")}]})
    assert len(sources) == 2 and not issues
    assert all(row["citation_status"] == "bibliography_only" for row in sources)


def test_redirects_and_large_offsets_cannot_expand_scope(project, monkeypatch):
    def redirect(url, **kw):
        r = response(url, **kw)
        r.status_code = 302
        r.headers["Location"] = "https://example.org"
        return r
    send = Mock(side_effect=redirect)
    monkeypatch.setattr(requests, "get", send)
    job = search.ProjectSearch(*project)
    assert job.run(search.plan(["urban"], ["OpenAlex"]))["status"] == "failed"
    assert send.call_count == 1
    assert search.services._openalex_abstract({"abstract_inverted_index": {"x": [100001]}}) == ""


def test_checkpoint_conflict_and_no_silent_edit_replay(project, monkeypatch):
    send = Mock(side_effect=response)
    monkeypatch.setattr(requests, "get", send)
    first, other = search.ProjectSearch(*project), search.ProjectSearch(*project)
    p = search.plan(["urban"], ["Crossref"])
    first.run(p)
    with pytest.raises(ValueError, match="changed"):
        other.run(p)
    with pytest.raises(ValueError, match="changed"):
        first.run(search.plan(["urban survey"], ["Crossref"]))
    assert send.call_count == 1
    (project[0] / first.path).write_text("{}", encoding="utf8")
    with pytest.raises(ValueError, match="invalid"):
        search.ProjectSearch(*project).load()


def test_time_limit_and_cancel_before_dispatch(project, monkeypatch):
    send = Mock(side_effect=response)
    monkeypatch.setattr(requests, "get", send)
    job = search.ProjectSearch(*project)
    p = search.plan(["urban"], ["OpenAlex"])
    assert job.run(p, stopped=lambda: True)["status"] == "stopped"
    monkeypatch.setattr(search, "MAX_SECONDS", 0)
    assert job.run(p)["status"] == "time_limit"
    send.assert_not_called()
