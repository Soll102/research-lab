# QC & Đánh bóng Báo cáo — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Thêm chuỗi chấm & sửa chất lượng cho `08_report.md` của crew — 8 bộ quét tất định, polish có kiểm soát, kiểm chứng reference qua Crossref, xuất BibTeX/RIS.

**Architecture:** Chuỗi hậu-xử lý 5 bước **nằm ngoài DAG crew** (`crew_graph.NODES` không đổi). Một lớp QC tất định (`crew_qc.py`, 0 request) là **trọng tái quyết "sạch"**; LLM chỉ đề xuất sửa và không có quyền kết luận.

**Tech Stack:** Python 3.11 · PySide6 6.11.2 · `requests` (đã có) · **không thêm dependency** — `crew_qc.py` chỉ dùng stdlib `re`, `unicodedata`, `difflib`.

**Spec:** `docs/superpowers/specs/2026-10-15-qc-polish-report-design.md` — plan này luôn đi cùng spec; người thực thi đọc cả hai.

---

## Global Constraints

Áp dụng cho **mọi** task, không cần lặp lại:

- **0 dependency mới.** `crew_qc.py` chỉ `re`, `unicodedata`, `difflib`. `crossref_lookup()` dùng `requests` (đã có).
- **Chỉ model free.** Model ID phải kết thúc `:free` **trừ** khi xuất hiện trong `budget.FREE_MODELS`. Cấm `inclusionai/ling-3.1-flash` (không có bản free, `budget.py:75-77`).
- **Mọi role trong `budget.ROLE_MODELS` phải ≥2 model** — bất biến có sẵn của repo.
- **Mọi LLM call qua `crew.ask()`** (`crew.py:1038`). Không gọi `services.chat_complete` trực tiếp.
- **Không sửa `crew_graph.NODES`.** Không sửa chữ ký `harden_report` / `coverage_gaps`.
- **0 request khi QC ra 0 lỗi.** Dừng ngay, xuất BibTeX, không gọi LLM.
- **Ngôn ngữ:** `keep` (mặc định, dùng `crew.output_lang`) · `en` · `bilingual`. `keep` không được ghi đè `output_lang`.
- **Trần 5 vòng.** Dừng sớm khi: signature lặp y hệt, hoặc lỗi `high`+`medium` giảm <30%.
- **Chạy test:** `cd python-app && python tests/test_core.py` — assert thuần, **không pytest**, không mạng, Qt `offscreen`.
- **Giữ nguyên chữ ký cũ** — mọi hàm sửa phải có default để call site cũ không đổi.

## Review Focus

Năm lớp rủi ro mà spec ngụ ý nhưng không task nào test tới. Mỗi dòng được ghim bằng test ở task sở hữu nó:

1. **Paper không có key `doi`** — dict OpenAlex (`services.py:600-614`) **không** có `doi`, Crossref (`services.py:669`) thì có. `ref_verify` phải **bỏ qua**, không được crash. → Task 3
2. **Crossref trả 429 hoặc timeout** — phải ghi *"chưa xác minh"*, **tuyệt đối không** ghi "đúng"; pipeline tiếp tục. Một ref không xác minh được không được bị tính là finding `high`. → Task 3
3. **`polish` trả về thiếu hoặc thừa marker `@@@BLOCK`** — phải giữ nguyên bản trước, tính 1 vòng hỏng, dừng loop. Không được ghép bản hỏng vào report. → Task 4
4. **`08_report.md` không tồn tại** hoặc rỗng — phải chặn **trước** mọi LLM call. → Task 6
5. **Bấm "Chấm & Sửa" hai lần liên tiếp** — lần hai phải đọc lại artifact của chính lần một, không đè `08_report.md` gốc. → Task 7

---

## Cấu trúc file

| File | Trách nhiệm |
|---|---|
| `core/crew_qc.py` **(mới)** | 8 bộ quét tất định + `signature()`. Thuần, không import `crew`/`services`/`budget` để tránh vòng phụ thuộc. |
| `core/crew_polish.py` **(mới)** | `ref_verify`, `to_bibtex`, `to_ris`, `polish`, `review`, `run_polish`. Orchestrator. |
| `core/services.py` (sửa) | `crossref_lookup(doi)` — tra theo DOI. **Khác** `fetch_crossref(query)` sẵn có (tra theo từ khoá). |
| `core/budget.py` (sửa) | Thêm `polish` + `polish_reviewer` vào 3 bảng. |
| `core/workers.py` (sửa) | `PolishWorker(QThread)` — UI không đứng hình. |
| `core/ui_main.py` (sửa) | Nút Chấm & Sửa, combo ngôn ngữ, panel findings, 4 nút export. |
| `tests/test_core.py` (sửa) | Block `12. QC & POLISH`. |

> **Sửa spec:** spec §14 không liệt kê `workers.py`. Thiếu nó thì `run_polish()` chạy trên UI thread và đóng băng cửa sổ. Task 7 thêm file này.

---

### Task 1: Bộ quét số & thuật ngữ

**Files:**
- Create: `python-app/core/crew_qc.py`
- Test: `python-app/tests/test_core.py` (block `12. QC & POLISH`, dòng ~3254, cuối file)

**Interfaces:**
- Consumes: không có — task đầu tiên.
- Produces:
  ```python
  Finding = dict          # {line:int, col:int, kind:str, excerpt:str, message:str, severity:str, fix_hint:str}
  KINDS: frozenset        # 8 giá trị kind
  def scan_numbers(text: str, jargon: set[str] | None = None) -> list[Finding]
  def scan_claim_drift(text: str) -> list[Finding]
  def signature(findings: list[Finding]) -> str
  ```
  `kind` ∈ `precision` · `unit` · `terminology` · `claim_drift`

- [ ] **Step 1: Viết test thất bại** — thêm block `12a` vào cuối `test_core.py`:

