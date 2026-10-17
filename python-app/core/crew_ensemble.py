"""Self-Consistency Voting (Idea 7) - Phase 2.

Run N models on the same prompt at important stages (manager/reviewer),
then vote to pick the best output. Reduces failed runs caused by unstable free models
(429 / empty / wrong-shaped JSON).

Only enabled in premium mode (enable_ensemble=True). eco/balanced keep the
old behavior: a single call via Crew.ask.
"""
from __future__ import annotations

import json
from typing import Any


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / max(1, len(a | b))


def _json_keys(obj: Any, prefix: str = "") -> set:
    """The flat key set of a JSON (recurse one level of dict/list) to compare similarity."""
    keys: set = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(f"{prefix}{k}")
            if isinstance(v, dict):
                keys.update(_json_keys(v, prefix + k + "."))
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                keys.update(_json_keys(v[0], prefix + k + "[]."))
    elif isinstance(obj, list) and obj and isinstance(obj[0], dict):
        keys.update(_json_keys(obj[0], prefix + "[]."))
    return keys


def pick_majority_json(candidates: list[dict]) -> dict | None:
    """Pick the JSON with the highest average similarity to the other candidates.

    candidates: [{"model": id, "json": {...}}, ...] — needs >= 2 entries.
    Returns the winning json dict, or None if no choice can be made.
    """
    valid = [c for c in candidates if isinstance(c.get("json"), (dict, list))]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]["json"]
    keysets = [_json_keys(c["json"]) for c in valid]
    best_i, best_avg = 0, -1.0
    for i in range(len(valid)):
        sims = [_jaccard(keysets[i], keysets[j])
                for j in range(len(valid)) if j != i]
        avg = sum(sims) / max(1, len(sims))
        if avg > best_avg:
            best_avg, best_i = avg, i
    return valid[best_i]["json"]


def ask_ensemble(
    crew,
    role: str,
    stage: str,
    messages: list[dict],
    want_tokens: int = 3000,
    voters: int = 3,
    vote_method: str = "majority",
) -> tuple[str, dict]:
    """Run the N-model ensemble then vote.

    Returns (winning_raw_text, meta) with meta = {"voters": [...], "winner": model_id}.
    - vote_method="majority": parse each output's JSON, vote by Jaccard keys.
      Used for the manager (roadmap JSON) and reviewer JSON.
    - vote_method="judge": use the reviewer role to pick the best prose output.
      (Backup — currently both manager and reviewer are JSON so majority is the default.)

    Broken models (exception / empty) are silently dropped; if all break → raise CrewError
    so the caller falls back to the old behavior (default roadmap / Accept).
    """
    from . import budget as B
    from . import crew as C

    models = list(B.ROLE_MODELS.get(role) or [])[: max(1, voters)]
    outputs: list[dict] = []
    for m in models:
        try:
            # Force a specific model by temporarily reordering ROLE_MODELS?
            # Crew.ask has no force_model — simulate it by trying the model at the head
            # of the shortened list. A simple approach that does not touch the core: call ask
            # with max_try=1 after temporarily swapping slot 0.
            lst = B.ROLE_MODELS.get(role) or []
            old_order = list(lst)
            try:
                lst.remove(m)
                lst.insert(0, m)
                txt = crew.ask(role, stage, messages,
                               want_tokens=want_tokens, max_try=1)
            finally:
                lst.clear()
                lst.extend(old_order)
            if (txt or "").strip():
                outputs.append({"model": m, "output": txt})
        except Exception:
            continue

    if not outputs:
        raise C.CrewError(f"ensemble {role}: all {len(models)} voters failed")

    meta = {"voters": [o["model"] for o in outputs], "winner": outputs[0]["model"]}

    if vote_method == "majority":
        parsed = []
        for o in outputs:
            try:
                j = C.extract_json(o["output"], None)
            except Exception:
                j = None
            if isinstance(j, (dict, list)) and j:
                parsed.append({"model": o["model"], "json": j})
        winner_json = pick_majority_json(parsed)
        if winner_json is not None:
            win_model = next((p["model"] for p in parsed if p["json"] is winner_json),
                             parsed[0]["model"])
            meta["winner"] = win_model
            win_raw = next((o["output"] for o in outputs if o["model"] == win_model),
                           outputs[0]["output"])
            return win_raw, meta
        # No JSON could be parsed → return the first output (the caller falls back to the default)
        return outputs[0]["output"], meta

    # vote_method == "judge": have the reviewer pick the best index
    try:
        listing = "\n\n".join(
            f"--- OUTPUT {i} (model {o['model']}) ---\n{o['output'][:4000]}"
            for i, o in enumerate(outputs))
        verdict_txt = crew.ask("reviewer", stage, [
            {"role": "system", "content":
                "Pick the best output for research (correct JSON schema, "
                "all fields present, no invention). Return JSON only: "
                '{"best_index": N, "reason": "..."}. ' + C.JSON_RULES},
            {"role": "user", "content": listing},
        ], want_tokens=800)
        best = int((C.extract_json(verdict_txt, {}) or {}).get("best_index", 0))
        if 0 <= best < len(outputs):
            meta["winner"] = outputs[best]["model"]
            return outputs[best]["output"], meta
    except Exception:
        pass
    return outputs[0]["output"], meta
