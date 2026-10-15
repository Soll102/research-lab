"""Smart rerank (M2) — cụm chủ đề + prefilter có bonus phủ + judge gộp role
+ chọn phân tầng. Pure code ngoại trừ `judge_with_roles` (LLM).

Mọi hàm đều có fallback rỗng, không bao giờ raise lên caller.
"""
from __future__ import annotations

import math
import re

ROLES = ("foundation", "survey", "empirical", "theoretical", "critique")
CLUSTER_BONUS = 1.5


def cluster_papers(papers: list[dict], n_clusters: int = 5) -> dict:
    """Cụm paper theo chủ đề (TF-IDF title+abstract + KMeans).
    Trả {"labels": [...], "names": [...], "members": {cid: [pos]}}.
    Thiếu sklearn / papers < 3 / lỗi → labels rỗng, caller bỏ bonus."""
    empty = {"labels": [], "names": [], "members": {}}
    items = [p for p in (papers or []) if isinstance(p, dict)]
    if len(items) < 3:
        return dict(empty)
    try:
        import warnings
        from sklearn.cluster import KMeans
        from sklearn.feature_extraction.text import TfidfVectorizer
        texts = [((p.get("title") or "") + " " + (p.get("abstract") or ""))[:2000]
                 for p in items]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            vec = TfidfVectorizer(max_features=100, stop_words="english").fit_transform(texts)
            k = max(2, min(int(n_clusters or 5), len(items)))
            km = KMeans(n_clusters=k, n_init=10, random_state=42).fit(vec)
        labels = [int(x) for x in km.labels_]
        terms = list(TfidfVectorizer(max_features=100, stop_words="english")
                     .fit(texts).get_feature_names_out())
        names = []
        for cid in range(k):
            center = km.cluster_centers_[cid]
            top = sorted(range(len(terms)), key=lambda i: -center[i])[:3]
            names.append(" ".join(terms[i] for i in top) or f"cluster-{cid}")
        members: dict[int, list[int]] = {cid: [] for cid in range(k)}
        for pos, cid in enumerate(labels):
            members[cid].append(pos)
        return {"labels": labels, "names": names, "members": members}
    except Exception:
        return dict(empty)


def coverage_prefilter(papers: list[dict], keywords: str = "", top_n: int = 16,
                       pin_ids=()) -> list[dict]:
    """Prefilter cũ + bonus phủ cụm: paper đầu tiên của mỗi cluster chưa có
    đại diện trong top được +CLUSTER_BONUS rồi xếp lại, cắt top_n.
    Mỗi mục ra có thêm `cluster_id` (-1 khi không cụm được)."""
    from . import crew as _C
    items = [p for p in (papers or []) if isinstance(p, dict)]
    if not items:
        return []
    # chấm rộng hơn rồi mới cộng bonus — cắt trước thì bonus vô nghĩa
    wide = _C.prefilter_candidates(items, keywords,
                                   top_n=max(int(top_n), len(items)),
                                   pin_ids=pin_ids)
    if not wide:
        return []
    try:
        cl = cluster_papers(wide, 5)
        labels = cl.get("labels") or []
    except Exception:
        labels = []
    if len(labels) != len(wide):
        for p in wide:
            p["cluster_id"] = -1
        return wide[: max(1, int(top_n))]
    seen: set[int] = set()
    for p, cid in zip(wide, labels):
        p["cluster_id"] = int(cid)
        if cid not in seen:
            seen.add(cid)
            try:
                p["pre_score"] = round(float(p.get("pre_score") or 0) + CLUSTER_BONUS, 2)
            except Exception:
                pass
    # pin (seed người dùng) đứng đầu, còn lại theo pre_score giảm dần
    pins = {str(i) for i in (pin_ids or ()) if str(i) not in ("", "None")}
    head = [p for p in wide if str(p.get("id")) in pins]
    rest = sorted([p for p in wide if str(p.get("id")) not in pins],
                  key=lambda p: -(p.get("pre_score") or 0))
    return (head + rest)[: max(1, int(top_n))]


def extract_concepts_v2(roadmap: dict) -> list[str]:
    """Concepts bản cũ (viết hoa) + cụm danh từ thường 2-3 từ từ
    subquestions/literature_focus (bỏ stopwords, dài ≥ 6 ký tự)."""
    from . import crew_gap as _GAP
    try:
        base = list(_GAP.extract_concepts(roadmap or {}))
    except Exception:
        base = []
    try:
        from . import crew as _C
        stops = set(_C._STOPWORDS)
    except Exception:
        stops = set()
    texts = []
    for sq in ((roadmap or {}).get("subquestions") or [])[:5]:
        texts.append(str(sq or ""))
    texts.append(str((roadmap or {}).get("literature_focus") or ""))
    seen = {c.lower() for c in base}
    out = list(base)
    for text in texts:
        words = [w.strip(".,;:\"'()[]").lower() for w in text.split()]
        words = [w for w in words if w]
        for n in (2, 3):
            for i in range(len(words) - n + 1):
                gram = words[i:i + n]
                if any((w in stops) or len(w) < 2 for w in gram):
                    continue
                phrase = " ".join(gram)
                if len(phrase) < 6 or phrase in seen:
                    continue
                # bỏ cụm toàn từ ngắn vô nghĩa
                if not any(len(w) > 3 for w in gram):
                    continue
                seen.add(phrase)
                out.append(phrase)
    return out


