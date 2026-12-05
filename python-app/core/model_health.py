"""Persistent free-model probe results and runtime failures awaiting a new scan."""
from __future__ import annotations

import hashlib
import json
import threading
import time

from . import storage

KEY = "openrouter_model_health"
HISTORY_LIMIT = 20
_LOCK = threading.RLock()


def records() -> dict:
    record = storage.get_setting(KEY, {})
    models = record.get("models") if isinstance(record, dict) and record.get("schema") == 1 else None
    return models if isinstance(models, dict) else {}


def fingerprint(info) -> str:
    fields = {name: getattr(info, name) for name in
              ("id", "context", "max_out", "vision", "chat_eligible", "reasoning_required", "reasoning_efforts")}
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


def record_probe(info, result, *, started_revision, now=None) -> dict:
    with _LOCK:
        newer_failure = failure_revision(info.id) != started_revision
        ok = result.get("ok") is True
        update = {"status": "needs_retest" if newer_failure else "passed" if ok else "failed",
                  "fingerprint": fingerprint(info), "tested_at": time.time() if now is None else now,
                  "last_probe": result}
        return _write(info.id, update, {"event": "probe_passed" if ok else "probe_failed",
                                      **result}, now=now)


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
    return records().get(model, {}).get("status") == "failed"


def probe_model(info, api_key: str) -> dict:
    """One sequential, bounded, zero-price call, including new catalog candidates."""
    from . import budget, services
    from .model_policy import require_free_model
    from .run_budget import RunBudget
    require_free_model(info.id, candidate=info)
    if not api_key:
        raise ValueError("Save an OpenRouter API key before testing the free-model catalog.")
    started = time.monotonic()
    deadline = started + 45
    ledger = RunBudget(20000, 1, deadline=deadline)
    stats = {}
    efforts = info.reasoning_efforts
    effort = next((value for value in ("low", "minimal", "medium", "high", "xhigh", "max")
                   if value in efforts), "low") if info.reasoning_required else "none"
    tokens = min(info.max_out, max(64, 4096 if info.reasoning_required else 64))

    def reserve(request_id):
        budget.BUDGET.wait_slot("crew", info.id, "model-scan", "model_probe",
                               should_stop=lambda: time.monotonic() >= deadline)

    ok, error = False, ""
    try:
        text = services.chat_complete([{"role": "user", "content": "Reply with one word: OK"}],
            api_key, info.id, max_tokens=tokens, effort=effort, stats=stats, retry_on_empty=False,
            timeout=(10, 35), deadline=deadline, production_budget=ledger, before_post=reserve,
            _catalog_candidate=info, _record_health=False)
        ok = bool(text.strip()) and stats.get("finish") != "length"
        if not ok:
            error = "Probe returned empty or truncated content."
    except budget.BudgetExhausted:
        if ledger.snapshot()["requests"] == 0:
            raise  # No quota is a scan blocker, not a failed model.
        error = "Probe needs another request after a provider error; the one-request cap was retained."
    except services.RequestCancelled:
        raise RuntimeError("Model scan stopped while waiting for request quota.")
    except Exception as exc:
        error = services._diagnostic_text(str(exc), api_key, 500)
    usage = ledger.snapshot()
    measured = [row for row in usage["receipts"] if row["usage_complete"]]
    budget.BUDGET.record(info.id, ok, sum(row["prompt_tokens"] for row in measured),
                         sum(row["completion_tokens"] for row in measured), "model-scan", err=error)
    return {"ok": ok, "milliseconds": round((time.monotonic() - started) * 1000), "error": error,
            "requests": usage["requests"], "actual_tokens": usage["actual_tokens"],
            "usage_complete": usage["usage_complete"],
            **({"provider_error": stats["provider_error"]} if stats.get("provider_error") else {})}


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
