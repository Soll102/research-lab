"""Offline regressions for per-run receipt reconciliation and SSE dispatch accounting."""

import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import budget, config, crew, crew_usage, services, storage
from core.run_budget import RunBudget

MODEL = config.DEFAULT_MODEL
MESSAGES = [{"role": "user", "content": "PRIVATE_PROMPT_SENTINEL"}]


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    monkeypatch.setattr(budget, "BUDGET", budget.Budget())
    monkeypatch.setattr(services, "_NO_DISABLE_REASONING", set())
    monkeypatch.setattr(services, "_record_model_failure", Mock())
    monkeypatch.setattr(services.requests, "get", lambda *a, **kw: pytest.fail("Unexpected GET"))
    post = Mock(side_effect=AssertionError("Unexpected POST"))
    monkeypatch.setattr(services.requests, "post", post)
    return post


def response(status=200, *, stream=False):
    r = services.requests.Response()
    r.status_code = status
    payload = ({"error": "Reasoning is mandatory"} if status == 400 else
               {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 501, "completion_tokens": 6}})
    r._content = json.dumps(payload).encode()
    r._content_consumed = True
    r.close = Mock()
    if stream:
        r.iter_content = lambda **kw: iter([b'data: {"choices":[{"delta":{"content":"ok"}}]}\n',
                                            b'data: [DONE]\n'])
    return r


def test_sse_mandatory_retry_counts_both_posts_and_debits_two_chat_slots(http):
    a, b = response(400), response(stream=True)
    http.side_effect = [a, b]
    stats = {}
    assert list(services.chat_stream(MESSAGES, "offline-key", MODEL, stats=stats)) == ["ok"]
    assert stats["logical_calls"] == 1
    assert stats["http_attempts"] == http.call_count == 2
    assert stats["mandatory_reasoning_retried"]
    assert budget.BUDGET.snapshot()["by_stage"]["chat"] == 2
    assert http.call_args.kwargs["json"]["reasoning"]["effort"] == "low"
    for call in http.call_args_list:
        assert call.kwargs["allow_redirects"] is False
        assert not any(call.kwargs["json"]["provider"]["max_price"].values())
    a.close.assert_called_once()
    b.close.assert_called_once()
    assert "PRIVATE_PROMPT_SENTINEL" not in json.dumps(stats)
    assert "offline-key" not in json.dumps(stats)


def test_sse_rejected_retry_is_not_an_http_attempt(http):
    first = response(400)
    budget.BUDGET._day_cap = 1
    http.side_effect = [first, response(stream=True)]
    stats = {}
    with pytest.raises(budget.BudgetExhausted):
        list(services.chat_stream(MESSAGES, "offline-key", MODEL, stats=stats))
    assert stats["http_attempts"] == http.call_count == 1
    first.close.assert_called_once()


def test_sse_transport_failure_on_second_post_counts_and_closes_once(http):
    first = response(400)
    http.side_effect = [first, services.requests.ConnectionError("offline failure")]
    stats = {}
    with pytest.raises(services.requests.ConnectionError):
        list(services.chat_stream(MESSAGES, "offline-key", MODEL, stats=stats))
    assert stats["http_attempts"] == http.call_count == 2
    first.close.assert_called_once()


def test_sse_cancel_before_dispatch_never_debits_or_posts(http):
    stats = {}
    assert list(services.chat_stream(MESSAGES, "offline-key", MODEL, stats=stats, should_stop=lambda: True)) == []
    assert stats["stopped"] and stats["http_attempts"] == 0
    http.assert_not_called()
    assert budget.BUDGET.snapshot()["by_stage"] == {}


def test_crew_report_joins_one_logical_call_to_two_http_receipts(http, tmp_path):
    http.side_effect = [response(400), response()]
    c = crew.Crew("PRIVATE_PROMPT_SENTINEL", "offline-key", out_dir=tmp_path / "run",
                  workspace_base=tmp_path, long_run=True, role_models={"writer": [MODEL]},
                  max_requests=4, production_budget=RunBudget(100000, 4))
    assert c.ask("writer", "bao-cao", MESSAGES, max_try=1) == "ok"
    c._write_usage({"calls": c.calls, "tokens": c.tokens, "models": c.models_used,
                    "question": c.question, "production_usage": c.production_budget.snapshot(),
                    "steps": [vars(step) for step in c.steps]})
    u = json.loads((c.dir / "10_usage.json").read_bytes())
    md = (c.dir / "10_usage.md").read_text(encoding="utf-8")
    assert "PRIVATE_PROMPT_SENTINEL" not in json.dumps(u) + md
    assert "offline-key" not in json.dumps(u) + md
    assert u["totals"]["logical_calls"] == 1
    assert u["totals"]["http_attempts"] == http.call_count == c.calls == 2
    assert u["retries"]["transport_retries"] == 1
    assert u["by_stage"][0]["http_attempts"] == 2
    assert u["by_model"][0]["tokens"] == u["totals"]["tokens"] == 507
    assert u["attribution"]["unknown_usage_attempts"] == 1
    assert not u["attribution"]["usage_complete"] and "Unknown usage is not zero" in md


