"""Single-use, previewed calls for Research Studio. No Qt or direct network I/O."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from uuid import uuid4

from . import budget, model_policy, providers, research_sharing, services, sharing_store, storage, workspace
from .content_safety import check_content, check_output
from .model_gateway import GatewayCancelled, GatewayRequest, ModelGateway
from .research_project import canonical, sha, unlinked
from .run_budget import BudgetExhausted, RunBudget, prompt_upper_bound
from .run_spec import initialize_workspace_identity, workspace_identity


@dataclass(frozen=True)
class Preview:
    base: Path
    identity: str
    request_id: str
    role: str
    stage: str
    model: str
    scope: str = field(repr=False)
    instructions: str = field(repr=False)
    data: str = field(repr=False)
    max_output: int
    stamp: tuple[int, str | None]
    grants: tuple[str, ...]
    validate_input: Callable[[], None] = field(repr=False)

    @property
    def messages(self):
        return [{"role": "system", "content": self.instructions}, {"role": "user", "content": self.data}]

    @property
    def token_limit(self):
        return prompt_upper_bound(self.messages) + self.max_output

    @property
    def fingerprint(self):
        return sha([self.request_id, str(self.base), self.identity, self.role, self.stage, "openrouter",
                    self.model, self.scope, self.messages, self.max_output, self.stamp, self.grants])


@dataclass(frozen=True)
class Response:
    request_id: str
    model: str
    content: str = field(repr=False)
    http_attempts: int
    actual_tokens: int | None
    token_limit: int

    def usage(self):
        return {"request_id": self.request_id, "model": self.model, "http_attempts": self.http_attempts,
                "actual_tokens": self.actual_tokens, "token_limit": self.token_limit}


def _route():
    scope = storage.openrouter_quota_scope()
    if not scope:
        raise PermissionError("Select OpenRouter and an enabled free model in Settings for this action.")
    model = storage.get_model()
    info = model_policy.require_free_model(model)
    return scope, model, info


def _validate(preview):
    if workspace_identity(preview.base) != preview.identity:
        raise PermissionError("The workspace changed. Prepare a new preview.")
    scope, model, info = _route()
    if (preview.scope, preview.model) != (scope, model):
        raise PermissionError("The model or account changed. Review the request again.")
    if preview.token_limit > info.context or preview.max_output > info.max_out:
        raise ValueError("The selected material exceeds this model's limits. Select a shorter passage.")
    store = sharing_store.require_stamp(preview.base, preview.stamp)
    for digest in preview.grants:
        research_sharing.require_grant(store, digest, "provider", "openrouter")
    preview.validate_input()


def prepare(base, *, stage, role, instructions, data, validate_input, grants=(), max_output=900) -> Preview:
    """Plan on device. Reading the selected free model requires no credential lookup."""
    base = Path(base).resolve()
    if not base.is_dir() or not callable(validate_input):
        raise ValueError("A workspace and a freshness check are required.")
    if type(max_output) is not int or not 1 <= max_output <= 8192:
        raise ValueError("Invalid output allowance.")
    if not re.fullmatch(r"[a-z0-9_-]{1,64}", stage) or role not in {"reviewer", "writer", "analyst"}:
        raise ValueError("Unsupported Research Studio request.")
    scope, model, _ = _route()
    text = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)
    check_content([instructions, text])
    if len(text.encode()) > 96 * 1024:
        raise ValueError("Reduce the selected text or evidence before requesting assistance.")
    call = Preview(base, initialize_workspace_identity(base), uuid4().hex, role, stage, model, scope,
                   instructions, text, max_output, sharing_store.store_stamp(base), tuple(grants), validate_input)
    _validate(call)
    return call


def dispatch(preview: Preview, *, approved_fingerprint: str, should_stop=lambda: False,
             production=None, deadline=None, budget_changed=None) -> Response:
    """Exactly one authorized HTTP attempt. The existing transport owns the run ledger."""
    if not approved_fingerprint or approved_fingerprint != preview.fingerprint:
        raise PermissionError("Review the exact data and approve this request before sending.")
    deadline = min(deadline or time.monotonic() + 120, time.monotonic() + 120)
    if not re.fullmatch("[0-9a-f]{32}", preview.request_id):
        raise ValueError("Invalid request identity.")
    ledger = production or RunBudget(preview.token_limit, 1, deadline=deadline)
    receipt_file = unlinked(preview.base, f".labs-assist/requests/{preview.request_id}.json")
    prior_ids = {r["request_id"] for r in ledger.snapshot()["receipts"]}
    stats = {}

    def verify(*_):
        if should_stop():
            raise GatewayCancelled("Stopped before sending.")
        if time.monotonic() >= deadline:
            raise BudgetExhausted("The request deadline has been reached.")
        _validate(preview)

    def save(status="reserved"):
        snap = ledger.snapshot()
        rows = [r for r in snap["receipts"] if r["request_id"] not in prior_ids]
        record = {"schema": 1, "request_id": preview.request_id, "workspace_id": preview.identity,
                  "fingerprint": approved_fingerprint, "stage": preview.stage,
                  "recipient": "openrouter", "model": preview.model, "status": status,
                  "updated_at": datetime.now(timezone.utc).isoformat(), "receipts": rows,
                  "http_attempts": stats.get("http_attempts", 0)}
        if workspace_identity(preview.base) != preview.identity:
            raise PermissionError("Workspace changed during the request.")
        workspace.atomic_write(receipt_file, canonical(record), base=preview.base)
        if budget_changed is not None:
            budget_changed()

    verify()
    snap = ledger.snapshot()
    if snap["requests"] >= snap["max_requests"] or preview.token_limit > snap["remaining_tokens"]:
        raise BudgetExhausted("This request would exceed the approved run limits.")
    if budget.BUDGET.remaining("crew") <= 0:
        raise BudgetExhausted("No daily model requests remain.")
    with workspace.metadata_update(preview.base):
        if receipt_file.exists():
            raise PermissionError("This preview has already been used. Check its receipt first.")
        save("approved")

    def before_post(_request_id):
        verify()
        budget.BUDGET.wait_slot("crew", preview.model, preview.stage, preview.role,
                                should_stop=lambda: should_stop() or time.monotonic() >= deadline,
                                scope=preview.scope)
        verify()

    def no_implicit_retry():
        raise BudgetExhausted("The single approved request was used. No automatic retry was sent.")

    def transport(model, messages, timeout):
        verify()
        config = providers.current_config()
        if config.recipient != "openrouter" or config.model != model:
            raise PermissionError("The provider changed. Review the request again.")
        providers.check_ready(config)
        success = False
        try:
            text = services.chat_complete(
                messages, config.api_key, model, max_tokens=preview.max_output,
                should_stop=should_stop, stats=stats, retry_on_empty=False, timeout=(15, timeout),
                before_retry=no_implicit_retry, before_post=before_post, deadline=deadline,
                budget_changed=save, production_budget=ledger, provider_config=config,
            )
            check_output(text, config.api_key)
            if not text.strip() or stats.get("finish") == "length":
                raise ValueError("Incomplete model response. The draft was not changed.")
            if stats.get("http_attempts") != 1:
                raise RuntimeError("No single confirmed request receipt was returned.")
            success = True
            return {"content": text, "usage": stats.get("usage", {})}
        finally:
            if stats.get("http_attempts"):
                usage = stats.get("usage") or {}
                budget.BUDGET.record(model, success, usage.get("prompt", 0), usage.get("total", 0),
                                     preview.stage, err="" if success else "studio_request", scope=preview.scope)

    # No duplicate reservation at the gateway. services.chat_complete writes one
    # durable receipt per real HTTP attempt, including incomplete/cancelled calls.
    gateway = ModelGateway(transport=transport, permission_guard=verify, should_stop=should_stop)
    request = GatewayRequest(role=preview.role, stage=preview.stage, models=(preview.model,),
                             messages=tuple(preview.messages), prompt_tokens_est=prompt_upper_bound(preview.messages),
                             output_tokens_est=preview.max_output, max_retries=0, timeout_s=120)
    status = "failed"
    try:
        answer = gateway.dispatch(request)
        verify()
        status = "received"
        return Response(preview.request_id, answer.model, answer.content, stats["http_attempts"],
                        answer.actual_tokens, preview.token_limit)
    except GatewayCancelled:
        status = "stopped"
        raise
    finally:
        save(status)
