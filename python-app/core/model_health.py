"""Persistent free-model probe results and runtime failures awaiting a new scan."""
from __future__ import annotations

import hashlib
import json
import threading
import time

from . import storage

KEY = "openrouter_model_health"
HISTORY_LIMIT = 20
TEMPORARY = {"unavailable", "needs_retest"}
ACCOUNT_BLOCKERS = {401, 402}
PROBE_MESSAGES = {
    "authentication": "OpenRouter API key is invalid or expired (401). Save a valid key in Settings.",
    "credit": "The OpenRouter account is out of credit or limited (402). Check the account in OpenRouter.",
    "access": "OpenRouter did not permit this model on the current account (403). Check account and model access.",
    "rate_limited": "OpenRouter rate limit (429). Wait before testing again.",
    "shared_pool_busy": "OpenRouter rate limit (429). The provider's shared free pool is busy.",
    "stale_catalog": "The listed model is no longer available on this route (404). Scan the catalog again.",
    "quota": "The app's Labs request allowance or throttle blocked the test. Check usage and try later.",
    "network": "Could not reach OpenRouter. Check the network or proxy and try again.",
    "timeout": "The OpenRouter compatibility check timed out. Try again later.",
    "reasoning_required": "The model requires reasoning. A new confirmed test can try that format.",
    "empty_response": "The model did not return a complete answer to the fixed test.",
    "incompatible": "OpenRouter rejected this model's request format for the fixed test.",
    "service": "OpenRouter or its upstream service could not complete the test. Try again later.",
    "internal": "The compatibility check did not complete. Try again once or check the app state.",
}
_LOCK = threading.RLock()


def records() -> dict:
    record = storage.get_setting(KEY, {})
    models = record.get("models") if isinstance(record, dict) and record.get("schema") == 1 else None
    return models if isinstance(models, dict) else {}


def fingerprint(info) -> str:
    fields = {name: getattr(info, name) for name in
              ("id", "context", "max_out", "vision", "chat_eligible", "reasoning_required", "reasoning_efforts")}
    # Match previous receipt identity only when no canonical slug is supplied.
    # A supplied slug changing with a public ID is a new verification target.
    if getattr(info, "canonical_id", ""):
        fields["canonical_id"] = info.canonical_id
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def _write(model, update, event, *, now=None):
    with _LOCK:
        models = records()
        old = models.get(model, {})
        stamp = time.time() if now is None else now
        history = old.get("history", []) if isinstance(old, dict) else []
        row = {**old, **update, "updated_at": stamp}
        row["history"] = [*history, {"at": stamp, **event}][-HISTORY_LIMIT:]
        models[model] = row
        storage.set_setting(KEY, {"schema": 1, "models": models})
        return row


def failure_revision(model) -> int:
    with _LOCK:
        return int(records().get(model, {}).get("failure_revision", 0))


def can_skip(info) -> bool:
    with _LOCK:
        row = records().get(info.id, {})
        return row.get("status") == "passed" and row.get("fingerprint") == fingerprint(info)


def record_skip(info, *, now=None):
    _write(info.id, {}, {"event": "scan_skipped", "reason": "Previous probe passed; no runtime failure."}, now=now)


def _http_status(value) -> int | None:
    if isinstance(value, str) and len(value) == 3 and value.isascii() and value.isdigit():
        value = int(value)
    return value if type(value) is int and 100 <= value <= 599 else None


def provider_code(result) -> int | None:
    detail = result.get("provider_error") if isinstance(result, dict) else None
    if not isinstance(detail, dict):
        return None
    status = _http_status(detail.get("http_status"))
    # Real non-200 auth/access/quota responses trump a contradictory JSON body.
    if status is not None and status >= 400:
        return status
    return _http_status(detail.get("code"))


def probe_reason(result) -> str:
    """Return only predefined categories; never expose provider prose."""
    if not isinstance(result, dict) or result.get("ok") is True:
        return ""
    detail = result.get("provider_error")
    code = provider_code(result)
    if code == 429:
        return ("shared_pool_busy" if isinstance(detail, dict)
                and detail.get("limit_source") == "upstream_provider_shared_pool" else "rate_limited")
    explicit = result.get("reason")
    if code in (401, 402, 403, 404, 408):
        return {401:"authentication", 402:"credit", 403:"access",
                404:"stale_catalog", 408:"timeout"}[code]
    if code in (400, 422):
        return "service" if explicit == "service" else "incompatible"
    if code is not None and code >= 500:
        return "service"
    return explicit if isinstance(explicit, str) and explicit in PROBE_MESSAGES else "internal"


def _safe_probe_result(result) -> dict:
    result = result if isinstance(result, dict) else {}
    reason = probe_reason(result)
    data = {"ok": result.get("ok") is True, "reason": reason,
            "error": PROBE_MESSAGES.get(reason, "")}
    for key in ("milliseconds", "requests", "actual_tokens"):
        number = result.get(key)
        if type(number) is int and number >= 0:
            data[key] = number
    if type(result.get("usage_complete")) is bool:
        data["usage_complete"] = result["usage_complete"]
    detail = result.get("provider_error")
    if isinstance(detail, dict):
        diagnostic = {key: number for key in ("code", "http_status")
                      if (number := _http_status(detail.get(key))) is not None}
        if detail.get("limit_source") == "upstream_provider_shared_pool":
            diagnostic["limit_source"] = "upstream_provider_shared_pool"
        if diagnostic:
            data["provider_error"] = diagnostic
    return data


