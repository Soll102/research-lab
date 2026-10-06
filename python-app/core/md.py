"""Markdown nhẹ cho câu trả lời AI — parse tự viết, không phụ thuộc thư viện ngoài.

Vì sao tự viết: câu trả lời đến TỪNG ĐOẠN một lúc nên luôn có markdown chưa đóng
(`**`, ` ``` `, `*`). Thư viện markdown kiểu commonmark sẽ nuốt phần còn lại của
văn bản vào một khối đậm/code, hoặc vứt hẳn dấu đi. Nguyên tắc ở đây:

  - CHỈ render cái đã cân bằng: `open_markup()` báo "còn dấu mở" → BlockStream giữ
    dòng đó lại chờ chunk sau (xem chat.py).
  - Dấu thừa (mở không đóng) bị BỎ, không bao giờ hiện nguyên chữ `**` ra UI.
  - Luôn escape HTML trước khi chèn → nội dung model không thể chèn style/script.

Chỉ hỗ trợ những gì prompt có yêu cầu model dùng: tiêu đề `#`, gạch đầu dòng,
đánh số, trích dẫn `>`, code fence, đậm/nghiêng/gạch ngang, code nội tuyến,
link, và link trần. Không cố làm bảng: bảng Markdown dễ vỡ khi streaming và
hiện ra bảng vỡ còn khó đọc hơn.
"""
from __future__ import annotations

import re

