"""Self-healing experiment loop (AutoResearchClaw stage 13 equivalent).

When the sandbox run fails with a fixable error, ask the coder model to patch
the code, re-scan it (AST) and rerun — bounded by attempt and budget limits.

Not retried on purpose:
- `blocked`  — the AST scanner refused the code (intentional, never run it)
- `missing_module` — the sandbox has no network, so pip install is impossible;
  retrying only burns requests
- `timeout` — a timeout usually means an algorithmic problem; rerunning it costs
  the full timeout again, so we stop and report instead
"""
from __future__ import annotations

import re

MAX_ATTEMPTS = 3

DIAG_SYS = (
    "You repair a Python experiment that failed inside a sandbox. "
    "You receive the failing code and its error output. Fix ONLY the cause of the "
    "failure; keep the experiment logic, metric names and print protocol unchanged. "
    "Return the FULL corrected file in ONE ```python block, no commentary. "
    "Rules: standard library + numpy/scipy/scikit-learn/pandas/matplotlib only; "
    "no network; no subprocess; write files only in the current directory; "
    "seed all randomness; print `KEY: value` lines and a final `RESULT_JSON: {...}` "
    "line; finish with `DONE: ok`."
)


def missing_module(stdout: str) -> str | None:
    """Module name from `No module named 'X'` (also when the code catches it and prints ERROR)."""
    m = re.search(r"No module named '([^']+)'", stdout or "")
    return m.group(1) if m else None


def failure_kind(result: dict) -> str:
    """Classify a sandbox result: ok | blocked | missing_module | timeout | error."""
    if result.get("ok"):
        return "ok"
    if result.get("backend") == "blocked" or result.get("blocked"):
        return "blocked"
    if result.get("timed_out"):
        return "timeout"
    if missing_module(result.get("stdout") or ""):
        return "missing_module"
    return "error"


def _extract_code(text: str) -> str:
    """Take the code from a model reply (prefers a ```python fence)."""
    s = (text or "").strip()
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", s, re.S)
    if blocks:
        return max(blocks, key=len).strip()
    lines = s.split("\n")
    for i, ln in enumerate(lines):
        if ln.startswith(("import ", "from ", "def ", "class ", "#")):
            return "\n".join(lines[i:]).strip()
    return ""


def diagnose(crew, code: str, result: dict, question: str) -> str | None:
    """One repair request. Returns the patched code, or None if unusable."""
    user = (f"Research question: {question}\n\n"
            f"Code that failed:\n```python\n{(code or '')[:14000]}\n```\n\n"
            f"exit={result.get('exit')} · timeout={result.get('timed_out')} · "
            f"backend={result.get('backend')}\n\n"
            f"Error output (tail):\n{(result.get('stdout') or '')[-4000:]}")
    out = crew.ask("coder", "sua-code", [
        {"role": "system", "content": DIAG_SYS},
        {"role": "user", "content": user},
    ], want_tokens=6000)
    patched = _extract_code(out)
    if not patched or patched.strip() == (code or "").strip():
        return None
    return patched


def run_with_repair(crew, code: str, workdir, timeout_s: int,
                    max_attempts: int = MAX_ATTEMPTS) -> tuple[str, dict, list]:
    """Run, and on a fixable failure patch + rerun. Returns (final_code, result, history)."""
    from . import sandbox as SB

    history: list[dict] = []
    current = code or ""
    last: dict = {}
    for attempt in range(1, max_attempts + 1):
        res = SB.run(current, workdir=workdir, timeout_s=timeout_s)
        last = {"ok": bool(res.ok), "backend": res.backend, "exit": res.exit,
                "timed_out": bool(res.timed_out), "seconds": round(res.seconds, 1),
                "stdout": res.stdout or "", "note": res.note or "",
                "blocked": list(res.blocked or [])}
        kind = failure_kind(last)
        history.append({"attempt": attempt, "kind": kind, "ok": last["ok"],
                        "exit": last["exit"], "seconds": last["seconds"],
                        "note": last["note"][:160]})
        if kind != "error" or attempt >= max_attempts:
            break
        crew._check_stop()
        patched = diagnose(crew, current, last, getattr(crew, "question", ""))
        if not patched:
            crew._log("sua-code", f"Repair attempt {attempt}: no usable patch", ok=False)
            break
        crew._write(f"04b_fix_{attempt}.py", patched)
        crew._log("sua-code", f"Repair attempt {attempt}: patched and rerunning", ok=True,
                  note=f"exit was {last['exit']}")
        current = patched
    return current, last, history
