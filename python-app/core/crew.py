"""Crew nghiên cứu: tìm paper → tổng hợp → đề xuất experiment → viết/chạy code
→ phân tích → critic → báo cáo.

Nguyên tắc thiết kế (rút từ các bài đã tra):

1. **Mỗi request đi qua `budget.Budget`** → không bao giờ vượt 20 RPM / 1000
   request/ngày, và luôn còn phần dành cho chat.
2. **Tra paper không tốn quota** — arXiv/Semantic Scholar/OpenAlex/HF là HTTP
   thường, không phải request suy luận. Chặng 1 vì thế gần như miễn phí, nên ta
   tra *rộng* (nhiều nguồn, nhiều biến thể truy vấn) rồi mới để LLM lọc.
3. **Tách "sinh" khỏi "kiểm chứng"**: planner chỉ viết kế hoạch, critic chấm
   điểm kế hoạch trước khi coder được phép viết code.
4. **Mọi khẳng định về paper phải kèm trích dẫn** nguyên văn lấy từ abstract
   (VeriCite) — không để model tự nhớ nội dung.
5. **Chạy code là việc rủi ro duy nhất** → mặc định TẮT (`allow_run=False`).
   Chạy trong subprocess cô lập `-I`, timeout cứng, chỉ ghi được vào thư mục run.
   Đây KHÔNG phải sandbox thật (không chặn được network/file hệ thống) — nên mặc
   định không bật, và bật thì phải hiểu rõ giới hạn.
6. **Mọi lần gọi đều ghi log** vào `run.json` (model, vai trò, chặng, token, giây,
   lỗi) → sau một lần chạy biết ngay request nào ăn nhiều ngân sách.

Cấu trúc một lần chạy (thư mục `crew/run-YYYYmmdd-HHMMSS/`):
    00_question.md   03_proposal.md   05_results.json   run.json
    01_papers.json   04_experiment.py  06_report.md
    02_literature.md
"""
from __future__ import annotations

import json
import re
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from . import budget as B
from . import crew_tools as T
from . import sandbox as SB
from . import services, storage
from .config import data_dir

STAGES = ["tim-paper", "tong-hop", "de-xuat", "code", "chay", "phan-tich", "critic", "bao-cao"]
STAGE_LABEL = {
    "tim-paper": "Tìm paper", "tong-hop": "Tổng hợp phương pháp", "de-xuat": "Đề xuất thí nghiệm",
    "code": "Viết code", "chay": "Chạy thí nghiệm", "phan-tich": "Phân tích kết quả",
    "critic": "Critic chấm", "bao-cao": "Viết báo cáo",
}
JSON_RULES = (
    "CHỈ trả về JSON hợp lệ, không thêm chữ nào trước/sau, không bọc trong ```.\n"
    "Dùng đúng khóa được yêu cầu. Nếu không chắc, trả mảng rỗng thay vì bịa."
)

# Cấu trúc báo cáo — ĐỊNH NGHĨA MỘT LẦN DUY NHẤT. Prompt của writer dựng khung
# mục từ đây, harden_report khớp mục cũng từ đây. Trước đây tên mục nằm rải rác
# ở 2 chỗ (prompt ghi "## 4. Kết quả" trong khi template đã là "## 5") nên quy
# tắc cứng không khớp — model cứ thế viết số bịa vào chỗ không ai kiểm.
# Mỗi mục: key (ổn định cho code) + title (hiện trong báo cáo) + match (chuỗi
# con để tìm heading, phải là chuỗi con của title.lower()) + desc (mô tả cho prompt).
REPORT_SECTIONS = [
    {"key": "tom_tat", "title": "Tóm tắt", "match": "tóm tắt",
     "desc": "abstract: câu hỏi, phương pháp, phát hiện chính, giới hạn"},
    {"key": "gioi_thieu", "title": "1. Giới thiệu", "match": "giới thiệu",
     "desc": "bối cảnh, câu hỏi nghiên cứu, đóng góp của báo cáo này"},
    {"key": "tai_lieu", "title": "2. Tài liệu liên quan", "match": "tài liệu liên quan",
     "desc": "tổng hợp có cấu trúc, kèm [n]"},
    {"key": "phuong_phap", "title": "3. Phương pháp", "match": "phương pháp",
     "desc": "thiết kế thí nghiệm, baseline, metric, dữ liệu"},
    {"key": "thi_nghiem", "title": "4. Thí nghiệm", "match": "thí nghiệm",
     "desc": "môi trường chạy, backend, thời gian"},
    {"key": "ket_qua", "title": "5. Kết quả", "match": "kết quả",
     "desc": None},   # thân mục do harden/quy tắc cứng quyết định, không mô tả tự do
    {"key": "thao_luan", "title": "6. Thảo luận", "match": "thảo luận",
     "desc": "kết quả nói gì, có/không ủng hộ giả thuyết, vì sao"},
    {"key": "han_che", "title": "7. Hạn chế", "match": "hạn chế",
     "desc": "liệt kê trung thực mọi điểm yếu"},
    {"key": "ket_luan", "title": "8. Kết luận và hướng tiếp theo", "match": "kết luận",
     "desc": None},
    {"key": "tham_khao", "title": "Tài liệu tham khảo", "match": "tài liệu tham khảo",
     "desc": None},
]


def _sec(key: str) -> dict:
    return next(s for s in REPORT_SECTIONS if s["key"] == key)


def report_structure_text() -> str:
    """Khung mục cho prompt writer, dựng từ REPORT_SECTIONS (không viết tay)."""
    lines = ["# <tiêu đề>"]
    for s in REPORT_SECTIONS:
        if s["desc"]:
            lines.append(f"## {s['title']} ({s['desc']})")
        else:
            lines.append(f"## {s['title']}")
    return "\n".join(lines)


class CrewStopped(RuntimeError):
    """Người dùng bấm Dừng."""


class CrewError(RuntimeError):
    """Lỗi không hồi phục được (hết quota, hết model, script hỏng nặng)."""


# ============================== tiện ích ==============================

def _scan_balanced(text: str, start: int) -> str | None:
    """Cắt khối JSON từ vị trí mở ngoặc tới dấu đóng cân bằng, tôn trọng chuỗi
    (dấu ngoặc trong "..." không tính). Trả None nếu không đóng được."""
    pairs = {"{": "}", "[": "]"}
    closer = pairs.get(text[start:start + 1])
    if not closer:
        return None
    stack = [closer]
    in_str, esc = False, False
    for i in range(start + 1, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in pairs:
            stack.append(pairs[c])
        elif c in "}]":
            if not stack or stack.pop() != c:
                return None
            if not stack:
                return text[start:i + 1]
    return None


def extract_json(text: str, default=None):
    """Lấy JSON từ câu trả lời model (hay bọc trong ``` hoặc kèm lời dẫn).

    Model free hay trả về ```` ```json ... ``` ````, "Dưới đây là kết quả:", và
    cả JSON thừa một dấu `}` ở cuối — gặp thật ở node manager (output nhìn hoàn
    hảo nhưng `json.loads` báo "Extra data" ở ký tự cuối). Không có hàm này thì
    crew chết ở bước đầu tiên.
    """
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s).strip()
    try:
        return json.loads(s)
    except Exception:
        pass
    # quét từng vị trí mở ngoặc theo thứ tự, lấy khối cân bằng đầu tiên parse được
    for m in re.finditer(r"[{[]", s):
        chunk = _scan_balanced(s, m.start())
        if not chunk:
            continue
        try:
            return json.loads(chunk)
        except Exception:
            continue
    return default


