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

MAX_REVISE = 2          # vòng sửa báo cáo tối đa — revise free model khó hội tụ
REVIEWER_PASS_SCORE = 70  # điểm reviewer < ngưỡng này mới đề nghị revise (tham khảo)

# Danh sách artifact hiện lên trang Crew, đúng thứ tự đọc của một báo cáo.
GRAPH_ARTIFACTS: list[tuple[str, str]] = [
    ("Roadmap nghiên cứu", "roadmap.json"),
    ("Ngữ cảnh từ chat", "00_chat_context.md"),
    ("Tài liệu rà soát", "02_literature.md"),
    ("Dữ liệu thực tế", "02b_data.md"),
    ("Kế hoạch thí nghiệm (đã qua critic)", "03_proposal.md"),
    ("Code thí nghiệm", "04_experiment.py"),
    ("Kết quả chạy", "05_results.json"),
    ("Phân tích", "06_analysis.md"),
    ("Kiểm chứng dẫn chứng", "evidence.json"),
    ("Tổng hợp tri thức", "synthesis.md"),
    ("Critic", "07_review.md"),
    ("Ý tưởng / giả thuyết", "ideas.md"),
    ("BÁO CÁO", "08_report.md"),
    ("Peer review", "peer_review.json"),
]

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
    try:
        raw = crew.ask("manager", "quan-ly", [
            {"role": "system", "content":
                "Bạn là research manager. Đọc câu hỏi nghiên cứu rồi lập ROADMAP.\n"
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
                '"không tải dữ liệu ngoài"]}\n' + C.JSON_RULES},
            {"role": "user", "content": user_content},
        ], want_tokens=2500)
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

def node_literature(crew, ctx: dict) -> dict:
    """Literature Agent: tra paper + rà soát, hướng theo roadmap."""
    crew.stage1_papers()
    focus = ((ctx.get("roadmap") or {}).get("literature_focus") or "")
    subs = (ctx.get("roadmap") or {}).get("subquestions") or []
    if subs:
        focus = (focus + "\nCâu hỏi con: " + " | ".join(str(s)[: 160] for s in subs[: 4])).strip()
    crew.stage2_literature(focus=focus)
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
    """Experiment Agent: viết code từ spec của roadmap, chạy, phân tích."""
    spec = spec_text(ctx.get("roadmap") or {})
    crew.stage4_code(plan_text=spec)
    crew.stage5_run()
    crew.stage6_analyse()
    return {"ran": bool((crew.results or {}).get("ran"))}


def node_evidence(crew, ctx: dict) -> dict:
    """Evidence Agent: mỗi khẳng định kiểm chứng được phải kèm quote nguyên văn.

    Không phải "chấm cảm tính": output là JSON từng cặp claim↔quote, và runner
    kiểm tra bằng code xem quote có thật sự nằm trong abstract đã tra không
    (`quote_found`). Không tìm được quote → `uncertain`, writer phải dè dặt.
    """
    crew._check_stop()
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


def node_synthesizer(crew, ctx: dict) -> dict:
    """Knowledge Synthesizer: ghép roadmap + rà soát + dữ liệu + evidence thành
    tri thức có cấu trúc: pattern, gap, câu hỏi mở xếp hạng."""
    crew._check_stop()
    ev = ctx.get("evidence") or {}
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
            f"[DỮ LIỆU]\n{(crew.data_text or '')[:4000]}\n\n"
            f"[KIỂM CHỨNG] {json.dumps({k: ev.get(k) for k in ('supported', 'uncertain')}, ensure_ascii=False)}"},
    ], want_tokens=5000)
    crew._write("synthesis.md", out)
    return {"synthesis": out[: 2000]}