```python
print("[12a] QC so + thuat ngu")
from core import crew_qc as QC
_dirty = "# Ket qua\n\nMô hình tăng 15% hiệu năng.\nMô hình tăng 15.0% hiệu năng.\nMuc 5 ug, sau do 5 μg.\nAI thay cho trí tuệ nhân tạo.\n"
_p = QC.scan_numbers(_dirty)
_kinds = {f["kind"] for f in _p}
assert "precision" in _kinds, _p
assert "unit" in _kinds, _p
assert "terminology" in _kinds, _p
assert all(1 <= f["line"] <= 5 for f in _p), _p
assert all(f["col"] >= 1 for f in _p), _p
# fixture sach: KHONG duoc bao dong gia
_clean = "# Ket qua\n\nMô hình tăng 15% hiệu năng.\nDung lượng 5 μg.\nAI và trí tuệ nhân tạo.\n"
assert QC.scan_numbers(_clean) == [], QC.scan_numbers(_clean)
# so trong bang: 15.0% co chu dich, khong bao precision
_table = "| Nhom | Do tang |\n|---|---|\n| A | 15.0% |\n| B | 12.5% |\n"
assert QC.scan_numbers(_table) == [], QC.scan_numbers(_table)
# jargon thi duoc mien canh bao
assert QC.scan_numbers(_dirty, jargon={"15.0%", "ug"}) == []
# claim drift: cung mot claim, hai cach viet
_drift = "Ket luan: mo hinh nay co hieu qua cao.\n\nKet luan: mo hinh nay co hieu qua thap.\n"
assert any(f["kind"] == "claim_drift" for f in QC.scan_claim_drift(_drift)), "claim drift"
# signature bo so dong -> phai bang nhau duoi ke ca khi lech day
_a = [{"line": 3, "col": 1, "kind": "unit", "excerpt": "ug", "message": "M", "severity": "low", "fix_hint": "h"}]
_b = [{"line": 99, "col": 7, "kind": "unit", "excerpt": "ug", "message": "M", "severity": "low", "fix_hint": "h"}]
assert QC.signature(_a) == QC.signature(_b)
assert QC.signature(_a + [{"kind": "precision", "message": "Z"}]) != QC.signature(_a)
```

- [ ] **Step 2: Chạy, xác nhận FAIL**

Run: `cd python-app && python tests/test_core.py`
Expected: `ImportError: No module named 'core.crew_qc'`

- [ ] **Step 3: Viết `core/crew_qc.py`**

Skeleton đặt ở cuối file này dùng cho Task 2:

```python
"""QC tất định cho 08_report.md. 0 request, chỉ stdlib.

Nguyên tắc: KHÔNG BAO GIỜ báo động giả. Mỗi quy tắc đều kèm phép loại trừ;
một quét báo động giả làm người dùng bỏ dụng ngay.
"""
import re
import difflib

KINDS = frozenset({"terminology", "unit", "precision", "claim_drift", "citation",
                   "spelling", "formatting", "ref_mismatch"})
```

Các hàm cần viết (chữ ký ở Interfaces; thân tự do):

- `scan_numbers(text, jargon=None)` — gom `precision` + `unit` + `terminology`.
  - `precision`: nhóm theo cặp `(số, đơn vị)`; báo khi một nhóm có ≥2 kiểu viết số (`15%` vs `15.0%`). **Bỏ qua dòng nằm trong khối bảng** (dòng bắt đầu bằng `|`) — số nhiều chữ số ở bảng là chủ đích.
  - `unit`: map `ug`→`μg`, `µg`→`μg`, `C` (đứng riêng sau số)→`°C`, số + đơn vị thiếu khoảng trắng (`10kg`).
  - `terminology`: từ điển tĩnh ~60 cặp đồng nghĩa, chỉ phủ miền công nghệ-AI/ML. Báo khi **một khái niệm dùng nhiều hơn một cách viết**. Mọi mục trong `jargon` bị loại khỏi cả nhóm.
- `scan_claim_drift(text)` — tách văn bản thành câu qua `re.split(r"(?<=[.!?])\s+")`, chỉ xét câu ≥6 từ; nhóm các cặp có `difflib.SequenceMatcher(None, a, b).ratio()` trong khoảng `0.75..0.92` **và** khác nhau ở từ cuối. Báo `severity="medium"`.
- `signature(findings)` — `json.dumps(sorted({(f["kind"], f["message"]) for f in findings}), ensure_ascii=False)`. Phải `import json` ở đầu file.

- [ ] **Step 4: Chạy, xác nhận PASS**

Run: `cd python-app && python tests/test_core.py`
Expected: toàn bộ suite xanh, in ra `[12a] QC so + thuat ngu`

- [ ] **Step 5: Commit**

```bash
git add python-app/core/crew_qc.py python-app/tests/test_core.py
git commit -m "feat(qc): so do chinh xac, don vi, thuat ngu + chu ky khong hoi tu"
```

---

### Task 2: Bộ quét văn bản & trích dẫn

**Files:**
- Modify: `python-app/core/crew_qc.py`
- Test: `python-app/tests/test_core.py` (thêm block `12b` ngay sau `12a`)

**Interfaces:**
- Consumes: `Finding`, `KINDS` (Task 1).
- Produces:
  ```python
  def scan_text(text: str, jargon: set[str] | None = None) -> list[Finding]   # spelling + formatting
  def scan_citation(text: str, papers: list[dict]) -> list[Finding]
  def scan(text: str, papers: list[dict] | None = None,
           jargon: set[str] | None = None) -> list[Finding]   # HỢP TẤT CẢ, entry point duy nhất
  def severity_weight(findings: list[Finding]) -> int          # đếm high+medium
  ```

- [ ] **Step 1: Viết test thất bại**

```python
print("[12b] QC van ban + trich dan")
_bad = ("# T\n\n## Mat so\n\n## Ket luan\n\nbang sai cot.\n\n| a | b |\n|---|---|\n| 1 |\n"
        "cong thuc $x^2 khong dong.\n![](khong-ton-tai.png)\n")
_b = QC.scan_text(_bad)
assert any(f["kind"] == "formatting" for f in _b), _b
# heading nhay bac h1 -> h3
assert any("nhay bac" in f["message"] for f in _b), [f["message"] for f in _b]
# $ khong dong
assert any("$" in f["message"] for f in _b), [f["message"] for f in _b]
# anh tro file ton tai
assert any("khong ton tai" in f["message"] for f in _b), [f["message"] for f in _b]
# bang lech so cot
assert any("bang" in f["message"].lower() for f in _b), [f["message"] for f in _b]
# spelling: sai dau
assert any(f["kind"] == "spelling" for f in QC.scan_text("Ket qua cho thay khoa hoc ky thuat.")), "spelling"
# khoa thuat tu tieng anh khong bao spelling
assert QC.scan_text("Transformer architecture achieves SOTA performance.") == []
# trich dan bia: [9] khi chi co 2 paper
_papers = [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}]
_c = QC.scan_citation("Ket luan rat tot [1] va rat xau [9].", _papers)
assert len(_c) == 1 and _c[0]["kind"] == "citation" and _c[0]["severity"] == "high", _c
# trich dan hop le: khong bao
assert QC.scan_citation("Ket luan tot [1] va [2].", _papers) == []
# entry point hop nhat
assert set(QC.KINDS) == {"terminology","unit","precision","claim_drift","citation",
                         "spelling","formatting","ref_mismatch"}
_m = QC.scan("Ket qua cho thay. Ket luan [9].", _papers)
assert {f["kind"] for f in _m} >= {"spelling", "citation"}, _m
assert QC.severity_weight([{"severity": "high"}, {"severity": "low"}]) == 1
```