# ---- rút truy vấn tra paper từ câu hỏi ----
# Gửi nguyên văn câu hỏi cho arXiv là sai: fetch_arxiv bọc nó vào `all:(...)`, nên
# các từ chức như "the", "from", "and" cũng đi vào truy vấn → kết quả nhiễu. Lượt
# chạy thật với câu "Research the evolution from GPT-1 to GPT-5 and open-source
# LLMs" đã cho 14 ứng viên rồi lọc còn 2, trong đó 1 bài về y tế hoàn toàn lạc đề.
_STOPWORDS = {
    # tiếng Anh — chức năng
    "the", "and", "for", "with", "that", "this", "from", "into", "are", "was",
    "were", "have", "has", "had", "not", "but", "you", "your", "its", "their",
    "which", "what", "when", "where", "how", "why", "can", "will", "would",
    "should", "could", "than", "then", "they", "them", "our", "out", "about",
    "over", "under", "between", "each", "more", "most", "any", "all", "some",
    "very", "much", "many", "such", "only", "also", "does", "did", "to",
    # tiếng Anh — từ báo "đây là việc gì" (không phải từ khoá chủ đề)
    "research", "study", "studies", "investigate", "analysis", "analyze",
    "explore", "overview", "paper", "papers", "literature", "review", "work",
    # tiếng Việt
    "của", "và", "có", "là", "cho", "với", "các", "những", "một", "này",
    "đó", "được", "về", "như", "khi", "nếu", "từ", "trong", "ra", "thì", "mà",
    "nên", "tại", "theo", "để", "nào", "bao", "nhiêu", "so", "nghiên", "cứu",
    "tổng", "hợp", "phân", "tích", "đánh", "giá", "thử", "làm", "thực",
}
# \w là Unicode-aware nên giữ được từ khoá tiếng Việt có dấu ("hiệu quả", "mất cân
# bằng"). Regex ASCII-only sẽ âm thầm vứt hết chúng — hỏng đúng ngôn ngữ app này.
_KEEP_NGRAM = re.compile(r"^[\w][\w.+#-]*$", re.UNICODE)
_POSSESSIVE = re.compile(r"'s$")


def keyword_query(question: str, limit: int = 7) -> str:
    """Rút từ khoá tra được từ câu hỏi tự nhiên.

    Giữ nguyên thứ tự câu, bỏ từ chức và từ báo, giữ từ khoá kỹ thuật (gpt-5, llm,
    rag, reranker, bge-m3) và số. Xuất hiện đúng câu hỏi:
    "Research the evolution from GPT-1 to GPT-5 and open-source LLMs."
      → "evolution GPT-1 GPT-5 open-source LLMs"
    (trước đây gửi nguyên văn → arXiv match rác, 14 ứng viên chỉ còn 1 bài dùng).

    Câu hỏi song ngữ ("Nghiên cứu sự phát triển từ GPT-1 … Research the evolution
    from GPT-1 to GPT-5") thì từ khoá tiếng Việt sẽ chiếm hết suất đầu và đẩy mấy
    từ tiếng Anh quan trọng ra ngoài — mà arXiv/S2 lập chỉ mục tiếng Anh. Nên ưu tiên
    từ có chữ latin hoặc chữ số, rồi mới ghép lại theo đúng thứ tự câu.
    """
    q = " ".join(str(question or "").split())
    q = re.sub(r"[?!.,;:\"'()\[\]]+", " ", q)
    picked: list[tuple[int, int, str]] = []      # (điểm, vị trí, từ)
    seen: set[str] = set()
    for pos, w in enumerate(q.split()):
        lw = w.lower().strip()
        if not lw:
            continue
        # bỏ dạng sở hữu ("models'" -> "models") nhưng KHÔNG bỏ số nhiều
        lw = _POSSESSIVE.sub("", lw)
        if lw in _STOPWORDS or len(lw) < 2 or lw in seen:
            continue
        if not _KEEP_NGRAM.match(lw):
            continue
        seen.add(lw)
        # "thuần latin hoặc có số" mới được ưu tiên. Phải kiểm cả chữ CÓ DẤU, nếu
        # không "phát" cũng bị coi là kỹ thuật vì p/h/t đều là ASCII.
        pure_latin = all((not c.isalpha()) or c.isascii() for c in lw)
        tech = 2 if (pure_latin or any(c.isdigit() for c in lw)) else 1
        out_word = w if w.isupper() and len(w) > 1 else lw      # giữ acronym nguyên vẹn
        picked.append((-tech, pos, out_word))
    picked.sort()                                              # ưu tiên từ kỹ thuật
    chosen = picked[:limit]
    chosen.sort(key=lambda t: t[1])                             # ghép lại theo thứ tự câu
    return " ".join(w for _, _, w in chosen)


def search_queries(question: str) -> list[str]:
    """2 truy vấn: từ khoá thuần, và từ khoá + góc nhìn tổng quan.

    Không cắt bớt từ khoá giữa chừng: với tiếng Việt thứ tự từ mang nghĩa
    ("tiếng Việt" ≠ "Việt tiếng"), cắt sẽ ra cụm vô nghĩa.
    """
    kw = keyword_query(question)
    if not kw:
        return [str(question or "").strip()[:200]]
    return [kw, f"{kw} survey review"]


def norm_keep(pick) -> list[dict]:
    """Chuẩn hoá "danh sách paper cần giữ" từ nhiều kiểu model hay trả về.

    Thực tế đã gặp đủ: {"keep":[{...}]}, [{...}], {"keep":["arxiv-1","arxiv-2"]},
    {"papers":[...]}. Không chuẩn hoá thì một câu trả lời lệch kiểu làm hỏng cả
    lượt crew.
    """
    items: list = []
    if isinstance(pick, dict):
        for k in ("keep", "papers", "kept", "selected", "results", "scored"):
            v = pick.get(k)
            if isinstance(v, list):
                items = v
                break
    elif isinstance(pick, list):
        items = pick
    out: list[dict] = []
    for it in items:
        if isinstance(it, str):
            out.append({"id": it})
        elif isinstance(it, dict):
            out.append(it)
    return out


MIN_KEEP = 3          # sàn: luôn giữ ít nhất bấy nhiêu bài (trừ khi không có ứng viên)
KEEP_SCORE = 3        # ngưỡng điểm liên quan (0-5) để giữ


def _score_of(item: dict) -> int:
    """Điểm liên quan của 1 mục. Mục không có điểm (kiểu trả về cũ) được 4 —
    tương đương "được chọn rõ ràng", để tương thích ngược."""
    try:
        return max(0, min(5, int(item.get("score", 4))))
    except Exception:
        return 4


def scored_keep(pick, max_papers: int, min_keep: int = MIN_KEEP) -> tuple[list[dict], list[dict]]:
    """Chia output lọc thành (giữ, loại-bỏ-theo-điểm).

    - Giữ mọi mục điểm >= KEEP_SCORE (tối đa max_papers), sắp theo điểm giảm dần.
    - Nếu thiếu so với sàn min_keep thì lấy thêm mục điểm cao nhất cho đủ sàn
      (kể cả < KEEP_SCORE), đánh dấu để người đọc biết đây là bài yếu.
    - Không bao giờ vượt max_papers; sàn cũng bị chặn bởi max_papers.
    Trả về (kept, dropped) — mỗi mục giữ nguyên dict gốc kèm thêm key "score".
    """
    items = norm_keep(pick)
    for it in items:
        it["score"] = _score_of(it)
    items.sort(key=lambda t: -t["score"])
    floor = max(0, min(int(min_keep), int(max_papers)))
    kept = [it for it in items if it["score"] >= KEEP_SCORE][:max_papers]
    have = {id(x) for x in kept}
    for it in items:
        if len(kept) >= floor or len(kept) >= max_papers:
            break
        if id(it) not in have:
            it["below_bar"] = True
            kept.append(it)
            have.add(id(it))
    dropped = [it for it in items if id(it) not in have]
    return kept, dropped


def slug(text: str) -> str:
    t = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")
    return (t[:40] or "run")


def _as_year(iso) -> int:
    m = re.search(r"(20\d{2})", str(iso or ""))
    return int(m.group(1)) if m else 0


# ===================== chặn bịa số liệu / trích dẫn =====================
# Model free rất sẵn sàng "bịa" kết quả: báo cáo đầu tiên của lượt chạy thật đã
# ra bảng nDCG@10 68,1 → 72,3 kèm "p<0,01" trong khi thí nghiệm CHƯA CHẠY, và vẽ
# ra [1] "Smith, J. — LLaMA as Reranker, arXiv:2310.12345" không tồn tại. Không thể
# chỉ dựa vào mệnh lệnh trong prompt, nên hai chỗ này được làm lại bằng code.


def section_bounds(lines: list[str], keyword: str) -> tuple[int, int] | None:
    """(bắt đầu, kết thúc) của mục `## ...keyword...` trong danh sách dòng."""
    start = None
    for i, ln in enumerate(lines):
        if ln.startswith("## "):
            if start is not None:
                return (start, i)
            if keyword in ln.lower():
                start = i
    return (start, len(lines)) if start is not None else None