def node_critic(crew, ctx: dict) -> dict:
    """Critic Agent: chấm spec bằng JSON điểm (tái dùng schema đã đo), sửa 1 vòng
    nếu REVISE; rồi phản biện toàn bộ như reviewer hội nghị."""
    crew._check_stop()
    spec = spec_text(ctx.get("roadmap") or {})
    rev = crew.ask("critic", "critic", [
        {"role": "system", "content":
            "Bạn là critic nghiêm khắc. Chấm KẾ HOẠCH NGHIÊN CỨU theo 4 tiêu chí "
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
            "Trả về JSON: {\"scores\":{\"specific\":n,\"falsifiable\":n,"
            "\"cost\":n,\"novel\":n},\"total\":n,\"verdict\":\"OK|REVISE|REJECT\","
            "\"must_fix\":[\"...\"],\"note\":\"1-2 câu\"}\n" + C.JSON_RULES},
        {"role": "user", "content":
            f"Câu hỏi: {crew.question}\n\nKế hoạch:\n{spec}\n\n"
            f"Tóm tắt tri thức:\n{(ctx.get('synthesis') or '')[:4000]}"},
    ], want_tokens=3200)
    data = C.extract_json(rev, {}) or {}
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
    out = crew.ask("idea", "y-tuong", [
        {"role": "system", "content":
            "Bạn đề xuất hướng nghiên cứu mới. Dựa vào khoảng trống đã tìm ra và "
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


def node_reviewer(crew, ctx: dict) -> dict:
    """Peer Reviewer: chấm như reviewer hội nghị, ra verdict máy-đọc-được."""
    crew._check_stop()
    rep = (crew.report or "")[: 20000]
    try:
        out = crew.ask("reviewer", "phan-bien", [
            {"role": "system", "content":
                "Bạn là reviewer hội nghị, khó tính nhưng công bằng. Đọc bản thảo và "
                "chấm 4 tiêu chí (0-25 mỗi tiêu chí): tính mới, phương pháp, trình "
                "bày/trích dẫn, trung thực số liệu.\n"
                "TRẢ VỀ JSON: {\"scores\":{\"novelty\":n,\"method\":n,\"clarity\":n,"
                "\"honesty\":n},\"total\":n,\"verdict\":\"Accept|Revise\","
                "\"must_fix\":[\"yêu cầu sửa cụ thể, tối đa 5\"],"
                "\"note\":\"nhận xét 2-3 câu\"}\n"
                "Chấm chặt: báo cáo không số liệu thật thì honesty ≤ 10; trích dẫn "
                "không khớp paper thì clarity ≤ 12. " + C.JSON_RULES},
            {"role": "user", "content":
                f"Câu hỏi: {crew.question}\n\nBẢN THẢO:\n{rep}"},
        ], want_tokens=2000)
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
    Node("synthesizer", "tong-hop-cao", "Knowledge Synthesizer",
         ["manager", "literature", "data", "evidence"], node_synthesizer),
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


def run_graph(crew, max_revise: int = MAX_REVISE) -> dict:
    """Chạy toàn bộ DAG. Trả ctx (gồm verdict + số vòng revise)."""
    t0 = time.time()
    ctx: dict = {"question": crew.question}
    crew._write("00_question.md", f"# {crew.question}\n\n_(lần chạy {crew.ts})_\n")
    if (crew.chat_context or "").strip():
        crew._write("00_chat_context.md",
                    "# Ngữ cảnh từ trang chat AI\n\n"
                    "(hội thoại + mục đã chọn lúc bấm nút → Crew; chỉ dùng để hiểu "
                    "người dùng, không phải nguồn trích dẫn)\n\n" + crew.chat_context.strip())
        ctx["has_chat_context"] = True
    for li, layer in enumerate(_layers(NODES)):
        crew._check_stop()
        crew._log("tang", f"Tầng {li + 1}/{len(_layers(NODES))}: "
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
        ctx.update(node_writer(crew, ctx))
        ctx.update(node_reviewer(crew, ctx))
        verdict = ctx.get("verdict") or "Accept"
    ctx["revise_rounds"] = rounds
    ctx["verdict"] = verdict
    ctx["graph_seconds"] = round(time.time() - t0, 1)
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