def saved(tmp_path, values):
    folder = tmp_path / "context"
    folder.mkdir()
    tracker = RunBudget(500000, 100)
    steps = [{"stage": "workflow", "tokens": 0} for _ in range(40)]
    for i, amount in enumerate(values, 1):
        rid = f"req-{i}"
        tracker.reserve(rid, amount, 10)
        tracker.settle(rid, {"prompt": amount - 1, "total": 1, "usage_complete": True})
        steps.append({"stage": "review", "model": MODEL, "tokens": 0 if i == 12 else amount})
        data = {"schema": 1, "model": MODEL, "stage": "review", "requests": [{"request_id": rid}],
                "outcome": "invalid_response" if i == 12 else "complete", "error": "PRIVATE_RESPONSE_SENTINEL"}
        (folder / f"response-{i:04d}-{int(i == 13)}.json").write_text(json.dumps(data), encoding="utf8")
    return {"steps": steps, "calls": len(values), "tokens": sum(values), "dir": str(tmp_path),
            "models": {MODEL: len(values)}, "production_usage": tracker.snapshot()}


def test_alias_57_events_17_calls_8710_rejected_tokens_still_charged(tmp_path):
    summary = saved(tmp_path, [4800] * 11 + [8710] + [4800] * 4 + [4998])
    u = crew_usage.build_usage(summary, run_dir=tmp_path)
    assert u["totals"]["workflow_events"] == sum(r["events"] for r in u["by_stage"]) == 57
    assert u["totals"]["logical_calls"] == sum(r["calls"] for r in u["by_stage"]) == 17
    assert u["totals"]["http_attempts"] == 17 and u["retries"]["same_model_retry_hops"] == 1
    assert u["by_model"][0]["tokens"] == sum(r["tokens"] for r in u["by_stage"]) == 85708
    assert u["attribution"]["unattributed_tokens"] == 0
    assert "PRIVATE_RESPONSE_SENTINEL" not in json.dumps(u) + crew_usage.render_md(u)
    # A directory embedded in a supplied summary is never an authorization to read from it.
    assert crew_usage.build_usage(summary)["attribution"]["unattributed_tokens"] == 85708


@pytest.mark.parametrize("kind", ["malformed", "too_large", "reparse", "wrong_id", "duplicate_id"])
def test_unsafe_or_unjoinable_metadata_is_unattributed(tmp_path, kind, monkeypatch):
    summary = saved(tmp_path, [100, 350])
    path = tmp_path / "context" / "response-0002-0.json"
    if kind == "reparse":
        original = Path.lstat
        def metadata(self):
            if self == path:
                return SimpleNamespace(st_file_attributes=1024)  # FILE_ATTRIBUTE_REPARSE_POINT
            return original(self)
        monkeypatch.setattr(Path, "lstat", metadata)
    elif kind == "malformed":
        path.write_text("{", encoding="utf8")
    elif kind == "too_large":
        path.write_text(path.read_text(encoding="utf8") + " " * 70000, encoding="utf8")
    else:
        path.write_text(path.read_text(encoding="utf8").replace("req-2", "req-1" if kind == "duplicate_id"
                                                                  else "unknown"), encoding="utf8")
    u = crew_usage.build_usage(summary, run_dir=tmp_path)
    assert u["totals"]["http_attempts"] == 2
    assert u["totals"]["logical_calls"] is None
    assert u["attribution"]["unattributed_tokens"] == (450 if kind == "duplicate_id" else 350)
    assert "Unattributed tokens" in crew_usage.render_md(u)


def test_pending_allowance_is_not_a_confirmed_attempt(tmp_path):
    ledger = RunBudget(50000, 2)
    ledger.reserve("pending", 3000, 2000)
    u = crew_usage.build_usage({"calls": 1, "tokens": 0, "production_usage": ledger.snapshot()}, run_dir=tmp_path)
    assert u["totals"]["http_attempts"] is None
    assert u["attribution"]["confirmed_http_attempts"] == 0
    assert not u["attribution"]["usage_complete"]
    assert u["totals"]["tokens"] == 0


def test_legacy_steps_are_not_declared_measured_transport():
    summary = {"calls": 1, "tokens": 500, "steps": [{"stage": "find"}, {"stage": "find", "model": MODEL,
               "tokens": 300}, {"stage": "find", "model": MODEL, "tokens": 150}]}
    u = crew_usage.build_usage(summary)
    assert u["totals"]["calls"] == 1 and u["by_stage"][0]["events"] == 3
    assert u["totals"]["http_attempts"] is None and u["totals"]["logical_calls"] is None
    assert u["attribution"]["unattributed_tokens"] == 50
    assert u["retries"]["retried"] == 1 and u["retries"]["transport_retries"] is None
    assert "not proof of HTTP attempts" in crew_usage.render_md(u)
