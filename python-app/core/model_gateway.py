"""ARC-02: Framework-agnostic ModelGateway separating model selection, permissions, budget, dispatch and settlement.

Pure Python (no Qt, HTTP client libraries, or benchmark imports).
Preserves the exact separation between:
- daily quota (`daily_quota_guard`) and per-run budget (`RunBudget`),
- free-model policy enforcement (`require_free_model`),
- pre-dispatch permission checks (including re-checking before every retry),
- cancellation before dispatch (0 HTTP attempts, 0 budget consumed) vs. after dispatch
  (receipt preserved; never resets quota or erases an unknown/in-flight attempt),
- bounded retries on transient rate limits / timeouts.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import time
from uuid import uuid4

from .run_budget import BudgetExhausted, RunBudget


class GatewayError(RuntimeError):
    """Base error raised by ModelGateway."""


class GatewayCancelled(GatewayError):
    """Execution was cancelled before or during dispatch."""


class GatewayPermissionError(PermissionError):
    """Sharing or policy check refused dispatch."""


class GatewayModelPolicyError(GatewayError):
    """Model violates the active free-model / allowlist policy."""


class GatewayTransientError(GatewayError):
    """Retryable transport error (e.g. HTTP 429 or transient timeout)."""

    def __init__(self, message: str, *, kind: str = "rate_limit", retry_after_s: float = 0.0, sent_http: bool = True):
        super().__init__(message)
        self.kind = kind
        self.retry_after_s = max(0.0, float(retry_after_s))
        self.sent_http = bool(sent_http)


@dataclass(frozen=True)
class GatewayRequest:
    role: str
    stage: str
    models: tuple[str, ...]
    messages: tuple[dict, ...]
    prompt_tokens_est: int
    output_tokens_est: int
    max_retries: int = 1
    timeout_s: float = 120.0
    recipient: str = "openrouter"


@dataclass(frozen=True)
class GatewayResponse:
    model: str
    content: str
    attempts: int
    receipts: tuple[dict, ...]
    usage_complete: bool
    actual_tokens: int | None
    stop_reason: str = "ok"
    elapsed_seconds: float = 0.0


def is_free_model(model: str) -> bool:
    """Default Labs policy: only explicitly free OpenRouter models are eligible."""
    return isinstance(model, str) and model.strip().endswith(":free")


class ModelGateway:
    """Single audited dispatch path shared across workflow, reviewer, writing assistant and agent."""

    def __init__(
        self,
        *,
        transport: Callable[[str, list[dict], float], dict],
        run_budget: RunBudget | None = None,
        daily_quota_remaining: Callable[[], int] | None = None,
        consume_daily_quota: Callable[[int], None] | None = None,
        permission_guard: Callable[[str, str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
        require_free_model: bool = True,
        allow_model: Callable[[str], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self._transport = transport
        self._run_budget = run_budget
        self._daily_quota_remaining = daily_quota_remaining
        self._consume_daily_quota = consume_daily_quota
        self._permission_guard = permission_guard
        self._should_stop = should_stop or (lambda: False)
        self._require_free_model = bool(require_free_model)
        self._allow_model = allow_model
        self._clock = clock
        self._sleep = sleep_fn or (lambda _s: None)

    def _select_model(self, models: tuple[str, ...]) -> str:
        if not models:
            raise GatewayModelPolicyError("No candidate models provided.")
        for candidate in models:
            name = (candidate or "").strip()
            if not name:
                continue
            if self._require_free_model and not is_free_model(name):
                continue
            if self._allow_model is not None and not self._allow_model(name):
                continue
            return name
        raise GatewayModelPolicyError("No eligible model satisfied the active free-model policy.")

    def _check_cancel(self) -> None:
        if self._should_stop():
            raise GatewayCancelled("Request cancelled before dispatch.")

    def _check_permissions(self, recipient: str, stage: str) -> None:
        if self._permission_guard is not None:
            try:
                self._permission_guard(recipient, stage)
            except PermissionError as exc:
                raise GatewayPermissionError(str(exc)) from exc

    def _check_daily_quota(self) -> None:
        if self._daily_quota_remaining is not None:
            if int(self._daily_quota_remaining()) <= 0:
                raise BudgetExhausted("Daily quota exhausted; per-run budget was not modified.")

    def dispatch(self, request: GatewayRequest) -> GatewayResponse:
        """Execute one logical call with bounded retries, exact budget accounting, and permission checks."""
        started = self._clock()
        model = self._select_model(request.models)
        max_attempts = 1 + max(0, int(request.max_retries))
        receipts: list[dict] = []
        last_error: Exception | None = None

        for attempt in range(1, max_attempts + 1):
            # 1. Check cancellation and permissions BEFORE reserving budget or sending HTTP.
            self._check_cancel()
            self._check_permissions(request.recipient, request.stage)
            self._check_daily_quota()

            req_id = f"gw-{uuid4().hex[:12]}"
            reserved = False
            if self._run_budget is not None:
                self._run_budget.reserve(
                    req_id,
                    max(0, int(request.prompt_tokens_est)),
                    max(0, int(request.output_tokens_est)),
                )
                reserved = True

            if self._consume_daily_quota is not None:
                self._consume_daily_quota(1)

            try:
                raw = self._transport(model, [dict(m) for m in request.messages], float(request.timeout_s))
            except GatewayTransientError as exc:
                last_error = exc
                # Settle as incomplete usage if an HTTP attempt was actually dispatched.
                if reserved and self._run_budget is not None and exc.sent_http:
                    self._run_budget.settle(req_id, {"usage_complete": False})
                receipts.append(
                    {
                        "request_id": req_id,
                        "attempt": attempt,
                        "model": model,
                        "outcome": exc.kind,
                        "sent_http": exc.sent_http,
                        "usage_complete": False,
                        "actual_tokens": None,
                    }
                )
                if self._should_stop():
                    raise GatewayCancelled("Request cancelled after transient transport error.") from exc
                if attempt < max_attempts:
                    if exc.retry_after_s > 0:
                        self._sleep(min(exc.retry_after_s, 30.0))
                    continue
                raise
            except TimeoutError as exc:
                last_error = exc
                if reserved and self._run_budget is not None:
                    self._run_budget.settle(req_id, {"usage_complete": False})
                receipts.append(
                    {
                        "request_id": req_id,
                        "attempt": attempt,
                        "model": model,
                        "outcome": "timeout",
                        "sent_http": True,
                        "usage_complete": False,
                        "actual_tokens": None,
                    }
                )
                if self._should_stop():
                    raise GatewayCancelled("Request cancelled after timeout.") from exc
                if attempt < max_attempts:
                    continue
                raise

            usage = raw.get("usage") if isinstance(raw, dict) and isinstance(raw.get("usage"), dict) else {}
            usage_complete = usage.get("usage_complete") is True
            prompt_t = usage.get("prompt")
            total_t = usage.get("total")
            actual = (
                int(prompt_t) + int(total_t)
                if usage_complete and type(prompt_t) is int and type(total_t) is int
                else None
            )
            if reserved and self._run_budget is not None:
                self._run_budget.settle(
                    req_id,
                    usage if usage_complete else {"usage_complete": False},
                )
            receipts.append(
                {
                    "request_id": req_id,
                    "attempt": attempt,
                    "model": model,
                    "outcome": "ok",
                    "sent_http": True,
                    "usage_complete": usage_complete,
                    "actual_tokens": actual,
                }
            )
            if self._should_stop():
                # Dispatch already completed and settled; do not erase its receipt.
                raise GatewayCancelled("Cancelled after response settled; usage receipt preserved.")

            return GatewayResponse(
                model=model,
                content=str((raw or {}).get("content") or ""),
                attempts=attempt,
                receipts=tuple(receipts),
                usage_complete=usage_complete,
                actual_tokens=actual,
                stop_reason="ok",
                elapsed_seconds=max(0.0, self._clock() - started),
            )

        raise GatewayError(f"Dispatch failed after {max_attempts} attempts: {last_error}")