# ---- regex nhận diện khối ----
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*([A-Za-z0-9_+#.-]*)\s*$")
HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(\S.*?)\s*#*\s*$")
BULLET_RE = re.compile(r"^(\s{0,6})[-*+]\s+(\S.*)$")
ORDERED_RE = re.compile(r"^(\s{0,6})(\d{1,4})[.)]\s+(\S.*)$")
QUOTE_RE = re.compile(r"^\s{0,3}>\s?(.*)$")
HR_RE = re.compile(r"^\s{0,3}(?:-\s*-[\s-]*|\*\s*\*[\s*]*|_\s*_[_\s]*)$")
LINK_RE = re.compile(r"\[([^\]\n]*)\]\(\s*([^)\s]+?)\s*(?:\"[^\"]*\")?\s*\)")
URL_RE = re.compile(r"https?://[^\s<>\"'`\\]+")
# Ký tự mở nội tuyến: cần xử lý từng ký tự. 'h' để bắt link trần (https://...).
_SPECIAL_RE = re.compile(r"[\\`*_~\[]|https?://")
_TICK_RE = re.compile(r"`+")
# Dấu đóng nghiêng hợp lệ: `*` đứng riên (không thuộc `**`).
_STAR_CLOSE = re.compile(r"(?<!\*)\*(?!\*)")
# '[' bị mở ở CUỐI dòng mà chưa có '](...)' → dòng còn dang dấu.
_OPEN_BRACKET_TAIL = re.compile(r"\[[^\]\n]*$")

_ESC = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}
SAFE_SCHEMES = ("http://", "https://")


def esc(s: str) -> str:
    """Escape HTML — luôn gọi trước khi chèn bất kỳ thứ gì của model vào HTML."""
    return "".join(_ESC.get(c, c) for c in s or "")


# ============================ nhận diện khối ============================

def is_fence(line: str) -> bool:
    return bool(FENCE_RE.match(line or ""))


def fence_char(line: str) -> str:
    m = FENCE_RE.match(line or "")
    return m.group(1)[0] if m else ""


def fence_lang(line: str) -> str:
    m = FENCE_RE.match(line or "")
    return m.group(2) if m else ""


def classify(line: str) -> tuple[str, dict]:
    """Phân loại 1 dòng → (kind, payload).

    kind: blank | hr | head | bullet | number | quote | para
    (fence không nằm trong đây — BlockStream xử riêng vì nó có trạng thái nhiều dòng)
    """
    s = (line or "").rstrip()
    if not s.strip():
        return "blank", {}
    if HR_RE.match(s):
        return "hr", {}
    m = HEADING_RE.match(s)
    if m:
        return "head", {"level": len(m.group(1)), "text": m.group(2)}
    m = QUOTE_RE.match(s)
    if m:
        return "quote", {"text": m.group(1).strip()}
    m = BULLET_RE.match(s)
    if m:
        return "bullet", {"indent": len(m.group(1)) // 2, "text": m.group(2).strip()}
    m = ORDERED_RE.match(s)
    if m:
        return "number", {"indent": len(m.group(1)) // 2,
                          "num": int(m.group(2)), "text": m.group(3).strip()}
    return "para", {"text": s.strip()}


# ============================ nội tuyến ============================

def _safe_url(url: str) -> bool:
    u = (url or "").strip()
    return u.lower().startswith(SAFE_SCHEMES)


def _literal(text: str, i: int, ch: str) -> bool:
    """Dấu `ch` ở vị trí i có phải ký tự thường (không phải dấu md) không.

    Giữ nguyên: `snake_case`, `a_b`, `3 * 4` (dấu nhân), `a * b` (nhân hai số).
    Bỏ: `**`, `*` bị lơ lửng — đó chính là loại "dấu thừa gây lỗi md" ta muốn dọn.
    """
    prev = text[i - 1] if i else ""
    nxt = text[i + 1] if i + 1 < len(text) else ""
    if ch == "_":
        return prev.isalnum() or prev == "_" or nxt.isalnum() or nxt == "_"
    return (prev.isspace() and nxt.isspace()) or (prev.isdigit() and nxt.isdigit())


def _find_close(text: str, start: int, ch: str) -> int:
    """Vị trí dấu đóng `ch` hợp lệ từ `start` trở đi, hoặc -1.

    Dấu đóng được phép đứng ngay sau khoảng trắng (`*nghiêng* rất` rất phổ biến),
    chỉ bắt buộc không đứng ngay sau khoảng trắng. Với `*` còn phải là dấu `*`
    đứng riên — không thuộc `**` — nếu không `*nghiêng* **thừa` sẽ bị hiểu thành
    nghiêng từ "nghiêng* **".
    """
    n = len(text)
    if ch == "*":
        for m in _STAR_CLOSE.finditer(text, start):
            j = m.start()
            if j == start or text[j - 1].isspace():
                continue
            return j
        return -1
    for j in range(start, n):
        if text[j] != ch or j == start:
            continue
        prev, nxt = text[j - 1], text[j + 1] if j + 1 < n else ""
        if prev.isspace() or nxt == ch:
            continue
        if ch == "_" and (prev.isalnum() or nxt.isalnum()):
            continue
        return j
    return -1


def _fence_run(text: str, i: int, run: str) -> bool:
    """Run backtick >=3 đứng đầu dòng là mở code fence, không phải code nội tuyến."""
    return len(run) >= 3 and (i == 0 or text[i - 1] == "\n")


def _plain_span(text: str, a: int, b: int) -> str:
    """Nội dung bên trong một cặp dấu, đã cân bằng → bản thuần sạch dấu."""
    return strip_strays(text[a:b])


def _iter_nested(text: str, a: int, b: int):
    """Cắt text[a:b] (dấu đã biết là cân bằng) rồi render phần trong."""
    return render_inline(text[a:b])


def render_inline(text: str) -> str:
    """text thuần → HTML an toàn. Dấu mở không có dấu đóng thì BỎ dấu, giữ chữ.

    Không bao giờ nuốt phần sau: `**in đậm` → `in đậm` (chứ không phải
    `in đậm` + mọi thứ còn lại của văn bản).
    """
    text = text or ""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        m = _SPECIAL_RE.search(text, i)
        if not m:
            out.append(esc(text[i:]))
            break
        if m.start() > i:
            out.append(esc(text[i:m.start()]))
            i = m.start()
        if text[i] == "\\" and i + 1 < n:
            out.append(esc(text[i + 1]))
            i += 2
            continue
        if text[i] == "`":
            run = _TICK_RE.match(text, i).group(0)
            j = -1 if _fence_run(text, i, run) else text.find(run, i + len(run))
            if j != -1:
                out.append(f"<code>{esc(text[i + len(run):j].strip())}</code>")
                i = j + len(run)
            else:
                i += len(run)          # dấu thừa / mở fence → bỏ
            continue
        if text.startswith("**", i) or text.startswith("__", i):
            mk = text[i:i + 2]
            j = text.find(mk, i + 2)
            if j != -1 and text[i + 2:j].strip():
                out.append(f"<b>{_iter_nested(text, i + 2, j)}</b>")
                i = j + 2
            else:
                i += 2                  # dấu thừa → bỏ
            continue
        if text.startswith("~~", i):
            j = text.find("~~", i + 2)
            if j != -1 and text[i + 2:j].strip():
                out.append(f"<s>{_iter_nested(text, i + 2, j)}</s>")
                i = j + 2
            else:
                i += 2
            continue
        if text[i] in "*_":
            ch = text[i]
            if _literal(text, i, ch):
                out.append(esc(ch))
                i += 1
                continue
            j = _find_close(text, i + 1, ch)
            if j != -1:
                out.append(f"<i>{_iter_nested(text, i + 1, j)}</i>")
                i = j + 1
            else:
                i += 1                  # dấu thừa → bỏ
            continue
        if text[i] == "[":
            lm = LINK_RE.match(text, i)
            if lm and _safe_url(lm.group(2)):
                out.append(f'<a href="{esc(lm.group(2))}">{render_inline(lm.group(1))}</a>')
                i = lm.end()
            else:
                out.append("[")
                i += 1
            continue
        um = URL_RE.match(text, i)
        if um:
            url, tail = um.group(0), ""
            while url and url[-1] in ".,;:!?)]}'\"":
                tail, url = url[-1] + tail, url[:-1]
            if url.lower().startswith(SAFE_SCHEMES):
                out.append(f'<a href="{esc(url)}">{esc(url)}</a>{esc(tail)}')
                i = um.end()
                continue
            out.append(esc(text[i]))
            i += 1
            continue
        out.append(esc(text[i]))
        i += 1
    return "".join(out)


def strip_strays(text: str) -> str:
    """Bỏ mọi dấu markdown mở không đóng, giữ nguyên chữ (dùng cho Copy).

    Dùng CHUNG bộ quét với render_inline nên kết quả khớp đúng những gì người
    đọc vừa thấy trên màn hình.
    """
    text = text or ""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            out.append(text[i + 1])
            i += 2
            continue
        if c == "`":
            run = _TICK_RE.match(text, i).group(0)
            j = -1 if _fence_run(text, i, run) else text.find(run, i + len(run))
            if j != -1:
                out.append(_plain_span(text, i + len(run), j))
                i = j + len(run)
            else:
                i += len(run)
            continue
        if text.startswith("**", i) or text.startswith("__", i):
            mk = text[i:i + 2]
            j = text.find(mk, i + 2)
            if j != -1 and text[i + 2:j].strip():
                out.append(_plain_span(text, i + 2, j))
                i = j + 2
            else:
                i += 2
            continue
        if text.startswith("~~", i):
            j = text.find("~~", i + 2)
            if j != -1 and text[i + 2:j].strip():
                out.append(_plain_span(text, i + 2, j))
                i = j + 2
            else:
                i += 2
            continue
        if c in "*_":
            if _literal(text, i, c):
                out.append(c)
                i += 1
                continue
            j = _find_close(text, i + 1, c)
            if j != -1:
                out.append(_plain_span(text, i + 1, j))
                i = j + 1
            else:
                i += 1
            continue
        if c == "[":
            lm = LINK_RE.match(text, i)
            if lm:
                url = lm.group(2) if _safe_url(lm.group(2)) else ""
                label = _plain_span(text, lm.start(1), lm.end(1))
                out.append(f"{label} ({url})" if url else label)
                i = lm.end()
                continue
            out.append("[")
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def open_markup(text: str) -> bool:
    """True nếu chuỗi còn dấu markdown MỞ chưa đóng ở cuối → chưa nên chốt khối.

    Đây là hàm quyết định "in từng chữ" hay không: dòng đang còn dấu mở thì giữ lại,
    chờ chunk sau đóng nốt. Nhờ vậy người đọc không bao giờ thấy `**` lơ lửng.
    """
    text = text or ""
    i, n = 0, len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if text[i] == "`":
            run = _TICK_RE.match(text, i).group(0)
            j = text.find(run, i + len(run))
            if j == -1:
                return True
            i = j + len(run)
            continue
        if text.startswith("**", i) or text.startswith("__", i):
            mk = text[i:i + 2]
            j = text.find(mk, i + 2)
            if j == -1:
                return True
            i = j + 2
            continue
        if text.startswith("~~", i):
            j = text.find("~~", i + 2)
            if j == -1:
                return True
            i = j + 2
            continue
        if text[i] in "*_":
            ch = text[i]
            if _literal(text, i, ch):
                i += 1
                continue
            j = _find_close(text, i + 1, ch)
            if j == -1:
                return True
            i = j + 1
            continue
        if text[i] == "[":
            lm = LINK_RE.match(text, i)
            if lm:
                i = lm.end()
                continue
            if _OPEN_BRACKET_TAIL.search(text, i):
                return True
            i += 1
            continue
        i += 1
    return False


# ============================ render khối ============================

_HEAD_COLORS = {1: "#F2F4F8", 2: "#DCE7F5", 3: "#DCE7F5", 4: "#C7CEDA", 5: "#C7CEDA", 6: "#C7CEDA"}


def block_html(block) -> str:
    """Block (chat.py) → HTML. Trả "" cho kind='code' (code hiển thị bằng label
    text thuần monospace — Qt RichText không `<pre>` đáng tin cậy)."""
    kind = block.kind
    if kind == "code":
        return ""
    if kind == "head":
        lv = max(1, min(int(getattr(block, "level", 2) or 2), 6))
        size = {1: 15, 2: 14, 3: 13.5, 4: 13, 5: 13, 6: 13}[lv]
        col = _HEAD_COLORS.get(lv, "#DCE7F5")
        weight = 700 if lv <= 2 else 600
        body = render_inline(block.text)
        return (f'<span style="font-size:{size}px;font-weight:{weight};color:{col}">'
                f"{body}</span>")
    if kind in ("bullet", "number"):
        indent = int(getattr(block, "indent", 0) or 0)
        mark = "•" if kind == "bullet" else f"{int(getattr(block, 'num', 1) or 1)}."
        pad = 14 + indent * 16
        return (f'<span style="padding-left:{pad}px">'
                f'<span style="color:#378ADD">{mark}</span>&nbsp; '
                f"{render_inline(block.text)}</span>")
    if kind == "quote":
        # Qt RichText không vẽ border-left trên <span> → dùng dấu "▸" + màu chữ
        # để khối trích dẫn vẫn phân biệt được với đoạn văn.
        return (f'<span style="color:#9AA3B2">▸&nbsp; {render_inline(block.text)}</span>')
    if kind == "hr":
        return '<span style="color:#3A3D45">──────────</span>'
    # para
    return render_inline(block.text).replace("\n", "<br>")


def _plain_prose(s: str) -> str:
    """Bỏ dấu khối + dấu thừa trong phần văn xuôi (KHÔNG đụng vào code)."""
    s = re.sub(r"^\s{0,3}(#{1,6})\s+", "", s, flags=re.M)
    s = re.sub(r"^\s{0,6}[-*+]\s+", "• ", s, flags=re.M)
    s = re.sub(r"^\s{0,6}(\d{1,4})[.)]\s+", r"\1. ", s, flags=re.M)
    s = re.sub(r"^\s{0,3}>\s?", "▸ ", s, flags=re.M)
    s = strip_strays(s)
    # dấu thừa bị bỏ giữa hai khoảng trắng → gộp lại một, tránh "x  y".
    # (?<=\S) để thụt dòng đầu dòng (code) không bị dính.
    return re.sub(r"(?<=\S) {2,}", " ", s)


def to_plain(text: str) -> str:
    """Bản text thuần để copy: bỏ dấu markdown thừa, giữ nguyên chữ.

    Dùng khi bấm "Copy" và khi lưu lịch sử — để người dùng dán đi đâu cũng không
    bị dính `**` hay ``` lơ lửng. Giữ lại link dạng "nhãn (url)" vì đây là app
    nghiên cứu, mất URL thì mất luôn tham chiếu.

    Phần trong code fence GIỮ NGUYÊN từng ký tự (`x ** 2` phải còn `**` — bỏ đi
    thì copy ra code sai).
    """
    # Nhóm bắt buộc: re.split chỉ trả về phần giữa khi pattern có nhóm — cần nó để
    # biết lúc nào đang ở trong code (và để giữ đúng số dòng khi bỏ hàng rào).
    parts = re.split(r"^[ \t]{0,3}(`{3,}|~{3,})[^\n]*$", text or "", flags=re.M)
    out: list[str] = []
    in_code = False
    for p in parts:
        if FENCE_RE.match(p.strip()) and p.strip():
            in_code = not in_code
            out.append("")               # giữ số dòng, chỉ bỏ hàng rào
            continue
        out.append(p if in_code else _plain_prose(p))
    s = "\n".join(out)
    s = re.sub(r"\n{4,}", "\n\n\n", s)
    return s.strip()
