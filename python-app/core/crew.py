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
import math
import re
import threading
import time
import traceback
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import budget as B
from . import crew_tools as T
from . import sandbox as SB
from . import config, services, storage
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

# Loại nhiệm vụ crew: research giữ nguyên DAG đầy đủ (có code); paper viết theo
# khung bài báo; forecast bỏ nhánh thí nghiệm (dự báo không code) và writer theo
# khung kịch bản 5-10 năm; survey viết TỔNG QUAN/PHÂN TÍCH thuần túy (không code,
# không sandbox, khung mục không có Thí nghiệm/Kết quả, reviewer không trừ điểm
# vì thiếu số liệu). Giá trị lạ → research (hành vi cũ, test cũ không đổi).
TASK_KINDS = {"research": "Nghiên cứu", "paper": "Bài báo khoa học",
              "forecast": "Dự báo tương lai", "survey": "Tổng quan nghiên cứu"}
_VI_BASE_RE = re.compile("[ăâđêôơưĂÂĐÊÔƠƯ]")


def _has_vietnamese(text: str) -> bool:
    """Có dấu tiếng Việt không. Chuẩn hoá NFD: dấu thanh thành combining mark
    U+0300-U+036F (sắc/huyền/hỏi/ngã/nặng đều trong khoảng), chữ gốc ăâđêôơư
    giữ nguyên khối. Trước đây chỉ check 14 chữ gốc nên "Báo cáo"/"Dự báo" bị
    thành tiếng Anh (bug gặp ở lượt live)."""
    s = unicodedata.normalize("NFD", text or "")
    if _VI_BASE_RE.search(s):
        return True
    return any("\u0300" <= ch <= "\u036f" for ch in s)


def detect_lang(question: str) -> str:
    """Ngôn ngữ bài viết theo câu hỏi: có dấu tiếng Việt → tiếng Việt, còn lại
    (thường là tiếng Anh) → tiếng Anh."""
    return "tiếng Việt" if _has_vietnamese(question or "") else "tiếng Anh"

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

# Khung mục theo loại nhiệm vụ. research = REPORT_SECTIONS gốc (không đụng vào:
# harden_report và test cũ khớp chuỗi mục này). paper/forecast/survey có khung
# riêng; harden_report chỉ thay mục tham khảo + gắn nhãn ước tính (không có thí
# nghiệm nên không stub số liệu). survey KHÔNG có mục ket_qua/thao_luan nên mọi
# code dùng _sec("ket_qua", kind) phải đi qua nhánh has_numbers (survey không bao
# giờ có số vì không chạy code) — đã kiểm tra, an toàn.
REPORT_STRUCTURES = {
    "research": list(REPORT_SECTIONS),
    "paper": [
        {"key": "tom_tat", "title": "Tóm tắt", "match": "tóm tắt",
         "desc": "abstract: vấn đề, phương pháp, phát hiện chính, ý nghĩa"},
        {"key": "gioi_thieu", "title": "1. Giới thiệu", "match": "giới thiệu",
         "desc": "bối cảnh, vấn đề, đóng góp của bài báo này"},
        {"key": "tai_lieu", "title": "2. Tổng quan tài liệu", "match": "tổng quan",
         "desc": "các công trình liên quan, kèm [n]"},
        {"key": "phuong_phap", "title": "3. Phương pháp", "match": "phương pháp",
         "desc": "thiết kế, dữ liệu, metric, baseline"},
        {"key": "ket_qua", "title": "4. Kết quả và Thảo luận", "match": "kết quả và thảo luận",
         "desc": None},
        {"key": "han_che", "title": "5. Hạn chế", "match": "hạn chế",
         "desc": "điểm yếu, điều chưa làm được"},
        {"key": "ket_luan", "title": "6. Kết luận", "match": "kết luận",
         "desc": None},
        {"key": "tham_khao", "title": "Tài liệu tham khảo", "match": "tài liệu tham khảo",
         "desc": None},
    ],
    "forecast": [
        {"key": "tom_tat", "title": "Tóm tắt điều hành", "match": "tóm tắt",
         "desc": "kết luận chính trong 5-10 năm + độ chắc chắn"},
        {"key": "hien_trang", "title": "1. Hiện trạng và động lực", "match": "hiện trạng",
         "desc": "điểm xuất phát + các lực đẩy chính"},
        {"key": "kich_ban", "title": "2. Kịch bản 5–10 năm", "match": "kịch bản",
         "desc": "cơ sở / lạc quan / bi quan, mỗi kịch bản kèm điều kiện xảy ra"},
        {"key": "moc_thoi_gian", "title": "3. Mốc thời gian", "match": "mốc thời gian",
         "desc": "cột mốc dự kiến theo năm"},
        {"key": "rui_ro", "title": "4. Rủi ro và cơ hội", "match": "rủi ro",
         "desc": "điều gì làm kịch bản chệch hướng, cơ hội nào mở ra"},
        {"key": "khuyen_nghi", "title": "5. Khuyến nghị", "match": "khuyến nghị",
         "desc": "ai nên làm gì từ hôm nay"},
        {"key": "han_che", "title": "6. Giới hạn của phân tích", "match": "giới hạn",
         "desc": "giả định nào sai thì kết luận đổi"},
        {"key": "tham_khao", "title": "Nguồn tham khảo", "match": "nguồn tham khảo",
         "desc": None},
    ],
    "survey": [
        {"key": "tom_tat", "title": "Tóm tắt", "match": "tóm tắt",
         "desc": "câu hỏi, phạm vi tổng quan, phát hiện chính"},
        {"key": "gioi_thieu", "title": "1. Giới thiệu", "match": "giới thiệu",
         "desc": "bối cảnh, câu hỏi, phạm vi và cách chọn tài liệu"},
        {"key": "tai_lieu", "title": "2. Tổng quan tài liệu", "match": "tổng quan",
         "desc": "tổng hợp có cấu trúc theo chủ đề, kèm [n]"},
        {"key": "phan_tich", "title": "3. Phân tích và so sánh", "match": "phân tích",
         "desc": "so sánh các hướng tiếp cận, điểm đồng thuận và mâu thuẫn"},
        {"key": "khoang_trong", "title": "4. Khoảng trống và hướng tiếp theo",
         "match": "khoảng trống",
         "desc": "điều chưa ai làm, câu hỏi mở xếp hạng quan trọng"},
        {"key": "han_che", "title": "5. Hạn chế", "match": "hạn chế",
         "desc": "giới hạn của tổng quan này (phạm vi, nguồn, thời gian)"},
        {"key": "ket_luan", "title": "6. Kết luận", "match": "kết luận",
         "desc": None},
        {"key": "tham_khao", "title": "Tài liệu tham khảo", "match": "tài liệu tham khảo",
         "desc": None},
    ],
}


def _sec(key: str, kind: str = "research") -> dict:
    return next(s for s in REPORT_STRUCTURES.get(kind, REPORT_SECTIONS) if s["key"] == key)


