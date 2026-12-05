"""Live-failure regressions: busy requests must not consume answer repair capacity."""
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
from core import budget, crew as crew_module, crew_deep, crew_manuscript, crew_results, services, storage
from core.crew import Crew, CrewError
from core.run_budget import RunBudget

MODEL = "nvidia/nemotron-3.5-super-vl:free"
MANDATORY = "test/high-reasoner:free"


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(budget, "BUDGET", budget.Budget())
    monkeypatch.setitem(budget.FREE_MODELS, MANDATORY, budget.ModelInfo(
        MANDATORY, "High reasoner", 1024000, 921600,
        reasoning_required=True, reasoning_efforts=("high",)))
    monkeypatch.setattr(services, "_NO_DISABLE_REASONING", set())
    monkeypatch.setattr(Crew, "_nap", lambda *_: None)
    monkeypatch.setattr(services.requests, "get", lambda *a, **k: pytest.fail("Unexpected HTTP GET"))
    monkeypatch.setattr(services.requests, "post", lambda *a, **k: pytest.fail("Unexpected HTTP POST"))


def response(text="A complete response.", *, status=200, finish="stop", tokens=300, reasoning=0):
    r = services.requests.Response()
    r.status_code = status
    payload = ({"error": {"message": "overloaded"}} if status == 429 else
               {"choices": [{"message": {"content": text}, "finish_reason": finish}],
                 "usage": {"prompt_tokens": 100, "completion_tokens": tokens,
                           "completion_tokens_details": {"reasoning_tokens": reasoning}}})
    r._content = json.dumps(payload).encode()
    r._content_consumed = True
    return r


def make(tmp_path, *, model=MODEL, cap=10, **kwargs):
    return Crew("Compare supplied evidence", "offline-test-key", out_dir=tmp_path / "run", workspace_base=tmp_path,
                long_run=True, role_models={"writer": [model], "benchmark_judge": [model]},
                max_requests=cap, production_budget=RunBudget(250000, cap), **kwargs)


def virtual_clock(monkeypatch):
    now, waits = [time.monotonic()], []
    clock = SimpleNamespace(monotonic=lambda: now[0], time=time.time, strftime=time.strftime)
    monkeypatch.setattr(crew_module, "time", clock)
    monkeypatch.setattr(services, "time", clock)
    def nap(self, seconds):
        waits.append(seconds)
        now[0] += seconds
    monkeypatch.setattr(Crew, "_nap", nap)
    return now, waits


@pytest.mark.parametrize("prefix", ["busy_first", "length_first"])
def test_two_busy_requests_do_not_consume_the_length_retry(tmp_path, monkeypatch, prefix):
    cut = response("A partial section", finish="length", tokens=2000)
    busy = [response(status=429), response(status=429)]
    replies = [*busy, cut] if prefix == "busy_first" else [cut, *busy]
    post = Mock(side_effect=[*replies, response()])
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path)
    assert c.ask("writer", "bao-cao", [{"role": "user", "content": "Write a complete section"}],
                 want_tokens=2000, max_try=1) == "A complete response."
    assert post.call_count == c.calls == c.requests == 4
    budgets = [call.kwargs["json"]["max_tokens"] for call in post.call_args_list]
    assert budgets[-1] > budgets[0]
    usage = c.production_budget.snapshot()
    assert usage["requests"] == 4 and usage["actual_tokens"] is None
    assert [r["usage_complete"] for r in usage["receipts"]].count(False) == 2
    logs = [json.loads(p.read_text(encoding="utf8")) for p in (c.dir / "context").glob("response-*.json")]
    assert sorted(row["outcome"] for row in logs) == ["complete", "provider_busy", "provider_busy", "truncated"]
    assert len(list((c.dir / "context").glob("truncated-*.md"))) == 1


def test_two_busy_requests_do_not_consume_the_contract_retry(tmp_path, monkeypatch):
    post = Mock(side_effect=[response(status=429), response(status=429), response("Invalid section"), response()])
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path)
    def validate(raw):
        if raw == "Invalid section":
            raise ValueError("Section contract requires substantive prose")
    assert c.ask("writer", "bao-cao", [{"role": "user", "content": "Write a complete section"}],
                 want_tokens=2000, max_try=1, response_validator=validate) == "A complete response."
    assert post.call_count == c.calls == 4
    assert len(list((c.dir / "context").glob("invalid-response-*.md"))) == 1


