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
import json
import hashlib
from . import sandbox as SB

MAX_ATTEMPTS = 3

DIAG_SYS = (
    "You repair a Python experiment that failed inside a sandbox. "
    "You receive the failing code and its error output. Fix ONLY the cause of the "
    "failure; keep the experiment logic, metric names and print protocol unchanged. "
    "Return the FULL corrected file in ONE ```python block, no commentary. "
    "You have no interactive tools or terminal; return actual standalone Python, "
    "never tool-call tags or Bash commands. Read the full frozen inputs using the "
    "injected manifest snapshot paths. Preserve the complete approved method, "
    "including cohort, normalization, uncertainty, seed, and success checks. "
    "Measurements and RESULT_JSON must come from calculations over those inputs; "
    "expected benchmark values are comparison targets only and must never replace "
    "computed measurements. Do not remove failed checks or fabricate success. "
    + SB.CODE_SOURCE_REUSE_HINT + " "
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
    if result.get("backend") in {"wsl", "docker"} and any(
        term in (result.get("note") or "").lower() for term in ("not prepared", "not ready")
    ):
        return "environment_unavailable"
    if result.get("timed_out"):
        return "timeout"
    if missing_module(result.get("stdout") or ""):
        return "missing_module"
    return "error"


def _extract_code(text: str) -> str:
    """Use the same complete-file extraction as initial code generation."""
    from .crew import Crew
    return Crew._extract_code(text).strip()


def diagnose(crew, code: str, result: dict, question: str) -> str | None:
    """One repair request. Returns the patched code, or None if unusable."""
    from .crew import Crew
    protocol = getattr(crew, "research_protocol", {}) or {}
    plan = getattr(crew, "proposal", "") or json.dumps(protocol.get("protocol") or {}, ensure_ascii=False)
    user = (f"Research question: {question}\n\n"
            f"Complete approved method (preserve it):\n{plan}\n\n"
            f"Complete code that failed:\n```python\n{code or ''}\n```\n\n"
            f"exit={result.get('exit')} · timeout={result.get('timed_out')} · "
            f"backend={result.get('backend')}\n\n"
            f"Error output (tail):\n{(result.get('stdout') or '')[-4000:]}")
    out = crew.ask("coder", "sua-code", [
        {"role": "system", "content": DIAG_SYS},
        {"role": "user", "content": user},
    ], want_tokens=6000, response_validator=Crew._validate_code_response)
    patched = Crew._validate_code_response(out)
    if not patched or patched.strip() == (code or "").strip():
        return None
    return patched


def _restore_frozen_inputs(crew, workdir) -> None:
    """Rebuild each retry from verified source snapshots, never failed outputs."""
    from . import workspace as WS
    for info in getattr(crew, "local_inputs", []) or []:
        source = WS._jail(info["snapshot"], base=crew.dir)
        with source.open("rb") as handle:
            data = handle.read(WS.MAX_READ_BYTES + 1)
        if len(data) > WS.MAX_READ_BYTES or len(data) != info["bytes"] or hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise ValueError(f"Input snapshot changed: {info['path']}")
        target = WS._jail(info["snapshot"], base=workdir)
        WS.atomic_write(target, data)


def run_with_repair(crew, code: str, workdir, timeout_s: int,
                    max_attempts: int = MAX_ATTEMPTS) -> tuple[str, dict, list]:
    """Run, and on a fixable failure patch + rerun. Returns (final_code, result, history)."""
    from . import sandbox as SB, workspace as WS
    from pathlib import Path
    import shutil
    from .crew import Crew, CrewError, CrewStopped
    from . import budget as B

    original_workdir = Path(workdir)
    history: list[dict] = []
    current = code or ""
    last: dict = {}
    for attempt in range(1, max_attempts + 1):
        crew._check_stop()
        if attempt > 1:
            # Keep failed outputs, but do not let them masquerade as the repaired run.
            workdir = WS.new_experiment_dir(crew.run_id, base=crew.workspace_base)
            if not getattr(crew, "local_inputs", []) and (original_workdir / "inputs").is_dir():
                shutil.copytree(original_workdir / "inputs", Path(workdir) / "inputs")
        _restore_frozen_inputs(crew, workdir)
        if getattr(crew, "code_conformance_required", False):
            from . import crew_code_review as CR
            CR.require(crew, current)
        res = SB.run(current, workdir=workdir, timeout_s=timeout_s, require_isolation=True)
        last = {"ok": bool(res.ok), "backend": res.backend, "exit": res.exit,
                "workdir": str(workdir),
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
        crew._write(f"04b_failed_attempt_{attempt}.json", json.dumps(last, ensure_ascii=False, indent=2))
        try:
            patched = diagnose(crew, current, last, getattr(crew, "question", ""))
        except (CrewStopped, B.BudgetExhausted):
            raise
        except RuntimeError as exc:
            crew._log("sua-code", f"Repair attempt {attempt}: model repair failed", ok=False,
                      note=str(exc)[:200])
            break
        if not patched:
            crew._log("sua-code", f"Repair attempt {attempt}: no usable patch", ok=False)
            break
        try:
            patched = Crew._validate_code_response(patched)
            if getattr(crew, "code_conformance_required", False):
                patched = CR.ensure(crew, patched)
                patched = Crew._validate_code_response(patched)
        except (CrewStopped, B.BudgetExhausted):
            raise
        except RuntimeError as exc:
            crew._log("sua-code", f"Repair attempt {attempt}: patch rejected before execution", ok=False,
                      note=str(exc)[:200])
            break
        crew._write(f"04b_fix_{attempt}.py", patched)
        crew._log("sua-code", f"Repair attempt {attempt}: patched and rerunning", ok=True,
                  note=f"exit was {last['exit']}")
        current = patched
    return current, last, history