# Chữ Hán (model glitch thật: "làm剩剩本 chệch hướng" trong mục Rủi ro).
# Quét Unified + Ext A + Compat — hiragana/katakana/hangul không quét vì báo cáo
# có thể trích thuật ngữ gốc hợp lệ; chữ Hán trong bài Việt/Anh luôn là lỗi.
CJK_RE = re.compile("[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


def scrub_cjk(report: str) -> tuple[str, int]:
    """Thay mỗi cụm chữ Hán bằng `[lỗi font]`, giữ nguyên cấu trúc dòng/mục để
    các matcher section phía sau vẫn khớp. Trả (báo cáo, số cụm đã thay)."""
    n = [0]

    def _sub(m):
        n[0] += 1
        return "[lỗi font]"
    return CJK_RE.sub(_sub, report or ""), n[0]


def report_structure_text(kind: str = "research") -> str:
    """Khung mục cho prompt writer, dựng từ REPORT_STRUCTURES (không viết tay)."""
    lines = ["# <tiêu đề>"]
    for s in REPORT_STRUCTURES.get(kind, REPORT_SECTIONS):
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
    # biến thể không dấu (câu hỏi không dấu rất phổ biến; lượt live attention
    # đã lọt "quan" từ "Tổng quan" vào mọi query latin → nhiễu S2/Crossref).
    # Chỉ là bản không dấu của các từ trên + "quan" (tổng quan = overview).
    "cua", "va", "co", "la", "voi", "cac", "nhung", "mot", "nay",
    "do", "duoc", "ve", "nhu", "neu", "tu", "thi", "ma",
    "nen", "tai", "de", "nao", "nhieu", "nghien", "cuu",
    "tong", "hop", "phan", "tich", "danh", "gia", "thu", "lam", "thuc",
    "quan", "đến", "den",
    # mảnh từ ghép Việt hay sót (cơ chế, chế độ, tốc độ): đứng một mình vô nghĩa
    # với nguồn lập chỉ mục tiếng Anh, giữ lại chỉ làm nhiễu query.
    "cơ", "chế", "độ", "tốc", "co", "che", "toc",
    # động từ ghép phổ biến (so sánh, sử dụng/áp dụng, xây dựng): tách ra là mảnh vụn.
    "sánh", "sử", "dụng", "xây", "áp", "sanh", "su", "dung", "xay", "ap",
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
PREFILTER_TOPN = 2    # vòng A giữ top (max_papers × số này) cho vòng B chấm
JUDGE_BATCH = 12      # mỗi request judge chấm tối đa bấy nhiêu mục (quá thì chia đợt)
TRIAGE_BATCH = 25     # decisions chấm 25 paper/request (mỗi paper 1 câu score)
TRIAGE_KEEP = 1.0     # thang mercury bị nén (bài đúng nhất ~4.3) — ngưỡng tương đương judge 3
TRIAGE_TOPN = 40      # tối đa vào vòng judge sau triage
DEEP_PER_SOURCE = 18  # deep mode: mỗi nguồn 18 (pool ~150 sau khử trùng)
DEEP_PREFILTER_TOP = 60  # deep mode: prefilter giữ 60 cho triage


def _score_of(item: dict) -> int:
    """Điểm liên quan của 1 mục. Mục không có điểm (kiểu trả về cũ) được 4 —
    tương đương "được chọn rõ ràng", để tương thích ngược."""
    try:
        return max(0, min(5, int(item.get("score", 4))))
    except Exception:
        return 4


def prefilter_candidates(papers: list[dict], keywords: str = "", top_n: int = 16,
                         pin_ids=()) -> list[dict]:
    """Vòng A rerank (0 request): chấm rẻ bằng code rồi cắt top_n cho vòng B.

    điểm = khớp từ khoá (tiêu đề ×3, abstract ×1) + mới (2023+: 2, 2020+: 1) +
    có venue (+1) + log10(trích dẫn + 1). `pin_ids`: paper người dùng đã chọn
    (seed) luôn được giữ và đứng đầu — lọc rẻ không được loại ý người dùng.
    Mỗi mục ra kèm thêm key "pre_score" (để chẩn đoán, không dùng để trích dẫn).
    """
    words = [w.lower() for w in re.split(r"\s+", keywords or "") if len(w) > 2]
    pins = {str(i) for i in (pin_ids or ())
            if str(i) not in ("", "None")}  # seed thiếu id thì không pin gì cả
    scored = []
    for p in papers or []:
        if not isinstance(p, dict):
            continue
        t = (p.get("title") or "").lower()
        a = (p.get("abstract") or "").lower()
        hit_t = sum(1 for w in words if w in t)
        hit_a = sum(1 for w in words if w in a)
        yr = _as_year(p.get("published"))
        fresh = 2 if yr >= 2023 else (1 if yr >= 2020 else 0)
        venue = 1 if (p.get("venue") or "").strip() else 0
        try:
            cite = math.log10(int(p.get("citations") or 0) + 1)
        except Exception:
            cite = 0
        q = dict(p)
        q["pre_score"] = round(hit_t * 3 + hit_a + fresh + venue + cite, 2)
        scored.append(q)
    scored.sort(key=lambda p: -p["pre_score"])
    head = [p for p in scored if str(p.get("id")) in pins]
    rest = [p for p in scored if str(p.get("id")) not in pins]
    return (head + rest)[: max(1, int(top_n))]


def _chunks(items: list, n: int) -> list[list]:
    """Chia danh sách thành đợt ≤ n mục (judge LLM chấm từng đợt)."""
    n = max(1, int(n))
    return [list(items[i:i + n]) for i in range(0, len(items or []), n)]


def expand_queries(question: str, keywords: str) -> list[str]:
    """Truy vấn mở rộng cho đợt tra bổ sung khi tài liệu mỏng (tối đa 2).

    Dùng bản latin (nguồn mới kén dấu) + hậu tố tổng quan — khác với 2 truy vấn
    gốc (từ khoá thuần + survey review) để đợt 2 ra paper mới chứ không trùng.
    """
    kw = (keywords or "").strip()
    lat = T._ascii_keywords(kw) or kw
    out = []
    for suffix in ("systematic review", "recent advances"):
        q = f"{lat} {suffix}".strip()
        if q and q not in out:
            out.append(q)
    return out[:2]


def coverage_gaps(text: str, papers: list[dict]) -> dict:
    """Trích dẫn [n] trong văn bản có khớp danh mục không — kiểm bằng code,
    0 request. Chỉ quét PHẦN THÂN (cắt bỏ mục Tài liệu/Nguồn tham khảo ở cuối —
    nếu không số [n] trong danh mục tự nó sẽ làm mọi paper thành "đã trích").
    Trả {"cited": [...], "uncited": [tiêu đề chưa trích lần nào],
    "bad": [số vượt quá danh mục = trích dẫn bịa]}."""
    body = (text or "").splitlines()
    cut = len(body)
    for i, ln in enumerate(body):
        if ln.startswith("## ") and "tham khảo" in ln.lower():
            cut = i
            break
    body = "\n".join(body[:cut])
    n = len(papers or [])
    used = sorted({int(m) for m in re.findall(r"\[(\d{1,3})\]", body)})
    bad = [m for m in used if m < 1 or m > max(1, n)]
    cited = [m for m in used if 1 <= m <= n]
    uncited = [(p.get("title") or "")[: 100] for i, p in enumerate(papers or [], 1)
               if i not in cited]
    return {"cited": cited, "uncited": uncited, "bad": bad}


TRIAGE_MODEL = "inception/mercury-decide:free"


def mercury_triage(papers: list[dict], question: str, api_key: str,
                   topn: int = TRIAGE_TOPN, batch: int = TRIAGE_BATCH,
                   keep: float = TRIAGE_KEEP, stop=None) -> list[dict]:
    """Triage rẻ bằng decisions model: mỗi paper 1 câu score 0-5, gộp nhiều câu
    vào 1 request (đã đo: 3 paper/1 request, ~1.5s). Trả topn paper điểm ≥ keep,
    kèm key "tri_score". Hết quota thì ném ra ngoài (dừng cả lượt); lỗi khác thì
    trả [] để vòng judge dùng thẳng kết quả prefilter (không sập lượt chạy)."""
    items = [p for p in (papers or []) if isinstance(p, dict)]
    out: list[dict] = []
    for chunk in _chunks(items, batch):
        if stop is not None and stop():
            break
        qs = {}
        order: list[tuple[str, dict]] = []
        for i, p in enumerate(chunk):
            # Paper thiếu id vẫn phải chấm được: key dự phòng theo vị trí, tra
            # cứu đúng cả hai chiều (trước đây pid rỗng là rớt thầm).
            pid = str(p.get("id") or "")
            key = pid or ("__pos%d" % i)
            order.append((key, p))
            qs[key] = {
                "type": "score",
                "instructions":
                    "Paper '%s'. Abstract: %s. How directly relevant is it to: %s"
                    % ((p.get("title") or "")[:180],
                       (p.get("abstract") or "")[:500], (question or "")[:200]),
                "criteria": ["Completely off-topic", "Same broad field only",
                             "Indirectly related", "Partially relevant",
                             "Directly usable", "Answers exactly"],
            }
        B.BUDGET.wait_slot("crew", TRIAGE_MODEL, "tim-paper", "triage")
        try:
            res = services.decide_call(TRIAGE_MODEL, {"task": "rank papers"},
                                       qs, api_key)
            B.BUDGET.record(TRIAGE_MODEL, True, stage="tim-paper")
        except Exception as e:  # noqa: BLE001
            if isinstance(e, (B.BudgetExhausted, CrewStopped)):
                raise
            B.BUDGET.record(TRIAGE_MODEL, False, stage="tim-paper",
                            err=str(e)[:80])
            continue
        ans = (res.get("answers") or {})
        for key, p in order:
            a = ans.get(key) or {}
            try:
                s = float(a.get("score", -1))
            except (TypeError, ValueError):
                continue
            if s >= keep:
                q = dict(p)
                q["tri_score"] = round(s, 2)
                out.append(q)
    out.sort(key=lambda p: -p.get("tri_score", 0))
    return out[: max(1, int(topn))]


def _apply_source_cap(kept: list[dict], dropped: list[dict], cap: int,
                      max_papers: int) -> tuple[list[dict], list[dict]]:
    """Không nguồn nào chiếm quá `cap` suất. Bỏ bài điểm thấp nhất của nguồn vượt
    trần (ưu tiên bỏ bài dưới ngưỡng trước), rồi lấy bù từ nhóm rớt theo điểm."""
    from collections import Counter as _Counter
    cnt = _Counter(str(p.get("source") or "?") for p in kept)
    # thứ tự bỏ: điểm thấp trước, cùng điểm thì bài dưới ngưỡng (below_bar) trước
    for p in sorted(kept, key=lambda p: (p.get("score", 0),
                                        0 if p.get("below_bar") else 1)):
        s = str(p.get("source") or "?")
        if cnt[s] > cap:
            kept = [q for q in kept if id(q) != id(p)]
            dropped = dropped + [p]
            cnt[s] -= 1
    for p in sorted(dropped, key=lambda p: -p.get("score", 0)):
        if len(kept) >= max_papers:
            break
        s = str(p.get("source") or "?")
        if cnt[s] >= cap:
            continue
        kept = kept + [p]
        dropped = [q for q in dropped if id(q) != id(p)]
        cnt[s] += 1
    kept.sort(key=lambda p: -p.get("score", 0))
    return kept, dropped


def scored_keep(pick, max_papers: int, min_keep: int = MIN_KEEP,
                max_per_source: int = 0) -> tuple[list[dict], list[dict]]:
    """Chia output lọc thành (giữ, loại-bỏ-theo-điểm).

    - Giữ mọi mục điểm >= KEEP_SCORE (tối đa max_papers), sắp theo điểm giảm dần.
    - Nếu thiếu so với sàn min_keep thì lấy thêm mục điểm cao nhất cho đủ sàn
      (kể cả < KEEP_SCORE), đánh dấu để người đọc biết đây là bài yếu.
    - Không bao giờ vượt max_papers; sàn cũng bị chặn bởi max_papers.
    - max_per_source > 0: không nguồn nào chiếm quá bấy nhiêu suất (đa dạng
      nguồn; mặc định 0 = giữ hành vi cũ).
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
    if max_per_source and max_per_source > 0:
        kept, dropped = _apply_source_cap(kept, dropped, int(max_per_source),
                                          int(max_papers))
    return kept, dropped


STRONG_SCORE = 4        # paper "mạnh": liên quan trực tiếp, dùng được ngay
STRONG_FLOOR = 3        # sàn paper mạnh để không bị gắn "tài liệu mỏng"


def assess_depth(kept: list[dict] | None, max_papers: int) -> str | None:
    """Cảnh báo khi thiếu paper mạnh (score≥STRONG_SCORE).

    Thay quy tắc cũ (tỷ lệ giữ/pool < 1/3): lọc kỹ pool rộng cũng ra tỷ lệ
    thấp mà papers toàn điểm cao — gắn "mỏng" là sai ngữ nghĩa, còn pool
    8 paper toàn điểm 2 thì tỷ lệ 100% vẫn lọt. Trả None khi đủ sâu.
    """
    papers = [p for p in (kept or []) if isinstance(p, dict)]
    try:
        strong = sum(1 for p in papers if int(p.get("score") or 0) >= STRONG_SCORE)
    except Exception:
        strong = 0
    floor = max(1, min(STRONG_FLOOR, int(max_papers or 1)))
    if strong < floor:
        return (f"Cơ sở tài liệu mỏng: chỉ có {strong}/{len(papers)} paper điểm cao "
                f"(cần ≥{floor}). Mọi khẳng định ngoài phạm vi các paper nêu ở mục "
                "Tài liệu tham khảo không được coi là có căn cứ.")
    return None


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


_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")


def clean_headings(report: str) -> tuple[str, int]:
    """Dọn headings do model viết bẩn (pure code, 0 requests).

    Lỗi thật ở lượt RAG premium: `## 6. Thảo luận (kết quả nói gì, có/không]</b>
    endors</b> giả thuyết, vì sao)` — model copy desc trong ngoặc từ prompt vào
    heading + chèn tag HTML rác. Dọn:
    1. Tag HTML trong dòng heading → xóa.
    2. Phần `(...)` ở CUỐI dòng heading → cắt (đó là desc prompt, không phải
       tên mục). Chỉ cắt khi ngoặc đóng ở cuối dòng để không phá nội dung
       thân bài (chỉ chạm dòng bắt đầu `## `).
    Trả (report, số heading đã dọn).
    """
    n = [0]
    out_lines = []
    for ln in (report or "").splitlines():
        if ln.startswith("## "):
            new = _HTML_TAG_RE.sub("", ln)
            m = re.search(r"\s+\([^()]*\)\s*$", new)
            if m:
                new = new[: m.start()].rstrip()
            if new != ln:
                n[0] += 1
            out_lines.append(new)
        else:
            out_lines.append(ln)
    return "\n".join(out_lines), n[0]


def harden_report(report: str, results: dict, papers: list[dict], question: str = "",
                  task_kind: str = "research") -> tuple[str, list[str]]:
    """Đảm bảo báo cáo không chứa số liệu bịa và không chứa trích dẫn bịa.

    - research: như cũ (stub số liệu khi chưa chạy thí nghiệm).
    - paper/forecast/survey: không có thí nghiệm nên không stub số liệu; chỉ
      thay mục tham khảo bằng đúng paper đã tra, và forecast gắn thêm nhãn
      "ước tính".
    Ngoài ra cả hai nhánh đều quét CHỮ LẠ (chữ Hán do model glitch) trước mọi
    xử lý khác — thay bằng `[lỗi font]` để reviewer bắt viết lại, không để sót
    trong báo cáo xuất ra.
    Trả về (báo cáo đã sửa, danh sách cảnh báo để hiện lên UI).
    """
    report, n_cjk = scrub_cjk(report)
    warns: list[str] = []
    if n_cjk:
        warns.append(f"Phát hiện CHỮ LẠ (nghi chữ Hán) ở {n_cjk} chỗ — đã thay bằng "
                     "[lỗi font], reviewer bắt viết lại.")
    if task_kind in ("paper", "forecast", "survey"):
        return _harden_no_experiment(report, results, papers, task_kind, warns)
    # (research: tiếp tục như cũ bên dưới, giữ nguyên warns đã có)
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


def _harden_no_experiment(report: str, results: dict, papers: list[dict],
                          task_kind: str,
                          warns: list[str] | None = None) -> tuple[str, list[str]]:
    """Lưới an toàn cho paper/forecast: thay danh mục tham khảo bằng paper
    thật (model hay bịa tác giả/năm), forecast gắn thêm nhãn ước tính. Nếu đã
    chạy thí nghiệm thật (paper giữ nhánh code) thì mục Kết quả cũng bị thay
    bằng số đo — như nhánh research, không để số bịa sống."""
    warns = list(warns or [])
    r = results or {}
    metrics = r.get("metrics") or {}
    has_numbers = bool(r.get("ran")) and bool(metrics) and not (
        len(metrics) == 1 and "ERROR" in metrics)
    if has_numbers:
        m = metrics
        body = ["Số liệu đo được (đọc từ stdout của lần chạy):", ""]
        body += ([f"- `{k}`: {v}" for k, v in list(m.items())[:12]]
                 or ["- (không đọc được metric)"])
        if r.get("result_json"):
            body += ["", "```json", json.dumps(r["result_json"], ensure_ascii=False)[:1200], "```"]
        report, done = replace_section(report, _sec("ket_qua", task_kind)["match"],
                                       "\n".join(body))
        if done:
            warns.append("Mục Kết quả đã thay bằng số liệu đọc thật từ lần chạy.")
    refs = []
    for i, p in enumerate(papers or [], 1):
        au = ", ".join(a for a in (p.get("authors") or [])[:3] if a)
        bits = [b for b in ((p.get("venue") or p.get("source") or "").strip(),
                            (p.get("published") or "")[:4]) if b]
        refs.append(f"[{i}] {p.get('title','').strip()}."
                    + (f" {au}." if au else "")
                    + (f" {', '.join(bits)}." if bits else "")
                    + (f" {p.get('url','')}" if p.get("url") else ""))
    match = _sec("tham_khao", task_kind)["match"]
    if refs:
        report, done = replace_section(report, match, "\n".join(refs))
        if done:
            warns.append("Mục tham khảo đã thay bằng đúng paper đã tra về.")
    else:
        report, done = replace_section(
            report, match, "_Chưa tra được paper nào, không có tài liệu tham khảo để dẫn._")
        if done:
            warns.append("Đã xoá danh mục tham khảo vì không có paper thật nào.")
    if task_kind == "forecast":
        report = ("\n".join([
            "> 🔮 **PHÂN TÍCH DỰ BÁO — mọi con số trong bài là ƯỚC TÍNH, không phải "
            "số liệu đo được.** Kịch bản thay đổi khi giả định nền đổi.",
            "", report])).strip() + "\n"
    return report, warns


def _metadata_context(metadata, timeline) -> str:
    """Đoạn [METADATA]/[TIMELINE] chèn vào prompt literature (M3).
    Trống thì trả "" để prompt y hệt cũ. Cắt 6000 ký tự tổng."""
    parts = []
    if isinstance(metadata, list) and metadata:
        lines = []
        for m in metadata[:8]:
            if not isinstance(m, dict):
                continue
            claims = "; ".join(str(c)[:120] for c in (m.get("key_claims") or [])[:3])
            lines.append(f"- [{m.get('idx')}] ({m.get('type', '?')}): "
                         f"{(m.get('contribution') or '')[:150]}"
                         + (f" | khẳng định: {claims}" if claims else ""))
        if lines:
            parts.append("[METADATA TRÍCH XUẤT — dùng khẳng định này thay vì đoán "
                         "từ abstract]\n" + "\n".join(lines))
    if isinstance(timeline, dict) and (timeline.get("years") or timeline.get("narrative")):
        parts.append("[TIẾN TRIỂN THEO THỜI GIAN]\n"
                     + str(timeline.get("narrative") or "")[:300])
    if not parts:
        return ""
    return "\n\n" + "\n\n".join(parts)[:6000]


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
    reasoning: str = ""   # suy nghĩ thô của model (chỉ khi bật want_reasoning)
    output: str = ""      # câu trả lời thô (rút gọn, xem full trong artifact)


class Crew:
    """Chạy 1 nghiên cứu. Gọi `run()` trong QThread; xem tiến độ qua `log`."""

    def __init__(self, question: str, api_key: str, out_dir: Path | None = None,
                 allow_run: bool = False, timeout_s: int = 120, should_stop=None,
                 max_papers: int = 8, log=None, power: bool = False,
                 power_cap: int = 32768, power_step_timeout: int = 900,
                 chat_context: str = "", seed_papers: list | None = None,
                 task_kind: str = "research", want_reasoning: bool = False,
                 deep: bool = False, budget_mode: str = "balanced",
                 max_requests: int = 0):
        self.question = (question or "").strip()
        self.api_key = api_key
        # Loại nhiệm vụ: research (đầy đủ, có code) / paper / forecast (bỏ code).
        # Giá trị lạ → research để giữ hành vi cũ.
        self.task_kind = task_kind if task_kind in TASK_KINDS else "research"
        self.output_lang = detect_lang(self.question)  # bài viết theo ngôn ngữ câu hỏi
        # Budget mode (Ý tưởng 6 - Phase 1): eco / balanced / premium
        self.budget_mode = budget_mode if budget_mode in ["eco", "balanced", "premium"] else "balanced"
        # Hiện suy nghĩ AI: bật thì mỗi request xin reasoning về để hiện lên UI
        # (mặc định TẮT — tốn token, dễ làm câu trả lời dài bị cắt).
        self.want_reasoning = bool(want_reasoning)
        # Deep mode: pool ~150 (mỗi nguồn 18) + triage mercury trước vòng judge.
        # Tốn thêm ~4-6 request/lượt — chỉ bật khi cần đào sâu.
        self.deep = bool(deep)
        # Cờ chữ lạ: harden phát hiện chữ Hán thì reviewer bắt viết lại.
        self.cjk_found = False
        self.allow_run = allow_run
        self.timeout_s = int(timeout_s)
        self.should_stop = should_stop or (lambda: False)
        self.max_papers = max(1, min(int(max_papers), 20))
        # Trần request MỖI LƯỢT chạy. Đã rà toàn bộ `while` trong core/: không
        # có vòng lặp vô hạn nào (mọi vòng đều có biến đếm, mốc thời gian, hoặc
        # return/raise). Trần này là lớp phòng thủ cho thứ khác: một lượt chạy
        # hỏng vẫn có thể đốt hết 1000 request/ngày nếu các node cứ quay lại
        # việc đã làm. `0` = mặc định theo budget_mode.
        self.max_requests = int(max_requests) if int(max_requests or 0) > 0 else \
            int(config.CREW_BUDGET_MODES.get(budget_mode, {}).get("max_requests", 120))
        self.requests = 0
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

    def _charge(self) -> None:
        """Trừ 1 request vào trần lượt chạy. Tách riêng khỏi `ask` để test
        gọi thẳng được — gọi bên trong `ask` thì test phải monkeypatch `ask` và
        như vậy là test của cái giả, không phải của code thật."""
        self.requests += 1
        if self.max_requests and self.requests > self.max_requests:
            raise B.BudgetExhausted(
                "Đạt trần %d request cho một lượt chạy — dừng để không đốt hết "
                "hạn mức ngày." % self.max_requests)

    def ask(self, role: str, stage: str, messages: list[dict], want_tokens: int = 3000,
            max_try: int = 4) -> str:
        # Chặn TRƯỚC mỗi lần thử model: chỉ chặn ở request thành công thì một
        # vòng retry 4 model vẫn lách qua trần.
        self._charge()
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
        # Tương tự khi người dùng bật "Hiện suy nghĩ AI": xin reasoning về để HIỆN
        # lên UI (tốn token, mặc định tắt).
        exclude_rs = (not self.power) and (not self.want_reasoning)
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
                              note=f"{tok:,} token · {time.time() - t0:.1f}s{cut}",
                              reasoning=(stats.get("reasoning_text") or "")[:4000],
                              output=(out or "")[:4000])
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
                except Exception as e:  # noqa: BLE001
                    # Lỗi mạng thô (ChunkedEncodingError, ConnectionError, DNS...):
                    # chat_complete thường bọc thành RuntimeError, nhưng chunk stream
                    # vỡ giữa chừng văng thẳng exception gốc ra ngoài — gặp thật ở
                    # run live 2, làm sập cả lượt chạy. Coi như model lỗi thời vụ:
                    # khoá tạm rồi thử model khác, không bao giờ sập run vì 1 chunk.
                    # (CrewStopped/BudgetExhausted đã raise ở trên, không lọt vào đây.)
                    last_err = f"{type(e).__name__}: {e}"[:200]
                    B.BUDGET.record(model, False, stage=stage, err=last_err)
                    skip.add(model)
                    B.BUDGET.note_model_failure(model, 60.0)
                    self._log(stage, f"{B.ROLE_LABEL.get(role, role)} — thử model khác",
                              ok=False, model=model, calls=1,
                              seconds=round(time.time() - t0, 1),
                              note=f"lỗi mạng thô, {last_err[:120]}")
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

    # ======================= CHẶNG 1: tìm paper (cả 8 nguồn) =======================
    # Không tốn quota suy luận: chỉ gọi API tra paper.
    def stage1_papers(self) -> list[dict]:
        self._check_stop()
        t0 = time.time()
        queries = search_queries(self.question)
        lists: list[list[dict]] = []
        errors: list[str] = []
        seen_q = set()
        # Budget mode (Phase 1 - Ý tưởng 6): eco tra ít hơn, premium tra rộng
        # hơn. deep=True (checkbox cũ) vẫn ưu tiên cao nhất để giữ hành vi cũ.
        try:
            from .config import CREW_BUDGET_MODES as _MODES
            _pps = int(_MODES.get(getattr(self, "budget_mode", "balanced"), {}).get(
                "paper_per_source", 6))
        except Exception:
            _pps = 6
        # premium + deep checkbox: deep mode pool ~150 giữ nguyên
        if self.deep and getattr(self, "budget_mode", "balanced") == "premium":
            from .config import CREW_BUDGET_MODES as _M2
            _deep_flag = bool(_M2.get("premium", {}).get("deep_papers", True))
            per_source = DEEP_PER_SOURCE if _deep_flag else max(4, _pps)
        else:
            per_source = DEEP_PER_SOURCE if self.deep else max(1, min(_pps, 12))
        for qq in queries:
            if qq in seen_q:
                continue
            seen_q.add(qq)
            ps, errs = T.tool_search_papers(qq, per_source=per_source)
            lists.append(ps)
            errors += errs
        cand = T.merge_papers(lists)
        # Paper người dùng đã chọn ở trang chat/AI đi thẳng vào pool ứng viên
        # (đứng đầu để ưu tiên khi trùng) rồi vẫn qua các vòng lọc như thường —
        # không có đặc quyền qua mặt filter.
        pin_ids: set = set()
        if self.seed_papers:
            pin_ids = {str(p.get("id")) for p in self.seed_papers
                       if isinstance(p, dict)}
            cand = T.merge_papers([self.seed_papers, cand])
        full_n = len(cand)
        # Lưu cả pool thô (kèm nguồn gốc) để chẩn đoán nguồn nào đóng góp gì —
        # lượt chạy thật cho thấy có khi cả 8 nguồn đều trả về mà bước lọc chỉ giữ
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
                 "prefilter_topn": self.max_papers * PREFILTER_TOPN,
                 "candidates": pool_info}, ensure_ascii=False, indent=2))
        except Exception:
            pass
        # Vòng A rerank (0 request): chấm rẻ bằng code, chỉ top cho vòng B —
        # 8 nguồn × 2 truy vấn có thể ra ~100 ứng viên, judge LLM không đọc hết.
        pre_top = DEEP_PREFILTER_TOP if self.deep else self.max_papers * PREFILTER_TOPN
        cand = prefilter_candidates(cand, " ".join(queries),
                                    top_n=pre_top,
                                    pin_ids=pin_ids)
        if self.deep and len(cand) > 20:
            # Deep: triage mercury (score có probabilities, ~25 paper/request)
            # trước vòng judge — pool lớn mà judge hết thì vỡ quota.
            tri = mercury_triage(cand, self.question, self.api_key,
                                 topn=TRIAGE_TOPN, stop=self.should_stop)
            if tri:
                errors.append(f"deep triage: {len(cand)} → {len(tri)} (ngưỡng {TRIAGE_KEEP})")
                cand = tri
            else:
                errors.append("deep triage hỏng → judge thẳng kết quả prefilter")
        kept: list[dict] = []
        if cand:
            # Deep: judge cả top triage (40), không cắt ngọn ở 16 — nếu không
            # request triage thành vô ích (chấm xong vứt).
            _brief_top = TRIAGE_TOPN if self.deep else self.max_papers * PREFILTER_TOPN
            brief = T.brief_papers(cand, 400, _brief_top)
            batches = _chunks(brief, JUDGE_BATCH)
            raws = []
            batch_picks: list[dict] = []
            JSYS = ("Bạn lọc tài liệu nghiên cứu. CHẤM ĐIỂM từng paper 0-5 theo "
                    "mức liên quan TRỰC TIẾP tới câu hỏi (không phải lĩnh vực rộng):\n"
                    "5 = trả lời đúng câu hỏi; 4 = phương pháp/kết quả dùng được ngay; "
                    "3 = liên quan một phần (bối cảnh/kỹ thuật lân cận); "
                    "2 = gián tiếp (chỉ chung từ khoá); 1 = cùng lĩnh vực rộng; "
                    "0 = lạc đề hoàn toàn.\n"
                    "Ví dụ: câu hỏi về lịch sử phát triển mô hình ngôn ngữ mà gặp bài "
                    "về ứng dụng lâm sàng thì cho 0-1, DÙ abstract có chữ 'language model'.\n"
                    "Ngang điểm thì ưu tiên bài MỚI (2023+) và bài có venue/journal "
                    "rõ ràng hơn preprint không nguồn. Mỗi mục giữ lại BẮT BUỘC "
                    "có \"why\" 1 câu.\n"
                    "Chấm HẾT mọi mục trong danh sách, kể cả khi bạn nghĩ không cái "
                    "nào đạt — hệ thống tự lấy top điểm cao nếu thiếu.\n"
                    "CHỈ trả về JSON: {\"scored\":[{\"idx\":<số thứ tự>,"
                    "\"score\":0-5,\"why\":\"lý do, 1 câu\","
                    "\"claim\":\"phát hiện chính, 1 câu\"}]}\n"
                    + JSON_RULES)

            def _judge(chunk, tag):
                ans = self.ask("extract", "tim-paper", [
                    {"role": "system", "content": JSYS},
                    {"role": "user", "content":
                        f"Câu hỏi nghiên cứu: {self.question}\n\n"
                        f"Danh sách paper ({tag} — chấm hết {len(chunk)} mục, "
                        f"giữ tối đa {self.max_papers}):\n"
                        f"{json.dumps(chunk, ensure_ascii=False)}"},
                ], want_tokens=2500)
                # Lưu output thô để chẩn đoán vì sao giữ/bỏ (đã từng giữ 1 bài lạc đề
                # mà bỏ 10 bài đúng chủ đề — không có file này thì không biết được).
                raws.append(f"--- {tag} ---\n{ans}")
                return list(norm_keep(extract_json(ans, {}) or {}))

            try:
                for bi, chunk in enumerate(batches, 1):
                    batch_picks += _judge(chunk, f"đợt {bi}/{len(batches)}")
                self._write("01c_filter_raw.md", "\n\n".join(raws))
                cap = max(2, (self.max_papers + 1) // 2)  # không nguồn nào quá nửa
                judged_ids = {str(b.get("id")) for b in brief}
                kept_items, dropped = scored_keep({"scored": batch_picks},
                                                 self.max_papers,
                                                 max_per_source=cap)
                # So mỏng với pool GỐC (full_n), không phải pool sau prefilter/
                # triage — giữ 6/16 trông đủ, nhưng 6/100 thì thiếu (pool to mà
                # chỉ chấm 16 là do cắt ngọn, không phải do đủ bài tốt).
                thin_base = full_n
                if thin_base and len(kept_items) * 3 < thin_base:
                    # TỰ MỞ RỘNG (trần cứng 1 đợt/lượt): giữ < 1/3 pool thì tra bổ
                    # sung bằng truy vấn mở rộng rồi chấm RIÊNG phần mới (đợt cũ
                    # khỏi chấm lại), gộp chung khi lọc cuối.
                    kw_all = " ".join(queries)
                    extra_q = [q for q in expand_queries(self.question, kw_all)
                               if q not in queries]
                    new_lists = []
                    for qq in extra_q[:2]:
                        self._check_stop()
                        ps2, errs2 = T.tool_search_papers(qq, per_source=4)
                        new_lists.append(ps2)
                        errors += [f"mở rộng: {e}" for e in errs2]
                    full2 = T.merge_papers([cand, *new_lists])
                    pool2 = [p for p in full2 if str(p.get("id")) not in judged_ids]
                    pins = {str(p.get("id")) for p in (self.seed_papers or [])
                            if isinstance(p, dict)}
                    cand2 = prefilter_candidates(pool2, kw_all,
                                                top_n=self.max_papers, pin_ids=pins)
                    errors.append(f"mở rộng đợt 2: pool {len(cand)} → {len(full2)}, "
                                  f"chấm thêm {len(cand2)}")
                    try:
                        self._write("01b_pool.json", json.dumps(
                            {"queries": queries, "expand_queries": extra_q,
                             "per_source": dict(_Counter(p.get("source", "?")
                                                         for p in full2)),
                             "prefilter_topn": self.max_papers * PREFILTER_TOPN,
                             "candidates": [
                                 {"source": p.get("source", "?"),
                                  "title": (p.get("title") or "")[: 100],
                                  "year": (p.get("published") or "")[: 4],
                                  "citations": p.get("citations", 0)}
                                 for p in full2]}, ensure_ascii=False, indent=2))
                    except Exception:
                        pass
                    for chunk in _chunks(T.brief_papers(cand2, 400, self.max_papers),
                                        JUDGE_BATCH):
                        # idx đợt 2 phải TIẾP NỐI toàn cục (đợt 1 đã chiếm 1..N) —
                        # nếu không bước khớp `cand[i-1]` sẽ trỏ nhầm paper đợt 1.
                        for b in chunk:
                            b["idx"] = int(b.get("idx", 0)) + len(cand)
                        batch_picks += _judge(chunk, "mở rộng đợt 2")
                    cand = T.merge_papers([cand, cand2])  # giữ thứ tự: đợt 1 trước
                    self._write("01c_filter_raw.md", "\n\n".join(raws))
                    kept_items, dropped = scored_keep({"scored": batch_picks},
                                                     self.max_papers,
                                                     max_per_source=cap)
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
        # Cảnh báo theo SỐ PAPER MẠNH (score≥4), không theo tỷ lệ giữ/pool:
        # lọc kỹ pool rộng cũng ra tỷ lệ thấp — đó là selectivity tốt (lượt live
        # attention giữ 8/161 toàn paper đúng chủ đề vẫn bị gắn "mỏng" oan).
        if cand:
            _thin = assess_depth(kept, self.max_papers)
            if _thin:
                self.warnings.append(_thin)
        self._write("01_papers.json", json.dumps(kept, ensure_ascii=False, indent=2))
        note = "không cần request suy luận cho phần tra"
        if self.warnings:
            note = self.warnings[-1]
        if errors:
            note += f" · lỗi: {'; '.join(errors[:2])}"
        self._log("tim-paper", f"Tra {full_n} → giữ {len(kept)} paper",
                  ok=True, seconds=round(time.time() - t0, 1), note=note)
        return kept

    # ======================= CHẶNG 2: tổng hợp =======================
    def stage2_literature(self, focus: str = "", metadata=None,
                          timeline=None) -> str:
        """Rà soát tài liệu. `focus`: câu hỏi con từ Manager (crew_graph) để tài
        liệu có trọng tâm thay vì tổng hợp lan man. `metadata`/`timeline`
        (M3, optional): kết quả trích xuất có cấu trúc — có thì writer dùng số
        thật thay vì tóm tắt abstract; None thì viết như cũ (tương thích)."""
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
                + "Danh mục paper:\n" + "\n".join(digest)
                + _metadata_context(metadata, timeline)},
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

    # ======================= CHẶNG 5: chạy (đã tắt, chỉ nghiên cứu) =======================
    def stage5_run(self) -> dict:
        self._check_stop()
        self.results = {"ran": False,
                        "note": "Chế độ nghiên cứu khoa học: không thực thi code trong sandbox."}
        self._write("05_results.json", json.dumps(self.results, ensure_ascii=False, indent=2))
        self._log("chay", "Bỏ qua (chế độ nghiên cứu)", ok=True, note="không thực thi code")
        return self.results

    # ======================= CHẶNG 6: phân tích + chấm lần cuối =======================
    def stage6_analyse(self) -> str:
        self._check_stop()
        r = self.results or {}
        if not r.get("ran"):
            self.analysis = ("_Chưa chạy thí nghiệm nên chưa có kết quả để phân tích._\n"
                             "Nghiên cứu tập trung vào phân tích lý thuyết và tài liệu khoa học.")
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
                "về kết quả chạy thật. Khi nghi số hiệu paper (arXiv/DOI/năm) sai: chỉ "
                "nêu 'số hiệu [n] cần đối chiếu lại danh mục', không tự đưa ra mã thay "
                "thế, không tự điền mã arXiv 'đúng' từ trí nhớ. Trả về Markdown với "
                "các mục: "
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
        kind = self.task_kind
        # Danh sách paper tra về, đưa thẳng vào prompt: không có nó, model sẽ tự
        # bịa ra [1] "Smith, J. — arXiv:2310.12345" (đã xảy ra thật).
        reflist = "\n".join(
            f"[{i}] {p.get('title','').strip()} | {(p.get('authors') or ['?'])[0]} | "
            f"{(p.get('published') or '')[:4]} | {p.get('url','')}"
            for i, p in enumerate(self.papers, 1)) or "(không có paper nào)"
        role = "writer" if kind in ("paper", "forecast", "survey") else "reporter"
        struct = report_structure_text(kind)
        if kind == "paper":
            sys = (f"Viết BÀI BÁO KHOA HỌC hoàn chỉnh bằng {self.output_lang}, Markdown, "
                   "theo đúng cấu trúc sau (giữ nguyên tên mục, đúng thứ tự):\n"
                   + struct + "\n\n"
                   "QUY TẮC CỨNG (vi phạm làm bài báo bị loại):\n"
                   + (f"- Thí nghiệm CHƯA CHẠY. Mục '4. Kết quả và Thảo luận' chỉ được "
                      "tổng hợp từ tài liệu đã tra, KHÔNG được chứa số đo mới (không "
                      "% accuracy, không p-value). TUYỆT ĐỐI KHÔNG tự ra số hay vẽ "
                      "bảng số liệu.\n"
                      if not ran else
                      "- Chỉ được dùng đúng số liệu trong mục [KẾT QUẢ] dưới đây.\n")
                   + ("- Có file hình `figure.png` do code sinh ra: mục Kết quả phải có dòng "
                      "`![Kết quả thí nghiệm](figure.png)`.\n"
                      if r.get("has_figure") else "")
                   + f"- Trích dẫn chỉ được dùng số [n] có trong danh sách [{len(self.papers)} "
                     "paper] dưới đây, và mục 'Tài liệu tham khảo' phải liệt kê đúng danh "
                     "sách đó. KHÔNG được tự chế tác giả/năm/đường dẫn.\n"
                   "- Không dùng bảng Markdown.\n"
                   "- Không suy đoán: nếu tài liệu không nói, viết 'tài liệu chưa đề cập'.")
        elif kind == "forecast":
            sys = (f"Viết PHÂN TÍCH DỰ BÁO 5–10 NĂM bằng {self.output_lang}, Markdown, "
                   "theo đúng cấu trúc sau (giữ nguyên tên mục, đúng thứ tự):\n"
                   + struct + "\n\n"
                   "QUY TẮC CỨNG (vi phạm làm bài phân tích bị loại):\n"
                   "- Mọi con số đều là ƯỚC TÍNH — mỗi số phải kèm chữ 'ước tính' hoặc "
                   "khoảng (vd: 'khoảng 30–50%'). Cấm viết số như sự thật đã đo.\n"
                   "- Mục Kịch bản phải có ít nhất 3 kịch bản (cơ sở / lạc quan / bi quan), "
                   "mỗi kịch bản nêu rõ ĐIỀU KIỆN nào thì xảy ra.\n"
                    "- Cấm khẳng định chắc chắn về tương lai ('sẽ') — dùng 'có thể', "
                    "'dự kiến', 'nhiều khả năng'.\n"
                    f"- Trích dẫn chỉ được dùng số [n] có trong danh sách [{len(self.papers)} "
                    "paper] dưới đây, và mục 'Nguồn tham khảo' phải liệt kê đúng danh "
                    "sách đó. KHÔNG được tự chế tác giả/năm/đường dẫn.\n"
                    "- Không dùng bảng Markdown.")
        elif kind == "survey":
            sys = (f"Viết BÀI TỔNG QUAN NGHIÊN CỨU bằng {self.output_lang}, Markdown, "
                    "theo đúng cấu trúc sau (giữ nguyên tên mục, đúng thứ tự):\n"
                    + struct + "\n\n"
                    "QUY TẮC CỨNG (vi phạm làm bài tổng quan bị loại):\n"
                    "- Đây là tổng quan tài liệu, KHÔNG có thí nghiệm — không được "
                    "viết mục Thí nghiệm/Kết quả đo lường, không được bịa số "
                    "(không % accuracy, không p-value, không bảng số liệu). Số liệu "
                    "nào có thì phải là SỐ TRONG PAPER đã tra (kèm [n]), giữ nguyên "
                    "văn bản gốc.\n"
                    "- Mục '3. Phân tích và so sánh' phải chỉ ra điểm đồng thuận và "
                    "mâu thuẫn GIỮA CÁC PAPER, mỗi nhận định kèm [n].\n"
                    f"- Trích dẫn chỉ được dùng số [n] có trong danh sách [{len(self.papers)} "
                    "paper] dưới đây, và mục 'Tài liệu tham khảo' phải liệt kê đúng danh "
                    "sách đó. KHÔNG được tự chế tác giả/năm/đường dẫn.\n"
                    "- Không dùng bảng Markdown.\n"
                    "- Không suy đoán: nếu tài liệu không nói, viết 'tài liệu chưa đề cập'.")
        else:
            sys = (f"Viết BÁO CÁO NGHIÊN CỨU cuối cùng bằng {self.output_lang}, Markdown, "
                   "theo đúng cấu trúc sau (giữ nguyên tên mục, đúng thứ tự):\n"
                   + struct + "\n\n"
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
                   "- Không suy đoán: nếu tài liệu không nói, viết 'tài liệu chưa đề cập'.")
        user = (f"Câu hỏi: {self.question}\n\n"
                f"[RÀ SOÁT]\n{(self.literature or '')[:14000]}\n\n"
                + (f"[DỮ LIỆU THỰC TẾ]\n{(self.data_text or '')[:4000]}\n\n"
                   if (self.data_text or "").strip() else ""))
        if kind not in ("forecast", "survey"):
            user += (f"[KẾ HOẠCH]\n{(self.proposal or '')[:6000]}\n\n"
                     f"[KẾT QUẢ CHẠY] {'(thí nghiệm đã chạy, số liệu thật)' if ran else '(CHƯA CHẠY)'}\n"
                     f"{json.dumps(r.get('metrics') or {}, ensure_ascii=False)}\n\n"
                     f"[PHÂN TÍCH]\n{(self.analysis or '')[:6000]}\n\n")
        user += (f"[KIỂM CHỨNG]\n{(self.evidence or '')[:1500]}\n\n"
                 f"[CRITIC]\n{(self.review or '')[:5000]}\n\n"
                 + (f"[Ý TƯỞNG ĐÃ QUA CRITIC]\n{(self.ideas or '')[:4000]}\n\n"
                    if (self.ideas or "").strip() else "")
                 + (f"[YÊU CẦU SỬA CỦA REVIEWER — BẮT BUỘC ÁP DỤNG]\n"
                    f"{(self.reviewer_feedback or '')[:2000]}\n\n"
                    if (self.reviewer_feedback or "").strip() else "")
                 + f"[DANH SÁCH PAPER ĐÃ TRA VỀ — chỉ được trích dẫn trong này]\n{reflist}")
        out = self.ask(role, "bao-cao", [
            {"role": "system", "content": sys
             + f"\n- Chỉ dùng chữ {self.output_lang}: TUYỆT ĐỐI không chèn chữ Hán "
               "hay chữ nước ngoài khác (kể cả trong tên mục) — câu nào dính chữ "
               "lạ sẽ bị loại."
             + f"\n- Toàn bài chỉ dùng đúng {self.output_lang} (trừ thuật ngữ chuyên môn "
               "và tên riêng đã quốc tế hoá như Transformer, F1-score, arXiv ID): "
               "không lẫn câu/chữ ngôn ngữ khác, headings và câu chuyển ý viết đúng "
               "ngôn ngữ bài — lẫn một cụm tiếng Anh vào bài tiếng Việt (hay ngược "
               "lại) là lỗi trình bày."},
            {"role": "user", "content": user},
        ], want_tokens=8000)
        out, n_clean = clean_headings(out)
        if n_clean:
            self._log("bao-cao", "Dọn headings (bỏ desc/tag HTML model chèn)", ok=True,
                      note=f"{n_clean} headings")
        out, warns = harden_report(out, r, self.papers, self.question, kind)
        self.cjk_found = any("CHỮ LẠ" in w for w in warns)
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
            "budget_mode": getattr(self, "budget_mode", "balanced"),
            "task_kind": self.task_kind, "want_reasoning": self.want_reasoning,
            "warnings": list(self.warnings),
            "verdict": ctx.get("verdict", ""),
            "revise_rounds": ctx.get("revise_rounds", 0),
            "models": self.models_used,
            "papers": len(self.papers),
            "steps": [{"stage": s.stage, "title": s.title, "ok": s.ok, "model": s.model,
                       "seconds": s.seconds, "tokens": s.tokens, "note": s.note,
                       "reasoning": (s.reasoning or "")[:1500],
                       "output": (s.output or "")[:1500]}
                      for s in self.steps],
            "dir": str(self.dir),
            "has_report": bool(self.report),
        }
        self._write("run.json", json.dumps(summary, ensure_ascii=False, indent=2))
        storage.save_crew_run({k: summary[k] for k in
                               ("id", "question", "ts", "status", "error", "seconds",
                                "calls", "tokens", "reasoning_tokens", "power", "models",
                                "papers", "dir", "has_report", "task_kind", "verdict",
                                "revise_rounds", "warnings")})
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