def record_probe(info, result, *, started_revision, now=None,
                 pool_enrollment='', verified_scope='') -> dict:
    with _LOCK:
        result = _safe_probe_result(result)
        newer_failure = failure_revision(info.id) != started_revision
        ok = result["ok"]
        # Busy, malformed and relay-level errors do not prove format mismatch.
        status = ("needs_retest" if newer_failure else "passed" if ok
                  else "failed" if result["reason"] == "incompatible" else "unavailable")
        update = {"status": status, "pool_enrollment": pool_enrollment, "verified_scope": verified_scope,
                  "fingerprint": fingerprint(info), "tested_at": time.time() if now is None else now,
                  "last_probe": result}
        event = "probe_passed" if ok else "probe_failed" if status == "failed" else "probe_unavailable"
        return _write(info.id, update, {"event": event, **result}, now=now)


def record_runtime_failure(model, error, *, api_key="", diagnostic=None, now=None):
    from .services import _diagnostic_text
    with _LOCK:
        detail = {"type": type(error).__name__, "message": _diagnostic_text(str(error), api_key, 500)}
        if diagnostic:
            # The service already restricts and redacts this shape.
            detail["provider_error"] = diagnostic
        return _write(model, {"status": "needs_retest", "failure_revision": failure_revision(model) + 1,
                              "last_runtime_error": detail}, {"event": "runtime_error", **detail}, now=now)


def excluded(model) -> bool:
    return records().get(model, {}).get("status") in TEMPORARY | {"failed"}


def probe_model(info, api_key: str, *, scan_deadline: float | None = None, should_stop=None,
                scope: str | None = None) -> dict:
    """One sequential, bounded, zero-price call, including new catalog candidates."""
    from . import budget, config, providers, services
    from .crew import CrewStopped
    from .model_policy import FREE_MODEL_PROBE_PROMPT, require_free_model
    from .run_budget import RunBudget
    require_free_model(info.id, candidate=info)
    if not api_key:
        raise ValueError("Save an OpenRouter API key before testing the free-model catalog.")
    started = time.monotonic()
    deadline = min(started + 15, scan_deadline) if scan_deadline is not None else started + 15
    # Explicit recipient, independently of a Settings change during this scan.
    route = providers.ProviderConfig("openrouter", "openrouter", "OpenRouter",
                                     config.OPENROUTER_ENDPOINT, api_key)
    ledger = RunBudget(20000, 1, deadline=deadline)
    stats = {}
    efforts = info.reasoning_efforts
    needs_reasoning = info.reasoning_required or services.model_requires_reasoning(info.id)
    effort = next((value for value in ("low", "minimal", "medium", "high", "xhigh", "max")
                   if value in efforts), "low") if needs_reasoning else "none"
    tokens = min(info.max_out, 4096 if needs_reasoning else 64)

    def cancelled():
        return ((should_stop is not None and should_stop())
                or (scope is not None and scope != storage.openrouter_quota_scope()))

    def reserve(request_id):
        budget.BUDGET.wait_slot("crew", info.id, "model-scan", "model_probe",
                               should_stop=lambda: cancelled() or time.monotonic() >= deadline,
                               scope=scope)

    ok, reason = False, ""
    try:
        text = services.chat_complete([{"role": "user", "content": FREE_MODEL_PROBE_PROMPT}],
            api_key, info.id, max_tokens=tokens, effort=effort, stats=stats, retry_on_empty=False,
            timeout=(5, 10), deadline=deadline, should_stop=cancelled, production_budget=ledger,
            before_post=reserve, provider_config=route, _catalog_candidate=info, _record_health=False)
        ok = bool(text.strip()) and stats.get("finish") != "length"
        if not ok:
            reason = "empty_response"
    except budget.BudgetExhausted:
        if ledger.snapshot()["requests"] == 0:
            raise  # No quota is an admission blocker, not a failed model.
        reason = "reasoning_required" if stats.get("mandatory_reasoning_retried") else "quota"
    except (services.RequestCancelled, budget.OpenRouterOperationStopped, CrewStopped) as exc:
        if cancelled():
            raise budget.OpenRouterOperationStopped("OpenRouter model verification stopped.") from None
        reason = "quota" if isinstance(exc, CrewStopped) and not stats.get("http_attempts") else "timeout"
    except (services.RequestDeadlineExceeded, services.requests.Timeout, TimeoutError):
        reason = "timeout"
    except services.ProviderRelayError:
        reason = "service"
    except services.requests.exceptions.InvalidJSONError:
        reason = "service"
    except services.requests.RequestException:
        reason = "network"
    except Exception:
        reason = "empty_response" if stats.get("empty_response_diagnostics") else "internal"
    usage = ledger.snapshot()
    measured = [row for row in usage["receipts"] if row["usage_complete"]]
    # Keep only bounded known codes and messages in verification diagnostics.
    result = _safe_probe_result({"ok": ok, "reason": reason,
        "milliseconds": round((time.monotonic() - started) * 1000),
        "requests": usage["requests"], "actual_tokens": usage["actual_tokens"],
        "usage_complete": usage["usage_complete"], "provider_error": stats.get("provider_error")})
    budget.BUDGET.record(info.id, ok, sum(row["prompt_tokens"] for row in measured),
                         sum(row["completion_tokens"] for row in measured), "model-scan", err=result["error"],
                         scope=scope)
    return result


def log_text() -> str:
    from datetime import datetime
    lines = []
    for model, row in sorted(records().items()):
        lines.append(f"{model} — {row.get('status', 'untested')}")
        for event in row.get("history", []):
            stamp = datetime.fromtimestamp(event["at"]).strftime("%Y-%m-%d %H:%M:%S")
            detail = event.get("error") or event.get("message") or event.get("reason") or ""
            elapsed = f" · {event['milliseconds']} ms" if "milliseconds" in event else ""
            lines.append(f"  {stamp} · {event['event']}{elapsed} · {detail}")
        lines.append("")
    return "\n".join(lines) or "No model tests have been recorded yet."
