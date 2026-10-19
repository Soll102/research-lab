"""One deep-report run: outline -> section by section (~9k words)."""
import json, sys, time
from pathlib import Path
APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP))
from core import crew as CR, storage  # noqa: E402

Q = ("Attention Is All You Need: Can Small Models beats Modern LLMs like claude and "
     "gpt? how to make strong small agent that can work in a laptop with least error "
     "and understand user question, context and know what to do in every situations.")

out = APP / "experiments" / "deep_report" / time.strftime("run-%Y%m%d-%H%M%S")
key = storage.get_api_key()
crew = CR.Crew(Q, key, out_dir=out, task_kind="research", budget_mode="eco",
               run_experiments=False, max_papers=8, deep_report=True)
t0 = time.time()
s = crew.run()
print(json.dumps({k: s.get(k) for k in ("status", "calls", "tokens", "tokens_in",
                                       "tokens_out", "reasoning_tokens", "seconds",
                                       "papers", "verdict", "revise_rounds", "dir")},
                 ensure_ascii=False, indent=1))
rep = Path(s.get("dir") or out) / "08_report.md"
if rep.is_file():
    txt = rep.read_text(encoding="utf-8")
    print("words:", len(txt.split()), "chars:", len(txt))
print("wall:", round(time.time() - t0, 1), "s")