def _resolve_scored(scored: list[dict], cand: list[dict]) -> list[dict]:
    """Khớp mục chấm (idx 1-based theo thứ tự cand, hoặc id) thành paper đầy đủ
    kèm score/why/claim/role. idx lạ / không khớp → bỏ (không đoán mò)."""
    out: list[dict] = []
    by_id = {}
    for p in cand:
        if isinstance(p, dict) and str(p.get("id") or ""):
            by_id.setdefault(str(p.get("id")), p)
    for it in scored or []:
        if not isinstance(it, dict):
            continue
        src = None
        pid = str(it.get("id") or "")
        if pid and pid in by_id:
            src = by_id[pid]
        else:
            try:
                i = int(it.get("idx"))
            except Exception:
                i = 0
            if 1 <= i <= len(cand) and isinstance(cand[i - 1], dict):
                src = cand[i - 1]
        if src is None:
            continue
        role = str(it.get("role") or "empirical").lower().strip()
        if role not in ROLES:
            role = "empirical"
        try:
            score = max(0, min(5, int(it.get("score", 4))))
        except Exception:
            score = 4
        merged = dict(src)
        merged["score"] = score
        merged["why"] = it.get("why", "")
        merged["claim"] = it.get("claim", "")
        merged["role"] = role
        if it.get("below_bar"):
            merged["below_bar"] = True
        out.append(merged)
    return out


