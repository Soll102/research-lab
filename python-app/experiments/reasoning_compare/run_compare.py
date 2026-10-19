"""Reasoning vs non-reasoning models on the same question — 5 runs.

Arm M (reasoning): minimax/minimax-m3.1-flash first everywhere. The probe on
2026-10-19 showed it emits reasoning tokens even with effort="none" (279 tokens),
so "off" is not a real arm for this model — the comparison is model-class.

Arm S (non-reasoning): nemotron-3.5-super-vl first, MiniMax absent from the
chain. Same question, same settings (eco, research, no experiments), code roles
identical.

Usage: python experiments/reasoning_compare/run_compare.py [M1 M2 ...]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "experiments" / "pool_compare"))

import run_compare as RC          # noqa: E402  (reuses run_pool + metrics)

MINI = "minimax/minimax-m3.1-flash:free"
SUPER = "nvidia/nemotron-3.5-super-vl:free"
DOTS = "dots-studio/dots-3-note-preview:free"
ULTRA = "nvidia/nemotron-3-ultra-550b-a55b:free"

# 3 reasoning runs vs 2 non-reasoning runs: the extra sample goes to the new
# model (unknown variance) and keeps the total at 5 runs / ~1 hour.
ARMS = {
    "M1_minimax": ("reasoning", lambda role: [MINI, SUPER, DOTS, ULTRA]),
    "M2_minimax": ("reasoning", lambda role: [MINI, SUPER, DOTS, ULTRA]),
    "M3_minimax": ("reasoning", lambda role: [MINI, SUPER, DOTS, ULTRA]),
    "S1_supervl": ("non-reasoning", lambda role: [SUPER, DOTS, ULTRA]),
    "S2_supervl": ("non-reasoning", lambda role: [SUPER, DOTS, ULTRA]),
}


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
        arm, chain = ARMS[name]
        print(f"\n=== {name} ({arm}) ===", flush=True)
        t0 = time.time()
        m = RC.run_pool(name, chain, root / "runs")
        m["arm"] = arm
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
