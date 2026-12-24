"""Offline regressions for source coverage and provider vs local response failures."""
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget, config, crew, services, storage
from core.run_budget import RunBudget

MODEL = config.DEFAULT_MODEL
WRITER = ("writer", "bao-cao", [{"role": "user", "content": "Draft a section."}])


@pytest.fixture
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    waits = []
    now = [time.monotonic()]

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    clock = SimpleNamespace(monotonic=lambda: now[0], time=time.time, strftime=time.strftime)
    monkeypatch.setattr(crew, "time", clock)
    monkeypatch.setattr(services, "time", clock)
    monkeypatch.setattr(crew.Crew, "_nap", lambda self, seconds: sleep(seconds))
    monkeypatch.setattr(budget, "BUDGET", budget.Budget(clock=clock.monotonic, sleep=sleep))
    monkeypatch.setattr(services.requests, "get", lambda *a, **kw: pytest.fail("Unexpected HTTP GET"))
    post = Mock(side_effect=AssertionError("Unexpected POST"))
    monkeypatch.setattr(services.requests, "post", post)
    c = crew.Crew("What variants were compared?", "offline-key", out_dir=tmp_path / "run",
                  workspace_base=tmp_path, long_run=True, context_chars=30000, retention="full_log",
                  role_models={"writer": [MODEL], "synthesize": [MODEL]},
                  max_requests=10, production_budget=RunBudget(250000, 10))
    return c, post, waits


def response(content="Completed", status=200, retry_after=None):
    r = services.requests.Response()
    r.status_code = status
    if retry_after is not None:
        r.headers["Retry-After"] = str(retry_after)
    payload = ({"error": {"message": "Overloaded"}} if status != 200 else
               {"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20}})
    r._content = json.dumps(payload).encode()
    r._content_consumed = True
    return r


def test_rejected_json_charges_usage_but_next_task_has_no_provider_wait(offline, monkeypatch):
    c, post, waits = offline
    health_failure = Mock()
    monkeypatch.setattr(services, "_record_model_failure", health_failure)
    # The second JSON error mentions "char 429". It is not a rate limit.
    post.side_effect = [response('{"missing":'), response(" " * 429 + "?"), response()]
    with pytest.raises(crew.CrewError, match="Invalid response for writer"):
        c.ask(*WRITER, max_try=1, response_validator=json.loads)
    assert c.calls == 2 and c.tokens == 240
    assert not c._blocked_models and not c._blocked_roles and not c._model_dispatch_gaps
    assert budget.BUDGET._cooldown_left(MODEL) == 0
    assert c.ask(*WRITER, max_try=1) == "Completed"
    assert waits == [] and post.call_count == c.calls == 3
    assert c.production_budget.snapshot()["actual_tokens"] == 360
    health_failure.assert_not_called()
    files = sorted((c.dir / "context").glob("response-*.json"))
    logs = [json.loads(p.read_text(encoding="utf8")) for p in files]
    assert [row["outcome"] for row in logs] == ["invalid_response", "invalid_response", "complete"]
    assert "char 429" in logs[1]["error"]


def test_genuine_429_keeps_backoff_and_respects_last_retry_after(offline):
    c, post, waits = offline
    post.side_effect = [response(status=429), response(status=429), response(status=429, retry_after=95)]
    with pytest.raises(crew.CrewError):
        c.ask(*WRITER, max_try=1)
    assert waits == [30, 60] and c.calls == post.call_count == 3
    assert budget.BUDGET._cooldown_left(MODEL) == pytest.approx(95)
    assert c.production_budget.snapshot()["requests"] == 3


def test_transport_error_still_cools_model(offline):
    c, post, _ = offline
    post.side_effect = services.requests.ConnectionError("offline transport unavailable")
    with pytest.raises(crew.CrewError):
        c.ask(*WRITER, max_try=1)
    assert budget.BUDGET._cooldown_left(MODEL) > 0


def test_abstract_tail_and_source_coverage_are_visible_in_actual_request(offline):
    c, post, _ = offline
    post.side_effect = [response("The paper compared two variants [1].")]
    abstract = "Background. " * 130 + "RAG-Sequence and RAG-Token were compared."
    extended = "Background. " * 4800 + "Calibration matters for held-out data."
    c.papers = [{"title": "Retrieval", "abstract": abstract, "extended": extended}]
    c.stage2_literature(focus="Calibration")
    request = next((c.dir / "context").glob("request-*.json"))
    logged = json.loads(request.read_text(encoding="utf8"))
    payload = post.call_args.kwargs["json"]
    assert "source_coverage" not in payload
    content = payload["messages"][-1]["content"]
    assert abstract in content and "Calibration matters" in content
    assert logged["trimmed"] is False
    coverage = logged["source_coverage"]
    assert coverage["truncated"] is True
    assert coverage["packed_chars"] <= coverage["budget_chars"] <= c.context_chars
    sources = coverage["sources"]
    assert sources["paper [1]/abstract"]["truncated"] is False
    assert sources["paper [1]/abstract"]["included_chars"] == len(abstract)
    selected = sources["paper [1]/extended"]
    assert selected["truncated"] is True
    assert selected["included_chars"] < len(extended)
    assert sum(b - a for a, b in selected["ranges"]) == selected["included_chars"]
    assert all(f"[paper [1]/extended chars {a}:{b}]\n{extended[a:b]}" in content
               for a, b in selected["ranges"])


def test_overflow_uses_relevant_snippets_not_a_prefix():
    abstract = "neutral " * 2000 + "Critical calibration result."
    papers = [{"abstract": abstract}, {"abstract": "Control result."}]
    text, trace = crew._pack_literature_sources(papers, "calibration", 4000)
    assert len(text) <= 4000
    assert "Critical calibration result." in text and "Control result." in text
    assert trace["sources"]["paper [1]/abstract"]["truncated"]
    assert not trace["sources"]["paper [2]/abstract"]["truncated"]


def test_crowded_abstracts_keep_matched_tails_within_the_source_budget():
    papers = [{"abstract": "Background. " * 120 + f"Calibration result {i}."} for i in range(20)]
    text, trace = crew._pack_literature_sources(papers, "Calibration", 14000)
    assert trace["packed_chars"] == len(text) <= trace["budget_chars"]
    for i, paper in enumerate(papers):
        assert f"Calibration result {i}." in text
        row = trace["sources"][f"paper [{i + 1}]/abstract"]
        assert row["truncated"] and len(row["ranges"]) == 1
        start, end = row["ranges"][0]
        marker = f"[paper [{i + 1}]/abstract chars {start}:{end}]\n"
        assert marker + paper["abstract"][start:end] in text
