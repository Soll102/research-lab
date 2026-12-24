"""Conservative per-run accounting, independent of the global provider quota.

Reservations are allowances, never observed usage. An uncertain HTTP attempt
retains its full allowance, including across a restart. Completion usage already
includes reasoning; the reasoning counter is diagnostic only.
"""
from __future__ import annotations

import copy
import json
import math
import threading
import time

from .budget import BudgetExhausted


def _counter(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def prompt_upper_bound(messages: list[dict]) -> int:
    if not isinstance(messages, list) or any(not isinstance(m, dict) for m in messages):
        raise ValueError("Messages must be a list of objects")
    # Includes serialized media. This is a conservative byte allowance, not an
    # exact tokenizer; receipts explicitly expose any bound discrepancy.
    return len(json.dumps(messages, ensure_ascii=False, allow_nan=False).encode("utf-8")) + 1024 * len(messages)


def restore_limits(record: dict, usage: dict | None) -> tuple[RunBudget | None, float]:
    """Use identical budget and active-time checks for restore preview and resume."""
    limit = _counter(record.get("max_run_seconds", 0), "max_run_seconds")
    remaining = limit
    # An interrupted node can consume time after the last completed node.
    for receipt in (record, usage or {}):
        if "remaining_run_seconds" in receipt:
            seconds = receipt["remaining_run_seconds"]
            if (type(seconds) not in (int, float) or not 0 <= seconds <= limit
                    or not math.isfinite(seconds)):
                raise ValueError("Invalid remaining active time in saved run")
            remaining = min(remaining, seconds)

    prior = record.get("production_budget")
    if usage is None:
        return (RunBudget.restore(prior, deadline=None) if prior is not None else None), remaining
    current = usage.get("production_budget")
    if current is None:
        if prior is not None:
            raise ValueError("Production budget is missing from the usage checkpoint")
        return None, remaining
    budget = RunBudget.restore(current, deadline=None)
    if prior is not None:
        RunBudget.restore(prior, deadline=None)
        if (budget.max_tokens, budget.max_requests) != (prior["max_tokens"], prior["max_requests"]):
            raise ValueError("Production budget caps changed since checkpoint")
        receipts = {r["request_id"]: r for r in current["receipts"]}
        for old in prior["receipts"]:
            now = receipts.get(old["request_id"])
            if now is None:
                raise ValueError("Production budget lost earlier requests")
            if (old["prompt_bound"], old["max_output"]) != (now["prompt_bound"], now["max_output"]):
                raise ValueError("Production request bounds changed since checkpoint")
            if old["usage_complete"] and old != now:
                raise ValueError("Settled production receipt changed since checkpoint")
    return budget, remaining


class RunBudget:
    def __init__(self, max_tokens=100000, max_requests=80, deadline=None):
        self.max_tokens = _counter(max_tokens, "max_tokens")
        self.max_requests = _counter(max_requests, "max_requests")
        if deadline is not None and (isinstance(deadline, bool) or not isinstance(deadline, (int, float))
                                     or not math.isfinite(deadline)):
            raise ValueError("Deadline must be finite")
        self.deadline = deadline
        self._lock = threading.RLock()
        self._receipts = {}

    def _snapshot(self):
        receipts = list(self._receipts.values())
        complete = all(r["usage_complete"] for r in receipts)
        charged = sum(r["actual_tokens"] if r["usage_complete"] else r["reserved_tokens"] for r in receipts)
        return {"schema": 1, "max_tokens": self.max_tokens, "max_requests": self.max_requests,
                "requests": len(receipts),
                "actual_tokens": sum(r["actual_tokens"] for r in receipts) if complete else None,
                "remaining_tokens": max(0, self.max_tokens - charged), "usage_complete": complete,
                "over_budget": charged > self.max_tokens or len(receipts) > self.max_requests,
                "receipts": copy.deepcopy(receipts)}

    def reserve(self, request_id, prompt_bound, max_output):
        if not isinstance(request_id, str) or not request_id or request_id.strip() != request_id:
            raise ValueError("A unique request ID is required")
        _counter(prompt_bound, "prompt_bound")
        _counter(max_output, "max_output")
        with self._lock:
            old = self._receipts.get(request_id)
            if old:
                if (old["prompt_bound"], old["max_output"]) != (prompt_bound, max_output):
                    raise ValueError("Request ID already reserved with different bounds")
                return
            snap = self._snapshot()
            if self.deadline is not None and time.monotonic() >= self.deadline:
                raise BudgetExhausted("Production deadline exhausted")
            if snap["over_budget"] or snap["requests"] >= self.max_requests:
                raise BudgetExhausted("Production request budget exhausted")
            if prompt_bound + max_output > snap["remaining_tokens"]:
                raise BudgetExhausted("Production token budget exhausted")
            self._receipts[request_id] = {
                "request_id": request_id, "prompt_bound": prompt_bound, "max_output": max_output,
                "reserved_tokens": prompt_bound + max_output, "prompt_tokens": None,
                "completion_tokens": None, "reasoning_tokens": None, "actual_tokens": None,
                "usage_complete": False, "bound_exceeded": False, "settled": False}

    def settle(self, request_id, usage):
        with self._lock:
            if request_id not in self._receipts:
                raise ValueError("Unknown request ID")
            r = self._receipts[request_id]
            complete = (isinstance(usage, dict) and usage.get("usage_complete") is True
                        and type(usage.get("prompt")) is int and usage["prompt"] >= 0
                        and type(usage.get("total")) is int and usage["total"] >= 0)
            if not complete:
                r["settled"] = True
                return
            prompt, completion = usage["prompt"], usage["total"]
            reasoning = usage.get("reasoning", 0)
            reasoning = min(reasoning, completion) if type(reasoning) is int and reasoning >= 0 else 0
            if r["usage_complete"]:
                if (r["prompt_tokens"], r["completion_tokens"], r["reasoning_tokens"]) != (prompt, completion, reasoning):
                    raise ValueError("Conflicting usage for settled request")
                return
            r.update(prompt_tokens=prompt, completion_tokens=completion, reasoning_tokens=reasoning,
                     actual_tokens=prompt + completion, usage_complete=True, settled=True,
                     bound_exceeded=prompt > r["prompt_bound"] or completion > r["max_output"])
            if self._snapshot()["over_budget"]:
                raise BudgetExhausted("Measured production usage exceeded the token cap")

    def snapshot(self):
        with self._lock:
            return self._snapshot()

    def _discard_unsent(self, request_id):
        """Transport admission failed before its worker started; never for sent HTTP."""
        with self._lock:
            if request_id in self._receipts and not self._receipts[request_id]["settled"]:
                del self._receipts[request_id]

    @classmethod
    def restore(cls, record, *, deadline):
        if not isinstance(record, dict) or type(record.get("schema")) is not int or record["schema"] != 1:
            raise ValueError("Unsupported production budget schema")
        restored = cls(record.get("max_tokens"), record.get("max_requests"), deadline)
        receipts = record.get("receipts")
        if not isinstance(receipts, list):
            raise ValueError("Invalid production receipts")
        # Validate raw receipts and derive all totals rather than trusting saved
        # allowances. Pending reservations stay uncertain after a crash.
        for raw in receipts:
            if not isinstance(raw, dict):
                raise ValueError("Invalid production receipt")
            rid = raw.get("request_id")
            if not isinstance(rid, str) or not rid or rid.strip() != rid or rid in restored._receipts:
                raise ValueError("Duplicate or invalid production request ID")
            p, c = _counter(raw.get("prompt_bound"), "prompt_bound"), _counter(raw.get("max_output"), "max_output")
            if any(type(raw.get(k)) is not bool for k in ("usage_complete", "bound_exceeded", "settled")):
                raise ValueError("Invalid production receipt flags")
            if raw["usage_complete"]:
                actual_p = _counter(raw.get("prompt_tokens"), "prompt_tokens")
                actual_c = _counter(raw.get("completion_tokens"), "completion_tokens")
                reason = _counter(raw.get("reasoning_tokens"), "reasoning_tokens")
                if reason > actual_c or not raw["settled"]:
                    raise ValueError("Invalid production usage")
                actual, exceeded = actual_p + actual_c, actual_p > p or actual_c > c
            else:
                actual_p = actual_c = reason = actual = None
                exceeded = False
            _counter(raw.get("reserved_tokens"), "reserved_tokens")
            if raw["usage_complete"]:
                _counter(raw.get("actual_tokens"), "actual_tokens")
            expected = {"request_id": rid, "prompt_bound": p, "max_output": c, "reserved_tokens": p + c,
                        "prompt_tokens": actual_p, "completion_tokens": actual_c, "reasoning_tokens": reason,
                        "actual_tokens": actual, "usage_complete": raw["usage_complete"],
                        "bound_exceeded": exceeded, "settled": raw["settled"]}
            if raw != expected:
                raise ValueError("Production receipt counters do not match")
            restored._receipts[rid] = expected
        for key in ("requests", "remaining_tokens"):
            _counter(record.get(key), key)
        if record.get("actual_tokens") is not None:
            _counter(record["actual_tokens"], "actual_tokens")
        if any(type(record.get(k)) is not bool for k in ("over_budget", "usage_complete")):
            raise ValueError("Invalid production budget flags")
        if record != restored.snapshot():
            raise ValueError("Production budget totals do not match receipts")
        return restored
