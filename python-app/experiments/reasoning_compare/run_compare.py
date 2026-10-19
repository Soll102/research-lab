"""MiniMax M3.1 Flash effort levels vs a non-reasoning model — 5 runs.

Arms (same question, same settings: eco, research, no experiments, code roles
identical):
  M0_none   MiniMax first, ROLE_EFFORT = none   (probe: still reasons ~490 tok)
  M1_low    MiniMax first, ROLE_EFFORT = low
  M2_high   MiniMax first, ROLE_EFFORT = high
  M3_max    MiniMax first, ROLE_EFFORT = max    (probe: ~1,600 reasoning tok)
  S0_super  super-vl first, no MiniMax, effort none  (non-reasoning baseline)

Effort is patched on B.ROLE_EFFORT for the whole run and restored afterwards —
`Crew.ask` reads it per request, so this isolates the effort knob without
touching the power mode (which would also change max_tokens and timeouts).

Usage: python experiments/reasoning_compare/run_compare.py [M0_none M3_max ...]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "experiments" / "pool_compare"))

import run_compare as RC          # noqa: E402
from core import budget as B      # noqa: E402

MINI = "minimax/minimax-m3.1-flash:free"
SUPER = "nvidia/nemotron-3.5-super-vl:free"
DOTS = "dots-studio/dots-3-note-preview:free"
ULTRA = "nvidia/nemotron-3-ultra-550b-a55b:free"

MINI_CHAIN = lambda role: [MINI, SUPER, DOTS, ULTRA]      # noqa: E731
BASE_CHAIN = lambda role: [SUPER, DOTS, ULTRA]            # noqa: E731

ARMS = {
    "M0_none": ("minimax · effort none", MINI_CHAIN, "none"),
    "M1_low": ("minimax · effort low", MINI_CHAIN, "low"),
    "M2_high": ("minimax · effort high", MINI_CHAIN, "high"),
    "M3_max": ("minimax · effort max", MINI_CHAIN, "max"),
    "S0_super": ("super-vl · no reasoning", BASE_CHAIN, "none"),
}


def run_arm(name: str, chain, effort: str, root: Path) -> dict:
    saved = dict(B.ROLE_EFFORT)
    try:
        for role in B.ROLE_EFFORT:
            B.ROLE_EFFORT[role] = effort
        return RC.run_pool(name, chain, root / "runs")
    finally:
        B.ROLE_EFFORT.clear()
        B.ROLE_EFFORT.update(saved)


def main(argv: list[str]) -> int:
    root = APP / "experiments" / "reasoning_compare"
    (root / "runs").mkdir(parents=True, exist_ok=True)
    names = [n for n in (argv or ARMS) if n in ARMS]
    path = root / "results.json"
    results = {}
    if path.is_file():
        try:
            results = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            results = {}

    for name in names:
        label, chain, effort = ARMS[name]
        print(f"\n=== {name} ({label}) ===", flush=True)
        t0 = time.time()
        m = run_arm(name, chain, effort, root)
        m["arm"] = label
        m["effort"] = effort
        m["wall_seconds"] = round(time.time() - t0, 1)
        results[name] = m
        path.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        rv = m.get("review") or {}
        print(f"  {m['status']} calls={m['calls']} tok={m['tokens']} "
              f"reason={m['reasoning_tokens']} fail={m['steps_failed']}/{m['steps_total']} "
              f"words={m['report_words']} reviewer={rv.get('total')} "
              f"honesty={rv.get('honesty')} ({m['wall_seconds']}s)", flush=True)
    print("\nDONE ->", path, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