- [ ] **Step 2: Chạy, xác nhận FAIL**

Run: `cd python-app && python tests/test_core.py`
Expected: `AttributeError: module 'core.crew_qc' has no attribute 'scan_text'`

- [ ] **Step 3: Viết 3 hàm vào `core/crew_qc.py`**

- `scan_text(text, jargon=None)` →
  - **spelling**: bảng ngữ âm Việt tĩnh nhúng sẵn (dạng dict `sai_dung -> dung`); bỏ qua từ không nằm trong bảng, từ có ký tự không phải ASCII (thuật ngữ), và mọi mục `jargon`. Kiểm tra cả dấu thanh, dấu mũ, dấu nặng. `severity="low"`.
  - **formatting**: 5 quy tắc — heading nhảy bậc (`^#{1,6} `, so bậc liền kề), `$` lẻ (đếm `$` chưa escape trên toàn văn bản, phải chẵn), ảnh `![](...)` mà file không tồn tại (kiểm `Path(text_dir, src).exists()`), dòng bảng có số cột lệch so với dòng header, danh sách đánh số đứt quãng. `severity="medium"`, trừ ảnh hỏng thì `"high"`.
- `scan_citation(text, papers)` — gọi `crew.coverage_gaps(text, papers)`; mỗi phần tử `bad` sinh một finding `kind="citation", severity="high"` với `excerpt` là số trích dẫn. **Không** báo về `uncited` (thiếu trích dẫn là cảnh báo mềm, đưa vào `08_refcheck.md` chứ không phải lỗi chặn sạch).
- `scan(text, papers=None, jargon=None)` — nối `scan_numbers` + `scan_text` + `scan_claim_drift` + `scan_citation` (bỏ qua nếu `papers is None`), sắp xếp theo `(severity_rank, line)`.
- `severity_weight(findings)` — `sum(1 for f in findings if f["severity"] in ("high","medium"))`.

- [ ] **Step 4: Chạy, xác nhận PASS**

Run: `cd python-app && python tests/test_core.py`
Expected: xanh, in `[12b] QC van ban + trich dan`

- [ ] **Step 5: Commit**

```bash
git add python-app/core/crew_qc.py python-app/tests/test_core.py
git commit -m "feat(qc): quet chinh ta, markdown, trich dan + entry point scan()"
```

---

### Task 3: Kiểm chứng reference + xuất thư viện

**Files:**
- Modify: `python-app/core/services.py` (thêm `crossref_lookup` **sau** `fetch_crossref`, quanh dòng 672)
- Create: `python-app/core/crew_polish.py`
- Test: `python-app/tests/test_core.py` (block `12c`)

**Interfaces:**
- Consumes: `Finding` (Task 1).
- Produces trong `services.py`:
  ```python
  def crossref_lookup(doi: str) -> dict | None
      # None nếu 404 / rỗng; raise requests.HTTPError cho 429, timeout
      # -> {"doi","title","authors","year","venue","volume","pages"}
  ```
  Dùng đúng header sẵn có: `{"User-Agent": "NewsReports/1.0 (mailto:newsreports@local)"}`, `timeout=25`.
- Produces trong `crew_polish.py`:
  ```python
  def ref_verify(papers: list[dict], cited: list[int], stop=None) -> tuple[list[Finding], str]
  def to_bibtex(papers: list[dict], cited: list[int]) -> str
  def to_ris(papers: list[dict], cited: list[int]) -> str
  ```
  `ref_verify` trả `(findings, markdown_bảng)`. Chỉ trả về findings cho **mâu thuẫn đã xác nhận**; không xác minh được thì chỉ ghi vào markdown với cột `"chưa xác minh"`.

- [ ] **Step 1: Viết test thất bại**

```python
print("[12c] Kiem chung tham khao + xuat .bib/.ris")
from core import crew_polish as CP
import core.services as SV
_pp = [{"id": "a", "title": "Deep learning for X", "authors": ["Jane Roe"],
         "published": "2023-05-02", "venue": "Nature", "doi": "10.1/abc",
         "citations": 3},
        {"id": "b", "title": "Khong co DOI", "authors": ["B"], "published": "2020-01-01",
         "venue": "ICML", "citations": 0}]
# paper KHONG co key 'doi' (shape OpenAlex services.py:600) -> bo qua, khong crash
_f, _md = CP.ref_verify(_pp, [1, 2])
assert isinstance(_f, list) and isinstance(_md, str)
# doi rong -> khong doi chieu
assert not any(f["kind"] == "ref_mismatch" for f in _f), _f
# Crossref 429 -> KHONG bao 'dung', van tiep tuc
def _boom429(doi): raise SV.requests.HTTPError("429 Too Many Requests")
_old = SV.crossref_lookup; SV.crossref_lookup = _boom429
_f2, _md2 = CP.ref_verify(_pp, [1])
assert not any(f["severity"] == "high" for f in _f2), _f2
assert "chua xac minh" in _md2.lower() or "chưa xác minh" in _md2.lower(), _md2
# Crossref tra metadata -> bat mau thuan
def _wrong(doi): return {"doi": doi, "title": "Khac", "authors": ["Zed"],
                         "year": "1999", "venue": "", "volume": "", "pages": ""}
SV.crossref_lookup = _wrong
_f3, _md3 = CP.ref_verify(_pp, [1])
assert any(f["kind"] == "ref_mismatch" for f in _f3), _f3
SV.crossref_lookup = _old
# BibTeX / RIS chi lay paper DUOC TRICH
_bib = CP.to_bibtex(_pp, [1]); _ris = CP.to_ris(_pp, [1])
assert "@article" in _bib and "10.1/abc" in _bib, _bib
assert "Khong co DOI" not in _bib, _bib
assert "TY" in _ris and "ER" in _ris and "10.1/abc" in _ris, _ris
# escape dau BibTeX: '{' trong tieu de phai duoc escape
_br = CP.to_bibtex([{"title": "Tieu de {x} va 100% $y$",
                     "authors": ["Nguyen Van A"], "published": "2020-01-01"}], [1])
assert r"\{" in _br and r"\}" in _br, _br
assert r"\%" in _br and r"\$" in _br, _br
# key BibTeX bo dau / khoang trang
import re as _re                                        # noqa: E402  (re chua co san o test_core.py)
assert "@article{" in _br and _re.search(r"\{nguyen[^,]*,", _br), _br

- [ ] **Step 2: Chạy, xác nhận FAIL**

Run: `cd python-app && python tests/test_core.py`
Expected: `ImportError: No module named 'core.crew_polish'`

- [ ] **Step 3a: `crossref_lookup` trong `services.py`**

```python
def crossref_lookup(doi: str) -> dict | None:
    """Tra metadata Crossref theo DOI (khác fetch_crossref — cái đó tra theo
    từ khoá). None = không tìm thấy. Lỗi mạng ném ra để caller tự xử lý."""
```
Gọi `https://api.crossref.org/works/{doi}`, đọc `message`, rút `title` (`" ".join(w.get("title") or [])`), `authors` (list `"Given Family"`, tối đa 8 — **giữ nguyên cách ghép `f"{given} {family}".strip()` của `fetch_crossref` dòng 642**), `year` (từ `published.date-parts`, có fallback `published-print`/`published-online` như dòng 645-651), `venue` (`container-title`), `volume`, `pages`. Trả `None` nếu HTTP 404.

- [ ] **Step 3b: `crew_polish.py` — `ref_verify`, `to_bibtex`, `to_ris`**

File header đặt ở cuối cho Task 4 dùng lại:
```python
"""Hậu-xử lý QC + polish cho 08_report.md. Xem spec
docs/superpowers/specs/2026-10-15-qc-polish-report-design.md."""
import json, time
from pathlib import Path
```

- `ref_verify(papers, cited, stop=None)` — với mỗi chỉ số `i` trong `cited`: lấy `papers[i-1]`, đọc `doi = (p.get("doi") or "").strip()`. **Ràng buộc:** OpenAlex không có key `doi` (xem test 12c) — dùng `.get()` chứ không `p["doi"]`. Rỗng → dòng markdown với `"không có DOI"`, không gọi mạng. Có DOI → `services.crossref_lookup` trong `try`; `except` bất kỳ → dòng markdown `"chưa xác minh"`, **không** tạo finding. Ngủ 1.0 s giữa 2 lần gọi (Crossref polite pool). So sánh `title` bằng so khớp chuỗi con, `year` so số, `authors` so tên họ đầu tiên — lệch → finding `kind="ref_mismatch", severity="medium"`. Markdown là bảng cột: `#` · `Tiêu đề` · `Năm` · `Trạng thái` (`khớp` / `lệch` / `chưa xác minh` / `không có DOI`).
- `to_bibtex(papers, cited)` / `to_ris(papers, cited)` — chỉ xét `papers[i-1]` với `i ∈ cited`. Key BibTeX: `tac-gia-nho-nam` viết thường, ký tự lạ thay `-`. Escape `{` `}` `&` `%` `$` `#` `_` `~` `\` theo quy tắc BibTeX.

- [ ] **Step 4: Chạy, xác nhận PASS**

Run: `cd python-app && python tests/test_core.py`
Expected: xanh, in `[12c] Kiem chung tham khao + xuat .bib/.ris`

- [ ] **Step 5: Commit**

```bash
git add python-app/core/services.py python-app/core/crew_polish.py python-app/tests/test_core.py
git commit -m "feat(qc): crossref_lookup theo DOI + kiem chung + xuat BibTeX/RIS"
```

---

### Task 4: Vai trò model + `polish` ghép block

**Files:**
- Modify: `python-app/core/budget.py` (`ROLE_MODELS` ~dòng 111-178, `ROLE_LABEL` ~180, `ROLE_EFFORT` ~196)
- Modify: `python-app/core/crew_polish.py`
- Test: `python-app/tests/test_core.py` (block `12d`)

**Interfaces:**
- Consumes: `Finding` (Task 1), `CP` (Task 3).
- Produces:
  ```python
  # crew_polish
  def build_blocks(text: str, findings: list[Finding]) -> list[tuple[int, int, str]]   # (start, end, noi_dung), 1-based, đã gộp
  def polish(crew, text: str, findings: list[Finding], lang: str = "keep") -> str | None
      # None = thất bại (sai marker / rỗng) -> caller giữ bản cũ
  ```

- [ ] **Step 1: Viết test thất bại**

```python
print("[12d] Vai trò model + ghep block")
from core import budget as BG
for _r in ("polish", "polish_reviewer"):
    assert _r in BG.ROLE_MODELS, _r
    assert len(BG.ROLE_MODELS[_r]) >= 2, (_r, BG.ROLE_MODELS[_r])
    assert all(m.endswith(":free") for m in BG.ROLE_MODELS[_r]), BG.ROLE_MODELS[_r]
    assert BG.ROLE_MODELS[_r][0] == "dots-studio/dots-3-note-preview:free", BG.ROLE_MODELS[_r]
assert BG.ROLE_EFFORT["polish"] == "none"
assert BG.ROLE_EFFORT["polish_reviewer"] == "low"
# block: 3 dong loi lien nhau -> 1 block, +/-3 dong
_ln = ["dong 1", "dong 2 sai", "dong 3 sai", "dong 4 sai", "dong 5", "dong 6", "dong 7"]
_b = CP.build_blocks("\n".join(_ln), [{"line": 2, "kind": "unit", "message": "m"},
                                     {"line": 3, "kind": "unit", "message": "m"},
                                     {"line": 4, "kind": "unit", "message": "m"}])
assert len(_b) == 1 and _b[0][0] == 1 and _b[0][1] == 5, _b
# 2 loi xa nhau -> 2 block
_b2 = CP.build_blocks("\n".join(_ln), [{"line": 2, "kind": "unit", "message": "m"},
                                       {"line": 7, "kind": "unit", "message": "m"}])
assert len(_b2) == 2, _b2
# polish that bai -> tra None (khong phai chuoi rong)
class _BadCrew:
    def ask(self, *a, **k): return "khong co marker gi"
assert CP.polish(_BadCrew(), "a\nb\nc", [{"line": 2, "col": 1, "kind": "unit", "excerpt": "b",
                                           "message": "m", "severity": "low", "fix_hint": "h"}]) is None
```

- [ ] **Step 2: Chạy, xác nhận FAIL**

Run: `cd python-app && python tests/test_core.py`
Expected: `KeyError: 'polish'` hoặc `AttributeError: ... 'build_blocks'`

- [ ] **Step 3a: Thêm vai trò vào `budget.py`**

Thêm vào `ROLE_MODELS` (đặt ngay sau khối `reviewer`, dòng 165):
```python
    # QC & polish (spec 2026-10-15). Xếp theo SỐ ĐO đã ghi ở dòng 97-110,
    # không theo cảm tính: dots-3-note là model duy nhất đo 7/7 ở cả writer
    # lẫn reviewer. Cấm ling-3.1-flash (không có bản :free).
    "polish": ["dots-studio/dots-3-note-preview:free",
               "apodex/apodex-1.1-mini:free",
               "google/gemma-4-31b-it:free"],
    "polish_reviewer": ["dots-studio/dots-3-note-preview:free",
                        "apodex/apodex-1.1-mini:free",
                        "inclusionai/ling-3.0-flash-sante:free"],
```
`ROLE_LABEL`: `"polish": "Sửa lỗi báo cáo", "polish_reviewer": "Duyệt chất lượng"`.
`ROLE_EFFORT`: `"polish": "none", "polish_reviewer": "low"`.

- [ ] **Step 3b: `build_blocks` và `polish`**

- `build_blocks(text, findings)` — tách `text.split("\n")`. Với mỗi finding lấy khoảng `[max(1, line-3), min(n, line+3)]`; sắp xếp; **gộp các khoảng chồng hoặc liền nhau** thành một; trả list `(start, end, "\n".join(lines[start-1:end]))`.
- `polish(crew, text, findings, lang="keep")` — dựng prompt theo §9 của spec (hệt khối trong spec). Truyền `crew.ask("polish", "cham-sua", msgs, want_tokens=2000)`. Parse output bằng `re.findall(r"@@@BLOCK (\d+)\n(.*?)\n@@@END \1", out, re.S)`.
  - **Trả `None` nếu**: không tìm thấy marker nào, hoặc **số block trả về ≠ số block gửi đi**.
  - Nếu hợp lệ: ghép ngược — `lines[:start-1] + new + lines[end:]` cho từng block, cắt-ghép theo `start` tăng dần.
  - `lang="keep"` → **không** ghi ràng buộc ngôn ngữ mới vào prompt (giữ nguyên `crew.output_lang`). `lang="en"` → thêm câu yêu cầu viết lại bằng Nature-style English. `lang="bilingual"` → yêu cầu dịch song ngữ.

- [ ] **Step 4: Chạy, xác nhận PASS**

Run: `cd python-app && python tests/test_core.py`
Expected: xanh, in `[12d] Vai tro model + ghep block`

- [ ] **Step 5: Commit**

```bash
git add python-app/core/budget.py python-app/core/crew_polish.py python-app/tests/test_core.py
git commit -m "feat(qc): vai tro polish/polish_reviewer + ghep block co kiem soat marker"
```

---

### Task 5: `review` chấm 4 tiêu chí

**Files:**
- Modify: `python-app/core/crew_polish.py`
- Test: `python-app/tests/test_core.py` (block `12e`)

**Interfaces:**
- Consumes: `Finding` (Task 1), `build_blocks` (Task 4).
- Produces:
  ```python
  def review(crew, text: str, prev: list[Finding]) -> dict
      # {"score": int, "criteria": {"chinh_ta":0-5,"noi_dung":0-5,"trinh_bay":0-5,
      #  "nhat_quan":0-5}, "verdict": "Clean"|"Revise", "remaining": [Finding], "must_fix": [str]}
      # JSON hop le -> tra dict; JSON hong -> {"score":0,"verdict":"Revise","remaining":prev,"must_fix":["reviewer tra ve JSON khong hop le"]}
  ```
  **Đây là đường DUY NHẤT `polish` gọi ra JSON — đừng tái dùng `crew_reasoning` để giữ dependency sạch.**

- [ ] **Step 1: Viết test thất bại**

```python
print("[12e] Review 4 tieu chi")
_ok = json.dumps({"score": 18, "criteria": {"chinh_ta": 5, "noi_dung": 5, "trinh_bay": 4, "nhat_quan": 4},
                  "verdict": "Clean", "remaining": [], "must_fix": []})
class _GoodCrew:
    def ask(self, *a, **k): return _ok
_r = CP.review(_GoodCrew(), "bao cao", [])
assert _r["score"] == 18 and _r["verdict"] == "Clean", _r
class _BadCrew:
    def ask(self, *a, **k): return "xin loi, toi khong the tra loi"
_prev = [{"line": 1, "col": 1, "kind": "unit", "excerpt": "ug", "message": "m",
          "severity": "high", "fix_hint": "h"}]
_r2 = CP.review(_BadCrew(), "b", _prev)
assert _r2["verdict"] == "Revise" and _r2["remaining"] == _prev, _r2
assert _r2["criteria"]["chinh_ta"] == 0, _r2
```

> Nếu `json` chưa có sẵn ở scope block `12`, thêm `import json` trong `test_core.py`.

- [ ] **Step 2: Chạy, xác nhận FAIL**

Run: `cd python-app && python tests/test_core.py`
Expected: `AttributeError: module 'core.crew_polish' has no attribute 'review'`

- [ ] **Step 3: Viết `review`**

Prompt yêu cầu JSON đúng khung trên, kèm `prev` (danh sách lỗi lần trước) để reviewer biết đã sửa được gì. Parse: bọc `json.loads` trong `try`, lỗi → trả fallback như Interfaces. **`Clean` chỉ được chấp nhận khi `remaining == []`** — nếu model nói `Clean` mà vẫn còn `remaining`, ép `verdict = "Revise"`. Không cần `crew._check_stop` ở đây (loop gọi).

- [ ] **Step 4: Chạy, xác nhận PASS**

Run: `cd python-app && python tests/test_core.py`
Expected: xanh, in `[12e] Review 4 tieu chi`

- [ ] **Step 5: Commit**

```bash
git add python-app/core/crew_polish.py python-app/tests/test_core.py
git commit -m "feat(qc): review 4 tieu chi, fallback khi JSON hong"
```

---

### Task 6: `run_polish` — vòng lặp và quy tắc dừng

**Files:**
- Modify: `python-app/core/crew_polish.py`
- Test: `python-app/tests/test_core.py` (block `12f`)

**Interfaces:**
- Consumes: `scan` / `severity_weight` / `signature` (Task 1–2), `ref_verify` / `to_bibtex` / `to_ris` (Task 3), `polish` (Task 4), `review` (Task 5), `crew.harden_report` / `crew.coverage_gaps` (đã có).
- Produces:
  ```python
  def run_polish(question: str, api_key: str, run_dir: Path, task_kind: str = "research",
                 lang: str = "keep", max_rounds: int = 5, stop=None, log=None) -> dict
      # Trả {"status","clean","rounds","stop_reason","findings_left","report",
      #        "qc_path","refs_path","bib_path","ris_path","warnings"}
      # status ∈ "ok" | "error"; clean = (qc.findings == []) — do CODE quyet.
  ```

- [ ] **Step 1: Viết test thất bại**

```python
print("[12f] Vong lap + quy tac dung")
# tempfile, Path, json da import san o dau test_core.py (dong 19-24)
from pathlib import Path as _P                              # noqa: E402  (alias de doc ro)
_d = tempfile.mkdtemp()
_r = CP.run_polish("q", "k", _P(_d))
assert _r["status"] == "error" and _r["stop_reason"] == "thieu_08_report", _r
# trang san, QC sach -> 0 request, sach ngay
(_P(_d) / "08_report.md").write_text("# T\n\nKet luan tot.\n", encoding="utf-8")
_calls = []
class _C:
    def ask(self, *a, **k):
        _calls.append(a); return "@@@BLOCK 1\nx\n@@@END 1"
    def _log(self, *a, **k): pass
    def _check_stop(self): pass
    # PHAI co: run_polish goi harden_report sau MOI vong polish (spec P2)
    def harden_report(self, report, results, papers, question="", task_kind="research"):
        return report, []
    def _write(self, n, t):
        (_P(_d) / n).write_text(t, encoding="utf-8"); return _P(_d) / n
_cp = _C(); _cp.papers = []; _cp.report = ""
_r1 = CP.run_polish("q", "k", _P(_d), crew=_cp)
assert _r1["clean"] is True and _calls == [], (_r1, _calls)
assert _P(_d, "08_qc.json").exists() and _P(_d, "09_bibliography.bib").exists()
# khong bao gio de 08_report.md goc
assert _P(_d, "08_report.md").read_text(encoding="utf-8") == "# T\n\nKet luan tot.\n"
# --simulate: loi lap nguyen van -> dung sau 2 vong
_d2 = tempfile.mkdtemp()
(_P(_d2) / "08_report.md").write_text("| a | b |\n|---|---|\n| 1 |\ncong thuc $x khong dong.\n",
                                       encoding="utf-8")
_n = {"i": 0}
class _C2(_C):
    def ask(self, *a, **k):
        _n["i"] += 1
        if a[0] == "polish":
            return "@@@BLOCK 1\n| a | b |\n|---|---|\n| 1 |\n| 2 |\ncong thuc $x$ dong.\n@@@END 1"
        return json.dumps({"score": 10, "criteria": {"chinh_ta": 2, "noi_dung": 3,
                                                     "trinh_bay": 2, "nhat_quan": 3},
                           "verdict": "Revise", "remaining": [], "must_fix": ["a"]})
_r2 = CP.run_polish("q", "k", _P(_d2), crew=_C2())
assert _r2["clean"] is True, _r2
# tran 5 vong: sau moi vong van con loi -> dung, khong duot 5
_d3 = tempfile.mkdtemp()
(_P(_d3) / "08_report.md").write_text("cong thuc $x khong dong.\n", encoding="utf-8")
_m = {"i": 0}
class _C3(_C):
    def ask(self, *a, **k):
        _m["i"] += 1
        return ("@@@BLOCK 1\ncong thuc $x khong dong.\n@@@END 1" if a[0] == "polish"
                else json.dumps({"score": 5, "criteria": {"chinh_ta": 1, "noi_dung": 1,
                                                          "trinh_bay": 1, "nhat_quan": 1},
                                "verdict": "Revise", "remaining": [], "must_fix": ["b"]}))
_r3 = CP.run_polish("q", "k", _P(_d3), crew=_C3())
assert _r3["rounds"] == 5, _r3
assert _m["i"] == 10, _m   # 5 x (polish + review) — KHONG duot
# polish tra ve rac -> giu ban cu, dung, khong ghep
_d4 = tempfile.mkdtemp()
(_P(_d4) / "08_report.md").write_text("cong thuc $x khong dong.\n", encoding="utf-8")
class _C4(_C):
    def ask(self, *a, **k):
        return "khong co marker" if a[0] == "polish" else json.dumps(
            {"score": 1, "criteria": {"chinh_ta": 1, "noi_dung": 1, "trinh_bay": 1, "nhat_quan": 1},
             "verdict": "Revise", "remaining": [], "must_fix": ["c"]})
_r4 = CP.run_polish("q", "k", _P(_d4), crew=_C4())
assert _r4["clean"] is False, _r4
assert _P(_d4, "08_report.md").read_text(encoding="utf-8") == "cong thuc $x khong dong.\n"
```

- [ ] **Step 2: Chạy, xác nhận FAIL**

Run: `cd python-app && python tests/test_core.py`
Expected: `TypeError: run_polish() got an unexpected keyword argument 'crew'`

- [ ] **Step 3: Viết `run_polish`**

**Thêm tham số `crew=None` vào chữ ký** (bắt buộc — test cần inject):
- `crew is None` → tự dựng: `from .crew import Crew; crew = Crew(question, api_key, out_dir=Path(run_dir), log=log)`.
- Ngay sau đó: `crew.papers = papers` (đọc `01_papers.json` nếu có, không thì `[]`), `crew.report = <nội dung 08_report.md>`. `run_polish` **không** gọi `crew.run()`.

Thứ tự thực thi:
1. Đọc `Path(run_dir, "08_report.md")`. Thiếu/rỗng → trả `{"status":"error","stop_reason":"thieu_08_report", ...}` **trước** mọi thứ khác.
2. `qc = QC.scan(report, crew.papers)` → `crew._write("08_qc.json", json.dumps(qc, ensure_ascii=False, indent=2))`. **`qc.findings` rỗng → nhảy tới bước 8 (xuất thư viện) với `rounds=0`.**
3. `from .crew import coverage_gaps` → `cited = coverage_gaps(report, crew.papers)["cited"]`. Dùng để (a) chỉ kiểm reference **thực sự được trích**, và (b) dựng `build_blocks` sau này. `coverage_gaps` là hàm module, **không** gọi qua `crew` → không cần stub.
4. `ref_f, ref_md = ref_verify(crew.papers, cited, stop=stop)` → `crew._write("08_refcheck.md", ref_md)`; gộp `ref_f` vào `qc.findings`.
5. Vòng lặp đúng như khối trong spec §6, với các biến thể bắt buộc:
   - `prev_sig`, `prev_n`, `round` khởi tạo `None, 0, 0`.
   - **Mỗi vòng dùng `crew._check_stop()`** và `stop` flag.
   - Sau `polish()` trả `None` → `crew._log("cham-sua", "Polish trả về sai định dạng, giữ bản trước", ok=False)`; **thoát vòng lặp** với `stop_reason="polish_malformed"`, `clean=False`.
   - Sau mỗi `polish` thành công: `report, warns = crew.harden_report(report, {}, crew.papers, question, task_kind)`; nếu `coverage_gaps(report, crew.papers)["bad"]` không rỗng → **hoàn nguyên về biến `prev_report`**, ghi finding `kind="citation", severity="high"`, và `_log` cảnh báo.
   - `review()` rồi `crew._write("08_review_polish.json", json.dumps(rv, ensure_ascii=False, indent=2))`.
   - `qc = QC.scan(report, crew.papers)` lại.
6. Sau vòng lặp: `clean = (qc.findings == [])` — **chỉ code mới quyết**.
7. `crew._write("08_report_polished.md", report)` **chỉ khi `rounds > 0`**.
8. `crew._write("09_bibliography.bib", to_bibtex(...))` và `"09_bibliography.ris"`.
9. Trả dict theo Interfaces, kèm `"findings_left": len(qc.findings)` và `"warnings"` gom từ `harden_report`.

**Không bao giờ** ghi đè `08_report.md` — người dùng phải luôn có bản gốc để đối chiếu.

- [ ] **Step 4: Chạy, xác nhận PASS**

Run: `cd python-app && python tests/test_core.py`
Expected: xanh, in `[12f] Vong lap + quy tac dung`

- [ ] **Step 5: Commit**

```bash
git add python-app/core/crew_polish.py python-app/tests/test_core.py
git commit -m "feat(qc): run_polish — vong lap 5, quy tac dung, harden sau moi vong"
```

---

### Task 7: UI — nút Chấm & Sửa, panel, export

**Files:**
- Modify: `python-app/core/workers.py` (thêm `PolishWorker` sau `CrewWorker`, dòng 105)
- Modify: `python-app/core/ui_main.py` (`_build_crew_page` dòng 1083, `_on_crew_done` dòng 1522, vùng export dòng 1249-1263)
- Test: `python-app/tests/test_core.py` (block `12g`, dùng `QT_QPA_PLATFORM=offscreen`)

**Interfaces:**
- Consumes: `CP.run_polish` (Task 6).
- Produces:
  ```python
  # workers.py
  class PolishWorker(QThread):
      step = Signal(object); done = Signal(object)
      def __init__(self, question: str, api_key: str, run_dir: str, stop_flag: dict,
                   task_kind: str = "research", lang: str = "keep", max_rounds: int = 5)
  ```
  Trong `run()`: dựng `Crew`, đặt `.papers`/`.report`, gọi `CP.run_polish(...)`, `self.done.emit(result)`; `except` → `self.done.emit({"status":"error","error":str(e),"steps":[]})` — **giữ nguyên cách làm của `CrewWorker.run()` dòng 98-105**.
  ```python
  # ui_main.py — thuộc tính mới trên MainWindow
  self._polish_worker  self._polish_result
  def _on_polish_start(self)      def _on_polish_step(self, step)
  def _on_polish_done(self, result: dict)
  def _render_polish_findings(self, findings: list[dict])
  ```

- [ ] **Step 1: Viết test thất bại**

```python
print("[12g] UI polish")
assert hasattr(win, "btn_polish"), "thieu nut Cham & Sua"
assert hasattr(win, "cbo_polish_lang"), "thieu combo ngon ngu"
assert hasattr(win, "spn_polish_rounds"), "thieu spinbox so vong"
assert hasattr(win, "_polish_worker")
# combo chi 3 lua chon va mac dinh 'keep'
assert win.cbo_polish_lang.count() == 3, win.cbo_polish_lang.count()
assert win.cbo_polish_lang.currentData() == "keep"
# KHONG co combo model (chi model free)
assert not hasattr(win, "cbo_polish_model"), "khong duoc co combo model"
# trang crew van dung — b_exp/b_pdf la bien CUC BO trong _build_crew_page
# (ui_main.py:1256-1263), khong assert attribute cho chung
for _n in ("btn_crew_run", "btn_crew_stop", "_read_crew_artifacts",
           "_export_crew_report", "_on_crew_done"):
    assert hasattr(win, _n), _n
# render findings khong crash khi rong / khong co 'severity'
win._render_polish_findings([])
win._render_polish_findings([{"kind": "unit", "line": 1, "message": "m"}])
```

- [ ] **Step 2: Chạy, xác nhận FAIL**

Run: `cd python-app && python tests/test_core.py`
Expected: `AssertionError: thieu nut Cham & Sua`

- [ ] **Step 3a: `PolishWorker` trong `workers.py`**

Sao chép nguyên văn khuôn của `CrewWorker` (`workers.py:65-105`): `self.args = dict(...)`, `should_stop=lambda: bool(stop_flag.get("stop", False))`, `run()` bọc `try/except Exception` và `done.emit({...})`. Không thêm signal mới.

- [ ] **Step 3b: UI trong `ui_main.py`**

Trong `_build_crew_page`, chèn ngay **dưới** hàng `foot` (sau `b_pdf`, dòng 1263) để nằm cạnh nút export:
- `QPushButton("Chấm & Sửa (QC)")`, `objectName="primary"`, `clicked → _on_polish_start`.
- `QComboBox` id `cbo_polish_lang`, itemData: `("Giữ ngôn ngữ hiện có", "keep")`, `("Nature-style English", "en")`, `("Song ngữ VI⇄EN", "bilingual")`.
- `QSpinBox` id `spn_polish_rounds`, `setRange(1, 5)`, `setValue(5)`.
- `QPushButton("Xuất BibTeX")` và `QPushButton("Xuất RIS")` — **luôn disabled**, chỉ bật sau khi có kết quả.

Trong `__init__` (`ui_main.py:311-324` khối khởi tạo trang) thêm `self._polish_worker = None; self._polish_result = {}`.

`_on_polish_start` — chặn theo thứ tự: (1) `_crew_run_dir` rỗng → `_log` cảnh báo và `return`; (2) `_polish_worker is not None and .isRunning()` → `return`; (3) lấy key qua `storage.get_setting("openrouter_key", "")` — rỗng thì báo và `return`; (4) disable `btn_polish`, `btn_crew_run`; (5) tạo `PolishWorker` với `{"stop": False}`, nối `step → _on_polish_step` (tái dùng `_on_crew_step`) và `done → _on_polish_done`, rồi `.start()`.

`_on_polish_done` — `btn_polish`/`btn_crew_run` enable lại; lưu `self._polish_result = result`; nếu `status == "error"` → hiện lỗi, `return`; `self._render_polish_findings(...)` từ `QC` đọc lại `08_qc.json` trong `_crew_run_dir`; bật 2 nút export; `self._read_crew_artifacts(self._crew_run_dir)` để vẽ lại danh sách artifact có file mới.

`_render_polish_findings(findings)` — `QTreeWidget`/`QVBoxLayout` đơn giản, nhóm theo `severity` (`high` → `medium` → `low`), mỗi dòng `f"{line}: {message}"`, `setToolTip(f["excerpt"])`; sắp xếp `line` tăng dần. Phải chịu được finding thiếu `severity` (test 12g) — dùng `.get("severity", "low")`.

Hai handler export ghi `self._polish_result["bib_path"]` / `["ris_path"]` ra `QFileDialog` tương ứng, theo đúng mẫu `_export_crew_report` (`ui_main.py:1619`).

- [ ] **Step 4: Chạy, xác nhận PASS**

Run: `cd python-app && python tests/test_core.py`
Expected: xanh, in `[12g] UI polish`

- [ ] **Step 5: Commit**

```bash
git add python-app/core/workers.py python-app/core/ui_main.py python-app/tests/test_core.py
git commit -m "feat(ui): nut Cham & Sua, combo ngon ngu, panel findings, export .bib/.ris"
```

---

### Task 8: Kiểm thử end-to-end và tài liệu

**Files:**
- Test: `python-app/tests/test_core.py` (block `12h`)
- Modify: `python-app/README.md`, `python-app/IMPLEMENTATION.md`

**Interfaces:**
- Consumes: mọi thứ từ Task 1–7.
- Produces: không có API mới. Block test `12h` là bảo vệ hồi quy cho tương lai.

- [ ] **Step 1: Viết test thất bại**

```python
print("[12h] E2E chuoi QC -> polish -> export")
_d = tempfile.mkdtemp()
_dl = Path(_d, "01_papers.json")
_dl.write_text(json.dumps([
    {"id": "p1", "title": "Scaling laws for neural language models",
     "authors": ["Kaplan et al"], "published": "2020-01-01",
     "venue": "arXiv", "doi": "", "citations": 100}], ensure_ascii=False), encoding="utf-8")
