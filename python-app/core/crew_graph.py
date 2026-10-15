"""Chạy crew theo sơ đồ DAG: Manager → 3 nhánh song song → Evidence → Synthesizer
→ Critic + Idea → Writer → Reviewer (Accept / Revise ≤ 2 vòng).

Nguyên tắc giữ từ bản tuyến tính (đã đo thật, không làm lại):

1. Mọi lệnh gọi LLM đều qua `Crew.ask()` — tức là qua `budget.wait_slot`
   (18 request/phút, chặn theo 1000 request/ngày UTC), fallback model khi 429,
   tự thử lại khi bị cắt, cooldown model hỏng. Không node nào được gọi
   OpenRouter lẻ.
2. Node độc lập về dữ liệu thì chạy thật song song (thread pool nhỏ). Khoá viết
   của `Budget` đã thread-safe; state của `Crew` được khoá bằng `crew._lock`;
   mỗi node trả về dict kết quả, runner gộp vào `ctx` sau khi xong — không ghi
   chung vào `ctx` giữa chừng.
3. Mọi output cần máy đọc (roadmap, evidence, verdict) là JSON có **mặc định an
   toàn khi parse hỏng**: roadmap hỏng → roadmap mặc định; evidence hỏng → coi
   như chưa kiểm chứng được (không chặn chạy tiếp); reviewer hỏng → Accept kèm
   cảnh báo (không bao giờ để một câu JSON lỗi làm hỏng cả lượt chạy).
4. Vòng Revise bị khoá cứng ở 2: với model free, revise có thể không bao giờ hội
   tụ; mỗi vòng tốn 2 request mà chất lượng không tăng thêm.
5. `harden_report` (xác định, 0 request) vẫn chạy cuối — Evidence Agent thông
   minh hơn nhưng chính nó cũng là LLM nên cũng ảo giác; code thay mục Kết quả
   và Tài liệu tham khảo là lưới an toàn cuối cùng.

Thứ tự tầng (deps):
  L0 manager
  L1 literature + data + experiment (chỉ cần roadmap) — SONG SONG
  L2 evidence (cần literature; đọc thêm roadmap/data/code/results)
  L3 synthesizer (cần roadmap + literature + data + evidence)
  L4 critic + idea (cần synthesizer) — SONG SONG
  L5 writer (cần tất cả)
  L6 reviewer → vòng revise (writer + reviewer, tối đa 2)
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from . import budget as B
from . import crew as C
from . import crew_tools as T
from . import crew_gap as GAP
from . import crew_verifier as VERIFIER
from . import crew_ensemble as ENS
from . import crew_inventory as INV
from . import crew_reasoning as REAS
from . import crew_search as SR
from . import crew_rerank as RR
from . import crew_analysis as AN

MAX_REVISE = 2          # vòng sửa báo cáo tối đa — revise free model khó hội tụ
REVIEWER_PASS_SCORE = 70  # điểm reviewer < ngưỡng này mới đề nghị revise (tham khảo)

# Danh sách artifact hiện lên trang Crew, đúng thứ tự đọc của một báo cáo.
GRAPH_ARTIFACTS: list[tuple[str, str]] = [
    ("Roadmap nghiên cứu", "roadmap.json"),
    ("Ngữ cảnh từ chat", "00_chat_context.md"),
    ("Tài liệu rà soát", "02_literature.md"),
    ("Cụm chủ đề", "01e_clusters.json"),
    ("Đối chiếu khẳng định", "01g_validation.json"),
    ("Phân loại + đọc sâu", "02c_taxonomy.md"),
    ("Phân tích gap", "01d_gap_analysis.md"),
    ("Dữ liệu thực tế", "02b_data.md"),
    ("Tài nguyên thí nghiệm", "03c_resources.json"),
    ("Kế hoạch thí nghiệm (đã qua critic)", "03_proposal.md"),
    ("Code thí nghiệm", "04_experiment.py"),
    ("Kết quả chạy", "05_results.json"),
    ("Phân tích", "06_analysis.md"),
    ("Kiểm chứng dẫn chứng", "evidence.json"),
    ("Verify trích dẫn", "evidence_verify.md"),
    ("Reasoning có cấu trúc", "synthesis_reasoning.json"),
    ("Tổng hợp tri thức", "synthesis.md"),
    ("Critic", "07_review.md"),
    ("Ý tưởng / giả thuyết", "ideas.md"),
    ("BÁO CÁO", "08_report.md"),
    ("Peer review", "peer_review.json"),
]

# forecast/survey không chạy code → ẩn 3 artifact thí nghiệm cho đỡ rối.
_FORECAST_HIDDEN = {"04_experiment.py", "05_results.json", "06_analysis.md"}
_NO_CODE_KINDS = ("forecast", "survey")
# survey tổng quan thuần túy: bỏ luôn data node (tin HN/trending không liên quan
# mà còn kéo lệch synthesizer/idea — gặp thật ở lượt attention live: ideas toàn
# về coding-agent tools). forecast giữ data (dự báo cần tin tức mới).
_NO_DATA_KINDS = ("survey",)
_SURVEY_HIDDEN = _FORECAST_HIDDEN | {"02b_data.md"}


def artifacts_for_kind(kind: str) -> list[tuple[str, str]]:
    if kind in _NO_DATA_KINDS:
        return [(t, n) for t, n in GRAPH_ARTIFACTS if n not in _SURVEY_HIDDEN]
    if kind in _NO_CODE_KINDS:
        return [(t, n) for t, n in GRAPH_ARTIFACTS if n not in _FORECAST_HIDDEN]
    return list(GRAPH_ARTIFACTS)


def nodes_for_kind(kind: str) -> list["Node"]:
    """Node theo loại nhiệm vụ. forecast/survey bỏ nhánh thí nghiệm (không code,
    tiết kiệm ~3 request); survey bỏ thêm node data (tiết kiệm 1 request, tránh
    nhiễu); research/paper giữ nguyên DAG 11 node."""
    if kind not in _NO_CODE_KINDS:
        return list(NODES)
    no_data = kind in _NO_DATA_KINDS
    out: list[Node] = []
    for n in NODES:
        if n.name == "experiment":
            continue
        if no_data and n.name == "data":
            continue
        if n.name in ("evidence", "synthesizer"):
            deps = [d for d in n.deps
                    if d != "experiment" and not (no_data and d == "data")]
            n = Node(n.name, n.stage, n.title, deps, n.fn)
        out.append(n)
    return out

# ============================ roadmap mặc định ============================

DEFAULT_ROADMAP = {
    "title": "",
    "subquestions": [],
    "literature_focus": "",
    "data_needs": [],
    "experiment_spec": {
        "hypothesis": "",
        "method": "",
        "metric": "",
        "baseline": "",
        "data": "",
        "success": "",
    },
    "constraints": ["chỉ dùng CPU", "không tải dữ liệu ngoài", "không cần GPU"],
}


def default_roadmap(question: str) -> dict:
    r = json.loads(json.dumps(DEFAULT_ROADMAP))
    r["title"] = (question or "")[: 160]
    r["subquestions"] = [(question or "")[: 200]]
    return r


def spec_text(roadmap: dict) -> str:
    """Spec thí nghiệm thành văn bản cho các node đọc (code, critic, writer)."""
    sp = (roadmap or {}).get("experiment_spec") or {}
    lines = [f"Tiêu đề: {(roadmap or {}).get('title', '')}"]
    for k in ("hypothesis", "method", "metric", "baseline", "data", "success"):
        v = str(sp.get(k) or "").strip()
        if v:
            lines.append(f"- {k}: {v[:600]}")
    sq = (roadmap or {}).get("subquestions") or []
    if sq:
        lines.append("Câu hỏi con: " + " | ".join(str(x)[: 200] for x in sq[: 5]))
    return "\n".join(lines)


# ============================ các node ============================

def node_manager(crew, ctx: dict) -> dict:
    """Research Manager: chia nhỏ câu hỏi, lập roadmap máy-đọc-được."""
    crew._check_stop()
    raw = ""
    chat_ctx = (crew.chat_context or "").strip()
    user_content = f"Câu hỏi nghiên cứu: {crew.question}"
    if chat_ctx:
        user_content += (
            "\n\n[NGỮ CẢNH TỪ CUỘC TRÒ CHUYỆN TRƯỚC — dùng để hiểu người dùng "
            "đang quan tâm gì, KHÔNG phải nguồn trích dẫn]:\n" + chat_ctx)
    kind = getattr(crew, "task_kind", "research")
    kind_line = {
        "paper": "Loại nhiệm vụ: BÀI BÁO KHOA HỌC — trọng tâm literature phải đủ "
                 "rộng để viết tổng quan, experiment_spec mô tả thí nghiệm/case "
                 "minh hoạ cho bài báo.\n",
        "forecast": "Loại nhiệm vụ: DỰ BÁO TƯƠNG LAI 5–10 NĂM — trọng tâm literature "
                    "là xu hướng + số liệu hiện tại; data_needs ưu tiên tin tức/dữ liệu "
                    "thực tế mới nhất; experiment_spec mô tả CÁCH KIỂM CHỨNG ĐỊNH "
                    "LƯỢNG NHẸ (số liệu công khai nào dùng được — nếu không có thì "
                    "method ghi 'không áp dụng, phân tích định tính'), KHÔNG yêu cầu "
                    "code phức tạp.\n",
        "survey": "Loại nhiệm vụ: TỔNG QUAN NGHIÊN CỨU (không thí nghiệm, không code) "
                  "— trọng tâm literature phải RỘNG và CÓ CẤU TRÚC theo chủ đề để "
                  "viết tổng quan; data_needs ưu tiên tin tức/bối cảnh thực tế; "
                  "experiment_spec ghi method 'không áp dụng — tổng quan thuần túy', "
                  "KHÔNG yêu cầu code hay số liệu đo mới.\n",
    }.get(kind, "")
    sys_msg = (
        "Bạn là research manager. Đọc câu hỏi nghiên cứu rồi lập ROADMAP.\n"
        + kind_line +
        "Nhiệm vụ: (1) tách thành 2-4 câu hỏi con có thể tra cứu độc lập, "
        "(2) nêu trọng tâm cho bước rà soát tài liệu, "
        "(3) liệt kê dữ liệu thực tế CẦN THU THẬP (chỉ những gì lấy được từ "
        "tin tức công nghệ, GitHub trending, hoặc bộ dữ liệu có sẵn của "
        "sklearn — KHÔNG yêu cầu thứ phải tải ngoài), "
        "(4) phác thảo spec thí nghiệm chạy được trên máy cá nhân CPU-only.\n"
        "TRẢ VỀ JSON ĐÚNG SCHEMA, không thêm chữ nào ngoài JSON:\n"
        '{"title":"...","subquestions":["..."],"literature_focus":"...",'
        '"data_needs":["..."],"experiment_spec":{"hypothesis":"...",'
        '"method":"...","metric":"...","baseline":"...","data":"...",'
        '"success":"..."},"constraints":["chỉ dùng CPU",'
        '"không tải dữ liệu ngoài"]}\n' + C.JSON_RULES)
    msgs = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user_content},
    ]
    try:
        # Self-consistency ensemble (Phase 2 - Ý tưởng 7): premium mode vote 3
        # model cho roadmap — nền tảng của cả lượt chạy nên đáng +2 requests.
        from . import config as _cfg
        _mode = _cfg.CREW_BUDGET_MODES.get(
            getattr(crew, "budget_mode", "balanced"), {})
        if _mode.get("enable_ensemble"):
            try:
                raw, meta = ENS.ask_ensemble(
                    crew, "manager", "quan-ly", msgs,
                    want_tokens=2500, voters=3, vote_method="majority")
                crew._log("quan-ly", "Manager ensemble vote", ok=True,
                          note=f"voters={meta.get('voters')} winner={meta.get('winner')}"[: 200])
            except Exception as e:  # noqa: BLE001
                crew._log("quan-ly", "Ensemble hỏng → fallback 1 model", ok=True,
                          note=str(e)[: 120])
                raw = crew.ask("manager", "quan-ly", msgs, want_tokens=2500)
        else:
            raw = crew.ask("manager", "quan-ly", msgs, want_tokens=2500)
        roadmap = C.extract_json(raw, {}) or {}
        if not isinstance(roadmap, dict) or not roadmap.get("experiment_spec"):
            raise ValueError("roadmap thiếu experiment_spec")
    except (ValueError, C.CrewError) as e:
        crew._log("quan-ly", "Roadmap mặc định (manager parse hỏng)", ok=True,
                  note=str(e)[: 120])
        roadmap = default_roadmap(crew.question)
    # Lưu output thô để chẩn đoán vì sao parse hỏng (gặp thật: model trả thiếu key)
    crew._write("00b_manager_raw.md", raw)
    crew.proposal = spec_text(roadmap)   # để stage4/stage7/stage8 đọc được như cũ
    crew._write("roadmap.json", json.dumps(roadmap, ensure_ascii=False, indent=2))
    return {"roadmap": roadmap}

def _restore_triage_pins(pref: list[dict], triaged: list[dict],
                         pin_ids: set[str]) -> list[dict]:
    """Seed bị triage chấm thấp loại mất thì giữ lại, đứng đầu để judge thấy
    trước. Seed là ý người dùng — triage rẻ không được loại."""
    tri_ids = {str(p.get("id")) for p in (triaged or []) if isinstance(p, dict)}
    pins = set(pin_ids or ())
    return [p for p in (pref or []) if isinstance(p, dict)
            and str(p.get("id")) in pins and str(p.get("id")) not in tri_ids]


def node_literature(crew, ctx: dict) -> dict:
    """Literature Agent: tra paper + rà soát, hướng theo roadmap.

    Eco (enable_smart_search=False): flow cũ — stage1_papers + stage2.
    Balanced/Premium: pipeline M1→M2→M3 (multi-strategy search, smart rerank,
    lightweight analysis). Chữ ký và giá trị trả giữ nguyên để runner không đổi.
    """
    from . import config

    mode_cfg = config.CREW_BUDGET_MODES.get(
        getattr(crew, "budget_mode", "balanced"), {})
    if not mode_cfg.get("enable_smart_search", False):
        crew.stage1_papers()
        focus = (((ctx.get("roadmap") or {}).get("literature_focus") or ""))
        subs = (ctx.get("roadmap") or {}).get("subquestions") or []
        if subs:
            focus = (focus + "\nCâu hỏi con: "
                     + " | ".join(str(s)[:160] for s in subs[:4])).strip()
        crew.stage2_literature(focus=focus)
        return {"papers": len(crew.papers)}
    return _node_literature_smart(crew, ctx, mode_cfg)


def _node_literature_smart(crew, ctx: dict, mode_cfg: dict) -> dict:
    """Pipeline M1→M2→M3. Mọi tầng lỗi đều fallback về tầng trước, không sập run."""
    import json as _json
    import re as _re

    from collections import Counter as _Counter

    t0 = time.time()
    roadmap = ctx.get("roadmap") or {}
    errors: list[str] = []

    # ---------- M1: multi-strategy search (0 request LLM) ----------
    try:
        _pps = int(mode_cfg.get("paper_per_source", 6))
    except Exception:
        _pps = 6
    if crew.deep and getattr(crew, "budget_mode", "balanced") == "premium":
        per_source = C.DEEP_PER_SOURCE if mode_cfg.get("deep_papers", True) \
            else max(4, _pps)
    else:
        per_source = C.DEEP_PER_SOURCE if crew.deep else max(1, min(_pps, 12))
    try:
        queries = SR.build_queries(crew.question, roadmap)
    except Exception:
        queries = C.search_queries(crew.question)
    if not queries:
        queries = C.search_queries(crew.question)
    lists: list[list[dict]] = []
    seen_q: set[str] = set()
    for qq in queries:
        if qq in seen_q:
            continue
        seen_q.add(qq)
        crew._check_stop()
        try:
            ps, errs = T.tool_search_papers(qq, per_source=per_source)
        except Exception as e:  # noqa: BLE001
            lists.append([])
            errors.append(f"search '{qq[:40]}': {e}")
            continue
        lists.append(ps)
        errors += errs
    cand = T.merge_papers(lists)
    pin_ids: set[str] = set()
    if crew.seed_papers:
        pin_ids = {str(p.get("id")) for p in crew.seed_papers
                   if isinstance(p, dict)}
        cand = T.merge_papers([crew.seed_papers, cand])
    full_n = len(cand)
    expand_queries_used: list[str] = []

    def _write_pool(extra: dict | None = None):
        try:
            payload = {"queries": queries,
                       "queries_expanded": list(expand_queries_used),
                       "per_source": dict(_Counter(p.get("source", "?")
                                                   for p in cand)),
                       "prefilter_topn": crew.max_papers * C.PREFILTER_TOPN,
                       "candidates": [
                           {"source": p.get("source", "?"),
                            "title": (p.get("title") or "")[:100],
                            "year": (p.get("published") or "")[:4],
                            "citations": p.get("citations", 0)}
                           for p in cand]}
            if extra:
                payload.update(extra)
            crew._write("01b_pool.json", _json.dumps(
                payload, ensure_ascii=False, indent=2))
        except Exception:
            pass

    _write_pool()
    crew._log("tim-paper", f"M1: {len(queries)} truy vấn → {full_n} ứng viên",
              ok=True, note="; ".join(queries)[:200])

    # ---------- M2: prefilter + triage + judge gộp role + stratified ----------
    kw_all = " ".join(queries)
    pre_wide = 60 if len(cand) > 40 else max(crew.max_papers * C.PREFILTER_TOPN,
                                             crew.max_papers)
    try:
        pref = RR.coverage_prefilter(cand, kw_all, top_n=pre_wide, pin_ids=pin_ids)
    except Exception:
        pref = []
    if not pref:
        pref = list(cand[:pre_wide])
    judge_pool = list(pref)
    if len(pref) > 20:
        try:
            tri = C.mercury_triage(pref, crew.question, crew.api_key,
                                   topn=C.TRIAGE_TOPN, stop=crew.should_stop)
        except (C.CrewError, B.BudgetExhausted):
            raise
        except Exception:
            tri = []
        if tri:
            # triage chấm điểm thấp có thể loại seed — giữ lại pin (đứng đầu
            # để judge thấy trước), vì seed là ý người dùng, không được rớt
            pins_back = _restore_triage_pins(pref, tri, pin_ids)
            if pins_back:
                errors.append(f"triage giữ lại {len(pins_back)} seed")
            errors.append(f"triage: {len(pref)} → {len(tri)}")
            judge_pool = pins_back + list(tri)
        else:
            errors.append("triage hỏng → judge thẳng kết quả prefilter")

    def _judge(pool: list[dict], idx_off: int = 0) -> list[dict]:
        brief = T.brief_papers(pool, 400, max(len(pool), 1))
        if idx_off:
            for b in brief:
                try:
                    b["idx"] = int(b.get("idx", 0)) + idx_off
                except Exception:
                    pass
        try:
            return RR.judge_with_roles(brief, crew.question, crew.max_papers, crew)
        except (C.CrewError, B.BudgetExhausted):
            raise
        except Exception as e:  # noqa: BLE001
            errors.append(f"judge: {e}")
            return []

    scored_all = _judge(judge_pool)
    try:
        crew._write("01c_filter_raw.md", _json.dumps(
            scored_all, ensure_ascii=False, indent=2)[:20000])
    except Exception:
        pass

    def _select(pool: list[dict], scored: list[dict]) -> tuple[list, list]:
        try:
            clusters = RR.cluster_papers(pool, 5)
        except Exception:
            clusters = {"labels": [], "names": [], "members": {}}
        try:
            crew._write("01e_clusters.json", _json.dumps(
                {"names": clusters.get("names", []),
                 "sizes": {str(k): len(v)
                           for k, v in (clusters.get("members") or {}).items()}},
                ensure_ascii=False, indent=2))
        except Exception:
            pass
        kept0, drop0 = RR.stratified_select(scored, pool, crew.max_papers,
                                            clusters, pin_ids)
        # stratified đã ép trần nguồn ở cuối; chỉ giữ lại pin phòng khi
        # caller sau này thêm bước lọc mới (idempotent, không tốn gì)
        kept0, drop0 = RR._enforce_pins(kept0, drop0, pin_ids, crew.max_papers)
        return kept0, drop0

    kept, dropped = _select(judge_pool, scored_all)

    # ---------- M2b: mở rộng khi mỏng (tối đa 1 đợt, HTTP + 1 judge) ----------
    if full_n and len(kept) * 3 < full_n:
        try:
            concepts = RR.extract_concepts_v2(roadmap)
            cov = GAP.coverage_analysis(concepts, kept)
            extra_q = [q for q in GAP.gap_queries(cov.get("gaps") or [],
                                                  crew.question, 2)
                       if q not in queries]
            if not extra_q:
                extra_q = [q for q in C.expand_queries(crew.question, kw_all)
                           if q not in queries][:2]
        except Exception:
            extra_q = []
        if extra_q:
            new_lists = []
            for qq in extra_q[:2]:
                crew._check_stop()
                try:
                    ps2, errs2 = T.tool_search_papers(qq, per_source=4)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"mở rộng: {e}")
                    continue
                new_lists.append(ps2)
                errors += [f"mở rộng: {e}" for e in errs2]
            expand_queries_used.extend(extra_q[:2])
            judged_ids = {str(p.get("id")) for p in judge_pool}
            full2 = T.merge_papers([judge_pool, *new_lists])
            cand = T.merge_papers([cand, *new_lists])
            pool2 = [p for p in full2 if str(p.get("id")) not in judged_ids]
            try:
                cand2 = RR.coverage_prefilter(pool2, kw_all,
                                              top_n=crew.max_papers,
                                              pin_ids=pin_ids)
            except Exception:
                cand2 = []
            if cand2:
                scored_all = list(scored_all) + _judge(cand2, idx_off=len(judge_pool))
                judge_pool = list(full2)
                kept, dropped = _select(judge_pool, scored_all)
                errors.append(f"mở rộng đợt 2: chấm thêm {len(cand2)}")
            _write_pool()

    n_low = sum(1 for p in kept if p.get("below_bar"))
    if n_low:
        errors.append(f"{n_low} bài dưới ngưỡng, giữ cho đủ sàn {C.MIN_KEEP}")
    if not kept:
        errors.append("model lọc rỗng → giữ theo năm gần + trích dẫn")
        kept = sorted(judge_pool or cand,
                      key=lambda p: (-C._as_year(p.get("published", "")),
                                     -int(p.get("citations") or 0))
                      )[:crew.max_papers]
        for p in kept:
            p["why"] = "(chọn theo năm gần + số trích dẫn, chưa qua lọc LLM)"
            p["claim"] = ""
            p.setdefault("role", "empirical")
            p.setdefault("score", 0)
    crew.papers = list(kept)

    # full-text top papers (reuse logic stage1: abstract chỉ ~5% nội dung)
    if kept:
        ranked = sorted(kept, key=lambda p: -int(p.get("score") or 0))
        for i, p in enumerate(ranked[:5]):
            crew._check_stop()
            aid = (p.get("arxiv_id") or "").strip()
            if not aid:
                continue
            try:
                ext = T.tool_fulltext(aid)
            except Exception:
                ext = ""
            if ext:
                p["extended"] = ext
                safe = _re.sub(r"[^a-zA-Z0-9]+", "_", aid)[:40]
                crew._write(f"01d_fulltext_{i + 1}_{safe}.txt",
                            f"# {p.get('title', '')}\n# {p.get('url', '')}\n\n{ext}")
        n_ext = sum(1 for p in kept if p.get("extended"))
        if n_ext:
            errors.append(f"đọc full-text {n_ext}/{len(kept)} paper")
    if cand:
        _thin = C.assess_depth(kept, crew.max_papers)
        if _thin:
            crew.warnings.append(_thin)
    crew._write("01_papers.json", _json.dumps(kept, ensure_ascii=False, indent=2))

    # ---------- M3: metadata + timeline + validation + deep read (5 req) ----------
    metadata: list[dict] = []
    timeline: dict = {}
    try:
        metadata = AN.extract_metadata_batch(kept, crew) or []
        crew._write("01h_metadata.json", _json.dumps(
            metadata, ensure_ascii=False, indent=2)[:20000])
    except (C.CrewError, B.BudgetExhausted):
        raise
    except Exception as e:  # noqa: BLE001
        errors.append(f"metadata: {e}")
        metadata = []
    try:
        timeline = AN.build_timeline(kept) or {}
        crew._write("01f_timeline.json", _json.dumps(
            timeline, ensure_ascii=False, indent=2))
    except Exception:
        timeline = {}
    try:
        validation = AN.cross_validate_claims(metadata, crew) or {}
        crew._write("01g_validation.json", _json.dumps(
            validation, ensure_ascii=False, indent=2))
    except (C.CrewError, B.BudgetExhausted):
        raise
    except Exception as e:  # noqa: BLE001
        errors.append(f"validation: {e}")
        validation = {}
    try:
        deep_reads = AN.deep_read_tops(kept, None, crew, top_n=3)
        by_id = {d.get("paper_id"): d for d in deep_reads}
        for p in kept:
            dr = by_id.get(str(p.get("id")))
            if dr and (dr.get("results") or dr.get("claims")):
                p["deep_read"] = {
                    "results": dr.get("results") or [],
                    "claims": [c.get("text", "") if isinstance(c, dict) else str(c)
                               for c in (dr.get("claims") or [])][:5],
                }
        if deep_reads:
            crew._write("01_papers.json", _json.dumps(
                kept, ensure_ascii=False, indent=2))
            errors.append(f"đọc sâu {len(deep_reads)} paper core")
    except (C.CrewError, B.BudgetExhausted):
        raise
    except Exception as e:  # noqa: BLE001
        errors.append(f"deep read: {e}")

    note = "không cần request suy luận cho phần tra"
    if crew.warnings:
        note = crew.warnings[-1]
    if errors:
        note += f" · lỗi: {'; '.join(errors[:2])}"
    crew._log("tim-paper", f"Smart search {full_n} → giữ {len(kept)} paper",
              ok=True, seconds=round(time.time() - t0, 1), note=note)

    # ---------- rà soát với metadata + timeline ----------
    focus = ((roadmap.get("literature_focus") or ""))
    subs = roadmap.get("subquestions") or []
    if subs:
        focus = (focus + "\nCâu hỏi con: "
                 + " | ".join(str(s)[:160] for s in subs[:4])).strip()
    crew.stage2_literature(focus=focus, metadata=metadata or None,
                           timeline=timeline or None)
    return {"papers": len(crew.papers)}


def node_data(crew, ctx: dict) -> dict:
    """Data Agent: gom dữ liệu thực tế từ tool miễn phí, rồi tổng hợp 1 lần."""
    crew._check_stop()
    roadmap = ctx.get("roadmap") or {}
    needs: list[str] = list((roadmap.get("data_needs") or [])[: 4]) or [crew.question[: 120]]
    parts: list[str] = []
    for need in needs:
        for n in T.tool_news(need, 4):
            parts.append(f"[tin] {n.get('title', '')} ({n.get('source', '')} "
                         f"{(n.get('published') or '')[: 10]})")
    for r in T.tool_trending("weekly", 8):
        parts.append(f"[repo] {r.get('full_name', '')}: {(r.get('desc') or '')[: 120]} "
                     f"⭐{r.get('stars', 0)}")
    data_raw = "\n".join(parts[: 40]) or "(không thu thập được dữ liệu nào)"
    out = crew.ask("data", "du-lieu", [
        {"role": "system", "content":
            "Bạn tổng hợp dữ liệu thực tế cho nghiên cứu. Đầu vào là danh sách tin "
            "tức và repo trending thu thập sẵn. Nhiệm vụ:\n"
            "- Chỉ dùng đúng dữ kiện trong danh sách; KHÔNG tự thêm số liệu, ngày "
            "tháng, benchmark nào không có trong đó. Thiếu thì ghi rõ 'chưa có dữ liệu'.\n"
            "- Trả về Markdown: ## Dữ kiện thu thập được / ## Hạn chế dữ liệu "
            "(nêu rõ cái gì KHÔNG đo được với dữ liệu này) / "
            "## Gợi ý kiểm chứng (cần dữ liệu gì thêm, lấy ở đâu).\n"
            "Không dùng bảng Markdown."},
        {"role": "user", "content":
            f"Câu hỏi: {crew.question}\n\nDữ liệu thu thập được:\n{data_raw}"},
    ], want_tokens=2500)
    crew.data_text = out
    crew._write("02b_data.md", out)
    return {"data_text": out}


def node_experiment(crew, ctx: dict) -> dict:
    """Experiment Agent: viết code từ spec của roadmap, chạy, phân tích.

    Evidence-Based (Phase 3 - Ý tưởng 3): inventory pure-code (0 requests) luôn
    chạy — quét datasets/APIs trong papers, chèn ràng buộc vào spec; sau khi
    chạy, label results is_real/data_kind để writer + harden biết đâu là số
    thật, đâu là mô phỏng.
    """
    from . import config as _cfg2
    _mode2 = _cfg2.CREW_BUDGET_MODES.get(
        getattr(crew, "budget_mode", "balanced"), {})
    strict = bool(_mode2.get("enable_deep_reader"))  # premium strict hơn
    try:
        inventory = INV.scan_resources(crew.papers or [])
        crew._write("03c_resources.json", json.dumps(
            inventory, ensure_ascii=False, indent=2))
        constraint = INV.inventory_constraint_text(inventory, strict=strict)
    except Exception as e:  # noqa: BLE001
        inventory, constraint = {"datasets": [], "apis": [],
                                 "benchmarks": [], "has_real_data": False}, ""
        crew._log("code", "Inventory bỏ qua (lỗi)", ok=True, note=str(e)[: 120])
    spec = spec_text(ctx.get("roadmap") or {})
    if constraint:
        spec = spec + "\n[RÀNG BUỘC DỮ LIỆU]\n" + constraint
    crew.stage4_code(plan_text=spec)
    crew.stage5_run()
    try:
        crew.results = INV.label_results(crew.code or "", crew.results or {})
        crew._write("05_results.json", json.dumps(
            crew.results, ensure_ascii=False, indent=2))
        crew._log("code", "Label kết quả", ok=True,
                  note=INV.result_banner(crew.results)[: 150])
    except Exception:
        pass
    crew.stage6_analyse()
    return {"ran": bool((crew.results or {}).get("ran"))}


def node_evidence(crew, ctx: dict) -> dict:
    """Evidence Agent: mỗi khẳng định kiểm chứng được phải kèm quote nguyên văn.

    Không phải "chấm cảm tính": output là JSON từng cặp claim↔quote, và runner
    kiểm tra bằng code xem quote có thật sự nằm trong abstract đã tra không
    (`quote_found`). Không tìm được quote → `uncertain`, writer phải dè dặt.
    """
    crew._check_stop()
    # Finalize inventory (Phase 3 - Ý tưởng 3): node_experiment chạy SONG SONG
    # với node_literature ở tầng 1 nên lúc quét papers còn trống → inventory
    # luôn rỗng (lỗi thật ở lượt quantization premium). Quét lại ở đây — lúc
    # này experiment đã xong (dep) và papers đã có — rồi label lại results.
    # Pure code, 0 requests, ghi đè 2 artifact cũ.
    try:
        _inv = INV.scan_resources(crew.papers or [])
        crew._write("03c_resources.json", json.dumps(
            _inv, ensure_ascii=False, indent=2))
        if (crew.code or "").strip() or (crew.results or {}):
            crew.results = INV.label_results(crew.code or "", crew.results or {})
            crew._write("05_results.json", json.dumps(
                crew.results, ensure_ascii=False, indent=2))
        crew._log("chung-cu", "Finalize inventory (papers đã đủ)", ok=True,
                  note=f"datasets={len(_inv.get('datasets', []))} "
                       f"apis={len(_inv.get('apis', []))} "
                       f"data_kind={(crew.results or {}).get('data_kind', '?')}")
    except Exception as e:  # noqa: BLE001
        crew._log("chung-cu", "Finalize inventory bỏ qua", ok=True,
                  note=str(e)[: 120])
    digest = T.brief_papers(crew.papers, 700, 12)
    digest_text = json.dumps(digest, ensure_ascii=False)
    lit = (crew.literature or "")[: 12000]
    try:
        out = crew.ask("evidence", "chung-cu", [
            {"role": "system", "content":
                "Bạn kiểm chứng dẫn chứng. Đọc tài liệu rà soát và danh mục paper, "
                "liệt kê TỐI ĐA 12 khẳng định có thể kiểm chứng.\n"
                "Mỗi khẳng định cần: nguyên văn câu trong tài liệu (≤200 ký tự), số "
                "paper [n] mà nó dựa vào, và TRÍCH ĐOẠN NGUYÊN VĂN ≤300 ký tự copy "
                "đúng từng chữ từ abstract của paper đó.\n"
                "TRẢ VỀ JSON: {\"checks\":[{\"claim\":\"...\",\"paper_idx\":n,"
                "\"quote\":\"...\",\"verdict\":\"supported|uncertain\"}]}\n"
                "Không tìm được trích đoạn khớp thì verdict=uncertain, KHÔNG được "
                "chế quote. " + C.JSON_RULES},
            {"role": "user", "content":
                f"Tài liệu rà soát:\n{lit}\n\nDanh mục paper (quote phải lấy từ đây):\n"
                f"{digest_text}"},
        ], want_tokens=3000)
        data = C.extract_json(out, {}) or {}
        checks = C.norm_keep(data.get("checks") or []) if isinstance(data, dict) else []
    except C.CrewError as e:
        crew._log("chung-cu", "Evidence bỏ qua (model lỗi)", ok=True, note=str(e)[: 120])
        checks = []
    for c in checks:
        q = str(c.get("quote") or "")
        c["quote_found"] = bool(q) and q in digest_text
        if not c.get("verdict") in ("supported", "uncertain", "contradicted"):
            c["verdict"] = "uncertain"
    sup = sum(1 for c in checks if c.get("verdict") == "supported" and c.get("quote_found"))
    unc = len(checks) - sup
    payload = {"checks": checks, "supported": sup, "uncertain": unc}
    crew._write("evidence.json", json.dumps(payload, ensure_ascii=False, indent=2))
    crew.evidence = (f"Đã kiểm chứng {len(checks)} khẳng định: {sup} có quote khớp "
                     f"nguyên văn trong abstract, {unc} chưa chắc chắn.")
    return {"evidence": payload}


def node_verify(crew, ctx: dict) -> dict:
    """Citation Verifier (Phase 2 - Ý tưởng 1): kiểm tra claims [n] trong
    literature có được paper [n] support thật không.

    Chạy ở MỌI mode (bỏ gate enable_verifier — lượt live attention cho thấy
    writer tráo số trích dẫn [2]↔[3] mà coverage gate chỉ check range nên lọt;
    verifier đối chiếu claim↔abstract mới bắt được; tốn thêm ~2-3 req, còn
    buffer). Kết quả lưu evidence_verify.md + verification.json; synthesizer/
    writer đọc cảnh báo để dè dặt với claims CONTRADICTS/NOT_MENTIONED.
    Mọi lỗi → bỏ qua, không chặn pipeline.
    """
    if not (crew.literature or "").strip() or not crew.papers:
        return {"verify": None}
    try:
        crew._check_stop()
        result = VERIFIER.verify_all_claims(
            crew.literature, crew.papers, crew, batch_size=5)
        crew._write("verification.json", json.dumps(
            {k: (v if k in ("total_claims", "verification_rate") else v[: 20])
             for k, v in result.items()}, ensure_ascii=False, indent=2))
        report = VERIFIER.format_verification_report(result)
        crew._write("evidence_verify.md", report)
        bad_n = len(result.get("contradicted", [])) + len(result.get("not_mentioned", []))
        crew._log("chung-cu", "Citation verifier xong", ok=True,
                  note=f"{len(result.get('verified', []))}/{result.get('total_claims', 0)} "
                       f"verified, {bad_n} đáng ngờ")
        if bad_n:
            crew.warnings.append(
                f"Kiểm chứng trích dẫn: {bad_n} khẳng định chưa được paper "
                "ủng hộ — đọc evidence_verify.md trước khi trích dẫn.")
        return {"verify": {"total": result.get("total_claims", 0),
                           "verified": len(result.get("verified", [])),
                           "suspect": bad_n}}
    except Exception as e:  # noqa: BLE001
        crew._log("chung-cu", "Verifier bỏ qua (lỗi)", ok=True, note=str(e)[: 150])
        return {"verify": None}


def node_synthesizer(crew, ctx: dict) -> dict:
    """Knowledge Synthesizer: ghép roadmap + rà soát + dữ liệu + evidence thành
    tri thức có cấu trúc: pattern, gap, câu hỏi mở xếp hạng."""
    crew._check_stop()
    ev = ctx.get("evidence") or {}
    # Structured reasoning (Phase 3 - Ý tưởng 5): premium chạy JSON reasoning
    # + reflection trước, rồi chèn context validate vào prompt prose.
    _reason_ctx = ""
    try:
        from . import config as _cfgr
        if _cfgr.CREW_BUDGET_MODES.get(
                getattr(crew, "budget_mode", "balanced"), {}).get(
                "enable_structured_reasoning"):
            _r = REAS.build_structured_reasoning(
                crew.literature or "", crew.data_text or "",
                ctx.get("roadmap") or {}, crew)
            crew._write("synthesis_reasoning.json", json.dumps(
                _r, ensure_ascii=False, indent=2)[: 20000])
            _ref = REAS.reflect_reasoning(_r, len(crew.papers or []), crew)
            crew._write("synthesis_reflection.json", json.dumps(
                {k: (v[: 10] if isinstance(v, list) else v)
                 for k, v in _ref.items()}, ensure_ascii=False, indent=2))
            _reason_ctx = REAS.reasoning_context_text(
                _ref.get("validated") or {}, _ref.get("flags") or [])
            if _reason_ctx:
                crew._log("tong-hop-cao", "Structured reasoning xong", ok=True,
                          note=f"{len(_r.get('connections', []))} connections, "
                               f"{len(_ref.get('flags', []))} flags")
    except Exception as e:  # noqa: BLE001
        crew._log("tong-hop-cao", "Reasoning bỏ qua (đi thẳng prose)", ok=True,
                  note=str(e)[: 120])
    _verify_warn = ""
    _v = ctx.get("verify") or {}
    if isinstance(_v, dict) and _v.get("suspect"):
        _verify_warn = (f"\nCẢNH BÁO VERIFIER: {_v['suspect']} khẳng định trong rà soát "
                        "KHÔNG được paper ủng hộ — khi tổng hợp phải viết kèm "
                        "'chưa được kiểm chứng', không lan truyền số liệu đó.")
    out = crew.ask("synthesizer", "tong-hop-cao", [
        {"role": "system", "content":
            "Bạn tổng hợp tri thức nghiên cứu từ nhiều nguồn thành MỘT tài liệu.\n"
            "Cấu trúc bắt buộc: ## 1. Bức tranh chung / ## 2. Pattern lặp lại "
            "(ý nào xuất hiện ở ≥2 nguồn) / ## 3. Điểm mâu thuẫn / ## 4. Khoảng "
            "trống nghiên cứu (xếp hạng theo mức độ quan trọng) / "
            "## 5. Câu hỏi mở đề xuất.\n"
            "Quy tắc: khẳng định nào được evidence đánh dấu 'uncertain' thì phải "
            "viết kèm 'chưa chắc chắn'. Mọi paper dẫn bằng [n] đúng số trong danh "
            "mục. Không dùng bảng Markdown."},
        {"role": "user", "content":
            f"Câu hỏi: {crew.question}\n\n"
            f"[ROADMAP]\n{json.dumps(ctx.get('roadmap') or {}, ensure_ascii=False)[:3000]}\n\n"
            f"[RÀ SOÁT]\n{(crew.literature or '')[:12000]}\n\n"
            + ((f"[DỮ LIỆU]\n{(crew.data_text or '')[:4000]}\n\n")
               if (crew.data_text or "").strip() else "")
            + f"[KIỂM CHỨNG] {json.dumps({k: ev.get(k) for k in ('supported', 'uncertain')}, ensure_ascii=False)}"
            f"{_verify_warn}\n\n"
            + (f"[REASONING ĐÃ VALIDATE]\n{_reason_ctx}\n\n" if _reason_ctx else "")},
    ], want_tokens=5000)
    crew._write("synthesis.md", out)
    return {"synthesis": out[: 2000]}


def node_critic(crew, ctx: dict) -> dict:
    """Critic Agent: chấm spec bằng JSON điểm (tái dùng schema đã đo), sửa 1 vòng
    nếu REVISE; rồi phản biện toàn bộ như reviewer hội nghị."""
    crew._check_stop()
    spec = spec_text(ctx.get("roadmap") or {})
    kind = getattr(crew, "task_kind", "research")
    kind_line = {
        "forecast": ("Nhiệm vụ là DỰ BÁO TƯƠNG LAI (không chạy thí nghiệm): thay kiểm tra "
                     "thư viện/GPU bằng kiểm tra (a) kế hoạch kiểm chứng định lượng nhẹ có "
                     "khả thi không, (b) các trục kịch bản đã rõ chưa. Bỏ qua must_fix về "
                     "thư viện chạy code.\n"),
        "survey": ("Nhiệm vụ là TỔNG QUAN NGHIÊN CỨU (không thí nghiệm, không code): "
                   "BỎ QUA toàn bộ kiểm tra thư viện/GPU/code. Thay vào đó kiểm tra "
                   "(a) phạm vi tổng quan có bao quát các hướng tiếp cận chính không, "
                   "(b) câu hỏi mở có kiểm chứng được bằng tài liệu không. Bỏ qua "
                   "must_fix về thư viện chạy code.\n"),
    }.get(kind, "")
    rev = crew.ask("critic", "critic", [
        {"role": "system", "content":
            "Bạn là critic nghiêm khắc. " + kind_line +
            "Chấm KẾ HOẠCH NGHIÊN CỨU theo 4 tiêu chí "
            "(mỗi tiêu chí 0-5): (1) tính cụ thể — có thể chạy được ngay không, "
            "(2) khả năng kiểm chứng giả thuyết — metric có thực sự đo được không, "
            "(3) rủi ro lãng phí — có mất nhiều giờ/request vô ích không, "
            "(4) tính mới so với tài liệu rà soát.\n"
            "KIỂM TRA CỨNG (không đạt là lỗi nghiêm trọng, ghi vào must_fix): kế "
            "hoạch chỉ được dùng thư viện chuẩn Python + numpy/scipy/sklearn/pandas/"
            "matplotlib; mọi thứ khác (torch, gymnasium, transformers, datasets...) "
            "đều KHÔNG chạy được vì sandbox cắt mạng — kế hoạch nào đòi chúng là "
            "không khả thi. Tương tự: kế hoạch đòi GPU là không khả thi khi ràng buộc "
            "ghi CPU-only.\n"
            "KIỂM TRA CỨNG (không đạt là lỗi nghiêm trọng, ghi vào must_fix): kế "
            "hoạch chỉ được dùng thư viện chuẩn Python + numpy/scipy/sklearn/pandas/"
            "matplotlib; mọi thứ khác (torch, gymnasium, transformers, datasets...) "
            "đều KHÔNG chạy được vì sandbox cắt mạng — kế hoạch nào đòi chúng là "
            "không khả thi.\n"
            "CẤM tự điền 'bản đúng' khi nghi số hiệu: nếu thấy arXiv ID/DOI/năm/tác "
            "giả khả nghi thì must_fix chỉ được ghi 'kiểm tra lại số hiệu [n] với "
            "danh mục paper đã tra', TUYỆT ĐỐI không tự đưa ra mã/năm/tên thay thế "
            "từ trí nhớ — trí nhớ model về số hiệu paper không đáng tin (đã gặp thật: "
            "critic quả quyết Linformer không phải arXiv:2006.04768 trong khi đúng là nó).\n"
            "Trả về JSON: {\"scores\":{\"specific\":n,\"falsifiable\":n,"
            "\"cost\":n,\"novel\":n},\"total\":n,\"verdict\":\"OK|REVISE|REJECT\","
            "\"must_fix\":[\"...\"],\"note\":\"1-2 câu\"}\n" + C.JSON_RULES},
        {"role": "user", "content":
            f"Câu hỏi: {crew.question}\n\nKế hoạch:\n{spec}\n\n"
            f"Tóm tắt tri thức:\n{(ctx.get('synthesis') or '')[:4000]}"},
    ], want_tokens=3200)
    data = C.extract_json(rev, {}) or {}
    if not isinstance(data, dict):
        # Model free hay trả lệch kiểu (list thay vì object) — không được để một
        # câu JSON lỗi làm hỏng cả lượt: ghi nhận rồi đi tiếp, stage7 vẫn chạy.
        crew._log("critic", "Critic bỏ qua (JSON lệch kiểu)", ok=True,
                  note=f"trả về {type(data).__name__} thay vì object")
        crew._write("03b_critic_plan.json", json.dumps(
            {"parse_error": True, "raw_type": type(data).__name__},
            ensure_ascii=False, indent=2))
        data = {}
    else:
        crew._write("03b_critic_plan.json", json.dumps(data, ensure_ascii=False, indent=2))
    total = data.get("total")
    if isinstance(total, (int, float)) and total < 12 and str(data.get("verdict") or "") != "OK":
        fixed = crew.ask("planner", "de-xuat", [
            {"role": "system", "content":
                "Sửa kế hoạch nghiên cứu theo góp ý critic. Giữ cấu trúc JSON "
                "experiment_spec như cũ, ưu tiên chạy được ngay và metric đo rõ. "
                "Trả về đúng JSON experiment_spec (không thêm chữ ngoài JSON)."},
            {"role": "user", "content":
                f"Kế hoạch cũ:\n{spec}\n\nGóp ý critic:\n{rev}"},
        ], want_tokens=3000)
        upd = C.extract_json(fixed, {}) or {}
        if isinstance(upd, dict) and upd:
            roadmap = dict(ctx.get("roadmap") or {})
            roadmap["experiment_spec"] = upd
            crew.proposal = spec_text(roadmap)
            crew._write("roadmap.json", json.dumps(roadmap, ensure_ascii=False, indent=2))
    crew.proposal = crew.proposal or spec
    crew._write("03_proposal.md", crew.proposal)
    # phản biện toàn bộ như reviewer hội nghị (tái dùng stage7 đã đo)
    crew.stage7_critic()
    return {"plan_total": total, "plan_verdict": str(data.get("verdict") or "?")}


def node_idea(crew, ctx: dict) -> dict:
    """Idea Agent: từ synthesis + critic sinh giả thuyết và hướng nghiên cứu mới."""
    crew._check_stop()
    kind_line = {
        "forecast": ("Nhiệm vụ là DỰ BÁO TƯƠNG LAI: tập trung vào tín hiệu mới nổi và "
                     "điểm uốn có thể làm đổi kịch bản, thay vì giả thuyết thí nghiệm.\n"),
        "survey": ("Nhiệm vụ là TỔNG QUAN NGHIÊN CỨU: tập trung vào khoảng trống "
                   "tài liệu và câu hỏi mở đáng nghiên cứu tiếp, thay vì giả thuyết "
                   "thí nghiệm.\n"),
    }.get(getattr(crew, "task_kind", "research"), "")
    out = crew.ask("idea", "y-tuong", [
        {"role": "system", "content":
            "Bạn đề xuất hướng nghiên cứu mới. " + kind_line +
            "Dựa vào khoảng trống đã tìm ra và "
            "điểm yếu critic đã chỉ, đưa 3-5 giả thuyết, mỗi giả thuyết gồm: phát "
            "biểu, vì sao mới (khác gì tài liệu hiện có), và cách kiểm chứng rẻ nhất "
            "(CPU-only, dữ liệu có sẵn hoặc tự sinh). Loại thẳng ý tưởng không kiểm "
            "chứng được. Markdown, không dùng bảng."},
        {"role": "user", "content":
            f"Câu hỏi: {crew.question}\n\n"
            f"[TỔNG HỢP]\n{(ctx.get('synthesis') or '')[:6000]}\n\n"
            f"[CRITIC GHI NHẬN]\n{(crew.review or '')[:3000]}"},
    ], want_tokens=3500)
    crew.ideas = out
    crew._write("ideas.md", out)
    return {"ideas": out[: 1500]}


def node_writer(crew, ctx: dict) -> dict:
    """Writer Agent: viết báo cáo (tái dùng stage8 + harden chống bịa)."""
    crew.stage8_report()
    return {"report_len": len(crew.report or "")}


def _coverage_note(crew, rep: str) -> str:
    """Cổng kiểm tra trích dẫn bằng code (0 request): trích dẫn [n] vượt danh mục
    là bịa — reviewer phải bắt sửa; paper chưa trích lần nào thì hỏi rõ (giữ hay
    bỏ qua). Kết quả cũng được log để người đọc thấy độ phủ."""
    papers = list(getattr(crew, "papers", []) or [])
    if not papers:
        return ""
    cov = C.coverage_gaps(rep or "", papers)
    note = ""
    if cov["bad"]:
        note += (f"\n\n[KIỂM TRA TỰ ĐỘNG — KHÔNG THỂ BỎ QUA] Trích dẫn {cov['bad']} "
                 f"vượt quá danh mục ({len(papers)} paper) — đây là trích dẫn BỊA, "
                 "must_fix phải yêu cầu sửa.")
    if cov["uncited"]:
        note += (f"\n\n[KIỂM TRA TỰ ĐỘNG] {len(cov['uncited'])}/{len(papers)} paper "
                 "chưa được trích dẫn lần nào"
                 + (": " + "; ".join(cov["uncited"][:4]) if cov["uncited"] else "")
                 + " — nếu bài nào liên quan thì trích, nếu giữ mà không trích thì "
                 "ghi rõ vì sao vào must_fix hoặc note.")
    if note:
        crew._log("phan-bien", "Kiểm tra độ phủ trích dẫn (bằng code)", ok=True,
                  note=f"trích {len(cov['cited'])}/{len(papers)} paper"
                       + (f", bịa: {cov['bad']}" if cov["bad"] else ""))
    return note


def node_reviewer(crew, ctx: dict) -> dict:
    """Peer Reviewer: chấm như reviewer hội nghị, ra verdict máy-đọc-được."""
    crew._check_stop()
    rep = (crew.report or "")[: 20000]
    kind = getattr(crew, "task_kind", "research")
    cjk_line = ""
    if getattr(crew, "cjk_found", False):
        # harden đã thay chữ Hán bằng [lỗi font] — reviewer phải bắt viết lại,
        # không được Accept khi còn marker (hết 2 vòng revise mà còn thì báo cáo
        # giữ banner đỏ chứ không im lặng).
        cjk_line = ("BẮT BUỘC: bản thảo còn câu đánh dấu [lỗi font] (chữ Hán do model "
                    "glitch) → verdict phải là Revise, must_fix ghi 'viết lại câu lỗi "
                    "font bằng đúng ngôn ngữ bài viết'.\n")
    if kind == "forecast":
        rubric = ("Bạn là reviewer phân tích dự báo, khó tính nhưng công bằng. Đọc bản "
                  "phân tích và chấm 4 tiêu chí (0-25 mỗi tiêu chí): logic kịch bản "
                  "(điều kiện → hệ quả có vững không), trung thực về bất định (mọi số "
                  "đều là ước tính + kèm điều kiện), mốc thời gian hợp lý, trích dẫn "
                  "đúng nguồn.\n"
                  "TRẢ VỀ JSON: {\"scores\":{\"novelty\":n,\"method\":n,\"clarity\":n,"
                  "\"honesty\":n},\"total\":n,\"verdict\":\"Accept|Revise\","
                  "\"must_fix\":[\"yêu cầu sửa cụ thể, tối đa 5\"],"
                  "\"note\":\"nhận xét 2-3 câu\"}\n"
                  "Chấm chặt: khẳng định chắc chắn về tương lai ('sẽ xảy ra') thì "
                  "honesty ≤ 10; số không ghi ước tính thì honesty ≤ 10. " + C.JSON_RULES)
    elif kind == "survey":
        rubric = ("Bạn là reviewer bài tổng quan, khó tính nhưng công bằng. Đây là BÀI "
                  "TỔNG QUAN TÀI LIỆU — KHÔNG có thí nghiệm nên KHÔNG được đòi số liệu "
                  "đo mới, KHÔNG được trừ điểm vì thiếu thí nghiệm. Đọc bản tổng quan và "
                  "chấm 4 tiêu chí (0-25 mỗi tiêu chí): độ bao quát (các hướng tiếp cận "
                  "chính có đủ không), phân tích so sánh (có chỉ ra đồng thuận/mâu thuẫn "
                  "giữa các paper không hay chỉ tóm tắt tuần tự), trình bày/trích dẫn "
                  "([n] có khớp paper thật không), trung thực (số liệu nào cũng phải có "
                  "nguồn [n], thiếu thì ghi 'tài liệu chưa đề cập').\n"
                  "TRẢ VỀ JSON: {\"scores\":{\"novelty\":n,\"method\":n,\"clarity\":n,"
                  "\"honesty\":n},\"total\":n,\"verdict\":\"Accept|Revise\","
                  "\"must_fix\":[\"yêu cầu sửa cụ thể, tối đa 5\"],"
                  "\"note\":\"nhận xét 2-3 câu\"}\n"
                  "Chấm chặt: trích dẫn không khớp paper thì clarity ≤ 12; số không "
                  "kèm nguồn thì honesty ≤ 10. CẤM ghi must_fix dạng 'chạy thí nghiệm "
                  "thật' — loại nhiệm vụ này không có thí nghiệm. " + C.JSON_RULES)
    else:
        rubric = ("Bạn là reviewer hội nghị khoa học, khó tính nhưng công bằng. Đọc bản thảo và "
                  "chấm 4 tiêu chí (0-25 mỗi tiêu chí): tính mới, phương pháp & lập luận, trình "
                  "bày/trích dẫn [n], trung thực học thuật (mọi khẳng định và số liệu phải có nguồn "
                  "từ các paper tham khảo [n], không tự bịa).\n"
                  "TRẢ VỀ JSON: {\"scores\":{\"novelty\":n,\"method\":n,\"clarity\":n,"
                  "\"honesty\":n},\"total\":n,\"verdict\":\"Accept|Revise\","
                  "\"must_fix\":[\"yêu cầu sửa cụ thể, tối đa 5\"],"
                  "\"note\":\"nhận xét 2-3 câu\"}\n"
                  "Chấm chặt: trích dẫn không khớp paper thì clarity ≤ 12; số không kèm nguồn [n] "
                  "thì honesty ≤ 10. CẤM ghi must_fix đòi 'chạy thí nghiệm code thật' vì đây là "
                  "nghiên cứu tổng hợp và phân tích lý thuyết. " + C.JSON_RULES)
    try:
        _msgs = [
            {"role": "system", "content": cjk_line + rubric},
            {"role": "user", "content":
                f"Câu hỏi: {crew.question}\n\nBẢN THẢO:\n{rep}"
                + _coverage_note(crew, rep)},
        ]
        # Reviewer ensemble (Phase 2): premium vote 3 model cho verdict.
        from . import config as _cfgew
        if _cfgew.CREW_BUDGET_MODES.get(
                getattr(crew, "budget_mode", "balanced"), {}).get("enable_ensemble"):
            try:
                out, meta = ENS.ask_ensemble(
                    crew, "reviewer", "phan-bien", _msgs,
                    want_tokens=2000, voters=3, vote_method="majority")
                crew._log("phan-bien", "Reviewer ensemble vote", ok=True,
                          note=f"winner={meta.get('winner')}"[: 150])
            except Exception as e:  # noqa: BLE001
                crew._log("phan-bien", "Reviewer ensemble hỏng → 1 model", ok=True,
                          note=str(e)[: 120])
                out = crew.ask("reviewer", "phan-bien", _msgs, want_tokens=2000)
        else:
            out = crew.ask("reviewer", "phan-bien", _msgs, want_tokens=2000)
        data = C.extract_json(out, {}) or {}
        if not isinstance(data, dict) or str(data.get("verdict") or "") not in ("Accept", "Revise"):
            raise ValueError("verdict không hợp lệ")
    except (ValueError, C.CrewError) as e:
        # Reviewer hỏng thì không được chặn cả lượt: coi như Accept kèm cảnh báo
        # (báo cáo đã qua harden chống bịa nên vẫn an toàn để xuất).
        crew._log("phan-bien", "Reviewer bỏ qua (parse hỏng)", ok=True,
                  note=str(e)[: 120])
        data = {"scores": {}, "total": 0, "verdict": "Accept",
                "must_fix": [], "note": "reviewer parse hỏng → mặc định Accept"}
    crew._write("peer_review.json", json.dumps(data, ensure_ascii=False, indent=2))
    return {"verdict": data.get("verdict"), "review": data}


# ============================ runner ============================

@dataclass
class Node:
    name: str
    stage: str
    title: str
    deps: list[str]
    fn: Callable


NODES: list[Node] = [
    Node("manager", "quan-ly", "Research Manager", [], node_manager),
    Node("literature", "tim-paper", "Literature Agent", ["manager"], node_literature),
    Node("data", "du-lieu", "Data Agent", ["manager"], node_data),
    Node("experiment", "code", "Experiment Agent", ["manager"], node_experiment),
    Node("evidence", "chung-cu", "Evidence Agent", ["literature", "data", "experiment"],
         node_evidence),
    # Citation Verifier (Phase 2): sau evidence, trước synthesizer.
    # Node luôn tồn tại nhưng tự skip ở eco/balanced (trả verify=None) nên DAG
    # cũ không đổi hành vi khi không ở premium.
    Node("verify", "kiem-chung", "Citation Verifier",
         ["literature", "evidence"], node_verify),
    Node("synthesizer", "tong-hop-cao", "Knowledge Synthesizer",
         ["manager", "literature", "data", "evidence", "verify"], node_synthesizer),
    Node("critic", "critic", "Critic Agent", ["synthesizer"], node_critic),
    Node("idea", "y-tuong", "Idea Agent", ["synthesizer"], node_idea),
    Node("writer", "bao-cao", "Research Writer", ["critic", "idea"], node_writer),
    Node("reviewer", "phan-bien", "Peer Reviewer", ["writer"], node_reviewer),
]


def _layers(nodes: list[Node]) -> list[list[Node]]:
    """Xếp node thành tầng theo deps (Kahn). Node trong cùng tầng độc lập nhau."""
    done: set[str] = set()
    rest = list(nodes)
    out: list[list[Node]] = []
    while rest:
        layer = [n for n in rest if all(d in done for d in n.deps)]
        if not layer:
            raise ValueError(f"vòng phụ thuộc: {[n.name for n in rest]}")
        out.append(layer)
        done.update(n.name for n in layer)
        rest = [n for n in rest if n.name not in done]
    return out


def _cooldown_glitch_model(crew) -> bool:
    """Model vừa viết báo cáo dính chữ lạ thì cho nghỉ dài để vòng revise sau
    đổi model khác (glitch chữ Hán thường theo model, không theo prompt —
    gặp thật ở lượt attention live: dots viết lại 2 vòng vẫn rò CJK).
    Trả True nếu đã khoá được model."""
    if not getattr(crew, "cjk_found", False):
        return False
    last = ""
    for s in reversed(getattr(crew, "steps", []) or []):
        if s.stage == "bao-cao" and (getattr(s, "model", "") or "").strip():
            last = s.model.strip()
            break
    if not last:
        return False
    try:
        B.BUDGET.note_model_failure(last, 3600.0)
    except Exception:
        return False
    try:
        crew._log("bao-cao", "Đổi model viết lại (bản trước dính chữ lạ)",
                  ok=True, note=f"cho {last} nghỉ 1 giờ")
    except Exception:
        pass
    return True


def run_graph(crew, max_revise: int | None = None) -> dict:
    """Chạy toàn bộ DAG. Trả ctx (gồm verdict + số vòng revise).

    max_revise mặc định lấy từ budget_mode (eco=1, balanced=2, premium=3) —
    caller cũ không truyền gì vẫn chạy đúng; test cũ (balanced mặc định) = 2.
    """
    from . import config as _cfgrun
    _mode_run = _cfgrun.CREW_BUDGET_MODES.get(
        getattr(crew, "budget_mode", "balanced"), {})
    if max_revise is None:
        max_revise = int(_mode_run.get("max_rounds", MAX_REVISE))
    t0 = time.time()
    nodes = nodes_for_kind(getattr(crew, "task_kind", "research"))
    layers = _layers(nodes)
    ctx: dict = {"question": crew.question}
    crew._write("00_question.md", f"# {crew.question}\n\n_(lần chạy {crew.ts})_\n")
    if (crew.chat_context or "").strip():
        crew._write("00_chat_context.md",
                    "# Ngữ cảnh từ trang chat AI\n\n"
                    "(hội thoại + mục đã chọn lúc bấm nút → Crew; chỉ dùng để hiểu "
                    "người dùng, không phải nguồn trích dẫn)\n\n" + crew.chat_context.strip())
        ctx["has_chat_context"] = True
    for li, layer in enumerate(layers):
        crew._check_stop()
        crew._log("tang", f"Tầng {li + 1}/{len(layers)}: "
                          f"{', '.join(n.title for n in layer)}", ok=True,
                  note=f"{len(layer)} node song song" if len(layer) > 1 else "")
        if len(layer) == 1:
            out = layer[0].fn(crew, ctx)
            ctx.update(out or {})
        else:
            with ThreadPoolExecutor(max_workers=len(layer),
                                    thread_name_prefix="crew") as ex:
                futs = {ex.submit(n.fn, crew, ctx): n for n in layer}
                for fut, node in futs.items():
                    try:
                        ctx.update(fut.result() or {})
                    except (C.CrewStopped, B.BudgetExhausted):
                        # trạng thái dừng/hết quota phải đi thẳng ra run() nguyên
                        # vẹn — bọc lại thành CrewError sẽ làm mất chúng
                        raise
                    except Exception as e:  # noqa: BLE001
                        raise C.CrewError(f"node {node.name}: {e}") from e
    # vòng revise: tối đa 2, chỉ sửa văn bản báo cáo (không chạy lại thí nghiệm).
    # Ngoài ra: nếu reviewer lặp lại đúng yêu cầu cũ thì dừng ngay — gặp thật khi
    # reviewer đòi "chạy thí nghiệm thật" ở cả 2 vòng trong khi đang ở chế độ
    # chỉ-đọc (yêu cầu kiểu này không bao giờ thoả mãn được, chạy tiếp chỉ đốt
    # request). So sánh chữ ký của must_fix, không so cả object review.
    rounds = 0
    verdict = (ctx.get("verdict") or "Accept")
    prev_sig: str | None = None
    while verdict == "Revise" and rounds < max_revise:
        must = ((ctx.get("review") or {}).get("must_fix") or [])[: 5]
        sig = json.dumps([str(m) for m in must], ensure_ascii=False, sort_keys=True)
        if prev_sig is not None and sig == prev_sig:
            crew._log("phan-bien", "Dừng revise: reviewer lặp lại yêu cầu cũ", ok=True,
                      note="không tiến triển sau 1 vòng → giữ bản hiện tại")
            break
        prev_sig = sig
        rounds += 1
        crew._check_stop()
        crew.reviewer_feedback = (
            "Reviewer yêu cầu sửa (vòng %d):\n%s" % (rounds, "\n".join(
                f"- {m}" for m in must) or "- tự rà lại các điểm yếu đã biết"))
        crew._log("phan-bien", f"Vòng revise {rounds}/{max_revise}", ok=True,
                  note="; ".join(str(m)[: 60] for m in must) or "không yêu cầu cụ thể")
        # bản trước dính chữ lạ thì đổi model viết lại (glitch theo model)
        _cooldown_glitch_model(crew)
        ctx.update(node_writer(crew, ctx))
        ctx.update(node_reviewer(crew, ctx))
        verdict = ctx.get("verdict") or "Accept"
    ctx["revise_rounds"] = rounds
    ctx["verdict"] = verdict
    ctx["graph_seconds"] = round(time.time() - t0, 1)
    if getattr(crew, "cjk_found", False) and "[lỗi font]" in (crew.report or ""):
        # Hết revise mà chữ Hán vẫn còn → không im lặng: gắn banner đỏ đầu báo cáo.
        crew.report = ("> 🈲 **BÁO CÁO CÒN CÂU LỖI FONT** ([lỗi font] — model chèn chữ "
                       "Hán, đã revise mà chưa sạch). Đừng trích dẫn các câu này.\n\n"
                       + (crew.report or "")).strip() + "\n"
        crew._write("08_report.md", crew.report)
        crew._log("phan-bien", "Còn câu lỗi font sau revise — đã gắn banner đỏ",
                  ok=False, note="cần viết tay lại các câu [lỗi font]")
    # Hết revise mà trích dẫn [n] vượt danh mục vẫn còn (writer bịa lại sau mỗi
    # vòng — gặp thật ở demo survey: 3 papers nhưng thân bài trích tới [8]).
    # Xóa là sai ngữ nghĩa câu, nên gắn banner chỉ rõ số nào bịa thay vì im lặng.
    try:
        _cov = C.coverage_gaps(crew.report or "",
                               list(getattr(crew, "papers", []) or []))
        _bad = [int(x) for x in (_cov.get("bad") or [])]
    except Exception:
        _bad = []
    if _bad:
        crew.report = ((f"> ⚠ **TRÍCH DẪN VƯỢT DANH MỤC** (trích dẫn bịa): các số "
                        f"{_bad} trong thân bài KHÔNG có paper tương ứng "
                        f"(danh mục chỉ có {len(list(getattr(crew, 'papers', []) or []))} "
                        "paper). Đừng tin các câu trích những số này.\n\n")
                       + (crew.report or "")).strip() + "\n"
        crew._write("08_report.md", crew.report)
        crew.warnings.append(f"Trích dẫn bịa còn sót sau revise: {_bad}")
        crew._log("phan-bien", "Còn trích dẫn bịa sau revise — đã gắn banner đỏ",
                  ok=False, note=f"bịa: {_bad}")
    try:
        _score = int(((ctx.get("review") or {}).get("total")) or 0)
    except Exception:
        _score = 0
    ctx["review_score"] = _score
    apply_quality_gate(crew, _score)
    return ctx


def apply_quality_gate(crew, score: int) -> bool:
    """Ngưỡng xuất bản: reviewer chấm < ngưỡng thì gắn banner đầu báo cáo.

    Trả True nếu đã gắn banner. Không giấu báo cáo — chỉ bắt người đọc thấy điểm
    trước khi trích dẫn. Ngưỡng lấy theo thang reviewer (4 tiêu chí × 25).
    """
    if not score or score >= REVIEWER_PASS_SCORE:
        return False
    _p = crew.dir / "08_report.md"
    try:
        _body = _p.read_text(encoding="utf-8") if _p.exists() else ""
        if not _body or "CHƯA ĐẠT CHUẨN XUẤT BẢN" in _body:
            return False
        _p.write_text(
            f"> ⚠ **BÁO CÁO CHƯA ĐẠT CHUẨN XUẤT BẢN** (reviewer chấm "
            f"{score}/100, ngưỡng {REVIEWER_PASS_SCORE}). "
            f"Đọc mục Hạn chế trước khi trích dẫn.\n\n{_body}",
            encoding="utf-8")
        crew._log("phan-bien", "Báo cáo dưới ngưỡng xuất bản", ok=True,
                  note=f"reviewer {score}/100 < {REVIEWER_PASS_SCORE}")
        return True
    except Exception:
        return False