def test_persistent_busy_is_still_limited_to_two_retries(tmp_path, monkeypatch):
    post = Mock(side_effect=lambda *a, **k: response(status=429))
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path)
    with pytest.raises(CrewError):
        c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], max_try=1)
    assert post.call_count == c.calls == 3


def test_repeated_truncation_remains_failed_after_busy_requests(tmp_path, monkeypatch):
    post = Mock(side_effect=[response(status=429), response(status=429),
                            response("Partial one", finish="length"), response("Partial two", finish="length")])
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path)
    with pytest.raises(CrewError, match="truncated"):
        c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], max_try=1)
    assert post.call_count == c.calls == 4
    assert len(list((c.dir / "context").glob("truncated-*.md"))) == 2
    assert not c.report


def test_run_cap_blocks_the_fourth_request_without_erasing_reservations(tmp_path, monkeypatch):
    post = Mock(side_effect=[response(status=429), response(status=429), response("Partial", finish="length")])
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path, cap=3)
    with pytest.raises(budget.BudgetExhausted):
        c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], max_try=1)
    assert post.call_count == c.calls == 3
    assert c.production_budget.snapshot()["requests"] == 3
    assert c.production_budget.snapshot()["actual_tokens"] is None


def test_repairs_share_the_original_absolute_deadline(tmp_path, monkeypatch):
    post = Mock(side_effect=[response(status=429), response("Partial", finish="length"), response()])
    monkeypatch.setattr(services.requests, "post", post)
    original = services.chat_complete
    deadlines = []
    def call(*args, **kwargs):
        deadlines.append(kwargs["deadline"])
        return original(*args, **kwargs)
    monkeypatch.setattr(services, "chat_complete", call)
    c = make(tmp_path, power_step_timeout=180)
    c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], max_try=1)
    assert len(deadlines) == 3 and len(set(deadlines)) == 1


def test_busy_retries_wait_for_provider_hint_and_use_longer_backoff(tmp_path, monkeypatch):
    busy = response(status=429)
    busy.headers["Retry-After"] = "45"
    post = Mock(side_effect=[busy, response(status=429), response()])
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path, power_step_timeout=180)
    _, waits = virtual_clock(monkeypatch)
    assert c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], max_try=1)
    assert waits == [45, 60]
    assert post.call_count == c.calls == 3
    usage = c.production_budget.snapshot()
    assert usage["actual_tokens"] is None
    assert sum(not r["usage_complete"] for r in usage["receipts"]) == 2


def test_provider_pacing_carries_into_the_next_section_before_another_post(tmp_path, monkeypatch):
    c = make(tmp_path, power_step_timeout=180)
    now, waits = virtual_clock(monkeypatch)
    sent = []
    replies = iter([response(status=429), response(), response()])
    def post(*args, **kwargs):
        sent.append(now[0])
        return next(replies)
    monkeypatch.setattr(services.requests, "post", post)
    for title in ("Introduction", "Comparison"):
        c.ask("writer", "bao-cao", [{"role": "user", "content": title}], max_try=1)
    assert len(sent) == 3 and sent[1] - sent[0] >= 30 and sent[2] - sent[1] >= 30
    assert waits == [30, 30]
    assert c.production_budget.snapshot()["requests"] == 3
    assert c.production_budget.snapshot()["actual_tokens"] is None


def test_pacing_that_cannot_fit_next_step_releases_only_unsent_reservation(tmp_path, monkeypatch):
    c = make(tmp_path, power_step_timeout=180)
    virtual_clock(monkeypatch)
    post = Mock(side_effect=[response(status=429), response()])
    monkeypatch.setattr(services.requests, "post", post)
    c.ask("writer", "bao-cao", [{"role": "user", "content": "Introduction"}], max_try=1)
    before = c.production_budget.snapshot()
    c.power_step_timeout = 10
    with pytest.raises(CrewError, match="provider pacing wait"):
        c.ask("writer", "bao-cao", [{"role": "user", "content": "Comparison"}], max_try=1)
    assert post.call_count == c.calls == c.requests == 2
    assert c.production_budget.snapshot() == before


@pytest.mark.parametrize("partial", ["A partial answer", ""])
def test_next_section_reserves_observed_reasoning_separately_from_short_answer(tmp_path, monkeypatch, partial):
    post = Mock(side_effect=[response(partial, finish="length", tokens=9976, reasoning=9657),
                            response(tokens=5500, reasoning=4900), response()])
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path, model=MANDATORY)
    for title in ("Introduction", "Comparison"):
        assert c.ask("writer", "bao-cao", [{"role": "user", "content": title}], want_tokens=1784, max_try=1)
    budgets = [call.kwargs["json"]["max_tokens"] for call in post.call_args_list]
    assert post.call_count == 3
    assert budgets[2] >= 1784 + 9657 and budgets[2] > budgets[0]
    assert c.production_budget.snapshot()["usage_complete"] is True