def replace_section(text: str, keyword: str, new_body: str) -> tuple[str, bool]:
    """Thay phần thân của mục `## ...keyword...`. Trả (text, có thay hay không)."""
    lines = text.splitlines()
    b = section_bounds(lines, keyword)
    if not b:
        return text, False
    s, e = b
    out = lines[:s] + [lines[s], ""] + (new_body.splitlines() if new_body else []) + [""] + lines[e:]
    return "\n".join(out).strip() + "\n", True


def replace_subsection(text: str, keyword: str, new_body: str) -> tuple[str, bool]:
    """Như replace_section nhưng cho mục con `### ...keyword...`.

    Cần riêng vì matcher `## ` bỏ sót `###`: model hay giấu bảng số bịa trong
    "### 4.2. Quá trình thực thi và Kết quả" nằm dưới "## 4. Thí nghiệm".
    Thay TẤT CẢ mục con khớp (thường chỉ 1).
    """
    lines = text.splitlines()
    out: list[str] = []
    i, n, changed = 0, len(lines), False
    while i < n:
        ln = lines[i]
        if ln.startswith("### ") and keyword in ln.lower():
            changed = True
            out.append(ln)
            out.append("")
            out.extend(new_body.splitlines() if new_body else [])
            i += 1
            while i < n and not lines[i].startswith("### ") \
                    and not lines[i].startswith("## "):
                i += 1
            continue
        out.append(ln)
        i += 1
    if not changed:
        return text, False
    return "\n".join(out).strip() + "\n", True


def _stub_conclusion_body(body_lines: list[str]) -> list[str]:
    """Thân mục Kết luận khi không có số liệu: thay toàn bộ bằng stub, TRỪ phần
    "hướng tiếp theo" (danh sách việc tiếp theo là nội dung hợp lệ, giữ lại)."""
    start = None
    for i, ln in enumerate(body_lines):
        if "hướng tiếp theo" in ln.lower():
            start = i
            break
    stub = ["**Chưa có số liệu nên chưa thể kết luận.**"]
    if start is None:
        return stub
    return stub + [""] + body_lines[start:]


def harden_report(report: str, results: dict, papers: list[dict], question: str = "") -> tuple[str, list[str]]:
    """Đảm bảo báo cáo không chứa số liệu bịa và không chứa trích dẫn bịa.

    - Thí nghiệm chưa chạy → thay cả **Tóm tắt điều hành** lẫn mục **Kết quả**, vì
      model hay đặt con số bịa ngay ở tóm tắt ("nDCG@10 68,1 → 72,3, p<0,01"), chỉ
      xoá mục Kết quả là không đủ. Thay bằng tóm tắt trung thực do code sinh.
    - Đã chạy thật → mục Kết quả lấy nguyên số đo trong `results`, không để
      model tự viết lại.
    - Mục Tài liệu tham khảo → thay bằng đúng danh sách paper đã tra về.
    Trả về (báo cáo đã sửa, danh sách cảnh báo để hiện lên UI).
    """
    warns: list[str] = []
    r = results or {}
    ran = bool(r.get("ran"))
    metrics = r.get("metrics") or {}
    # "Có số liệu thật" nghĩa là metric đọc được, KHÔNG tính dòng ERROR do code
    # tự in khi crash (gặp thật: metrics={"ERROR": "No module named 'matplotlib'"}
    # nhưng báo cáo vẫn viết cả bảng SFT 45% / PPO 71% như thể đo được).
    has_numbers = bool(ran) and bool(metrics) and not (
        len(metrics) == 1 and "ERROR" in metrics)
    if not has_numbers:
        real = ([f"- Câu hỏi: {question}" if question else ""]
                + [f"- Đã rà soát {len(papers)} tài liệu và đề xuất kế hoạch thí nghiệm "
                   f"(xem mục 3)."] if papers else
                ["- Chưa rà soát được tài liệu nào."])
        real += ["- **Thí nghiệm CHƯA CÓ SỐ LIỆU → chưa có kết quả nào.** Mọi câu hỏi "
                 "định lượng chỉ trả lời được sau khi chạy thí nghiệm thành công "
                 "rồi chạy lại.",
                 "- Các nhận định còn lại chỉ là tổng hợp từ tài liệu đã tra, **chưa được "
                 "kiểm chứng bằng thực nghiệm**."]
        report, done = replace_section(report, _sec("tom_tat")["match"], "\n".join(real))
        if done:
            warns.append("Tóm tắt đã thay lại (bỏ số liệu chưa có nguồn).")
        no_run = ("**Chưa có số liệu thí nghiệm** — mục này bị bỏ trống có chủ đích: "
                  "số liệu chỉ được ghi khi thí nghiệm thật sự chạy và in ra kết quả.")
        report, done = replace_section(report, _sec("ket_qua")["match"], no_run)
        if done:
            warns.append("Đã xoá mục “Kết quả” vì chưa có số liệu (số liệu bịa).")
        # Model hay giấu số bịa trong mục con "### 4.2 ... Kết quả" (nằm dưới ##
        # Thí nghiệm nên matcher ## bỏ sót) — gặp thật trong lượt chạy WSL.
        report, done = replace_subsection(report, _sec("ket_qua")["match"], no_run)
        if done:
            warns.append("Đã xoá mục con “Kết quả” nằm trong mục khác (số liệu bịa).")
        # Không số liệu thì không thể có thảo luận/kết luận về phát hiện — thay cả
        # hai, vì model đã viết "các kết quả thực tế đã khẳng định hai giả thuyết"
        # trong khi stdout chỉ có một dòng ERROR.
        stub_discuss = ("**Chưa có số liệu nên chưa thể thảo luận phát hiện.** "
                        "Mục này sẽ được viết lại sau khi thí nghiệm chạy thành công.")
        report, done = replace_section(report, _sec("thao_luan")["match"], stub_discuss)
        if done:
            warns.append("Đã thay mục “Thảo luận” (bàn về số liệu không tồn tại).")
        lines = report.splitlines()
        b = section_bounds(lines, "kết luận")
        if b:
            s, e = b
            new_body = _stub_conclusion_body(lines[s + 1:e])
            report = ("\n".join(lines[:s] + [lines[s], ""] + new_body + [""] + lines[e:])
                      .strip() + "\n")
            warns.append("Đã thay mục “Kết luận” (giữ phần hướng tiếp theo).")
        report = ("\n".join([
            "> ⚠ **BÁO CÁO CHƯA CÓ SỐ LIỆU THỰC NGHIỆM.** Thí nghiệm chưa chạy "
            "thành công, nên không có kết luận định lượng nào. Các phần còn lại là "
            "tổng hợp tài liệu.",
            "", report])).strip() + "\n"
    else:
        m = r.get("metrics") or {}
        body = ["Số liệu đo được (đọc từ stdout của lần chạy):", ""]
        body += ([f"- `{k}`: {v}" for k, v in list(m.items())[:12]]
                 or ["- (không đọc được metric)"])
        if r.get("result_json"):
            body += ["", "```json", json.dumps(r["result_json"], ensure_ascii=False)[:1200], "```"]
        report, done = replace_section(report, _sec("ket_qua")["match"], "\n".join(body))
        if done:
            warns.append("Mục “Kết quả” đã thay bằng số liệu đọc thật từ lần chạy.")
    refs = []
    for i, p in enumerate(papers or [], 1):
        au = ", ".join(a for a in (p.get("authors") or [])[:3] if a)
        bits = [b for b in ((p.get("venue") or p.get("source") or "").strip(),
                            (p.get("published") or "")[:4]) if b]
        refs.append(f"[{i}] {p.get('title','').strip()}."
                    + (f" {au}." if au else "")
                    + (f" {', '.join(bits)}." if bits else "")
                    + (f" {p.get('url','')}" if p.get("url") else ""))
    if refs:
        report, done = replace_section(report, _sec("tham_khao")["match"], "\n".join(refs))
        if done:
            warns.append("Mục “Tài liệu tham khảo” đã thay bằng đúng paper đã tra về.")
    else:
        report, done = replace_section(
            report, "tài liệu tham khảo",
            "_Chưa tra được paper nào, không có tài liệu tham khảo để dẫn._")
        if done:
            warns.append("Đã xoá danh mục tham khảo vì không có paper thật nào.")
    return report, warns


