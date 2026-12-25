"""ARC-02: ModelGateway tests — success, missing usage, timeout, 429 retry, cancel before/after, consent revocation, quota separation."""
from __future__ import annotations

import ast
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.model_gateway import (
    GatewayCancelled,
    GatewayModelPolicyError,
    GatewayPermissionError,
    GatewayRequest,
    GatewayTransientError,
    ModelGateway,
)
from core.run_budget import BudgetExhausted, RunBudget


def _req(models=("nvidia/nemotron-3.5-super-vl:free",), max_retries=1):
    return GatewayRequest(
        role="writer",
        stage="draft",
        models=models,
        messages=({"role": "user", "content": "Draft section"},),
        prompt_tokens_est=200,
        output_tokens_est=100,
        max_retries=max_retries,
    )


def test_gateway_success_and_missing_usage_accounting():
    budget = RunBudget(max_tokens=10000, max_requests=5)
    daily = {"remaining": 10, "consumed": 0}

    def transport(model, messages, timeout_s):
        return {
            "content": "Synthesized text.",
            "usage": {"usage_complete": True, "prompt": 83, "total": 40, "reasoning": 5},
        }

    gw = ModelGateway(
        transport=transport,
        run_budget=budget,
        daily_quota_remaining=lambda: daily["remaining"],
        consume_daily_quota=lambda n: daily.__setitem__("consumed", daily["consumed"] + n),
    )
    resp = gw.dispatch(_req())
    assert resp.content == "Synthesized text."
    assert resp.attempts == 1
    assert resp.usage_complete is True
    assert resp.actual_tokens == 123  # reasoning is not double-counted
    assert daily["consumed"] == 1
    snap = budget.snapshot()
    assert snap["requests"] == 1
    assert snap["actual_tokens"] == 123

    # Missing usage still counts 1 HTTP attempt and reports actual_tokens as None (never 0).
    budget2 = RunBudget(max_tokens=10000, max_requests=5)
    gw2 = ModelGateway(
        transport=lambda m, msg, t: {"content": "Partial usage", "usage": {"usage_complete": False}},
        run_budget=budget2,
    )
    resp2 = gw2.dispatch(_req())
    assert resp2.usage_complete is False
    assert resp2.actual_tokens is None
    assert budget2.snapshot()["requests"] == 1
    assert budget2.snapshot()["actual_tokens"] is None


def test_gateway_rate_limit_retry_and_timeout_account_for_every_http_attempt():
    budget = RunBudget(max_tokens=10000, max_requests=5)
    slept = []
    calls = {"n": 0}

    def transport(model, messages, timeout_s):
        calls["n"] += 1
        if calls["n"] == 1:
            raise GatewayTransientError("HTTP 429", kind="rate_limit", retry_after_s=2.0, sent_http=True)
        return {"content": "Recovered", "usage": {"usage_complete": True, "prompt": 50, "total": 25}}

    gw = ModelGateway(transport=transport, run_budget=budget, sleep_fn=slept.append)
    resp = gw.dispatch(_req(max_retries=1))
    assert resp.content == "Recovered"
    assert resp.attempts == 2
    assert slept == [2.0]
    assert budget.snapshot()["requests"] == 2

    # Timeout exceeding max_retries propagates and preserves HTTP attempt receipts.
    budget_to = RunBudget(max_tokens=10000, max_requests=5)
    gw_to = ModelGateway(
        transport=lambda m, msg, t: (_ for _ in ()).throw(TimeoutError("read timed out")),
        run_budget=budget_to,
    )
    with pytest.raises(TimeoutError):
        gw_to.dispatch(_req(max_retries=1))
    assert budget_to.snapshot()["requests"] == 2


def test_gateway_cancel_before_vs_after_dispatch_and_consent_revocation_between_retries():
    # Cancel before dispatch -> 0 HTTP attempts, 0 budget consumed.
    budget_pre = RunBudget(max_tokens=10000, max_requests=5)
    sent = []
    gw_pre = ModelGateway(
        transport=lambda m, msg, t: sent.append(m) or {"content": "never"},
        run_budget=budget_pre,
        should_stop=lambda: True,
    )
    with pytest.raises(GatewayCancelled):
        gw_pre.dispatch(_req())
    assert sent == []
    assert budget_pre.snapshot()["requests"] == 0

    # Cancel AFTER dispatch settled -> raises GatewayCancelled, but preserves settled receipt.
    budget_post = RunBudget(max_tokens=10000, max_requests=5)
    flag = {"stop": False}

    def transport_sets_stop(m, msg, t):
        flag["stop"] = True
        return {"content": "done", "usage": {"usage_complete": True, "prompt": 30, "total": 20}}

    gw_post = ModelGateway(
        transport=transport_sets_stop,
        run_budget=budget_post,
        should_stop=lambda: flag["stop"],
    )
    with pytest.raises(GatewayCancelled):
        gw_post.dispatch(_req())
    assert budget_post.snapshot()["requests"] == 1
    assert budget_post.snapshot()["actual_tokens"] == 50

    # Revoking permission between attempt 1 (429) and retry attempt 2 blocks retry with 0 extra HTTP.
    budget_rev = RunBudget(max_tokens=10000, max_requests=5)
    allowed = {"ok": True}
    attempts = []

    def guard(recipient, stage):
        if not allowed["ok"]:
            raise PermissionError("Consent revoked mid-retry")

    def transport_429(m, msg, t):
        attempts.append(m)
        allowed["ok"] = False
        raise GatewayTransientError("HTTP 429", kind="rate_limit", sent_http=True)

    gw_rev = ModelGateway(transport=transport_429, run_budget=budget_rev, permission_guard=guard)
    with pytest.raises(GatewayPermissionError, match="revoked"):
        gw_rev.dispatch(_req(max_retries=2))
    assert len(attempts) == 1
    assert budget_rev.snapshot()["requests"] == 1


def test_gateway_enforces_free_model_policy_and_daily_quota_separation():
    budget = RunBudget(max_tokens=10000, max_requests=5)
    gw = ModelGateway(
        transport=lambda m, msg, t: {"content": "ok"},
        run_budget=budget,
        require_free_model=True,
    )
    with pytest.raises(GatewayModelPolicyError):
        gw.dispatch(_req(models=("openai/gpt-4o",)))
    assert budget.snapshot()["requests"] == 0

    # Exhausted daily quota stops before touching RunBudget.
    gw_daily = ModelGateway(
        transport=lambda m, msg, t: {"content": "ok"},
        run_budget=budget,
        daily_quota_remaining=lambda: 0,
    )
    with pytest.raises(BudgetExhausted):
        gw_daily.dispatch(_req())
    assert budget.snapshot()["requests"] == 0


def test_model_gateway_has_no_qt_http_or_benchmark_imports():
    path = ROOT / "core" / "model_gateway.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = {"PySide6", "PyQt5", "PyQt6", "qtpy", "httpx", "requests", "urllib", "benchmarks", "providers", "services"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden
