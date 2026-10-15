"""QC tất định cho `08_report.md`. 0 request, chỉ stdlib.

Bất biến quan trọng nhất: **KHÔNG BAO GIỜ báo động giả**. Một bộ quét báo động
giá làm người dùng bỏ dụng ngay, nên mọi quy tắc đều kèm phép loại trừ.

Xem spec: docs/superpowers/specs/2026-10-15-qc-polish-report-design.md
"""

import json
import re
import difflib
from pathlib import Path

# 8 loại lỗi. `severity` luôn ∈ {high, medium, low}.
KINDS = frozenset({
    "terminology", "unit", "precision", "claim_drift",
    "citation", "spelling", "formatting", "ref_mismatch",
})

_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}

# Số + đơn vị đứng ngay sau, ví dụ "15%" / "15.0 %" / "5 μg".
_NUM_UNIT = re.compile(r"(\d+(?:[.,]\d+)?)\s*([a-zA-Zµμ°%‰]*)")

# Đơn vị hay bị viết nhiều kiểu. Giá trị là dạng ĐÚNG.
_UNIT_CANON = {
    "ug": "μg", "µg": "μg", "μg": "μg",
    "mg": "mg", "kg": "kg", "g": "g",
    "kb": "KB", "mb": "MB", "gb": "GB", "tb": "TB",
    "ms": "ms", "s": "s", "h": "h",
    "cm": "cm", "mm": "mm", "km": "km", "m": "m",
}

# Nhóm đồng nghĩa: chỉ phủ miền công nghệ-AI/ML, đúng chủ đề app.
_TERMS = [
    {"AI", "trí tuệ nhân tạo"},
    {"CNN", "mạng tích chập"},
    {"RNN", "mạng hồi quy"},
    {"NLP", "xử lý ngôn ngữ tự nhiên"},
    {"LLM", "mô hình ngôn ngữ lớn"},
    {"ML", "học máy"},
    {"DL", "học sâu"},
    {"GPU", "bộ xử lý đồ hoạ"},
    {"CPU", "bộ xử lý trung tâm"},
    {"API", "giao diện lập trình ứng dụng"},
    {"DB", "cơ sở dữ liệu"},
    {"UI", "giao diện người dùng"},
    {"TTFT", "độ trễ token đầu tiên"},
    {"batch", "lô"},
    {"checkpoint", "điểm kiểm tra"},
]


def _mk(line: int, col: int, kind: str, excerpt: str, message: str,
        severity: str = "low", fix_hint: str = "") -> dict:
    return {"line": int(line), "col": int(col), "kind": kind,
            "excerpt": (excerpt or "")[:200], "message": message,
            "severity": severity, "fix_hint": fix_hint}


def _is_table_row(line: str) -> bool:
    return line.lstrip().startswith("|")


def _num_key(raw: str) -> tuple:
    """(15.0, '%') cho cả '15%' và '15.0%' — đó là lý do chúng phải gộp."""
    s = raw.replace(",", ".")
    try:
        val = float(s)
    except ValueError:
        return (raw, "")
    return (val,)