# ============================== lớp Crew ==============================

@dataclass
class Step:
    stage: str
    title: str
    ok: bool = False
    note: str = ""
    seconds: float = 0.0
    model: str = ""
    calls: int = 0
    tokens: int = 0


class Crew:
    """Chạy 1 nghiên cứu. Gọi `run()` trong QThread; xem tiến độ qua `log`."""

    def __init__(self, question: str, api_key: str, out_dir: Path | None = None,
                 allow_run: bool = False, timeout_s: int = 120, should_stop=None,
                 max_papers: int = 8, log=None, power: bool = False,
                 power_cap: int = 32768, power_step_timeout: int = 900,
                 chat_context: str = "", seed_papers: list | None = None):
        self.question = (question or "").strip()
        self.api_key = api_key
        self.allow_run = allow_run
        self.timeout_s = int(timeout_s)
        self.should_stop = should_stop or (lambda: False)
        self.max_papers = max(1, min(int(max_papers), 20))
        # --- ngữ cảnh từ trang chat AI: hội thoại + mục đã chọn ---
        # Không phải nguồn trích dẫn (writer được dặn rõ), chỉ giúp Manager chia
        # câu hỏi con sát với thứ người dùng đang bàn, và giữ paper đã chọn.
        self.chat_context = (chat_context or "")[: 6000]
        self.seed_papers = [p for p in (seed_papers or []) if isinstance(p, dict)]
        # --- chế độ hết sức: suy nghĩ mạnh nhất + ngân sách cực lớn ---
        # Trên model :free thì TOKEN KHÔNG TỐN GÌ, chỉ có số request bị chặn, nên
        # thí nghiệm này gần như miễn phí. Ràng buộc thật sự là THỜI GIAN: 524k
        # token ở tốc độ ~40 token/s là vài tiếng. Nên có trần theo thời gian.
        self.power = bool(power)
        self.power_cap = int(power_cap)
        self.power_step_timeout = int(power_step_timeout)
        self.ts = time.strftime("%Y%m%d-%H%M%S")
        self.dir = Path(out_dir) if out_dir else (data_dir() / "crew" / f"run-{self.ts}")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.run_id = f"run-{self.ts}"
        self.log_fn = log or (lambda step: None)
        self.steps: list[Step] = []
        self.calls = 0
        self.tokens = 0
        self.reasoning_tokens = 0      # chỉ đo được ở chế độ hết sức
        self.models_used: dict[str, int] = {}
        self.papers: list[dict] = []
        self.literature = ""
        self.proposal = ""
        self.code = ""
        self.results: dict = {}
        self.analysis = ""
        self.review = ""
        self.report = ""
        self.error = ""
        self.ideas = ""                 # node idea (crew_graph) ghi vào đây
        self.data_text = ""             # node data: tổng hợp dữ liệu thực tế
        self.evidence = ""              # node evidence: tóm tắt kiểm chứng
        self.reviewer_feedback = ""     # vòng revise: yêu cầu sửa của reviewer
        self.warnings: list[str] = []       # cảnh báo chất lượng (tài liệu mỏng…)
        self.token_mem = B.TokenMemory()   # nhớ ngân sách token mỗi model/vai trò
        self._lock = threading.RLock()     # graph chạy node song song → khoá state

    # ---------- tiện ích nội bộ ----------
    def _log(self, stage: str, title: str, **kw):
        s = Step(stage=stage, title=title, **kw)
        with self._lock:
            self.steps.append(s)
        try:
            self.log_fn(s)
        except Exception:
            pass
        return s

    def _check_stop(self):
        if self.should_stop():
            raise CrewStopped("Người dùng đã dừng.")

    def _write(self, name: str, text: str) -> Path:
        p = self.dir / name
        p.write_text(text or "", encoding="utf-8")
        return p

    def ask(self, role: str, stage: str, messages: list[dict], want_tokens: int = 3000,
            max_try: int = 4) -> str:
        """Gọi 1 vai trò: chờ quota → thử lần lượt các model → trả text.

        Bốn kiểu lỗi, xử lý khác nhau:
        - **Bị cắt** (`finish_reason=length`): thử lại 1 lần với ngân sách token
          lớn hơn 1,8 lần. Việc bị cắt phụ thuộc nội dung từng lượt nên không thể
          chọn một con số cố định cho mọi câu hỏi; thử lại thì hết, và chỉ mất
          1 request (model free không tính tiền theo token).
        - **429 của provider** (model quá tải): thử LẠI CHÍNH model đó sau vài
          giây tối đa 2 lần. Chuyển model ngay thì lúc đó cả pool đều quá tải và
          crew chết oa. Chỉ khoá model khi đã thử hết số lần.
        - **403/404/400** (model không dùng được với tài khoản này): bỏ qua model
          đó ngay, không lãng phí thêm request.
        - **Content rỗng**: `chat_complete` tự thử lại không reasoning; vẫn rỗng
          thì chuyển model.
        """
        models = B.ROLE_MODELS.get(role) or list(B.FREE_MODELS)
        effort = "high" if self.power else B.ROLE_EFFORT.get(role, "none")
        # Ở chế độ hết sức, trả cả reasoning về để ĐO được model suy nghĩ bao nhiêu
        # (nội dung trả về vẫn chỉ lấy `content` — reasoning không lọt vào báo cáo).
        exclude_rs = not self.power
        http_timeout = (20, self.power_step_timeout) if self.power else (20, 300)
        skip: set[str] = set()
        last_err = ""
        cut_retried = False
        # Ngân sách trả lời = ngưỡng của vai trò + độ lớn prompt + nhớ từ lượt trước
        base_need = want_tokens
        prompt_est = B.estimate_prompt_tokens(messages)
        mem = self.token_mem
        for attempt in range(max_try):
            self._check_stop()
            cand = B.BUDGET._usable_models(role, skip) or \
                [m for m in models if m not in skip] or models[:1]
            model = cand[0]
            if self.power:
                cap = (B.FREE_MODELS.get(model).max_out if model in B.FREE_MODELS else 32768)
                need = max(int(base_need + prompt_est), min(self.power_cap, cap - 512))
            else:
                need = max(base_need + prompt_est, mem.hint(model, role))
            need = B.fit_output(model, need)
            # ---- chặn quota (hết thì ném ra ngoài, không thử model khác) ----
            B.BUDGET.wait_slot("crew", model, stage, role)
            with self._lock:
                self.calls += 1
                self.models_used[model] = self.models_used.get(model, 0) + 1
            t0 = time.time()
            for hop in range(3):            # hop 0,1: thử lại khi 429 provider
                self._check_stop()
                stats: dict = {}
                try:
                    out = services.chat_complete(
                        B.fit_context(messages, model), self.api_key, model,
                        max_tokens=need, should_stop=self.should_stop,
                        stats=stats, effort=effort,
                        exclude_reasoning=exclude_rs, timeout=http_timeout)
                    u = stats.get("usage") or {}
                    tok = int(u.get("prompt", 0)) + int(u.get("total", 0))
                    with self._lock:
                        self.tokens += tok
                        if int(u.get("reasoning", 0)):
                            self.reasoning_tokens += int(u.get("reasoning", 0))
                    rs_tok = int(u.get("reasoning", 0))
                    B.BUDGET.record(model, True, int(u.get("prompt", 0)),
                                    int(u.get("total", 0)), stage)
                    if not self._ok_text(out):
                        last_err = "model trả về rỗng"
                        break
                    # nhớ số token thực tế để lượt sau khỏi phải thử lại vì bị cắt
                    mem.remember(model, role, int(u.get("total", 0)))
                    # bị cắt vì hết max_tokens → nới ngân sách rồi thử lại 1 lần
                    if stats.get("finish") == "length" and not cut_retried and \
                            need < 20000:
                        cut_retried = True
                        need = B.fit_output(model, int(need * 1.8))
                        B.BUDGET.record(model, False, stage=stage, err="cut")
                        self._log(stage, f"{B.ROLE_LABEL.get(role, role)} — bị cắt, thử lại",
                                  ok=False, model=model, calls=1,
                                  seconds=round(time.time() - t0, 1),
                                  note=f"nới lên {need} token")
                        continue
                    cut = " · ⚠ bị cắt (hết max_tokens)" if stats.get("finish") == "length" else ""
                    if rs_tok:
                        cut += f" · suy nghĩ {rs_tok:,}tok"
                    self._log(stage, B.ROLE_LABEL.get(role, role), ok=True,
                              model=model, calls=1, tokens=tok,
                              seconds=round(time.time() - t0, 1),
                              note=f"{tok:,} token · {time.time() - t0:.1f}s{cut}")
                    return out
                except CrewStopped:
                    raise
                except B.BudgetExhausted:
                    raise
                except RuntimeError as e:
                    last_err = str(e)
                    busy = "429" in last_err or "tạm hết quota" in last_err
                    # Model chỉ suy nghĩ, không trả lời → đã tốn thời gian lẫn
                    # request mà không có gì. Khoá nó NGAY (kể cả ở nhánh dưới),
                    # nếu không lượt sau lại chọn lại đúng model đó.
                    talkative = "chỉ suy nghĩ" in last_err
                    if talkative:
                        B.BUDGET.note_model_failure(model, 300.0)
                    if busy and hop < 2:
                        B.BUDGET.record(model, False, stage=stage, err="busy")
                        self._log(stage, f"{B.ROLE_LABEL.get(role, role)} — chờ model",
                                  ok=False, model=model, calls=1,
                                  seconds=round(time.time() - t0, 1),
                                  note="429 provider, thử lại")
                        self._nap(5.0 * (hop + 1))
                        continue
                    B.BUDGET.record(model, False, stage=stage, err=last_err)
                    skip.add(model)
                    if not talkative:
                        B.BUDGET.note_model_failure(model, 60.0)
                    self._log(stage, f"{B.ROLE_LABEL.get(role, role)} — thử model khác",
                              ok=False, model=model, calls=1,
                              seconds=round(time.time() - t0, 1), note=last_err[:160])
                    break
        raise CrewError(f"Vai trò '{role}' thất bại sau {max_try} model: {last_err}")

    def _nap(self, seconds: float):
        """Chờ có thể dừng giữa chừng (thay cho time.sleep thuần)."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.should_stop():
                raise CrewStopped("Người dùng đã dừng.")
            time.sleep(0.2)

    @staticmethod
    def _ok_text(t: str) -> bool:
        return bool((t or "").strip())

    # ======================= CHẶNG 1: tìm paper (cả 4 nguồn) =======================
    # Không tốn quota suy luận: chỉ gọi API tra paper.
    def stage1_papers(self) -> list[dict]:
        self._check_stop()
        t0 = time.time()
        queries = search_queries(self.question)
        lists: list[list[dict]] = []
        errors: list[str] = []
        seen_q = set()
        for qq in queries:
            if qq in seen_q:
                continue
            seen_q.add(qq)
            ps, errs = T.tool_search_papers(qq, per_source=6)
            lists.append(ps)
            errors += errs
        cand = T.merge_papers(lists)[:self.max_papers * 2]
        # Paper người dùng đã chọn ở trang chat/AI đi thẳng vào pool ứng viên
        # (đứng đầu để ưu tiên khi trùng) rồi vẫn qua bước lọc chấm điểm như
        # thường — không có đặc quyền qua mặt filter.
        if self.seed_papers:
            cand = T.merge_papers([self.seed_papers, cand])[:self.max_papers * 2]
        # Lưu cả pool thô (kèm nguồn gốc) để chẩn đoán nguồn nào đóng góp gì —
        # lượt chạy thật cho thấy có khi cả 4 nguồn đều trả về mà bước lọc chỉ giữ
        # lại 1-2 nguồn, không có file này thì không biết được.
        try:
            from collections import Counter as _Counter
            pool_info = [{"source": p.get("source", "?"), "title": (p.get("title") or "")[: 100],
                          "year": (p.get("published") or "")[: 4],
                          "citations": p.get("citations", 0)}
                         for p in cand]
            self._write("01b_pool.json", json.dumps(
                {"queries": queries,
                 "per_source": dict(_Counter(p.get("source", "?") for p in cand)),
                 "candidates": pool_info}, ensure_ascii=False, indent=2))
        except Exception:
            pass
        kept: list[dict] = []
        if cand:
            brief = T.brief_papers(cand, 400, self.max_papers * 2)
            try:
                ans = self.ask("extract", "tim-paper", [
                    {"role": "system", "content":
                        "Bạn lọc tài liệu nghiên cứu. CHẤM ĐIỂM từng paper 0-5 theo "
                        "mức liên quan TRỰC TIẾP tới câu hỏi (không phải lĩnh vực rộng):\n"
                        "5 = trả lời đúng câu hỏi; 4 = phương pháp/kết quả dùng được ngay; "
                        "3 = liên quan một phần (bối cảnh/kỹ thuật lân cận); "
                        "2 = gián tiếp (chỉ chung từ khoá); 1 = cùng lĩnh vực rộng; "
                        "0 = lạc đề hoàn toàn.\n"
                        "Ví dụ: câu hỏi về lịch sử phát triển mô hình ngôn ngữ mà gặp bài "
                        "về ứng dụng lâm sàng thì cho 0-1, DÙ abstract có chữ 'language model'.\n"
                        "Chấm HẾT mọi mục trong danh sách, kể cả khi bạn nghĩ không cái "
                        "nào đạt — hệ thống tự lấy top điểm cao nếu thiếu.\n"
                        "CHỈ trả về JSON: {\"scored\":[{\"idx\":<số thứ tự>,"
                        "\"score\":0-5,\"why\":\"lý do, 1 câu\","
                        "\"claim\":\"phát hiện chính, 1 câu\"}]}\n"
                        + JSON_RULES},
                    {"role": "user", "content":
                        f"Câu hỏi nghiên cứu: {self.question}\n\n"
                        f"Danh sách paper (chấm hết {len(brief)} mục, "
                        f"giữ tối đa {self.max_papers}):\n"
                        f"{json.dumps(brief, ensure_ascii=False)}"},
                ], want_tokens=2500)
                # Lưu output thô để chẩn đoán vì sao giữ/bỏ (đã từng giữ 1 bài lạc đề
                # mà bỏ 10 bài đúng chủ đề — không có file này thì không biết được).
                self._write("01c_filter_raw.md", ans)
                pick = extract_json(ans, {}) or {}
                kept_items, dropped = scored_keep(pick, self.max_papers)
                n_low = sum(1 for it in kept_items if it.get("below_bar"))
                if n_low:
                    errors.append(f"{n_low} bài dưới ngưỡng, giữ cho đủ sàn {MIN_KEEP}")
                for it in kept_items:
                    pid = str(it.get("id") or "")
                    src = next((p for p in cand if str(p.get("id")) == pid), None)
                    if src is None:                      # thử khớp theo số thứ tự
                        try:
                            i = int(it.get("idx"))
                        except Exception:
                            i = 0
                        if 1 <= i <= len(cand):
                            src = cand[i - 1]
                    if src is None:
                        continue
                    src = dict(src)
                    src["why"] = it.get("why", "")
                    src["claim"] = it.get("claim", "")
                    src["score"] = it.get("score", 0)
                    kept.append(src)
            except (CrewError, B.BudgetExhausted) as e:
                errors.append(f"loc: {e}")
            if not kept:
                # Model lọc rỗng (hoặc hết quota) → KHÔNG để cả lượt chạy rỗng:
                # giữ các paper mới nhất / nhiều trích dẫn nhất. Rà soát vẫn được
                # viết, kèm ghi chú rằng đây là chọn theo chỉ số chứ không phải LLM.
                errors.append("model lọc rỗng → giữ theo năm gần + trích dẫn")
                kept = sorted(cand, key=lambda p: (-_as_year(p.get("published", "")),
                                                   -int(p.get("citations") or 0))
                              )[:self.max_papers]
                for p in kept:
                    p["why"] = "(chọn theo năm gần + số trích dẫn, chưa qua lọc LLM)"
                    p["claim"] = ""
        self.papers = kept
        # Đọc full-text (Introduction + Conclusion qua ar5iv) cho paper điểm cao.
        # Abstract chỉ ~5% nội dung paper — survey từ abstract thì nông bẩm sinh.
        # Chỉ làm cho top theo điểm để khỏi tốn thời gian chờ mạng.
        if kept:
            ranked = sorted(kept, key=lambda p: -int(p.get("score") or 0))
            for i, p in enumerate(ranked[:5]):
                self._check_stop()
                aid = (p.get("arxiv_id") or "").strip()
                if not aid:
                    continue
                ext = T.tool_fulltext(aid)
                if ext:
                    p["extended"] = ext
                    safe = re.sub(r"[^a-zA-Z0-9]+", "_", aid)[: 40]
                    self._write(f"01d_fulltext_{i + 1}_{safe}.txt",
                                f"# {p.get('title', '')}\n# {p.get('url', '')}\n\n{ext}")
            n_ext = sum(1 for p in kept if p.get("extended"))
            if n_ext:
                errors.append(f"đọc full-text {n_ext}/{len(kept)} paper")
        # Cơ sở tài liệu mỏng là nguyên nhân báo cáo sai độ tin cậy nhất. Đo thật:
        # 14 ứng viên → giữ 2 (một bài lạc đề hoàn toàn) mà crew vẫn viết ra báo
        # cáo 20k ký tự như thể tài liệu đã đủ.
        # Ngưỡng dạng "giữ được dưới 1/3": viết kiểu len(kept)*3 < len(cand) chứ
        # không phải len(kept) < len(cand)//3 — phép chia nguyên làm 2/8 thoát
        # (2 < 2 sai trong khi 2/8 = 25% < 33% phải cảnh báo).
        if cand and len(kept) * 3 < len(cand):
            self.warnings.append(
                f"Cơ sở tài liệu mỏng: chỉ giữ được {len(kept)}/{len(cand)} ứng viên. "
                "Mọi khẳng định ngoài phạm vi các paper nêu ở mục Tài liệu tham khảo "
                "không được coi là có căn cứ.")
        self._write("01_papers.json", json.dumps(kept, ensure_ascii=False, indent=2))
        note = "không cần request suy luận cho phần tra"
        if self.warnings:
            note = self.warnings[-1]
        if errors:
            note += f" · lỗi: {'; '.join(errors[:2])}"
        self._log("tim-paper", f"Tra {len(cand)} → giữ {len(kept)} paper",
                  ok=True, seconds=round(time.time() - t0, 1), note=note)
        return kept

    # ======================= CHẶNG 2: tổng hợp =======================
    def stage2_literature(self, focus: str = "") -> str:
        """Rà soát tài liệu. `focus`: câu hỏi con từ Manager (crew_graph) để tài
        liệu có trọng tâm thay vì tổng hợp lan man."""
        self._check_stop()
        if not self.papers:
            self.literature = "_Không tìm được paper nào._\n"
            self._write("02_literature.md", self.literature)
            return self.literature
        digest = []
        for i, p in enumerate(self.papers, 1):
            digest.append(
                f"### [{i}] {p.get('title','')}\n"
                f"- năm: {(p.get('published') or '')[:4]} | trích dẫn: {p.get('citations',0)}"
                f" | nguồn: {p.get('source','')} {(p.get('venue') or '')}\n"
                f"- abstract: {(p.get('abstract') or '(không có)')[:900]}\n"
                f"- url: {p.get('url','')}")
        out = self.ask("synthesize", "tong-hop", [
            {"role": "system", "content":
                "Bạn là nhà nghiên cứu tổng hợp. Viết tài liệu rà soát (survey) tiếng Việt.\n"
                "Cấu trúc bắt buộc:\n"
                "## 1. Câu hỏi nghiên cứu\n## 2. Các hướng tiếp cận đã có\n"
                "   (mỗi hướng: mô tả phương pháp, ưu/nhược, paper nào theo hướng đó — "
                "viết [n] theo số ở trên, KHÔNG bịa số)\n"
                "## 3. So sánh các phương pháp\n## 4. Khoảng trống nghiên cứu\n"
                "## 5. Câu hỏi nghiên cứu mở, đề xuất\n\n"
                "Mọi khẳng định phải kèm [n] trỏ về paper. Không suy đoán nội dung ngoài "
                "abstract và phần trích full-text (extended) đã cho. Paper nào có extended "
                "thì ưu tiên dùng nó thay vì chỉ abstract. Nếu tư liệu quá ngắn để kết "
                "luận, nói rõ 'chưa đủ dữ liệu'.\n"
                "Không dùng bảng Markdown."},
            {"role": "user", "content":
                f"Câu hỏi: {self.question}\n\n"
                + (f"Trọng tâm (từ roadmap):\n{focus}\n\n" if focus else "")
                + "Danh mục paper:\n" + "\n".join(digest)},
        ], want_tokens=6000)
        self.literature = out
        self._write("02_literature.md", out)
        return out

    # ======================= CHẶNG 4: viết code =======================
    def stage4_code(self, plan_text: str = "") -> str:
        """Viết code thí nghiệm. `plan_text`: spec từ Manager (crew_graph); rỗng
        thì dùng `self.proposal` như luồng tuyến tính cũ."""
        self._check_stop()
        plan = plan_text or self.proposal
        out = self.ask("coder", "code", [
            {"role": "system", "content":
                "Bạn viết một file Python DUY NHẤT, chạy được bằng `python file.py`.\n"
                f"IMPORT: {SB.CODE_IMPORTS_HINT}. Mọi thư viện ngoài danh sách này "
                "(torch, gymnasium, transformers, datasets, ...) đều KHÔNG chạy được "
                "vì sandbox cắt mạng, không pip install được — code import chúng sẽ "
                "chết ModuleNotFoundError ngay, đừng dùng.\n"
                "Quy tắc:\n"
                "- Chỉ trả về code trong MỘT khối ```python, không giải thích thêm.\n"
                "- Seed mọi hàm ngẫu nhiên (random.seed/np.random.seed).\n"
                "- In kết quả ra stdout dạng dòng `KEY: value` để máy đọc được "
                "(ví dụ `ACC: 0.812`), và in cả JSON cuối cùng trên 1 dòng "
                "bắt đầu bằng `RESULT_JSON: `.\n"
                "- Không đọc/ghi file ngoài thư mục hiện tại, không dùng network, "
                "không cài gói, không chạy subprocess.\n"
                "- Chạy xong in `DONE: ok`.\n"
                "- Nếu có số liệu so sánh (≥2 phương pháp hoặc ≥2 mức tham số): vẽ thêm "
                "hình `figure.png` bằng matplotlib (backend Agg có sẵn, không cần "
                "plt.show()), 1 hình duy nhất tóm tắt kết quả chính.\n"
                "- Tự kiểm tra lỗi: dùng try/except và in `ERROR: ...` thay vì crash."},
            {"role": "user", "content":
                f"Câu hỏi nghiên cứu: {self.question}\n\n"
                f"Kế hoạch đã được critic duyệt:\n{plan[:12000]}"},
        ], want_tokens=6000)
        code = self._extract_code(out)
        self.code = code
        self._write("04_experiment.py", code)
        self._write("04_raw_model_output.md", out)
        return code

    @staticmethod
    def _extract_code(text: str) -> str:
        """Lấy code từ câu trả lời (bỏ ``` ngoài, bỏ lời dẫn trước/sau)."""
        s = (text or "").strip()
        blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", s, re.S)
        if blocks:
            return max(blocks, key=len).strip() + "\n"
        # không có fence → lấy từ dòng import/def đầu tiên
        lines = s.splitlines()
        start = next((i for i, l in enumerate(lines)
                      if l.startswith(("import ", "from ", "def ", "class ", "#"))), 0)
        return "\n".join(lines[start:]).strip() + "\n"

    # ======================= CHẶNG 5: chạy (trong sandbox) =======================
    def stage5_run(self) -> dict:
        self._check_stop()
        if not self.allow_run:
            self.results = {"ran": False,
                            "note": "Chế độ chỉ-đọc: code đã viết nhưng KHÔNG chạy "
                                    "(bật 'cho phép chạy code' nếu bạn chấp nhận rủi ro)."}
            self._write("05_results.json", json.dumps(self.results, ensure_ascii=False, indent=2))
            self._log("chay", "Bỏ qua (chỉ-đọc)", ok=True, note="bật tùy chọn để chạy")
            return self.results
        from . import sandbox as SB
        work = self.dir / "work"
        backend = storage.get_setting("crew_sandbox", "auto")
        # Dùng đúng tập gói đã kiểm chứng (nếu setup từng verify xong), để scanner
        # fail-closed theo thực tế máy thay vì theo danh sách tĩnh.
        verified = storage.get_setting("crew_wsl_pkgs", {}) or {}
        third_party = {str(k) for k, v in verified.items() if v} or None
        res = SB.run(self.code or "print('DONE: ok')", work,
                     timeout_s=self.timeout_s, backend=backend,
                     third_party=third_party)
        out = res.stdout
        if res.backend == "blocked":
            self.results = {"ran": False, "backend": "blocked",
                            "note": "Sandbox chặn code nguy hiểm, không chạy.",
                            "blocked": res.blocked}
            self._write("05_results.json",
                        json.dumps(self.results, ensure_ascii=False, indent=2))
            self._log("chay", "Sandbox chặn (code nguy hiểm)", ok=False,
                      note="; ".join(res.blocked)[: 200])
            return self.results
        # Tự sửa 1 lần nếu code crash vì lỗi LOGIC (không phải thiếu gói — thiếu
        # gói thì sandbox cắt mạng nên pip không được, sửa cũng vô ích).
        # Nhận diện gói thiếu bằng "No module named 'X'" (code contract bắt lỗi
        # rồi in `ERROR: ...` nên tên exception class KHÔNG xuất hiện trong output
        # — check "ModuleNotFoundError" thuần tuý sẽ trượt, đã tốn 1 request vô
        # ích trong lượt chạy thật).
        missing = re.search(r"No module named ['\"]([\w.]+)['\"]", out)
        if missing:
            self._log("chay", "Thiếu gói, không tự sửa được", ok=False,
                      note=f"cần cài '{missing.group(1)}' (nút Chuẩn bị sandbox) "
                           f"rồi chạy lại")
        if not res.ok and not res.timed_out and not missing:
            tail = out[-2500:]
            try:
                fixed = self.ask("coder", "code", [
                    {"role": "system", "content":
                        "Sửa code Python bị lỗi khi chạy. Giữ nguyên contract output "
                        f"({SB.CODE_IMPORTS_HINT}; in `KEY: value`, `RESULT_JSON: `, "
                        "`DONE: ok`). Chỉ sửa phần gây lỗi, không viết lại toàn bộ. "
                        "CHỈ trả về code trong MỘT khối ```python."},
                    {"role": "user", "content":
                        f"Code cũ:\n{self.code[:8000]}\n\nLỗi khi chạy:\n{tail}"},
                ], want_tokens=3000)
                new_code = self._extract_code(fixed)
                if new_code.strip() and new_code != self.code:
                    self.code = new_code
                    self._write("04_experiment.py", new_code)
                    self._write("04b_fixed.md", fixed)
                    self._log("chay", "Tự sửa code 1 lần", ok=True,
                              note="chạy lại sau khi sửa")
                    res = SB.run(new_code, work, timeout_s=self.timeout_s,
                                 backend=backend, third_party=third_party)
                    out = res.stdout
            except (CrewError, B.BudgetExhausted):
                pass  # giữ kết quả lần chạy đầu, analyst xử lý tiếp
        metrics = {}
        for m in re.finditer(r"^([A-Z][A-Z0-9_ ]{1,30}):\s*(.+)$", out, re.M):
            metrics.setdefault(m.group(1).strip(), m.group(2).strip())
        rj = re.search(r"^RESULT_JSON:\s*(\{.*\})\s*$", out, re.M)
        parsed = extract_json(rj.group(1), None) if rj else None
        has_figure = (work / "figure.png").exists()
        self.results = {"ran": True, "backend": res.backend, "exit": res.exit,
                        "timeout": res.timed_out,
                        "seconds": res.seconds,
                        "metrics": metrics, "result_json": parsed,
                        "has_figure": has_figure,
                        "stdout_tail": out[-4000:],
                        "sandbox_note": res.note}
        self._write("05_results.json", json.dumps(self.results, ensure_ascii=False, indent=2))
        self._log("chay", f"[{res.backend}] exit={res.exit} · {res.seconds}s",
                  ok=res.ok, note=(f"{len(metrics)} metric" if metrics
                                   else "không đọc được metric"))
        return self.results

    # ======================= CHẶNG 6: phân tích + chấm lần cuối =======================
    def stage6_analyse(self) -> str:
        self._check_stop()
        r = self.results or {}
        if not r.get("ran"):
            self.analysis = ("_Chưa chạy thí nghiệm nên chưa có kết quả để phân tích._\n"
                             "Bật tùy chọn 'cho phép chạy code' rồi chạy lại.")
            self._write("06_analysis.md", self.analysis)
            return self.analysis
        out = self.ask("analyst", "phan-tich", [
            {"role": "system", "content":
                "Bạn phân tích kết quả thí nghiệm. Nói thẳng kết quả có/không ủng hộ "
                "giả thuyết, kể cả khi thất bại. Phân biệt rõ: (a) giả thuyết sai, "
                "(b) thiết kế thí nghiệm sai, (c) chưa đủ dữ liệu để kết luận.\n"
                "Nêu hạn chế của việc đo và đề xuất bước kiểm chứng kế tiếp. "
                "Không dùng bảng Markdown."},
            {"role": "user", "content":
                f"Giả thuyết:\n{self.proposal[:6000]}\n\n"
                f"Kết quả chạy (exit={r.get('exit')}, {r.get('seconds')}s):\n"
                f"{json.dumps({k: v for k, v in r.items() if k != 'stdout_tail'}, ensure_ascii=False)[:3000]}\n\n"
                f"Cuối stdout:\n{(r.get('stdout_tail') or '')[-2500:]}"},
        ], want_tokens=4500)
        self.analysis = out
        self._write("06_analysis.md", out)
        return out

    def stage7_critic(self) -> str:
        self._check_stop()
        rev = self.ask("critic", "critic", [
            {"role": "system", "content":
                "Bạn là reviewer nghiêm khắc, đọc như reviewer hội nghị. Chỉ ra mọi chỗ "
                "thiếu căn cứ, khẳng định quá tay, hoặc mâu thuẫn số liệu. Đặc biệt: "
                "mọi khẳng định về paper phải có [n] hợp lệ; mọi con số phải truy được "
                "về kết quả chạy thật. Trả về Markdown với các mục: "
                "## Điểm mạnh / ## Vấn đề nghiêm trọng / ## Sai sót cần sửa / "
                "## Kết luận (đáng tin / cần dè dặt / không tin). Không dùng bảng."},
            {"role": "user", "content":
                f"Câu hỏi: {self.question}\n\n--- RÀ SOÁT ---\n{(self.literature or '')[:12000]}"
                f"\n\n--- KẾ HOẠCH ---\n{(self.proposal or '')[:6000]}"
                f"\n\n--- PHÂN TÍCH ---\n{(self.analysis or '')[:6000]}"},
        ], want_tokens=6000)
        self.review = rev
        self._write("07_review.md", rev)
        return rev

    # ======================= CHẶNG 7: báo cáo =======================
    def stage8_report(self) -> str:
        self._check_stop()
        r = self.results or {}
        ran = bool(r.get("ran"))
        # Danh sách paper tra về, đưa thẳng vào prompt: không có nó, model sẽ tự
        # bịa ra [1] "Smith, J. — arXiv:2310.12345" (đã xảy ra thật).
        reflist = "\n".join(
            f"[{i}] {p.get('title','').strip()} | {(p.get('authors') or ['?'])[0]} | "
            f"{(p.get('published') or '')[:4]} | {p.get('url','')}"
            for i, p in enumerate(self.papers, 1)) or "(không có paper nào)"
        out = self.ask("reporter", "bao-cao", [
            {"role": "system", "content":
                "Viết BÁO CÁO NGHIÊN CỨU cuối cùng bằng tiếng Việt, Markdown, theo đúng "
                "cấu trúc sau (giữ nguyên tên mục, đúng thứ tự):\n"
                + report_structure_text() + "\n\n"
                "QUY TẮC CỨNG (vi phạm làm báo cáo bị loại):\n"
                + (f"- Thí nghiệm CHƯA CHẠY. Các mục sau KHÔNG được chứa bất kỳ con số "
                   "kết quả nào (không % accuracy, không số episode, không độ trễ, "
                   "không p-value): '## 4. Thí nghiệm' (chỉ mô tả môi trường), "
                   "'## 5. Kết quả' (viết đúng một câu: 'Chưa chạy thí nghiệm nên "
                   "chưa có số liệu.'), '## 6. Thảo luận' và '## 8. Kết luận' (không "
                   "được khẳng định giả thuyết được ủng hộ/phủ nhận). TUYỆT ĐỐI KHÔNG "
                   "tự ra số hay vẽ bảng số liệu.\n"
                   if not ran else
                   "- Chỉ được dùng đúng số liệu trong mục [KẾT QUẢ] dưới đây.\n")
                + ("- Có file hình `figure.png` do code sinh ra: mục Kết quả phải có dòng "
                   "`![Kết quả thí nghiệm](figure.png)`.\n"
                   if r.get("has_figure") else "")
                + f"- Trích dẫn chỉ được dùng số [n] có trong danh sách [{len(self.papers)} "
                  "paper] dưới đây, và mục 'Tài liệu tham khảo' phải liệt kê đúng danh "
                  "sách đó. KHÔNG được tự chế tác giả/năm/đường dẫn.\n"
                "- Không dùng bảng Markdown. Số liệu viết dạng gạch đầu dòng: "
                "`- nDCG@10: A 68,1 → B 72,3`.\n"
                "- Không suy đoán: nếu tài liệu không nói, viết 'tài liệu chưa đề cập'."},
            {"role": "user", "content":
                f"Câu hỏi: {self.question}\n\n"
                f"[RÀ SOÁT]\n{(self.literature or '')[:14000]}\n\n"
                + (f"[DỮ LIỆU THỰC TẾ]\n{(self.data_text or '')[:4000]}\n\n"
                   if (self.data_text or "").strip() else "")
                + f"[KẾ HOẠCH]\n{(self.proposal or '')[:6000]}\n\n"
                f"[KẾT QUẢ CHẠY] {'(thí nghiệm đã chạy, số liệu thật)' if ran else '(CHƯA CHẠY)'}\n"
                f"{json.dumps(r.get('metrics') or {}, ensure_ascii=False)}\n\n"
                f"[PHÂN TÍCH]\n{(self.analysis or '')[:6000]}\n\n"
                f"[KIỂM CHỨNG]\n{(self.evidence or '')[:1500]}\n\n"
                f"[CRITIC]\n{(self.review or '')[:5000]}\n\n"
                + (f"[Ý TƯỞNG ĐÃ QUA CRITIC]\n{(self.ideas or '')[:4000]}\n\n"
                   if (self.ideas or "").strip() else "")
                + (f"[YÊU CẦU SỬA CỦA REVIEWER — BẮT BUỘC ÁP DỤNG]\n"
                   f"{(self.reviewer_feedback or '')[:2000]}\n\n"
                   if (self.reviewer_feedback or "").strip() else "")
                + f"[DANH SÁCH PAPER ĐÃ TRA VỀ — chỉ được trích dẫn trong này]\n{reflist}"},
        ], want_tokens=8000)
        out, warns = harden_report(out, r, self.papers, self.question)
        # cảnh báo chất lượng tài liệu (mỏng/lạc đề) đứng ngay dưới cảnh báo số liệu
        for w in self.warnings:
            if w not in warns:
                warns.append(w)
        if any("Cơ sở tài liệu mỏng" in w for w in warns):
            head, _, rest = out.partition("\n\n")
            out = (f"{head}\n\n> ⚠ **CƠ SỞ TÀI LIỆU MỎNG.** "
                   f"{[w for w in warns if 'Cơ sở tài liệu mỏng' in w][0]}\n\n{rest}")
        for w in warns:
            self._log("bao-cao", "Kiểm tra chất lượng báo cáo", ok=True, note=w[:180])
        self.report = out
        self._write("08_report.md", out)
        if warns:
            self._write("08b_warnings.txt", "\n".join(warns))
        return out

    # ======================= chạy trọn (sơ đồ DAG) =======================
    def run(self) -> dict:
        """Chạy toàn bộ sơ đồ DAG (xem core/crew_graph.py). Giữ đúng format tổng
        kết cũ nên UI và test không phải đổi gì."""
        from . import crew_graph as G
        t0 = time.time()
        status = "ok"
        ctx: dict = {}
        try:
            ctx = G.run_graph(self)
        except (CrewStopped, B.BudgetExhausted, CrewError) as e:
            status = "stopped" if isinstance(e, CrewStopped) else "error"
            self.error = str(e)
            self._log("ket", f"Dừng: {e}", ok=False, note=str(e)[:200])
        except Exception as e:  # noqa: BLE001
            status = "error"
            self.error = f"{e}"
            self._log("ket", "Lỗi không lường trước", ok=False, note=traceback.format_exc()[-300:])
        summary = {
            "id": self.run_id, "question": self.question, "ts": self.ts,
            "status": status, "error": self.error,
            "seconds": round(time.time() - t0, 1),
            "calls": self.calls, "tokens": self.tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "power": self.power, "power_cap": self.power_cap if self.power else 0,
            "warnings": list(self.warnings),
            "verdict": ctx.get("verdict", ""),
            "revise_rounds": ctx.get("revise_rounds", 0),
            "models": self.models_used,
            "papers": len(self.papers),
            "steps": [{"stage": s.stage, "title": s.title, "ok": s.ok, "model": s.model,
                       "seconds": s.seconds, "tokens": s.tokens, "note": s.note}
                      for s in self.steps],
            "dir": str(self.dir),
            "has_report": bool(self.report),
        }
        self._write("run.json", json.dumps(summary, ensure_ascii=False, indent=2))
        storage.save_crew_run({k: summary[k] for k in
                               ("id", "question", "ts", "status", "error", "seconds",
                                "calls", "tokens", "reasoning_tokens", "power", "models",
                                "papers", "dir", "has_report")})
        self._write_reproduce(summary)
        return summary

    def _write_reproduce(self, summary: dict) -> None:
        """Gói tái lập: ai cầm thư mục run này + cùng câu hỏi đều chạy lại được.
        Viết bằng code (không tốn request): câu hỏi, code, lệnh chạy, môi trường,
        số liệu đã đo. Đây là điều phân biệt "báo cáo chuyên nghiệp" với bản nháp.
        """
        try:
            from . import sandbox as _SB
            pkgs = ", ".join(_SB.WSL_PKGS)
        except Exception:
            pkgs = "numpy, scikit-learn, matplotlib, pandas"
        r = self.results or {}
        lines = [
            f"# Tái lập lượt chạy {self.run_id}",
            "",
            f"Câu hỏi: {self.question}",
            "",
            "## Chạy lại thí nghiệm",
            "",
            "```powershell",
            "cd work",
            "python experiment.py",
            "```",
            "",
            "## Môi trường yêu cầu",
            "",
            f"- Python 3 (sandbox WSL: user riêng, cắt mạng, timeout {self.timeout_s}s)",
            f"- Gói pip: {pkgs} (xem nút 'Chuẩn bị sandbox' trên trang Crew)",
            "- Seed: code contract bắt buộc seed mọi hàm ngẫu nhiên "
            "(`random.seed`/`np.random.seed`)",
            "- Backend đã dùng: " + str(r.get("backend") or "(chưa chạy)"),
            "",
            "## Số liệu đã đo ở lượt này",
            "",
        ]
        m = r.get("metrics") or {}
        if m:
            lines += [f"- `{k}`: {v}" for k, v in list(m.items())[:12]]
        else:
            lines.append("- (lượt này chưa có số liệu — xem 05_results.json để biết vì sao)")
        lines += ["",
                  f"## Dấu vết ({len(self.steps)} bước, xem run.json chi tiết)",
                  "",
                  f"- Model đã dùng: {summary.get('models') or {}}",
                  f"- Tổng request: {summary.get('calls')}, token: {summary.get('tokens')}",
                  f"- Peer review: {summary.get('verdict') or '?'}",
                  f"- Artifact: 00_question.md, 01_papers.json, 04_experiment.py, "
                  "05_results.json, 08_report.md, run.json",
                  ""]
        try:
            self._write("REPRODUCE.md", "\n".join(lines))
        except Exception:
            pass
