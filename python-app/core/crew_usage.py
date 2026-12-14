"""Run-scoped usage. Never use day-wide counters, prompts or response bodies.

A workflow step is an event, not an HTTP request. A completed model invocation
may group several HTTP attempts (e.g. mandatory-reasoning negotiation). Recover
these groups from response metadata and join their IDs to settled run receipts.
Reasoning tokens are already part of completion, never an additional charge.
"""

from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import stat

__all__ = ["build_usage", "render_md"]

_RESPONSE = re.compile(r"response-([0-9]{4,8})-([0-9]{1,2})\.json")
_MAX_BYTES = 64 * 1024
_MAX_RECORDS = 4096


def _n(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        return default


def _clock(seconds: float) -> str:
    s = int(round(float(seconds or 0)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m {sec:02d}s"
    if m:
        return f"{m}m {sec:02d}s"
    return f"{sec}s"


def _plain(entry, *, directory=False):
    """Reject links, junctions, device files and hard-linked metadata."""
    if getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    if directory:
        return stat.S_ISDIR(entry.st_mode)
    return stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1 and entry.st_size <= _MAX_BYTES


def _request_ids(entries):
    if not isinstance(entries, list):
        return []
    return [r["request_id"] for r in entries if isinstance(r, dict)
            and isinstance(r.get("request_id"), str) and 0 < len(r["request_id"]) <= 128]


def _responses(run_dir, calls):
    """Read only bounded response metadata under the caller's trusted run root.

    No path in run.json or in a response is followed. Never open request files:
    they contain the prompt. Unreadable/ambiguous receipts remain unattributed.
    """
    if not run_dir or not calls:
        return
    root = Path(run_dir).absolute()
    folder = root / "context"
    try:
        if (not _plain(root.lstat(), directory=True) or not _plain(folder.lstat(), directory=True)
                or folder.resolve(strict=True) != folder):
            return
        files = []
        for p in folder.glob("response-*.json"):
            match = _RESPONSE.fullmatch(p.name)
            if not match:
                continue
            index, hop = map(int, match.groups())
            if not 0 < index <= calls or p.name != f"response-{index:04d}-{hop}.json":
                continue
            files.append((p, index, hop))
            if len(files) > _MAX_RECORDS:
                return
    except (OSError, RuntimeError):
        return
    seen = Counter(index for _, index, _ in files)
    for path, index, hop in files:
        try:
            info = path.lstat()
            if seen[index] != 1 or not _plain(info) or path.resolve(strict=True) != path:
                continue
            with path.open("rb") as f:
                if not os.path.samestat(info, os.fstat(f.fileno())):
                    continue
                payload = f.read(_MAX_BYTES + 1)
            if len(payload) > _MAX_BYTES:
                continue
            rec = json.loads(payload)
            if not isinstance(rec, dict) or rec.get("schema") != 1:
                continue
            model, stage = rec.get("model"), rec.get("stage")
            if not all(isinstance(x, str) and re.fullmatch(r"[\w./:@+-]{1,180}", x) for x in (model, stage)):
                continue
            ids = _request_ids(rec.get("requests"))
            if not ids or len(ids) != len(rec["requests"]) or len(ids) > index:
                continue
            # For runs without a production ledger only the final decoded
            # response has measured usage. Prior retry usage stays unknown.
            usage = rec.get("usage")
            actual = None
            if (rec.get("usage_complete") is True and isinstance(usage, dict)
                    and all(type(usage.get(k)) is int and usage[k] >= 0 for k in ("prompt", "total"))):
                actual = usage["prompt"] + usage["total"]
            yield model, stage, ids, actual, hop
        except (OSError, ValueError, RecursionError, RuntimeError):
            continue


def _ledger(production):
    """Confirmed sent IDs only. Never count a pending reservation as an HTTP attempt."""
    entries = production.get("receipts")
    ids = _request_ids(entries)
    counts = Counter(ids)
    settled = {}
    for row in entries if isinstance(entries, list) else []:
        if not isinstance(row, dict) or row.get("settled") is not True:
            continue
        rid = row.get("request_id")
        if not isinstance(rid, str) or counts[rid] != 1:
            continue
        amount = row.get("actual_tokens")
        complete = (row.get("usage_complete") is True and type(amount) is int and amount >= 0
                    and all(type(row.get(k)) is int and row[k] >= 0
                            for k in ("prompt_tokens", "completion_tokens"))
                    and amount == row["prompt_tokens"] + row["completion_tokens"])
        settled[rid] = amount if complete else None
    verified = isinstance(entries, list) and len(entries) == len(settled) == production.get("requests")
    return settled, verified


def build_usage(summary: dict, *, run_dir: Path | None = None) -> dict:
    """Keep run-level counters intact; do not infer HTTP activity from progress events."""
    summary = summary or {}
    steps = [s for s in (summary.get("steps") or []) if isinstance(s, dict)]
    calls, tokens = _n(summary.get("calls")), _n(summary.get("tokens"))
    tok_in, tok_out = _n(summary.get("tokens_in")), _n(summary.get("tokens_out"))
    split_known = bool(tok_in or tok_out)
    if not split_known:
        tok_out = tokens  # legacy JSON compatibility; report marks the split unknown
    production = summary.get("production_usage")
    has_ledger = isinstance(production, dict)
    receipts, verified = _ledger(production) if has_ledger else ({}, False)
    responses = list(_responses(run_dir, calls))
    counts = Counter(rid for _, _, ids, _, _ in responses for rid in ids)
    evidence = has_ledger or bool(responses)
    by_model, by_stage = {}, {}

    def rows(model, stage):
        for key, bucket in ((model, by_model), (stage, by_stage)):
            if key:
                yield bucket.setdefault(key, {"key": key, "events": 0, "model_events": 0,
                    "calls": 0, "logical_calls": 0 if evidence else None,
                    "http_attempts": 0 if evidence else None, "tokens": 0,
                    "unknown_usage_attempts": 0, "seconds": 0.0})

    model_events = 0
    for step in steps:
        model = (step.get("model") or "").strip()
        stage = (step.get("stage") or "").strip() or "(unknown)"
        model_events += bool(model)
        for row in rows(model, stage):
            row["events"] += 1
            row["model_events"] += bool(model)
            row["seconds"] += float(step.get("seconds") or 0)
            if not evidence and model:
                # Historical callers expected calls per model. Do not label
                # these observations as measured HTTP or logical calls.
                row["calls"] += 1
                row["tokens"] += _n(step.get("tokens"))

    linked = logical = retry_hops = 0
    for model, stage, ids, actual, hop in responses:
        if any(counts[rid] != 1 or (has_ledger and rid not in receipts) for rid in ids):
            continue
        if not has_ledger:
            receipts.update(dict.fromkeys(ids))
            receipts[ids[-1]] = actual
        known = [receipts[rid] for rid in ids if receipts[rid] is not None]
        linked += len(ids)
        logical += 1
        retry_hops += int(hop > 0)
        for row in rows(model, stage):
            row["logical_calls"] += 1
            row["calls"] += 1
            row["http_attempts"] += len(ids)
            row["tokens"] += sum(known)
            row["unknown_usage_attempts"] += len(ids) - len(known)

    if not has_ledger:
        verified = bool(responses) and len(receipts) == calls
    http = len(receipts) if verified else None
    linked_all = http is not None and linked == http
    models = sorted(by_model.values(), key=lambda r: (-r["tokens"], r["key"]))
    stages = sorted(by_stage.values(), key=lambda r: (-r["tokens"], r["key"]))
    attributed = sum(r["tokens"] for r in models)
    unknown = sum(v is None for v in receipts.values())
    reasoning = _n(summary.get("reasoning_tokens"))
    # Old clients consume "retried" as a heuristic. Expose its basis,
    # but never present event arithmetic as measured transport retries.
    retries = (linked - logical + retry_hops if linked_all else
               max(0, model_events - calls) if not evidence else None)
    return {
        "run": {
            "id": summary.get("id", ""), "ts": summary.get("ts", ""),
            "question": "", "status": summary.get("status", ""),
            "error": ("Details in run.json" if run_dir and summary.get("error") else summary.get("error", "")),
            "papers": _n(summary.get("papers")),
        },
        "totals": {
            "calls": calls, "logical_calls": logical if linked_all else None,
            "http_attempts": http, "workflow_events": len(steps), "model_events": model_events,
            "tokens": tokens, "tokens_in": tok_in, "tokens_out": tok_out,
            "reasoning_tokens": reasoning,
            "reasoning_share": round(100.0 * reasoning / tokens, 1) if tokens else 0.0,
            "avg_per_call": int(round(tokens / calls)) if calls else 0,
            "seconds": round(float(summary.get("seconds") or 0), 1),
        },
        "input_output_split_recorded": split_known,
        "by_model": models, "by_stage": stages,
        "attribution": {
            "source": "production_receipts" if has_ledger else "response_metadata" if evidence else "legacy_events",
            "confirmed_http_attempts": len(receipts) if evidence else None,
            "linked_http_attempts": linked if evidence else None,
            "unattributed_http_attempts": len(receipts) - linked if evidence else None,
            "unknown_usage_attempts": unknown if evidence else None,
            "known_logical_calls": logical if evidence else None,
            "attributed_tokens": attributed, "unattributed_tokens": max(0, tokens - attributed),
            "excess_attributed_tokens": max(0, attributed - tokens),
            "usage_complete": verified and not unknown and sum(v or 0 for v in receipts.values()) == tokens,
        },
        "retries": {
            "model_steps": model_events, "requests": calls, "retried": retries,
            "transport_retries": linked - logical if linked_all else None,
            "same_model_retry_hops": retry_hops if linked_all else None,
            "basis": "response_ids" if linked_all else "legacy_estimate" if not evidence else "unknown",
        },
        "models_declared": summary.get("models") if isinstance(summary.get("models"), dict) else {},
    }


def _shown(n):
    return f"{n:,}" if type(n) is int else "unknown"


def render_md(u: dict) -> str:
    u = u or {}
    run, tot = u.get("run") or {}, u.get("totals") or {}
    info = u.get("attribution") or {}
    retries = u.get("retries") or {}
    lines = ["# Token & request report", "",
             f"Run {run.get('id') or '(unknown)'} | {run.get('status', '')} | {run.get('ts', '')}", ""]
    if run.get("error"):
        lines += [f"> **Error:** {run['error']}", ""]
    lines += ["## Totals", "",
              "| Workflow events | Logical model calls | HTTP attempts | Wall time | Recorded tokens |",
              "|---:|---:|---:|---:|---:|",
              f"| {_shown(tot.get('workflow_events'))} | {_shown(tot.get('logical_calls'))} "
              f"| {_shown(tot.get('http_attempts'))} | {_clock(tot.get('seconds', 0))} "
              f"| {_shown(tot.get('tokens'))} |", "",
              "A logical call is one model invocation, including a failed validation. "
              "It may need multiple HTTP attempts. Workflow events also include non-model progress.", ""]
    if u.get("input_output_split_recorded"):
        lines += [f"Input: {_shown(tot.get('tokens_in'))}. Output: {_shown(tot.get('tokens_out'))}. "
                  f"Reasoning: {_shown(tot.get('reasoning_tokens'))} (already included in output).", ""]
    else:
        lines += ["Input/output split unknown.", ""]
    if info.get("source") == "legacy_events" or not info:
        lines += [f"Historical run counter: {_shown(tot.get('calls'))}. "
                  "Model-event token values are not proof of HTTP attempts or retries.", ""]
    elif not info.get("usage_complete"):
        lines += ["> Usage is incomplete or inconsistent. Unknown usage is not zero. "
                  f"Confirmed HTTP attempts: {_shown(info.get('confirmed_http_attempts'))}; "
                  f"without measured usage: {_shown(info.get('unknown_usage_attempts'))}. "
                  "Reserved allowances are never counted as actual tokens.", ""]
    if info.get("unattributed_tokens") or info.get("unattributed_http_attempts"):
        lines += [f"> Unattributed tokens: {_shown(info.get('unattributed_tokens'))}; "
                  f"unattributed HTTP attempts: {_shown(info.get('unattributed_http_attempts'))}. "
                  "No model or stage was guessed for missing data.", ""]
    if info.get("excess_attributed_tokens"):
        lines += [f"> Breakdown exceeds the run total by {_shown(info['excess_attributed_tokens'])} tokens.", ""]
    if retries.get("basis") == "response_ids":
        lines += [f"Transport retries within a call: {retries['transport_retries']}. "
                  f"Same-model retry calls: {retries['same_model_retry_hops']}.", ""]
    for label, bucket in (("model", "by_model"), ("stage", "by_stage")):
        if not u.get(bucket):
            continue
        lines += [f"## By {label}", "",
                  f"| {label} | events | linked logical calls | linked HTTP attempts | "
                  "recorded tokens | share | event seconds |", "|---|---:|---:|---:|---:|---:|---:|"]
        for row in u[bucket]:
            share = 100 * row["tokens"] / tot["tokens"] if tot.get("tokens") else 0
            lines.append(f"| {row['key']} | {_shown(row.get('events'))} | {_shown(row.get('logical_calls'))} "
                         f"| {_shown(row.get('http_attempts'))} | {row['tokens']:,} "
                         f"| {share:.1f}% | {row['seconds']:.1f} |")
        lines.append("")
    lines += ["Event durations may overlap. Only this run's counters and linked receipts are used.", ""]
    return "\n".join(lines)