def scan_numbers(text: str, jargon: set[str] | None = None) -> list[dict]:
    """Gộp `precision` + `unit` + `terminology`.

    Bỏ qua dòng bảng (bắt đầu bằng `|`) — số nhiều chữ số trong bảng là chủ
    đích, báo ở đó là báo động giả.
    """
    ban = set(jargon or ())
    lines = (text or "").split("\n")
    out: list[dict] = []

    # ---- precision + unit -------------------------------------------------
    # key = (giá trị, đơn vị chuẩn) -> {cách viết: (line, col)}
    groups: dict[tuple, dict[str, tuple]] = {}
    for ln_no, line in enumerate(lines, 1):
        if _is_table_row(line):
            continue
        for m in _NUM_UNIT.finditer(line):
            raw_num, raw_unit = m.group(1), m.group(2)
            if not raw_unit:
                continue
            # Miễn cảnh báo ở MỨC TOKEN: jargon có thể liệt kê "ug" (đơn vị),
            # "15.0%" (cả cụm) hoặc "15.0" (số) — phải khớp cả ba.
            if (m.group(0) in ban or raw_num in ban or raw_unit in ban
                    or raw_unit.lower() in ban):
                continue
            canon = _UNIT_CANON.get(raw_unit.lower(), raw_unit)
            key = (_num_key(raw_num), canon)
            groups.setdefault(key, {}).setdefault(m.group(0), (ln_no, m.start() + 1))

    for (val, unit), variants in groups.items():
        # 1 cách viết = đã thống nhất. Chỉ báo khi CÓ MẤT HAI cách viết khác nhau.
        if len(variants) < 2:
            continue
        lit = sorted(variants)
        parts = [m for m in (_NUM_UNIT.fullmatch(x) for x in lit) if m]
        # `ug` vs `μg` → đơn vị GỐC khác (dù chuẩn hoá về cùng) → lỗi đơn vị.
        # `15` vs `15.0` → đơn vị gốc giống → lỗi độ chính xác số.
        raw_units = {(m.group(2) or "") for m in parts}
        kind = "unit" if len(raw_units) > 1 else "precision"
        message = ("Đơn vị viết không thống nhất cho cùng đại lượng"
                   if kind == "unit" else
                   "Độ chính xác số không thống nhất cho cùng đại lượng")
        hint = ("chọn một dạng '%s' cho toàn bài" % unit if kind == "unit"
                else "chọn một dạng số cho toàn bài")
        for text_form, (ln_no, col) in sorted(variants.items(), key=lambda kv: kv[1]):
            out.append(_mk(ln_no, col, kind, text_form, message,
                           severity="low", fix_hint=hint))

    # ---- terminology ------------------------------------------------------
    for grp in _TERMS:
        # Convention học thuật: viết tắt lần đầu "mô hình ngôn ngữ lớn (LLM)".
        # Báo ở đây là báo động giả — đúng thứ làm người dùng bỏ tool.
        caps = [t for t in grp if t.isascii() and t.isupper()]
        if len(caps) == 1:
            full = next((t for t in grp if t is not caps[0]), "")
            if full and re.search(r"%s\s*\(\s*%s\s*\)" % (re.escape(full),
                                                           re.escape(caps[0])),
                                  text or ""):
                continue
        present = [t for t in grp if t not in ban and _has_token(text, t)]
        if len(present) < 2:
            continue
        first = present[0]
        ln_no, col = _locate(text, first)
        out.append(_mk(
            ln_no, col, "terminology", " / ".join(present),
            "Cùng một khái niệm dùng nhiều cách viết: %s" % ", ".join(present),
            severity="low",
            fix_hint="chọn một dạng duy nhất, ví dụ '%s'" % first))
    return out


def _tok_re(token: str):
    return re.compile(r"(?<![A-Za-zÀ-ỹ])%s(?![A-Za-zÀ-ỹ])" % re.escape(token))


def _has_token(text: str, token: str) -> bool:
    """Có token như một TỪ RIÊNG, không phải chuỗi con.

    'AI' phải khớp 'AI và ...' nhưng KHÔNG khớp 'AIR' hay 'MAIN'.

    Cho phép CHỮ ĐẦU viết hoa khi đứng đầu câu — "Mô hình ngôn ngữ lớn" phải
    khớp từ điển "mô hình ngôn ngữ lớn". Chỉ đổi chữ đầu, không đổi cả từ:
    bỏ qua luật này thì toàn bộ thuật ngữ tiếng Việt ở đầu câu đều bị bỏ sót.
    """
    if _tok_re(token).search(text or ""):
        return True
    if token[:1].isalpha():
        return bool(_tok_re(token[0].swapcase() + token[1:]).search(text or ""))
    return False


def _locate(text: str, token: str) -> tuple[int, int]:
    for cand in (token, token[:1].swapcase() + token[1:] if token[:1].isalpha()
                 else token):
        m = _tok_re(cand).search(text or "")
        if m:
            before = (text or "")[:m.start()]
            return before.count("\n") + 1, m.start() - before.rfind("\n")
    return 1, 1