Path(_d, "08_report.md").write_text(
    "# Bao cao\n\n## Ket luan\n\nMô hình đạt 15% va 15.0% hieu qua [1].\n"
    "AI la trí tuệ nhan tao.\n\n## Tai lieu tham khao\n\n[1] Kaplan et al.\n",
    encoding="utf-8")
_orig = Path(_d, "08_report.md").read_text(encoding="utf-8")
class _Crew:
    report = _orig
    def __init__(self, d=_d):
        self.written = {}
        self.dir = _P(d)
        self.papers = json.loads(_dl.read_text(encoding="utf-8"))
    def _log(self, *a, **k): pass
    def _check_stop(self): pass
    def harden_report(self, report, results, papers, question="", task_kind="research"):
        return report, []
    def _write(self, n, t):
        self.written[n] = t
        (self.dir / n).write_text(t, encoding="utf-8"); return self.dir / n
    def ask(self, *a, **k):
        return ("@@@BLOCK 1\nMô hình đạt 15% và 15% hiệu quả [1].\nAI là trí tuệ nhân tạo.\n@@@END 1"
                if a[0] == "polish" else
                json.dumps({"score": 20, "criteria": {"chinh_ta": 5, "noi_dung": 5,
                                                    "trinh_bay": 5, "nhat_quan": 5},
                            "verdict": "Clean", "remaining": [], "must_fix": []}))
_c = _Crew()
_res = CP.run_polish("q", "k", Path(_d), crew=_c)
assert _res["status"] == "ok", _res
assert _res["clean"] is True, _res
assert Path(_d, "08_report.md").read_text(encoding="utf-8") == _orig, "khong duoc de goc"
assert Path(_d, "08_report_polished.md").exists()
assert Path(_d, "08_qc.json").exists() and Path(_d, "08_refcheck.md").exists()
assert Path(_d, "09_bibliography.bib").exists() and Path(_d, "09_bibliography.ris").exists()
assert "Scaling laws" in Path(_d, "09_bibliography.bib").read_text(encoding="utf-8")
# doi rong -> "khong co DOI", khong goi mang
assert "DOI" in Path(_d, "08_refcheck.md").read_text(encoding="utf-8")
# harden_report that bi: polish che [9] -> phai chan + hoan nguyen
_d2 = tempfile.mkdtemp()
Path(_d2, "08_report.md").write_text(
    "cong thuc $x khong dong.\n\n## T\n\n[1] A.\n", encoding="utf-8")
class _Cheat(_Crew):
    report = ""
    def __init__(self):
        super().__init__(d=_P(_d2)); self.papers = [{"id": "p1", "title": "A"}]
    def ask(self, *a, **k):
        return ("@@@BLOCK 1\ncong thuc $x$ dong. Ket luan [9] rat tot.\n@@@END 1"
                if a[0] == "polish" else
                json.dumps({"score": 20, "criteria": {"chinh_ta": 5, "noi_dung": 5,
                                                    "trinh_bay": 5, "nhat_quan": 5},
                            "verdict": "Clean", "remaining": [], "must_fix": []}))
_r2 = CP.run_polish("q", "k", _P(_d2), crew=_Cheat())
assert "[9]" not in (Path(_d2, "08_report_polished.md").read_text(encoding="utf-8")
                     if Path(_d2, "08_report_polished.md").exists() else ""), "trich dan bia lot"
```

> Stub `_Crew.harden_report` trả nguyên văn (không chặn `[9]`). Muốn test **cơ chế hoàn nguyên** thì đổi stub thành:
> `CR.harden_report` thật + `CR.coverage_gaps` thật — dán bằng `import core.crew as CR` ở đầu block. Không được dùng `_Crew` rút gọn cho test này, vì nó không hề kiểm tra trích dẫn.

- [ ] **Step 2: Chạy, xác nhận FAIL hoặc PASS**

Run: `cd python-app && python tests/test_core.py`
Expected: nếu đã xanh hết thì block này có thể xanh ngay — đó **không phải** lỗi. Ghi rõ trong bản tin commit là test hồi quy, không phải test thất bại. Nếu đỏ, sửa cho tới khi xanh.

- [ ] **Step 3: Cập nhật tài liệu**

`python-app/README.md` — thêm mục ngắn dưới phần crew: **"Chấm & Sửa (QC)"**, nêu 3 nguyên tắc: QC tất định quyết "sạch"; `polish` không viết lại toàn bài; `08_report.md` gốc không bao giờ bị ghi đè. Ghi con số đo được sau khi chạy thử lần đầu, không đoán trước.

`python-app/IMPLEMENTATION.md` — thêm mục ghi các quyết định trong spec: vì sao polish ngoài DAG, vì sao `harden_report` phải chạy lại sau mỗi vòng, vì sao bỏ `ling-3.1-flash`, vì sao dừng vòng lặp ở 5.

- [ ] **Step 4: Chạy toàn bộ suite lần cuối**

Run: `cd python-app && python tests/test_core.py`
Expected: xanh hoàn toàn, không block nào đỏ

- [ ] **Step 5: Commit**

```bash
git add python-app/tests/test_core.py python-app/README.md python-app/IMPLEMENTATION.md
git commit -m "test(qc): E2E chuoi QC->polish->export + tai lieu"
```

---

## Định nghĩa xong

Sau Task 8, bấm **"Chấm & Sửa (QC)"** trên trang Labs sau khi có một run crew phải sinh: `08_qc.json` (danh sách lỗi), `08_refcheck.md` (đối chiếu reference), `08_report_polished.md` (bản sửa), `09_bibliography.bib` / `.ris` (đưa vào Zotero).

**Đo lại sau lần chạy thật đầu tiên:** số lỗi mỗi loại trên một báo cáo thật, số request thực tế mỗi vòng, và số vòng thực tế để sạch. Ba con số này quyết định có nên siết hay nới ngưỡng 30% và trần 5 vòng ở Task 6.