def test_busy_retry_that_cannot_fit_deadline_sends_no_extra_request(tmp_path, monkeypatch):
    busy = response(status=429)
    busy.headers["Retry-After"] = "120"
    post = Mock(return_value=busy)
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path, power_step_timeout=30)
    with pytest.raises(CrewError, match="rate-limit retry"):
        c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], max_try=1)
    assert post.call_count == c.calls == 1
    usage = c.production_budget.snapshot()
    assert usage["actual_tokens"] is None and usage["remaining_tokens"] < usage["max_tokens"]


def test_mandatory_writer_has_room_for_reasoning_and_its_answer(tmp_path, monkeypatch):
    post = Mock(return_value=response())
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path, model=MANDATORY)
    c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], want_tokens=4000, max_try=1)
    body = post.call_args.kwargs["json"]
    assert body["max_tokens"] >= 4000 + 8192
    assert body["reasoning"]["effort"] == "high"
    assert body["max_tokens"] <= budget.FREE_MODELS[MANDATORY].max_out - 512


def test_explicit_evaluator_allowance_is_not_inflated_by_writer_policy(tmp_path, monkeypatch):
    post = Mock(return_value=response())
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path, model=MANDATORY)
    c.ask("benchmark_judge", "benchmark", [{"role": "user", "content": "Audit"}], want_tokens=16384, max_try=1)
    assert post.call_args.kwargs["json"]["max_tokens"] == 16384


def test_discovered_reasoning_metadata_and_output_ceiling_are_respected(tmp_path, monkeypatch):
    model = "test/small-reasoner:free"
    monkeypatch.setitem(budget.FREE_MODELS, model, budget.ModelInfo(model, "Small", 32000, 8192, reasoning_required=True))
    post = Mock(return_value=response())
    monkeypatch.setattr(services.requests, "post", post)
    c = make(tmp_path, model=model)
    c.ask("writer", "bao-cao", [{"role": "user", "content": "Write"}], want_tokens=4000, max_try=1)
    assert post.call_args.kwargs["json"]["max_tokens"] == 8192 - 512


def test_source_scope_packet_keeps_abstracts_and_titles_bounded(tmp_path):
    c = make(tmp_path, article_quality=True, task_kind="survey", run_experiments=False)
    c.papers = [{"id": "abstract", "title": "An abstract source", "abstract": "Reported observation.",
                 "snapshot_scope": "official_abstract"}, {"id": "metadata", "title": "A title only"}]
    packet = crew_results.packet(c)
    abstract, title = packet["source_snapshot_scopes"]
    assert abstract["scope"] == "official_abstract" and abstract["available_fields"] == ["abstract"]
    assert title["scope"] == "metadata_only" and title["available_fields"] == []
    assert "full_text" not in abstract["available_fields"]
    assert all("must_cite" not in row and "concepts" not in row for row in packet["source_snapshot_scopes"])


def test_single_pass_and_section_writer_receive_the_same_source_support_policy(tmp_path, monkeypatch):
    c = make(tmp_path, article_quality=True, task_kind="survey", run_experiments=False)
    c.papers = [{"id": "source", "title": "Source", "abstract": "A reported result.", "snapshot_scope": "official_abstract"}]
    c.deep_report = False
    captured = []
    def ask(role, stage, messages, **kwargs):
        captured.append(messages[0]["content"])
        return ("## 1. Introduction\n\nThe supplied evidence reports a result under stated conditions [1]. "
                "This synthesis distinguishes the reported observation from its interpretation. "
                "The supplied excerpt does not establish behavior outside those conditions, so "
                "the argument preserves that limitation and proposes no universal ranking.")
    monkeypatch.setattr(c, "ask", ask)
    monkeypatch.setattr(c, "_finalize_report", lambda out: out)
    c.stage8_report()
    c._deep_record = {}
    crew_deep._section(c, {"thesis": "A bounded synthesis"},
                       {"id": "intro", "title": "1. Introduction", "goal": "Explain the result", "words": 200})
    assert len(captured) == 2
    assert all(crew_manuscript.EDITORIAL_POLICY in prompt for prompt in captured)
    assert all("abstract-only source does not grant access to the full paper" in prompt for prompt in captured)