def body_only(text: str) -> str:
    """Cắt bỏ mục Tài liệu/Nguồn tham khảo.

    Danh mục tham khảo là danh sách tiêu đề paper, không phải văn xuôi — so
    câu ở đó ra những cặp gần trùng rất giống nhau và báo động giả. `crew
    .coverage_gaps` cắt theo đúng luật này; QC phải cắt giống hệt, nếu
    không hai bộ quét sẽ bất đồng về cùng một câu."""
    lines = (text or "").split("\n")
    cut = len(lines)
    for i, ln in enumerate(lines):
        if ln.startswith("## ") and "tham khảo" in ln.lower():
            cut = i
            break
    return "\n".join(lines[:cut])


def scan_claim_drift(text: str) -> list[dict]:
    """Hai câu gần trùng nhau nhưng kết luận lệch (cao/thap, tăng/giảm...).

    Chỉ xét câu ≥6 từ. Ngưỡng hẹp 0.75–0.92 để tránh bắt nhầm hai câu thật sự
    khác nhau; câu trùng lặp hoàn toàn (ratio ≥0.95) là lặp ý, không phải lỗi.
    """
    out: list[dict] = []
    # Phải giữ số DÒNG thật của từng câu: Task 4 dựng block quanh finding này,
    # trả (1,1) nghĩa là ghép nhầm đoạn.
    sents: list[tuple[str, int]] = []
    for ln_no, line in enumerate(body_only(text).split("\n"), 1):
        for s in re.split(r"(?<=[.!?])\s+", line):
            s = s.strip()
            if len(s.split()) >= 6:
                sents.append((s, ln_no))
    for i, (a, la) in enumerate(sents):
        for b, lb in sents[i + 1:]:
            r = difflib.SequenceMatcher(None, a, b).ratio()
            if not (0.75 <= r < 0.95):
                continue
            wa, wb = a.split(), b.split()
            if not wa or not wb or wa[-1].lower().strip(".,!?:;") == \
                    wb[-1].lower().strip(".,!?:;"):
                continue
            out.append(_mk(lb, 1, "claim_drift", a,
                           "Hai câu gần trùng nhau nhưng kết luận lệch nhau",
                           severity="medium",
                           fix_hint="thống nhất kết luận: '%s' hay '%s'"
                                    % (wa[-1], wb[-1])))
            break
    return out


def signature(findings: list[dict]) -> str:
    """Chữ ký phục vụ phát hiện KHÔNG HỘI TỤ.

    Cố tình BỎ `line`/`col`: polish luôn làm dịch dòng, nên giữ số dòng thì
    hai vòng lặp khác nhau luôn ra chữ ký khác nhau và vòng lặp không bao giờ
    dừng được."""
    return json.dumps(sorted({(f.get("kind", ""), f.get("message", ""))
                              for f in (findings or [])}), ensure_ascii=False)


def _sort(findings: list[dict]) -> list[dict]:
    return sorted(findings or [],
                  key=lambda f: (_SEVERITY_RANK.get(f.get("severity", "low"), 3),
                                 f.get("line", 0), f.get("col", 0)))


def severity_weight(findings: list[dict]) -> int:
    """Đếm lỗi đủ nặng để bào một vòng LLM. Lỗi `low` thì không."""
    return sum(1 for f in (findings or []) if f.get("severity") in ("high", "medium"))


# ---------------- spelling ----------------
# CHỈ so dấu và chỉ lỗi SAI CHỮ (thiếu/thêm phụ âm), không chứa biến thể chấp
# nhận được — báo "văn hoá" là "văn hóa" chỉ là gây nhiễu. Bảng nằm sẵn trong
# file, 0 request.
_SPELL: dict[str, str] = {
    "hiệu sất": "hiệu suất",
    "độ chính xá": "độ chính xác",
    "tương tấc": "tương tác",
    "hội tấc": "hội tác",
    "hiệu thực hoá": "hiện thực hóa",
    "lý do": "lý do",
}

_HEADING = re.compile(r"^(#{1,6})\s")
_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")
_TABLE_SEP = re.compile(r"^\s*\|[\s:|-]+\|\s*$")


