"""Self-Consistency Voting (Ý tưởng 7) - Phase 2.

Chạy N model cho cùng 1 prompt ở stage quan trọng (manager/reviewer),
rồi vote chọn output tốt nhất. Giảm failed runs do model free bất ổn
(429 / empty / JSON lệch kiểu).

Chỉ bật ở premium mode (enable_ensemble=True). eco/balanced giữ nguyên
hành vi cũ: 1 lần gọi duy nhất qua Crew.ask.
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
    """Tập key phẳng của JSON (đệ quy 1 mức dict/list) để so độ giống."""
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
    """Chọn JSON có độ giống trung bình cao nhất với các ứng viên còn lại.

    candidates: [{"model": id, "json": {...}}, ...] — cần >= 2 phần tử.
    Trả về dict json của người thắng, hoặc None nếu không chọn được.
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
    """Chạy ensemble N model rồi vote.

    Trả (raw_text_thắng, meta) với meta = {"voters": [...], "winner": model_id}.
    - vote_method="majority": parse JSON từng output, vote theo Jaccard keys.
      Dùng cho manager (roadmap JSON), reviewer JSON.
    - vote_method="judge": dùng role reviewer chấm chọn output prose hay nhất.
      (Dự phòng — hiện tại manager/reviewer đều JSON nên mặc định majority.)

    Model hỏng (exception / rỗng) bị loại im lặng; tất cả hỏng → raise CrewError
    để caller fallback về hành vi cũ (roadmap mặc định / Accept).
    """
    from . import budget as B
    from . import crew as C

    models = list(B.ROLE_MODELS.get(role) or [])[: max(1, voters)]
    outputs: list[dict] = []
    for m in models:
        try:
            # Ép model cụ thể bằng cách tạm đảo thứ tự ROLE_MODELS?
            # Crew.ask không có force_model — mô phỏng bằng cách thử model đầu
            # danh sách rút gọn. Cách đơn giản, không đụng core: gọi ask với
            # max_try=1 sau khi tạm hoán đổi slot 0.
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
        raise C.CrewError(f"ensemble {role}: tất cả {len(models)} voters hỏng")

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
        # Không parse được JSON nào → trả output đầu (caller sẽ fallback mặc định)
        return outputs[0]["output"], meta

    # vote_method == "judge": nhờ reviewer chọn index hay nhất
    try:
        listing = "\n\n".join(
            f"--- OUTPUT {i} (model {o['model']}) ---\n{o['output'][:4000]}"
            for i, o in enumerate(outputs))
        verdict_txt = crew.ask("reviewer", stage, [
            {"role": "system", "content":
                "Chọn output tốt nhất cho nghiên cứu (đúng schema JSON, "
                "đầy đủ trường, không bịa). CHỈ trả JSON: "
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