def stratified_select(scored: list[dict], cand: list[dict], max_papers: int,
                      clusters: dict | None = None,
                      pin_ids=()) -> tuple[list[dict], list[dict]]:
    """Chọn phân tầng: trần mỗi nguồn (reuse) + mỗi role ≤ ceil(max/2) +
    mỗi cluster ≥ 1 suất (khi labels khớp độ dài cand). Trả (kept, dropped)
    cùng schema `scored_keep`."""
    from . import crew as _C
    max_papers = max(1, int(max_papers))
    resolved = _resolve_scored(scored, cand)
    if not resolved:
        return [], []
    cap = max(2, (max_papers + 1) // 2)
    kept, dropped = _C.scored_keep({"scored": [
        {"idx": i + 1, "score": p.get("score", 0), "source": p.get("source", "?"),
         "why": p.get("why", ""), "claim": p.get("claim", ""),
         "role": p.get("role", "empirical"), "_ptr": i}
        for i, p in enumerate(resolved)]}, max_papers, max_per_source=cap)
    # trỏ lại paper đầy đủ
    kept_p = [resolved[it["_ptr"]] for it in kept
              if isinstance(it.get("_ptr"), int) and 0 <= it["_ptr"] < len(resolved)]
    drop_p = [resolved[it["_ptr"]] for it in dropped
              if isinstance(it.get("_ptr"), int) and 0 <= it["_ptr"] < len(resolved)]
    for p in kept_p + drop_p:
        p.pop("_ptr", None)
    # ép đa dạng role: role nào vượt trần thì đổi suất thừa cho role thiếu.
    # Trần mềm: khi pool lệch hẳn (vd 11/12 empirical) mà cắt cứng ceil(max/2)
    # thì không bao giờ đủ suất — nới trần đúng bằng số suất còn lại sau khi
    # trừ mọi paper không thuộc role đông nhất (pool cân bằng → vẫn là ceil).
    from collections import Counter as _RC
    _rc = _RC(str(p.get("role") or "empirical") for p in resolved)
    _dom = max(_rc.values()) if _rc else 0
    role_cap = max(math.ceil(max_papers / 2),
                   max_papers - (len(resolved) - _dom), 1)
    kept_p, drop_p = _enforce_role_cap(kept_p, drop_p, role_cap, max_papers)
    kept_p, drop_p = _enforce_role_cover(kept_p, drop_p, resolved)
    # ép phủ cluster (chỉ khi labels khớp đúng thứ tự cand)
    kept_p, drop_p = _enforce_cluster_cover(kept_p, drop_p, cand, clusters)
    # trần nguồn CUỐI (role refill có thể phá trần của scored_keep — vd pool
    # toàn arXiv: refill lên 4/4 cùng nguồn, vừa mất đa dạng vừa tắt nhầm cơ
    # chế mở rộng khi mỏng). Công thức trần giống scored_keep.
    from . import crew as _C2
    try:
        kept_p, drop_p = _C2._apply_source_cap(
            kept_p, drop_p, max(2, (max_papers + 1) // 2), max_papers)
    except Exception:
        pass
    # pin cuối cùng: seed không bao giờ rớt, kể cả khi kept đã đầy
    kept_p, drop_p = _enforce_pins(kept_p, drop_p, pin_ids, max_papers)
    kept_p.sort(key=lambda p: -(p.get("score") or 0))
    return kept_p, drop_p


def _enforce_pins(kept: list[dict], dropped: list[dict], pin_ids,
                  max_papers: int) -> tuple[list[dict], list[dict]]:
    """Seed (pin) không bao giờ rớt: pin nào còn ở dropped thì đưa vào kept,
    hy sinh paper điểm thấp nhất KHÔNG phải pin khi đã đầy. Hết pin thì thôi."""
    pins = {str(i) for i in (pin_ids or ()) if str(i) not in ("", "None")}
    if not pins:
        return kept, dropped
    kept_ids = {str(p.get("id")) for p in kept}
    for p in list(dropped):
        pid = str(p.get("id"))
        if pid not in pins or pid in kept_ids:
            continue
        if len(kept) >= max(1, int(max_papers)):
            victims = sorted([q for q in kept if str(q.get("id")) not in pins],
                             key=lambda q: q.get("score", 0))
            if not victims:
                continue
            v = victims[0]
            kept = [q for q in kept if id(q) != id(v)]
            dropped = dropped + [v]
        kept = kept + [p]
        dropped = [q for q in dropped if id(q) != id(p)]
        kept_ids.add(pid)
    return kept, dropped


def _enforce_role_cap(kept: list[dict], dropped: list[dict], cap: int,
                      max_papers: int) -> tuple[list[dict], list[dict]]:
    from collections import Counter as _Counter
    cnt = _Counter(str(p.get("role") or "empirical") for p in kept)
    for p in sorted(kept, key=lambda p: (p.get("score", 0),
                                         0 if p.get("below_bar") else 1)):
        r = str(p.get("role") or "empirical")
        if cnt[r] > cap:
            kept = [q for q in kept if id(q) != id(p)]
            dropped = dropped + [p]
            cnt[r] -= 1
    for p in sorted(dropped, key=lambda p: -p.get("score", 0)):
        if len(kept) >= max_papers:
            break
        r = str(p.get("role") or "empirical")
        if cnt[r] >= cap:
            continue
        kept = kept + [p]
        dropped = [q for q in dropped if id(q) != id(p)]
        cnt[r] += 1
    return kept, dropped


def _enforce_role_cover(kept: list[dict], dropped: list[dict],
                        resolved: list[dict]) -> tuple[list[dict], list[dict]]:
    """Role nào có trong pool mà vắng trong kept thì đưa paper điểm cao nhất
    của role đó vào, hy sinh paper điểm thấp nhất của role đang thừa (≥2 suất).
    Không có donor thì thôi (giữ số lượng, không cố)."""
    from collections import Counter as _Counter
    have = {str(p.get("role") or "empirical") for p in kept}
    want = {str(p.get("role") or "empirical") for p in resolved} - have
    for r in sorted(want):
        cands_in = sorted([p for p in dropped
                           if str(p.get("role") or "empirical") == r],
                          key=lambda p: -p.get("score", 0))
        if not cands_in:
            continue
        cnt = _Counter(str(p.get("role") or "empirical") for p in kept)
        donor = None
        for p in sorted(kept, key=lambda p: p.get("score", 0)):
            if cnt.get(str(p.get("role") or "empirical"), 0) >= 2:
                donor = p
                break
        if donor is None:
            continue
        kept = [q for q in kept if id(q) != id(donor)] + [cands_in[0]]
        dropped = [q for q in dropped if id(q) != id(cands_in[0])] + [donor]
    kept.sort(key=lambda p: -(p.get("score") or 0))
    return kept, dropped


def _enforce_cluster_cover(kept: list[dict], dropped: list[dict],
                           cand: list[dict],
                           clusters: dict | None) -> tuple[list[dict], list[dict]]:
    """Mỗi cluster ≥ 1 suất: đổi paper điểm thấp nhất của cluster đã có ≥2 suất
    lấy paper điểm cao nhất của cluster chưa có suất. Labels phải khớp độ dài
    và thứ tự cand — không thì bỏ qua (không đoán)."""
    try:
        labels = (clusters or {}).get("labels") or []
    except Exception:
        labels = []
    if len(labels) != len(cand) or not kept:
        return kept, dropped
    # ánh xạ kept/dropped về cluster qua id paper (labels khớp thứ tự cand)
    by_key: dict[str, int] = {}
    for i, p in enumerate(cand):
        if isinstance(p, dict) and str(p.get("id") or ""):
            by_key[str(p.get("id"))] = labels[i] if i < len(labels) else -1

    def _cid(p: dict) -> int:
        return by_key.get(str(p.get("id") or ""), -1)

    from collections import Counter as _Counter
    cnt = _Counter(_cid(p) for p in kept if _cid(p) >= 0)
    all_cids = {c for c in (labels or []) if c >= 0}
    missing = [c for c in all_cids if cnt.get(c, 0) == 0]
    for c in missing:
        cands_in = sorted([p for p in dropped if _cid(p) == c],
                          key=lambda p: -p.get("score", 0))
        if not cands_in:
            continue
        # paper hy sinh: điểm thấp nhất của cluster đang thừa (≥2 suất)
        donor = None
        for p in sorted(kept, key=lambda p: p.get("score", 0)):
            if cnt.get(_cid(p), 0) >= 2:
                donor = p
                break
        if donor is None:
            continue
        kept = [q for q in kept if id(q) != id(donor)] + [cands_in[0]]
        dropped = [q for q in dropped if id(q) != id(cands_in[0])] + [donor]
        cnt[c] += 1
        cnt[_cid(donor)] -= 1
    kept.sort(key=lambda p: -(p.get("score") or 0))
    return kept, dropped


JUDGE_BATCH = 12

JUDGE_SYS = (
    "Bạn lọc tài liệu nghiên cứu. CHẤM ĐIỂM từng paper 0-5 theo "
    "mức liên quan TRỰC TIẾP tới câu hỏi (không phải lĩnh vực rộng):\n"
    "5 = trả lời đúng câu hỏi; 4 = phương pháp/kết quả dùng được ngay; "
    "3 = liên quan một phần (bối cảnh/kỹ thuật lân cận); "
    "2 = gián tiếp (chỉ chung từ khoá); 1 = cùng lĩnh vực rộng; "
    "0 = lạc đề hoàn toàn.\n"
    "Đồng thời GẮN ROLE cho từng paper: foundation (khái niệm/method gốc), "
    "survey (tổng quan), empirical (thí nghiệm/số liệu), theoretical "
    "(phân tích toán), critique (chỉ ra hạn chế).\n"
    "Ngang điểm thì ưu tiên bài MỚI (2023+) và bài có venue/journal "
    "rõ ràng hơn preprint không nguồn. Mỗi mục giữ lại BẮT BUỘC "
    "có \"why\" 1 câu.\n"
    "Chấm HẾT mọi mục trong danh sách, kể cả khi bạn nghĩ không cái "
    "nào đạt — hệ thống tự lấy top điểm cao nếu thiếu.\n"
    "CHỈ trả về JSON: {\"scored\":[{\"idx\":<số thứ tự>,"
    "\"score\":0-5,\"why\":\"lý do, 1 câu\","
    "\"claim\":\"phát hiện chính, 1 câu\",\"role\":\"foundation|survey|"
    "empirical|theoretical|critique\"}]}")


def judge_with_roles(brief: list[dict], question: str, max_papers: int,
                     crew) -> list[dict]:
    """Judge chấm điểm + gắn role cùng 1 prompt, batch 12 (0-5 + role).
    Brief mang idx toàn cục (như `brief_papers`) nên nối batch là xong, không
    offset. Role thiếu/lạ → "empirical". Lỗi batch nào thì batch đó rỗng
    (caller fallback prefilter), không raise."""
    from . import crew as _C
    import json as _json
    items = [b for b in (brief or []) if isinstance(b, dict)]
    if not items or crew is None:
        return []
    out: list[dict] = []
    n = max(1, int(JUDGE_BATCH))
    for bi in range(0, len(items), n):
        chunk = items[bi:bi + n]
        try:
            ans = crew.ask("extract", "tim-paper", [
                {"role": "system", "content": JUDGE_SYS + "\n" + _C.JSON_RULES},
                {"role": "user", "content":
                    f"Câu hỏi nghiên cứu: {question}\n\n"
                    f"Danh sách paper (đợt {bi // n + 1} — chấm hết {len(chunk)} mục, "
                    f"giữ tối đa {max_papers}):\n"
                    f"{_json.dumps(chunk, ensure_ascii=False)}"},
            ], want_tokens=2500)
            picks = _C.norm_keep(_C.extract_json(ans, {}) or {})
        except Exception:
            continue
        for it in picks:
            if not isinstance(it, dict):
                continue
            role = str(it.get("role") or "empirical").lower().strip()
            if role not in ROLES:
                role = "empirical"
            it["role"] = role
            out.append(it)
    return out