def scan_text(text: str, jargon: set[str] | None = None,
              base_dir: Path | None = None) -> list[dict]:
    """`spelling` + `formatting`. Chỉ soi PHẦN THÂN — mục tham khảo không phải
    văn xuôi (xem `body_only`).

    `base_dir` là thư mục chứa file ảnh của báo cáo (thường là run dir). Mặc
    định lấy cwd — sai với báo cáo chạy từ chỗ khác nên `run_polish` phải truyền
    `base_dir` vào."""
    ban = set(jargon or ())
    lines = body_only(text).split("\n")
    out: list[dict] = []

    # ---- spelling ----
    for ln_no, line in enumerate(lines, 1):
        for wrong, right in _SPELL.items():
            if wrong == right or wrong in ban:
                continue
            m = _tok_re(wrong).search(line)
            if m:
                out.append(_mk(ln_no, m.start() + 1, "spelling", m.group(0),
                               "Viết sai: %s" % right, severity="low",
                               fix_hint="đổi '%s' thành '%s'" % (wrong, right)))

    # ---- formatting: heading nhảy bậc ----
    prev_lvl = 0
    for ln_no, line in enumerate(lines, 1):
        m = _HEADING.match(line)
        if not m:
            continue
        lvl = len(m.group(1))
        if prev_lvl and lvl > prev_lvl + 1:
            out.append(_mk(ln_no, 1, "formatting", line[:60],
                           "Tiêu đề nhảy bậc: h%d → h%d" % (prev_lvl, lvl),
                           severity="medium",
                           fix_hint="thêm bậc tiêu đề còn thiếu giữa h%d và h%d"
                                    % (prev_lvl, lvl)))
        prev_lvl = lvl

    # ---- formatting: $ không đóng ----
    if "\n".join(lines).count("$") % 2:
        out.append(_mk(1, 1, "formatting", "$",
                       "Công thức $...$ không đóng số dấu $",
                       severity="medium", fix_hint="đóng/thêm dấu $ còn thiếu"))

    # ---- formatting: ảnh trỏ file không tồn tại ----
    root = Path(base_dir) if base_dir else Path.cwd()
    for ln_no, line in enumerate(lines, 1):
        for m in _IMAGE.finditer(line):
            src = m.group(1)
            if "://" in src or src.startswith("data:"):
                continue
            if not (root / src).exists():
                out.append(_mk(ln_no, 1, "formatting", m.group(0),
                               "Ảnh trỏ file không tồn tại: %s" % src,
                               severity="high",
                               fix_hint="tạo file ảnh hoặc bỏ dòng ảnh"))

    out.extend(_scan_tables(lines))
    return _sort(out)


def _scan_tables(lines: list[str]) -> list[dict]:
    out: list[dict] = []
    i = 0
    while i < len(lines) - 1:
        if not (_is_table_row(lines[i]) and _TABLE_SEP.match(lines[i + 1])):
            i += 1
            continue
        ncol = len(lines[i].strip().strip("|").split("|"))
        i += 2
        while i < len(lines) and _is_table_row(lines[i]):
            cells = len(lines[i].strip().strip("|").split("|"))
            if cells != ncol:
                out.append(_mk(i + 1, 1, "formatting", lines[i].strip()[:60],
                               "Bảng lệch số cột: dòng có %d cột, tiêu đề có %d"
                               % (cells, ncol), severity="medium",
                               fix_hint="thêm/bớt ô cho khớp %d cột" % ncol))
            i += 1
    return out


def scan_citation(text: str, papers: list[dict]) -> list[dict]:
    """Trích dẫn vượt danh mục = bịa. Dùng lại `crew.coverage_gaps` — cùng luật
    với pipeline cũ, để hai bộ kiểm không bất đồng về cùng một câu."""
    from .crew import coverage_gaps
    cov = coverage_gaps(text or "", papers or [])
    return [_mk(1, 1, "citation", "[%d]" % n,
                "Trích dẫn [%d] vượt quá danh mục (%d tài liệu) — đây là trích "
                "dẫn BỊA" % (n, len(papers or [])), severity="high",
                fix_hint="xoá [n] hoặc thêm tài liệu tương ứng")
            for n in (cov.get("bad") or [])]


def scan(text: str, papers: list[dict] | None = None,
         jargon: set[str] | None = None,
         base_dir: Path | None = None) -> list[dict]:
    """Entry point duy nhất: gộp mọi bộ quét, xếp theo mức nghiêm trọng."""
    out = scan_numbers(text, jargon)
    out += scan_claim_drift(text)
    out += scan_text(text, jargon, base_dir)
    if papers is not None:
        out += scan_citation(text, papers)
    return _sort(out)