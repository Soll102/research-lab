"""Main PySide6 window — sidebar layout + QStackedWidget (new design, design branch).

Structure:
- Left navigation rail instead of tabs on top
- New "Saved" page collecting bookmarked news
- News card: colored source badge + icon-style save button
- AI page: multiple conversations, answers appear paragraph by paragraph (no typing
  effect), markdown built by core/md.py so no stray markers leak
"""
from __future__ import annotations
import datetime as dt
import html
import json
import re
import sys
import time
import unicodedata
from pathlib import Path
from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QSize, Qt, QTimer, QUrl, QVariantAnimation, Signal,
)
from PySide6.QtGui import QDesktopServices, QTextOption
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QDialog, QFormLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QStatusBar,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from . import budget, chat, config, md, storage, services
from .ui_design import SLATE, configure_typography
from .ui_icons import IconView, NAV_ICONS, decorate_button, decorate_buttons, icon
from .discovery_ui import (
    DiscoveryRow, DiscoveryWorkspace, ItemInspector, RepositoryTable, SourceRail,
    display_count, text_label,
)
from .workers import CrewWorker, PolishWorker, Worker, StreamWorker

NAV_ITEMS = [
    ("news", "News"),
    ("trend", "Trending"),
    ("papers", "Papers"),
    ("bench", "Leaderboard"),
    ("ai", "AI"),
    ("crew", "Labs"),
    ("saved", "Saved"),
    ("settings", "Settings"),
]

_CREW_SPINNER_FRAMES = ("◴", "◷", "◶", "◵")


def time_ago(iso) -> str:
    """'2026-01-02T10:00:00' or an epoch value (float) → '3 hours ago'."""
    try:
        if isinstance(iso, (int, float)):
            d = dt.datetime.fromtimestamp(iso)
        else:
            d = dt.datetime.fromisoformat(str(iso).replace("Z", ""))
        if d.tzinfo is not None:
            d = d.replace(tzinfo=None)
        secs = (dt.datetime.now() - d).total_seconds()
        if secs < 60:
            return "just now"
        mins = int(secs // 60)
        if mins < 60:
            return f"{mins} min ago"
        h = mins // 60
        if h < 24:
            return f"{h} hours ago"
        return f"{h // 24} days ago"
    except Exception:
        return ""


def _as_int(v) -> int:
    """Safe int coercion — store.json is shared across app variants, so cache may
    hold odd types/strings; rendering must never crash."""
    try:
        return int(str(v).replace(",", "").strip())
    except Exception:
        return 0


def _pretty_model_name(model_id: str) -> str:
    """Human label for a model id: "Dots3-Note Preview" instead of
    "dots-studio/dots-3-note-preview:free".

    Uses the catalog's curated ``ModelInfo.name`` when we have one; otherwise
    makes a readable label out of the id's last segment so a hand-typed model
    still shows something sane. The raw id is never shown in the picker.
    """
    mid = (model_id or "").strip()
    if not mid:
        return ""
    try:
        from . import budget as _B
        info = _B.FREE_MODELS.get(mid)
        if info is not None and info.name:
            return str(info.name)
    except Exception:
        pass
    tail = mid.split("/")[-1].replace(":free", "")
    tail = tail.replace("-", " ").replace("_", " ").strip()
    return tail.title() if tail else mid


def enable_dark_title_bar(win, dark: bool = True) -> bool:
    """Paint the Windows title bar dark so it matches the dark QSS theme.

    The bar with minimize/maximize/close is drawn by DWM, not by Qt, so no
    stylesheet can reach it — it follows the *system* app mode, which is light
    unless the process opts in.  ``DWMWA_USE_IMMERSIVE_DARK_MODE`` is that opt-in.

    Attribute 20 is the current name (Windows 10 2004 / build 18985+); build
    17763-18984 only knows it as 19, so we try 20 then fall back.  Returns True
    when DWM accepted it.

    Harmless no-op on non-Windows and on Windows 7/8.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        hwnd = wintypes.HWND(int(win.winId()))
        enabled = wintypes.BOOL(bool(dark))
        dwm = ctypes.windll.dwmapi
        # E_INVALIDARG is returned for an unknown attribute, which is how we
        # detect that this Windows is too old for attribute 20.
        for attr in (20, 19):
            hr = dwm.DwmSetWindowAttribute(
                hwnd, wintypes.DWORD(attr),
                ctypes.byref(enabled), ctypes.sizeof(enabled))
            if hr == 0:
                return True
        return False
    except Exception:
        return False


def _ensure_pdf_fonts(app=None) -> int:
    """Make sure QTextDocument has at least one real TTF font available.

    Why this exists: Qt's ``offscreen`` QPA platform (used by tests and the
    headless test runs) ships with **zero** system fonts.
    Without a font, ``QTextDocument.print_`` rasterizes every glyph as a
    filled placeholder rectangle - the user sees a "black box" PDF with no
    readable text.  Loading any real TTF (Arial on Windows, DejaVu/Liberation
    on Linux, Arial/Helvetica on macOS) makes the PDF readable again.

    Returns the number of font families newly loaded.  Idempotent: if Qt
    already has fonts (the normal case for the GUI on a real desktop), this
    is a no-op and returns 0.

    Must be called after ``QApplication`` is created and before any PDF
    rendering that goes through ``QTextDocument``.
    """
    try:
        from PySide6.QtGui import QFont, QFontDatabase
    except Exception:
        return 0  # not in a Qt context; let the caller deal with it
    if app is None:
        try:
            from PySide6.QtWidgets import QApplication
        except Exception:
            return 0
        app = QApplication.instance()
    if app is None:
        return 0
    # If Qt already has fonts, don't override the desktop's defaults.
    if QFontDatabase.families():
        return 0
    import os
    loaded = []
    for path in _PDF_FONT_CANDIDATES:
        if not path or not os.path.exists(path):
            continue
        fid = QFontDatabase.addApplicationFont(path)
        if fid >= 0:
            fams = QFontDatabase.applicationFontFamilies(fid)
            if fams:
                loaded.append(fams[0])
    if loaded:
        # Use the first loaded family as the default for new documents.
        app.setFont(QFont(loaded[0], 10))
    return len(loaded)


# Cross-platform TTF candidates for PDF rendering.  Used by
# :func:`_ensure_pdf_fonts` to load a real font in environments where Qt
# has none (most importantly the ``offscreen`` QPA used by tests and the
# headless runs).  Without this, QTextDocument rasterizes
# every glyph as a filled placeholder rectangle and the user sees a
# "black box" PDF with no readable text.
_PDF_FONT_CANDIDATES = [
    # Serif first: arXiv-style papers are set in Times-like faces, and the PDF is
    # meant to look like a paper, not like a web page.  Windows.
    r"C:\Windows\Fonts\times.ttf",
    r"C:\Windows\Fonts\cambria.ttc",
    r"C:\Windows\Fonts\georgia.ttf",
    r"C:\Windows\Fonts\constan.ttf",
    r"C:\Windows\Fonts\pala.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\calibri.ttf",
    # macOS
    "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
    "/Library/Fonts/Times New Roman.ttf",
    "/System/Library/Fonts/Supplemental/Georgia.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    # Linux (Debian/Ubuntu, Fedora, Arch, Alpine - common package paths).
    # Liberation Serif is metrically compatible with Times New Roman.
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "/usr/share/fonts/TTF/DejaVuSerif.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
]


# Preferred serif families for the PDF, in priority order.  ``report_to_pdf``
# asks QTextDocument for the first one Qt actually knows; if none match (an
# offscreen QPA with only DejaVu Sans loaded) it silently keeps the default.
_PDF_SERIF_FAMILIES = [
    "Times New Roman", "Liberation Serif", "Nimbus Roman", "FreeSerif",
    "DejaVu Serif", "Georgia", "Cambria", "Constantia", "Palatino",
]


# Free model used to translate a non-English report into English at export time.
# Chosen from the :free pool (see core/budget.py) — no quota cost for the user.
_TRANSLATE_MODEL = "dots-studio/dots-3-note-preview:free"


def ensure_english_report(markdown_text: str, api_key: str | None) -> tuple[str, bool]:
    """Guarantee an **English-only** report before it is rendered to PDF.

    The user requirement: PDFs must be English, with no Vietnamese/CJK. Reports
    normally follow the question's language, so a Vietnamese question (or a stale
    stored report) could carry non-English text into the PDF. This guard makes the
    PDF boundary the single source of truth:

    * If the text is already English -> returns ``(text, False)`` with **no** network
      call (so offline/test/English runs are unchanged).
    * If it contains Vietnamese/CJK and ``api_key`` is available -> translates the
      whole Markdown to academic English (structure, ``[n]`` citations and code
      preserved) and returns ``(english_text, True)``.
    * If it contains Vietnamese/CJK but **no** key is available -> raises
      ``RuntimeError`` so the caller can tell the user to set a key or re-run with
      an English question (we never silently ship a non-English PDF).

    Returns ``(text, translated)``.
    """
    if not markdown_text:
        return markdown_text, False
    from .crew import CJK_RE, _has_vietnamese
    has_vn = _has_vietnamese(markdown_text or "")
    has_cjk = bool(CJK_RE.search(markdown_text or ""))
    if not (has_vn or has_cjk):
        return markdown_text, False
    if not api_key:
        raise RuntimeError(
            "The report contains non-English text (Vietnamese/CJK), but no API key "
            "is configured to translate it. Set an OpenRouter key in Settings, or "
            "run the pipeline with an English question so the report is generated in "
            "English.")
    from . import services as SV
    sys = (
        "Translate the following Markdown scientific report into clear academic "
        "English. Preserve ALL Markdown structure exactly: headings (#, ##, ###), "
        "bulleted/numbered lists, fenced code blocks (```), tables, [n] citation "
        "numbers, and **bold**/*italic*. Do NOT translate paper titles, author "
        "names, or URLs. Do NOT add, remove, or reorder content. Do NOT change any "
        "[n] citation number. Return ONLY the translated Markdown and nothing else."
    )
    try:
        out = SV.chat_complete(
            [{"role": "system", "content": sys},
             {"role": "user", "content": (markdown_text or "")[:20000]}],
            api_key, _TRANSLATE_MODEL, max_tokens=4000)
    except Exception as e:  # network/quota/timeout -> never ship a half-translated PDF
        raise RuntimeError(f"Translation to English failed ({e}). Cannot export an "
                           f"English-only PDF.") from e
    if not out or not out.strip():
        raise RuntimeError("Translation to English returned empty output; cannot "
                           "export an English-only PDF.")
    return out, True


def _pdf_serif_css() -> str:
    """CSS font stack for the PDF body: arXiv-look serif, always actually usable.

    Do NOT trust the ambient font database here. ``_ensure_pdf_fonts`` returns early
    when Qt already has *any* font, so in a process that loaded e.g. Calibri first
    the serif was never registered, a bare ``"serif"`` was emitted, and Qt silently
    substituted a family without the glyphs — the PDF came out with dropped letters
    and control codes (``Specula\x0cve``). So if no preferred family is known we
    load the serif candidates ourselves before giving up.
    """
    try:
        from PySide6.QtGui import QFontDatabase
    except Exception:
        return "serif"

    def _known() -> set[str]:
        return {str(f) for f in QFontDatabase.families()}

    known = _known()
    stack = [f for f in _PDF_SERIF_FAMILIES if f in known]
    if not stack:
        import os
        for path in _PDF_FONT_CANDIDATES:
            if not path or not os.path.exists(path):
                continue
            fid = QFontDatabase.addApplicationFont(path)
            if fid >= 0 and QFontDatabase.applicationFontFamilies(fid):
                break
        known = _known()
        stack = [f for f in _PDF_SERIF_FAMILIES if f in known]
    return ", ".join(stack) if stack else "serif"


_ABSTRACT_HEAD_RE = re.compile(
    r"(<h([1-6])[^>]*>\s*(?:abstract|summary|tóm tắt)\s*</h\2>)"
    r"(.*?)"
    r"(?=<h[1-6][^>]*>|\Z)",
    re.IGNORECASE | re.DOTALL)


def _strip_pdf_banners(markdown_text: str) -> str:
    """Drop the pipeline's warning blockquotes from the PDF (the .md keeps them).

    `crew.py` prepends operator warnings such as "REPORT HAS NO EXPERIMENTAL
    METRICS." and "THIN EVIDENCE BASE." as markdown blockquotes. They matter when
    reading the raw .md, but a paper the user prints should not carry them.
    """
    markers = ("NO EXPERIMENTAL METRICS", "THIN EVIDENCE BASE")
    out: list[str] = []
    dropping = False
    for line in (markdown_text or "").splitlines():
        s = line.strip()
        if s.startswith(">"):
            body = s.lstrip(">").strip()
            if any(m in body for m in markers):
                dropping = True
                continue
            if dropping:
                continue          # rest of the same banner blockquote
        else:
            dropping = False
        out.append(line)
    return "\n".join(out)


def _center_abstract_heading(doc) -> None:
    """Center the 'Abstract' heading. Qt ignores descendant selectors like
    `.abstract h2`, so the alignment has to be set on the block itself."""
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QTextCursor
    except Exception:
        return
    block = doc.firstBlock()
    while block.isValid():
        if block.text().strip().lower() == "abstract":
            cur = QTextCursor(block)
            fmt = block.blockFormat()
            fmt.setAlignment(Qt.AlignHCenter)
            fmt.setBottomMargin(6)
            cur.setBlockFormat(fmt)
            return
        block = block.next()


def _indent_abstract(doc, headings: set[str]) -> None:
    """Indent the abstract block like an arXiv preprint (Qt ignores div margins).

    Walks the blocks after the 'Abstract' heading and stops at the next markdown
    heading. Font-size sniffing does not work here — Qt reports 0 for blocks
    whose size comes from the stylesheet, which made every following paragraph
    indented too.
    """
    try:
        from PySide6.QtGui import QTextCursor
    except Exception:
        return
    width = doc.pageSize().width()
    if width <= 0:
        return
    pad = width * 0.07
    block = doc.firstBlock()
    started = False
    while block.isValid():
        txt = block.text().strip()
        if not started:
            if txt.lower() == "abstract":
                started = True
            block = block.next()
            continue
        if txt in headings:      # next section heading -> abstract ended
            return
        cur = QTextCursor(block)
        fmt = block.blockFormat()
        fmt.setLeftMargin(pad)
        fmt.setRightMargin(pad)
        cur.setBlockFormat(fmt)
        block = block.next()


def _force_serif_font(doc, family: str) -> None:
    """Make every block use `family` — Qt ignores font-family on td/th.

    Measured: a report with a table still embedded ArialMT even though body,
    p, td and th all named Times; Qt's rich text does not apply CSS
    font-family to table cells. Merging a char format per block (family only,
    so bold/italic/size survive) is the reliable fix. Monospace blocks (pre,
    code) keep their own family.
    """
    try:
        from PySide6.QtGui import QTextCharFormat, QTextCursor
    except Exception:
        return
    mono = {"consolas", "courier new", "courier", "monospace",
            "dejavu sans mono", "liberation mono"}
    block = doc.firstBlock()
    while block.isValid():
        fam = ""
        it = block.begin()
        if not it.atEnd():
            frag = it.fragment()
            if frag.isValid():
                fam = str(frag.charFormat().fontFamily() or "")
        if fam.lower() not in mono:
            cur = QTextCursor(block)
            cur.select(QTextCursor.BlockUnderCursor)
            fmt = QTextCharFormat()
            fmt.setFontFamily(family)
            cur.mergeCharFormat(fmt)
        block = block.next()


def _center_abstract_html(body_html: str) -> str:
    """Wrap the abstract section so it reads like an arXiv paper.

    ``markdown`` turns ``## Abstract`` + its paragraphs into ``<h2>Abstract</h2>``
    followed by sibling blocks.  Qt's rich text has no ``<section>``, so we cut
    the HTML from the abstract heading up to the next heading of any level and
    re-wrap it.  The two ``<hr>`` lines are the classic rules above and below an
    arXiv abstract — Qt draws ``<hr>``, but ignores border rules on a div.
    No match (no abstract) leaves the HTML untouched.
    """
    m = _ABSTRACT_HEAD_RE.search(body_html or "")
    if not m:
        return body_html
    head, inner = m.group(1), m.group(3)
    return (body_html[:m.start()] + "<hr>"
            + f'<div class="abstract">{head}{inner}</div>'
            + "<hr>" + body_html[m.end():])


def _markdown_headings(markdown_text: str) -> set[str]:
    """Heading texts of the markdown (fenced code blocks are ignored)."""
    out: set[str] = set()
    in_fence = False
    for raw in (markdown_text or "").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("#"):
            h = line.lstrip("#").strip()
            if h:
                out.add(h)
    return out


def _apply_justified(doc, markdown_text: str) -> None:
    """Căn hai mép (justify) cho các đoạn văn của PDF.

    Phải làm bằng `QTextBlockFormat.setAlignment(Qt.AlignJustify)` chứ không
    dùng CSS `text-align: justify`. Đo thực tế trên Qt 6 + QTextDocument:

        text-align: justify (qua setDefaultStyleSheet)  -> mép phải lệch 57.5pt
        <p style='text-align:justify'>                   -> mép phải lệch 57.5pt
        setAlignment(Qt.AlignJustify)                    -> lệch 0.6pt (đúng)

    Tức là Qt bỏ qua justify trong CSS (kể cả HTML attribute) nhưng vẫn thực
    hiện được khi set trực tiếp trên block. Các khối giữ nguyên canh cũ:
    - đã căn giữa/phải (tiêu đề h1, khối abstract)
    - tiêu đề markdown (# / ## / ###) — giãn chữ tiêu đề nhìn rất xấu
    - khối rỗng
    """
    headings = set()
    in_fence = False
    for raw in (markdown_text or "").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("#"):
            h = line.lstrip("#").strip()
            if h:
                headings.add(h)
    # QTextBlock không có setBlockFormat() trong PySide6 — phải đi qua cursor.
    try:
        from PySide6.QtGui import QTextCursor
    except Exception:
        return
    # Table cells are blocks too: justifying them stretches words across a
    # narrow column (seen: "Established   by   Cited   Papers"). Keep cells
    # left-aligned.
    table_ranges: list[tuple[int, int]] = []

    def _walk(frame):
        for child in frame.childFrames():
            try:
                from PySide6.QtGui import QTextTable
                if isinstance(child, QTextTable):
                    table_ranges.append((child.firstPosition(), child.lastPosition()))
            except Exception:
                pass
            _walk(child)

    try:
        _walk(doc.rootFrame())
    except Exception:
        pass

    cur = QTextCursor(doc)
    block = doc.firstBlock()
    while block.isValid():
        txt = block.text().strip()
        al = block.blockFormat().alignment()
        centered_or_right = bool(al & Qt.AlignHCenter) or bool(al & Qt.AlignRight)
        in_table = any(a <= block.position() <= b for a, b in table_ranges)
        if txt and not centered_or_right and not in_table and txt not in headings:
            bf = block.blockFormat()
            bf.setAlignment(Qt.AlignJustify)
            cur.setPosition(block.position())
            cur.setBlockFormat(bf)
        block = block.next()


def report_to_pdf(markdown_text: str, path: str, api_key: str | None = None) -> str:
    """Markdown report -> PDF file, right inside the app (nothing else to install).

    Uses the ``markdown`` lib (already in requirements) to build HTML, then prints
    via PySide6's QPrinter. System fonts are used at print time; if no font is
    available (e.g. Qt ``offscreen`` QPA, headless CI) we load a TTF ourselves
    via :func:`_ensure_pdf_fonts` so the PDF stays readable.

    The PDF is **always English**: any Vietnamese/CJK in the report is translated
    via :func:`ensure_english_report` before rendering (needs an API key only when
    the report is not already English).

    Returns the file path (raises if QPrinter could not write the file).
    """
    from PySide6.QtWidgets import QApplication
    # Guarantee a real font is available before printing.  No-op on a normal
    # desktop; loads Arial/DejaVu/etc. in offscreen QPA.
    _ensure_pdf_fonts(QApplication.instance())

    # ---- English-only guarantee (PDF must be English, no Vietnamese/CJK) ----
    if api_key is None:
        try:
            from . import storage as _st
            api_key = _st.get_api_key()
        except Exception:
            api_key = None
    # ensure_english_report returns the text unchanged (no network call) when the
    # report is already English, and only raises when it is non-English AND no key
    # is available — so this is safe to call unconditionally.
    try:
        markdown_text, _translated = ensure_english_report(markdown_text, api_key)
    except RuntimeError as e:
        raise RuntimeError(f"PDF export failed: {e}") from e

    # Warnings are for the operator reading the .md, not for a paper the user
    # prints: the PDF keeps the report clean. The .md file on disk is untouched.
    markdown_text = _strip_pdf_banners(markdown_text)

    import markdown as _md
    from PySide6.QtCore import QMarginsF
    from PySide6.QtGui import QFont, QPageLayout, QTextDocument
    from PySide6.QtPrintSupport import QPrinter
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(path)
    # arXiv preprint margins: ~1 inch on every side (was 15mm — cramped).
    printer.setPageMargins(QMarginsF(25, 25, 25, 25), QPageLayout.Millimeter)

    body = _md.markdown(markdown_text or "", extensions=["fenced_code", "tables"])
    # Qt ignores CSS padding/border on table cells; the HTML attributes do work.
    body = body.replace("<table>", '<table width="100%" cellpadding="4" '
                                    'cellspacing="0" border="1">')
    doc = QTextDocument()
    # Phải chốt kích thước trang theo VÙNG IN ĐƯỢC của printer. Nếu để
    # QTextDocument tự lo (-1), nó bố trí chữ trên một trang mặc định nhỏ hơn
    # (~396pt thay vì 510pt): khối chữ lệch cả hai mép, mà justify chỉ canh
    # trong khối đó nên PDF vẫn nhìn lệch mép phải.
    doc.setPageSize(printer.pageRect(QPrinter.Point).size())
    doc.setDocumentMargin(0)
    serif = _pdf_serif_css()
    # Qt's rich text does not inherit font-family into every block: a
    # blockquote/heading without an explicit family fell back to the app's
    # default (Arial), so the PDF embedded ArialMT next to Times. Set the
    # document default AND spell the family out in every selector.
    doc.setDefaultFont(QFont(serif.split(",")[0].strip(), 11))
    doc.setDefaultStyleSheet(
        f"body{{font-family:{serif};font-size:10.5pt;line-height:1.45;color:#000}}"
        # Căn hai mép như bài báo: mọi dòng (trừ dòng cuối của đoạn) trải đều
        # từ mép trái tới mép phải. Không có justify thì PDF lệch mép phải,
        # trông như bản thảo nháp chứ không phải paper đã xuất bản.
        f"p{{font-family:{serif};font-size:10.5pt;line-height:1.45;"
        "text-align:justify;text-justify:inter-word;margin:0 0 7px 0}}"
        f"h1{{font-family:{serif};font-size:17pt;font-weight:bold;"
        "text-align:center;margin:0 0 6px 0}"
        f"h2{{font-family:{serif};font-size:12.5pt;font-weight:bold;"
        "margin:14px 0 6px 0}"
        f"h3{{font-family:{serif};font-size:11pt;font-weight:bold;font-style:italic;"
        "margin:10px 0 4px 0}"
        f"li{{font-family:{serif};font-size:10.5pt;line-height:1.45;"
        "text-align:justify;margin:0 0 3px 0}"
        f"pre,code{{font-family:'Consolas','Courier New',monospace;font-size:9pt;"
        "text-align:left}"
        f"blockquote{{font-family:{serif};font-size:10pt;color:#333;margin:8px 18px}}"
        f"table{{font-family:{serif};border-collapse:collapse;margin:8px 0}}"
        f"td,th{{font-family:{serif};font-size:9.5pt;padding:3px 6px;"
        "border:0.5pt solid #777}"
        "th{font-weight:bold}"
        # arXiv-style abstract: full-width rule above/below, slightly smaller
        # type, justified (a centred abstract reads like a slide, not a paper).
        f".abstract{{font-family:{serif};margin:14px 7%;padding:8px 0;"
        "border-top:0.6pt solid #000;border-bottom:0.6pt solid #000}"
        ".abstract h2{font-size:12pt;text-align:center;margin:0 0 8px 0}"
        ".abstract p,.abstract li{font-size:10pt;line-height:1.4}")
    doc.setHtml(f"<html><body>{_center_abstract_html(body)}</body></html>")
    _apply_justified(doc, markdown_text)
    _center_abstract_heading(doc)
    _indent_abstract(doc, _markdown_headings(markdown_text))
    _force_serif_font(doc, serif.split(",")[0].strip())
    doc.print_(printer)
    if not Path(path).is_file() or Path(path).stat().st_size == 0:
        raise RuntimeError(f"QPrinter could not write the file: {path}")
    return path


class ChatInput(QTextEdit):
    """Multi-line input box: Enter sends, Shift+Enter inserts a newline (web chat style)."""

    sendRequested = Signal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Hide the vertical scrollbar for compactness — wheel/keys still scroll,
        # and the box auto-resizes with content (see _fit_chat_input), so no
        # scrollbar drag is needed.
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            self.sendRequested.emit()
            e.accept()
            return
        super().keyPressEvent(e)


class ResearchQuestionInput(ChatInput):
    """Plain-text question editor that reflows with its actual viewport width."""

    MIN_HEIGHT = 144
    MAX_HEIGHT = 256

    def __init__(self, parent=None):
        super().__init__(parent)
        from .ui_design import question_stylesheet
        self.setObjectName("labsQuestion")
        self.setStyleSheet(question_stylesheet())
        self.setAcceptRichText(False)
        self.setLineWrapMode(QTextEdit.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self.document().setDocumentMargin(4)
        self._height_timer = QTimer(self)
        self._height_timer.setSingleShot(True)
        self._height_timer.timeout.connect(self._fit_height)
        self.document().documentLayout().documentSizeChanged.connect(self._schedule_height)
        self.textChanged.connect(self._schedule_height)
        self.setFixedHeight(self.MIN_HEIGHT)

    def minimumSizeHint(self):
        return QSize(120, self.MIN_HEIGHT)

    def _schedule_height(self, *_):
        self._height_timer.start(0)

    def _fit_height(self):
        margin = self.height() - self.viewport().height()
        height = int(self.document().documentLayout().documentSize().height()) + margin + 8
        height = max(self.MIN_HEIGHT, min(self.MAX_HEIGHT, height))
        if height != self.height():
            self.setFixedHeight(height)
        self.ensureCursorVisible()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_height_timer"):
            self._schedule_height()


class AiAnswer:
    """One AI answer turn: receives markdown blocks and renders each block ONCE.

    Unlike the old version (redrawing the whole label every 90ms → the AI
    "typing letter by letter"), here we only append new widgets and never edit
    already-shown content. Result: no jitter, no mid-turn layout jumps, and
    copy/re-read always matches exactly what was seen.
    """

    def __init__(self, vbox: QVBoxLayout, model: str = "", on_crew=None):
        self._v = vbox
        self.text = ""      # raw text the AI returned (for saving + copying)
        self.model = model
        self.user_text = ""  # the question that produced this answer (to pass to Crew)
        self._on_crew = on_crew
        self.n_blocks = 0
        f = QFrame()
        f.setObjectName("msg_ai")
        v = QVBoxLayout(f)
        v.setContentsMargins(11, 8, 11, 9)
        v.setSpacing(5)
        head = QHBoxLayout()
        # Tên hiển thị cố định là "ChatBot". Trước đây in kèm model id
        # ("AI · dots-studio/dots-3-note-preview:free") vừa dài vừa lộ id kỹ thuật;
        # id vẫn được lưu trong self.model để gửi API và hiện ở status bar.
        lb = QLabel("ChatBot")
        lb.setObjectName("ailabel")
        head.addWidget(lb)
        head.addStretch(1)
        self.copy_btn = QPushButton("Copy")
        decorate_button(self.copy_btn)
        self.copy_btn.setObjectName("chipbtn")
        self.copy_btn.setToolTip("Copy the answer (stray markdown stripped)")
        self.copy_btn.clicked.connect(self.copy)
        head.addWidget(self.copy_btn)
        if on_crew is not None:
            self.crew_btn = QPushButton("→ Labs")
            decorate_button(self.crew_btn)
            self.crew_btn.setObjectName("chipbtn")
            self.crew_btn.setToolTip(
                "Send this Q&A turn to the Labs page: the question + conversation + "
                "currently selected items become the research context")
            self.crew_btn.clicked.connect(self._send_to_crew)
            head.addWidget(self.crew_btn)
        v.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(4)
        v.addLayout(self.body)
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(f, 5)
        row.addStretch(1)
        self.frame = f
        vbox.addWidget(wrap)
        self._think: QLabel | None = None
        self._notes: list = []

    # ---- "thinking / writing" state ----
    def set_thinking(self, text: str):
        """Status line shown before any block is finalized (replaces printing temporary text)."""
        if not text:
            if self._think is not None:
                self._think.setVisible(False)
            return
        if self._think is None:
            self._think = QLabel()
            self._think.setObjectName("thinking")
            self.body.addWidget(self._think)
        self._think.setText(text)
        self._think.setVisible(True)

    # ---- content ----
    def add_block(self, b):
        self.n_blocks += 1
        self.set_thinking("")
        if b.kind == "code":
            l = QLabel()
            l.setObjectName("code")
            l.setTextFormat(Qt.PlainText)   # code is not escaped, whitespace preserved
            l.setWordWrap(True)
            l.setTextInteractionFlags(Qt.TextSelectableByMouse)
            l.setText(b.text)
        else:
            l = QLabel()
            l.setObjectName({"head": "msghead", "bullet": "msgli", "number": "msgli",
                             "quote": "msgquote", "hr": "msghr"}.get(b.kind, "msgtext"))
            l.setWordWrap(True)
            l.setTextFormat(Qt.RichText)
            l.setOpenExternalLinks(True)
            l.setTextInteractionFlags(Qt.TextBrowserInteraction)
            l.setText(md.block_html(b))
        self.body.addWidget(l)
        return l

    def add_error(self, msg: str):
        self.set_thinking("")
        l = QLabel(md.render_inline(f"**Error:** {msg}"))
        l.setObjectName("msgerr")
        l.setWordWrap(True)
        l.setTextFormat(Qt.RichText)
        l.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.body.addWidget(l)
        self._notes.append("error")
        return l

    def add_note(self, msg: str, action=None, action_label: str = "Retry"):
        """Small note at the end of an answer (stopped, length-capped…) + action button."""
        self.set_thinking("")
        f = QFrame()
        h = QHBoxLayout(f)
        h.setContentsMargins(0, 2, 0, 0)
        h.setSpacing(6)
        l = QLabel(msg)
        l.setObjectName("msgnote")
        l.setWordWrap(True)
        h.addWidget(l, 1)
        if action is not None:
            b = QPushButton(action_label)
            b.setObjectName("chipbtn")
            b.clicked.connect(lambda _=False, a=action: a())
            h.addWidget(b, 0, Qt.AlignTop)
        self.body.addWidget(f)
        self._notes.append("note")
        return f

    def copy(self):
        QApplication.clipboard().setText(md.to_plain(self.text))

    def _send_to_crew(self):
        fn = getattr(self, "_on_crew", None)
        if fn:
            fn(self)




class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        configure_typography(QApplication.instance())
        self.setWindowTitle("AI Labs — OpenRouter Free")
        # Default (restore-down) size is 1920x1080; app.py shows the window
        # maximized so it fills a 1080p screen edge to edge on launch.
        self.resize(1920, 1080)
        # Restore the last catalog first, then refresh in the background when due.
        # Discovery costs no inference quota. Tests
        # set the NEWSREPORTS_NO_AUTO_MODEL_REFRESH=1 env var to avoid any network access.
        self._startup_work = QTimer(self)
        self._startup_work.setSingleShot(True)
        self._startup_work.timeout.connect(self._start_background_work)
        from . import model_catalog
        model_catalog.restore_catalog()
        self._model_scan_timer = QTimer(self)
        self._model_scan_timer.setInterval(60_000)
        self._model_scan_timer.timeout.connect(self._maybe_scan_models)

        self.news: list[dict] = []
        self.repos: list[dict] = []
        self.papers: list[dict] = []
        self.sel_news: set = set()
        self.sel_repos: set = set()
        self.sel_papers: set = set()
        # id -> QCheckBox của thẻ đang hiển thị, để tick/bỏ tick cập nhật tại
        # chỗ thay vì dựng lại cả danh sách (dựng lại làm màn hình nhảy).
        self._paper_chk: dict = {}
        self._repo_chk: dict = {}
        self._papers_loaded = False
        self._news_loaded = False
        self._trending_loaded = False
        self._ai_history_loaded = False
        self.bookmarks: set = set(storage.get_bookmarks())
        self._workers: list = []
        self.hn_kind = "top"
        self.trange = "daily"
        self.trend_query = ""  # empty = viewing trending; non-empty = viewing search results
        # --- AI state ---
        self.conv_id: str = ""            # currently open conversation
        self.conv: dict = {}              # its contents (loaded from storage)
        self._ai_busy = False             # an answer is currently running
        self._stop_flag = {"stop": False} # flag for services.chat_stream
        self._stats: dict = {}            # stream result (stopped / length-capped)
        self._cur: "AiAnswer | None" = None   # answer block currently running
        self._cur_stream: chat.BlockStream | None = None
        self._queue: list = []            # finalized blocks waiting to be emitted (1-2 per tick)
        self._pump: QTimer | None = None  # block emission timer
        self._retry_cmd: tuple | None = None   # ("summary"/"ideas"/"chat", ...) for Retry
        self._last_answer: "AiAnswer | None" = None  # the answer turn that just finished
        self._cur_kind = ""
        self._cur_model = ""

        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = self._build_sidebar()
        layout.addWidget(self.sidebar)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        header = QFrame()
        header.setObjectName("workspaceHeader")
        header.setFixedHeight(54)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(28, 0, 28, 0)
        crumb = QLabel("AI Labs   /")
        crumb.setObjectName("workspaceCrumb")
        header_layout.addWidget(crumb)
        self.lbl_location = text_label("News", "workspaceLocation", wrap=False)
        header_layout.addWidget(self.lbl_location, 1)
        self.lbl_workspace_context = QLabel("Personal workspace")
        self.lbl_workspace_context.setObjectName("workspaceCrumb")
        header_layout.addWidget(self.lbl_workspace_context)
        content_layout.addWidget(header)
        self.stack = QStackedWidget()
        content_layout.addWidget(self.stack, 1)
        layout.addWidget(content, 1)
        builders = {
            "news": self._build_news_page,
            "trend": self._build_trend_page,
            "papers": self._build_papers_page,
            "bench": self._build_bench_page,
            "ai": self._build_ai_page,
            "crew": self._build_crew_page,
            "saved": self._build_saved_page,
            "settings": self._build_settings_page,
        }
        self.pages: dict[str, QWidget] = {}
        for key, _label in NAV_ITEMS:
            page = builders[key]()
            self.pages[key] = page
            self.stack.addWidget(page)

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Ready.")
        self.lbl_model = QLabel(f"{storage.get_api_provider()} · {storage.get_model()}")
        self.lbl_model.setObjectName("statusright")
        self.statusBar().addPermanentWidget(self.lbl_model)

        # The token HUD is not built here: it lives inside the Labs page, under
        # the progress panel, so it scrolls with the run and needs no toggle.

        self._set_page("news")
        self._startup_work.start(50)
        decorate_buttons(self)
        self._update_count()

    def _start_background_work(self):
        if not self.isVisible():
            return
        if self.stack.currentWidget() == self.pages["news"] and not self._news_loaded:
            self._news_loaded = True
            self.load_news(False)
        self._model_scan_timer.start()
        self._maybe_scan_models()

    def _maybe_scan_models(self):
        from .model_catalog import automatic_scan_due
        if automatic_scan_due():
            self._on_model_refresh()

    def _scroll_timeline_to_end(self):
        """Follow the newest progress line while a run is going (cheap; only called on update)."""
        sc = getattr(self, "crew_timeline_scroll", None)
        if sc is None:
            return
        bar = sc.verticalScrollBar()
        bar.setValue(bar.maximum())

    def showEvent(self, event):
        # DWM owns the title bar, so it needs a per-window opt-in. Re-applied on
        # every show because winId() changes when the window is re-created.
        enable_dark_title_bar(self, storage.get_setting("theme", "light") == "dark")
        super().showEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "labs_splitter"):
            self._update_labs_responsive_layout()

    # ---------- sidebar ----------
    def _build_sidebar(self) -> QFrame:
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(220)
        v = QVBoxLayout(side)
        v.setContentsMargins(12, 16, 12, 14)
        v.setSpacing(5)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(9)
        mark = QFrame()
        mark.setObjectName("brandMark")
        mark.setFixedSize(32, 32)
        mark_layout = QHBoxLayout(mark)
        mark_layout.setContentsMargins(5, 5, 5, 5)
        mark_layout.addWidget(IconView("flask-conical"), 0, Qt.AlignCenter)
        brand_row.addWidget(mark)
        brand = QLabel("AI Labs")
        brand.setObjectName("brand")
        brand_row.addWidget(brand, 1)
        v.addLayout(brand_row)
        sub = QLabel("Research Desk")
        sub.setObjectName("brandsub")
        v.addWidget(sub)
        self.nav: dict[str, QPushButton] = {}

        def add_group(title: str, keys: tuple[str, ...]) -> None:
            v.addSpacing(13)
            heading = QLabel(title)
            heading.setObjectName("navGroup")
            v.addWidget(heading)
            labels = dict(NAV_ITEMS)
            for key in keys:
                button = QPushButton(labels[key])
                button.setCheckable(True)
                button.setMinimumHeight(40)
                button.setObjectName("nav")
                button.setIcon(icon(NAV_ICONS[key]))
                button.setIconSize(QSize(18, 18))
                button.setAccessibleName(labels[key])
                button.clicked.connect(lambda _=False, k=key: self._set_page(k))
                self.nav[key] = button
                v.addWidget(button)

        add_group("DISCOVER", ("news", "trend", "papers", "bench"))
        add_group("WORKSPACE", ("ai", "crew", "saved"))
        v.addStretch(1)
        add_group("PREFERENCES", ("settings",))

        footer = QHBoxLayout()
        footer.setSpacing(6)
        btn_refresh = QPushButton("Refresh")
        btn_refresh.setObjectName("refresh")
        btn_refresh.setMinimumHeight(36)
        btn_refresh.setToolTip("Reload news and trending")
        btn_refresh.clicked.connect(self.on_refresh_all)
        footer.addWidget(btn_refresh, 1)
        self.btn_theme = QPushButton()
        self.btn_theme.setObjectName("themeToggle")
        self.btn_theme.setIcon(icon("sun" if storage.get_setting("theme", "light") == "dark" else "moon"))
        self.btn_theme.setIconSize(QSize(17, 17))
        self.btn_theme.setAccessibleName("Toggle light or dark theme")
        self.btn_theme.setToolTip("Switch light / dark theme")
        self.btn_theme.clicked.connect(self._toggle_theme)
        footer.addWidget(self.btn_theme)
        v.addLayout(footer)
        return side

    def _set_page(self, key: str):
        self.stack.setCurrentWidget(self.pages[key])
        if hasattr(self, "lbl_location"):
            self.lbl_location.setText(dict(NAV_ITEMS)[key])
            self.lbl_workspace_context.setText({
                "trend": "GitHub repositories", "papers": "Scholarly sources",
            }.get(key, "Personal workspace"))
        if key == "news" and hasattr(self, "hn_kind") and self.isVisible() and not getattr(self, "_news_loaded", False):
            self._news_loaded = True
            self.load_news(False)
        if key == "ai" and not getattr(self, "_ai_history_loaded", False):
            self._ai_history_loaded = True
            migrated = storage.migrate_legacy_history()
            self._load_conversation(migrated or storage.current_conversation_id())
        if key == "trend" and not getattr(self, "_trending_loaded", False):
            self._trending_loaded = True
            self.load_trending(False)
        # Focus is local to Labs; navigating away must never strand the user
        # without the application's navigation rail.
        if hasattr(self, "btn_labs_focus"):
            self.sidebar.setVisible(not (key == "crew" and self.btn_labs_focus.isChecked()))
        if key == "papers" and not self._papers_loaded:
            self._papers_loaded = True
            self.load_papers(False)  # first load when the page opens (lazy)
        # The Benchmarks feed hits the network; load it once on first open.
        # The refresh function fetches in a worker and paints on the GUI
        # thread itself, so it is called directly here — wrapping it in
        # another _run() would build widgets off-thread (broken layouts).
        if key == "bench" and not getattr(self, "_bench_loaded", False):
            self._bench_loaded = True
            self._bench_refresh()
        previous = getattr(self, "_active_page", None)
        self._active_page = key
        if key == "crew":
            self._quota_timer.start()
            self._tick_quota()
        else:
            self._quota_timer.stop()
        for k, b in self.nav.items():
            if previous is not None and k not in (previous, key):
                continue
            active = (k == key)
            b.setChecked(active)
            b.setObjectName("nav_active" if active else "nav")
            b.style().unpolish(b)
            b.style().polish(b)

    def on_refresh_all(self):
        self._news_loaded = self._trending_loaded = True
        self.load_news(True)
        self.load_trending(True)

    # ---------- helpers ----------
    def _run(self, fn, ok, *args, modal=True, **kw):
        w = Worker(fn, *args, **kw)
        w.done.connect(ok)
        w.failed.connect(lambda e: self.statusBar().showMessage(f"Error: {e}", 6000))
        if modal:
            w.failed.connect(lambda e: QMessageBox.warning(self, "Error", e))
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()
        return w

    def _run_stream(self, gen_fn, done, on_chunk, *args, **kw):
        """Run StreamWorker: on_chunk(part) as the AI streams its answer, done(out) when finished."""
        w = StreamWorker(gen_fn, *args, **kw)
        w.done.connect(done)
        if on_chunk:
            w.chunk.connect(on_chunk)
        w.failed.connect(lambda e: self.statusBar().showMessage(f"Error: {e}", 6000))
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()
        return w

    def _update_count(self):
        n = len(self.sel_news) + len(self.sel_repos) + len(self.sel_papers)
        if hasattr(self, "lbl_count"):
            self.lbl_count.setText(f"{n} selected · {len(self.bookmarks)} saved")
        if hasattr(self, "btn_sum_news"):
            self.btn_sum_news.setText(f"Abstract ({n})" if n else "Abstract selected")
        if hasattr(self, "nav"):
            self.nav["saved"].setText("Saved")
        self._render_ai_selected()

    def _card(self, selected: bool) -> QFrame:
        f = QFrame()
        f.setObjectName("card_selected" if selected else "card")
        return f

    def _badge(self, source: str) -> QLabel:
        b = QLabel(source)
        b.setTextFormat(Qt.PlainText)
        b.setObjectName("badge")
        return b

    def _empty_label(self, text: str) -> QLabel:
        l = QLabel(text)
        l.setObjectName("desc")
        l.setWordWrap(True)
        return l
    def _clear_layout(self, lay):
        """Detach every item from the layout immediately (takeAt), leave the widget tree,
        and schedule destruction with a timer.

        setParent(None) is the crucial step: deleteLater only requests deletion when
        the event loop comes back around, so the widget is still a child of its parent
        → it keeps painting over the new spot (a ghost) and findChildren still finds
        it. Leaving the parent right away is a real cleanup.
        """
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w:
                w.setParent(None)
                w.deleteLater()

    def _scroll_with_layout(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setAlignment(Qt.AlignTop)
        scroll.setWidget(body)
        return scroll, lay

    # ---------- NEWS PAGE ----------
    def _build_news_page(self) -> QWidget:
        index = QWidget()
        index.setObjectName("discoveryIndex")
        v = QVBoxLayout(index)
        v.setContentsMargins(20, 24, 20, 16)
        v.setSpacing(12)
        v.addWidget(text_label("News", "discoveryHeading"))
        v.addWidget(text_label("Hacker News and Dev.to", "discoveryLead"))
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("meta")
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.seg_news: dict[str, QPushButton] = {}
        for key, label in [("top", "Top"), ("new", "New"), ("best", "Best")]:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == "top")
            b.setObjectName("seg_active" if key == "top" else "seg")
            b.clicked.connect(lambda _=False, k=key: self._set_hn_kind(k))
            self.seg_news[key] = b
            bar.addWidget(b)
        bar.addStretch(1)
        reload_button = QPushButton("Refresh")
        reload_button.setToolTip("Reload news")
        reload_button.clicked.connect(lambda: self.load_news(True))
        bar.addWidget(reload_button)
        v.addLayout(bar)
        self.cbo_source = QComboBox()
        self.cbo_source.addItems(["All", "HackerNews", "Dev.to"])
        self.cbo_source.setAccessibleName("News source")
        self.cbo_source.currentIndexChanged.connect(lambda _: self._render_news())
        v.addWidget(self.cbo_source)
        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText("Search stories…")
        self.txt_search.setAccessibleName("Search stories")
        self.txt_search.setClearButtonEnabled(True)
        self._search_timer = QTimer(self)  # debounce: wait 300ms after typing stops before filtering
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._render_news)
        self.txt_search.textChanged.connect(lambda _: self._search_timer.start(300))
        v.addWidget(self.txt_search)
        self.news_scroll, self.news_layout = self._scroll_with_layout()
        self.news_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.news_layout.setContentsMargins(0, 0, 0, 0)
        self.news_layout.setSpacing(0)
        v.addWidget(self.news_scroll, 1)
        v.addWidget(self.lbl_count)
        self.btn_sum_news = QPushButton("Abstract selected")
        self.btn_sum_news.setObjectName("primary")
        self.btn_sum_news.clicked.connect(self.on_summarize)
        v.addWidget(self.btn_sum_news)
        self._focused_news = None
        self._news_rows = {}
        self._news_chk = {}
        self._news_saved_only = False
        self.news_inspector = ItemInspector("news")
        self.news_inspector.bookmarkRequested.connect(lambda: self._bookmark_inspected("news"))
        self.news_inspector.selectionRequested.connect(lambda _: self._toggle_news(self._focused_news))
        self.news_sources = SourceRail("Sources", self.cbo_source, ["All sources", "Hacker News", "Dev.to"])
        self.btn_saved_stories = QPushButton("Saved stories")
        self.btn_saved_stories.setObjectName("sourceLink")
        self.btn_saved_stories.setCheckable(True)
        self.btn_saved_stories.toggled.connect(self._set_saved_stories)
        self.news_sources.footer.addWidget(self.btn_saved_stories)
        # The same saved view is reachable when the source rail is collapsed.
        self.btn_saved_stories_compact = QCheckBox("Saved stories only")
        self.btn_saved_stories_compact.toggled.connect(self.btn_saved_stories.setChecked)
        v.insertWidget(5, self.btn_saved_stories_compact)
        self._render_news()
        return DiscoveryWorkspace(self.news_sources, self.cbo_source, index, self.news_inspector,
                                  compact_controls=(self.btn_saved_stories_compact,))

    def _set_saved_stories(self, checked: bool):
        self._news_saved_only = checked
        self.btn_saved_stories_compact.blockSignals(True)
        self.btn_saved_stories_compact.setChecked(checked)
        self.btn_saved_stories_compact.blockSignals(False)
        self._render_news()

    def _set_hn_kind(self, k: str):
        self.hn_kind = k
        for key, b in self.seg_news.items():
            b.setChecked(key == k)
            b.setObjectName("seg_active" if key == k else "seg")
            b.style().unpolish(b)
            b.style().polish(b)
        self.load_news(True)

    def load_news(self, force: bool):
        # Cache exists → render instantly, fresh load runs in the background below
        cached = storage.get_cache("news_" + self.hn_kind, 30 * 60)
        if cached:
            self.news = cached
            self._render_news()
            if not force:
                self._refresh_news_bg()
                return
        elif not force:
            self.statusBar().showMessage("Loading news for the first time…")
        else:
            self.statusBar().showMessage("Loading news…")

        kind = self.hn_kind  # pin the kind to avoid races on rapid clicks

        def job():
            hn = services.fetch_hackernews(kind, 25)
            try:
                dev = services.fetch_devto(20)
            except Exception:
                dev = []
            merged = sorted(hn + dev, key=lambda x: x.get("published", ""), reverse=True)
            storage.set_cache("news_" + kind, merged)
            return kind, merged

        def ok(res):
            k, data = res
            if k != self.hn_kind:  # user switched to another kind → discard this result
                return
            self.news = data
            self._render_news()
            self._render_saved()
            self.statusBar().showMessage(f"Loaded {len(data)} news.", 4000)

        self._run(job, ok)

    def _refresh_news_bg(self):
        """Background load: update quietly when done, no loading message."""
        kind = self.hn_kind

        def job():
            hn = services.fetch_hackernews(kind, 25)
            try:
                dev = services.fetch_devto(20)
            except Exception:
                dev = []
            merged = sorted(hn + dev, key=lambda x: x.get("published", ""), reverse=True)
            storage.set_cache("news_" + kind, merged)
            return kind, merged

        def ok(res):
            k, data = res
            if k != self.hn_kind:
                return
            self.news = data
            self._render_news()
            self._render_saved()

        self._run(job, ok)

    def _filtered_news(self) -> list[dict]:
        src = self.cbo_source.currentText()
        q = self.txt_search.text().strip().lower()
        out = []
        for n in self.news:
            if src != "All" and n.get("source") != src:
                continue
            if self._news_saved_only and n.get("id") not in self.bookmarks:
                continue
            if q and q not in n.get("title", "").lower() and q not in (n.get("desc") or "").lower():
                continue
            out.append(n)
        return out

    def _render_news(self):
        self._clear_layout(self.news_layout)
        items = self._filtered_news()
        self._news_rows = {}
        self._news_chk = {}
        if not items:
            self.news_layout.addWidget(self._empty_label(
                "No matching stories. Clear the search or choose another source."
                if self.news else "No stories loaded. Press Refresh to get the latest news."))
            self._focused_news = None
            self.news_inspector.show_item(None)
            return
        if self._focused_news not in {n["id"] for n in items[:80]}:
            self._focused_news = items[0]["id"]
        for n in items[:80]:
            nid = n["id"]
            row = DiscoveryRow(n.get("title", ""), n.get("source", ""),
                               time_ago(n.get("published", "")), nid in self.sel_news)
            row.activated.connect(lambda i=nid: self._inspect_news(i))
            row.checkbox.toggled.connect(lambda _=False, i=nid: self._toggle_news(i))
            self._news_rows[nid] = row
            self._news_chk[nid] = row.checkbox
            self.news_layout.addWidget(row)
        self._inspect_news(self._focused_news)

    def _inspect_news(self, nid):
        self._focused_news = nid
        for key, row in self._news_rows.items():
            row.set_active(key == nid)
        item = next((n for n in self.news if n["id"] == nid), None)
        metadata = " · ".join(str(value) for value in (
            (item or {}).get("author"), time_ago((item or {}).get("published", ""))) if value)
        if item:
            details = [f"{display_count(item[key])} {label}" for key, label in
                       (("points", "points"), ("comments", "comments")) if item.get(key) is not None]
            metadata = " · ".join(value for value in (metadata, " · ".join(details)) if value)
        self.news_inspector.show_item(item, bookmarked=nid in self.bookmarks,
                                      selected=nid in self.sel_news, metadata=metadata)

    def _toggle_news(self, nid: str):
        self.sel_news.discard(nid) if nid in self.sel_news else self.sel_news.add(nid)
        checkbox = self._news_chk.get(nid)
        if checkbox is not None:
            checkbox.blockSignals(True)
            checkbox.setChecked(nid in self.sel_news)
            checkbox.blockSignals(False)
        self._inspect_news(self._focused_news)
        self._update_count()

    def _toggle_theme(self):
        from . import ui_design
        dark = storage.get_setting("theme", "light") != "dark"
        storage.set_setting("theme", "dark" if dark else "light")
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(ui_design.theme_stylesheet(dark))
        self.btn_theme.setIcon(icon("sun" if dark else "moon"))
        self.btn_theme.setAccessibleName("Switch to light theme" if dark else "Switch to dark theme")
        self.btn_theme.setToolTip("Switch to light theme" if dark else "Switch to dark theme")
        for page in self.findChildren(QWidget):
            if page.objectName() == "benchmarksPage":
                page.setStyleSheet(ui_design.benchmark_stylesheet())
            elif page.objectName() == "labsQuestion":
                page.setStyleSheet(ui_design.question_stylesheet())
        for tabs in self.findChildren(QTabWidget):
            tabs.setStyleSheet(ui_design.labs_tabs_stylesheet())
        self._render_news()

    def _bookmark_inspected(self, kind: str):
        item = (self.news_inspector.item if kind == "news" else self.paper_inspector.item
                if kind == "paper" else self._focused_repo)
        if item:
            self._toggle_mark(item["id"])

    def _toggle_mark(self, nid: str, btn: QPushButton | None = None):
        self.bookmarks = set(storage.toggle_bookmark(nid))
        if btn is not None:
            btn.setText("★" if nid in self.bookmarks else "☆")
            decorate_button(btn)
            btn.setToolTip("Remove bookmark" if nid in self.bookmarks else "Save")
        self._inspect_news(self._focused_news)
        self._inspect_paper(self._focused_paper)
        self._inspect_repo(self.repo_table.currentRow())
        if self._news_saved_only:
            self._render_news()
        self._update_count()
        self._render_saved()

    # ---------- TRENDING PAGE ----------
    def _build_trend_page(self) -> QWidget:
        w = QWidget()
        w.setObjectName("trendingPage")
        v = QVBoxLayout(w)
        v.setContentsMargins(28, 28, 28, 20)
        v.setSpacing(16)
        v.addWidget(text_label("Trending repositories", "discoveryHeading"))
        v.addWidget(text_label("Browse GitHub projects by period and language.", "discoveryLead"))

        bar = QHBoxLayout()
        self.seg_range: dict[str, QPushButton] = {}
        for key, label in [("daily", "Daily"), ("weekly", "Weekly"), ("monthly", "Monthly")]:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == "daily")
            b.setObjectName("seg_active" if key == "daily" else "seg")
            b.clicked.connect(lambda _=False, k=key: self._set_range(k))
            self.seg_range[key] = b
            bar.addWidget(b)
        self.cbo_lang = QComboBox()
        self.cbo_lang.addItems(["All languages"] + [x for x in config.POPULAR_LANGUAGES if x])
        self.cbo_lang.setAccessibleName("Repository language")
        self.cbo_lang.currentIndexChanged.connect(lambda _: self.load_trending(True))
        bar.addWidget(self.cbo_lang)
        bar.addStretch(1)
        v.addLayout(bar)

        srow = QHBoxLayout()
        srow.setSpacing(8)
        self.txt_repo_search = QLineEdit()
        self.txt_repo_search.setPlaceholderText("Search repositories…")
        self.txt_repo_search.setAccessibleName("Search GitHub repositories")
        self.txt_repo_search.returnPressed.connect(self.on_search_repos)
        srow.addWidget(self.txt_repo_search, 1)
        b_find = QPushButton("Search")
        b_find.setToolTip("Find repos by keyword (GitHub Search API)")
        b_find.clicked.connect(self.on_search_repos)
        srow.addWidget(b_find)
        self.btn_repo_clear = QPushButton("✕")
        self.btn_repo_clear.setObjectName("chipbtn")
        self.btn_repo_clear.setFixedSize(26, 26)
        self.btn_repo_clear.setToolTip("Clear the search, return to Trending")
        self.btn_repo_clear.clicked.connect(self.clear_repo_search)
        self.btn_repo_clear.setVisible(False)
        srow.addWidget(self.btn_repo_clear)
        v.addLayout(srow)

        self.lbl_trend_hint = QLabel("GitHub trending · Stars this period are shown when available.")
        self.lbl_trend_hint.setObjectName("hint")
        self.lbl_trend_hint.setWordWrap(True)
        v.addWidget(self.lbl_trend_hint)

        self.trend_state = text_label("No repositories loaded. Press Refresh to load GitHub trending.", "discoveryState")
        v.addWidget(self.trend_state)
        self.repo_table = RepositoryTable()
        self.trend_scroll = self.repo_table
        self.repo_table.currentCellChanged.connect(lambda row, *_: self._inspect_repo(row))
        self.repo_table.cellDoubleClicked.connect(lambda *_: self._open_repo())
        v.addWidget(self.repo_table, 1)
        self._focused_repo = None
        self.repo_summary = QFrame()
        self.repo_summary.setObjectName("repoSummary")
        summary = QVBoxLayout(self.repo_summary)
        summary.setContentsMargins(0, 20, 0, 0)
        summary.setSpacing(10)
        self.lbl_repo_title = text_label("Select a repository", "repoSummaryTitle")
        self.lbl_repo_meta = text_label("Inspect a project, or tick repositories to use them in AI.", "discoveryLead")
        summary.addWidget(self.lbl_repo_title)
        summary.addWidget(self.lbl_repo_meta)
        actions = QHBoxLayout()
        self.btn_repo_open = QPushButton("Open GitHub")
        self.btn_repo_open.clicked.connect(self._open_repo)
        self.btn_repo_save = QPushButton("Save repo")
        self.btn_repo_save.clicked.connect(lambda: self._bookmark_inspected("repo"))
        self.btn_repo_abstract = QPushButton("Abstract")
        self.btn_repo_abstract.clicked.connect(lambda: self._repo_action(self.on_summarize))
        self.btn_repo_ideas = QPushButton("Suggest ideas")
        self.btn_repo_ideas.setObjectName("primary")
        self.btn_repo_ideas.clicked.connect(lambda: self._repo_action(self.on_ideas))
        for button in (self.btn_repo_open, self.btn_repo_save, self.btn_repo_abstract, self.btn_repo_ideas):
            button.setEnabled(False)
            actions.addWidget(button)
        actions.addStretch(1)
        summary.addLayout(actions)
        v.addWidget(self.repo_summary)
        return w

    def _set_range(self, k: str):
        self.trange = k
        for key, b in self.seg_range.items():
            b.setChecked(key == k)
            b.setObjectName("seg_active" if key == k else "seg")
            b.style().unpolish(b)
            b.style().polish(b)
        self.load_trending(True)

    def load_trending(self, force: bool):
        if self.trend_query:
            self._load_repo_search(force)
            return
        lang = "" if self.cbo_lang.currentText() == "All languages" else self.cbo_lang.currentText()
        key = f"trend_v4_{self.trange}_{lang or 'all'}"  # v4: scrape the real trending page; v3 was broken by another variant using a different schema
        rng, lg = self.trange, lang  # pin to avoid races
        token = storage.get_github_token()

        def job():
            data = services.fetch_trending(rng, lg, 25, token)
            storage.set_cache(key, data)
            return rng, lg, data

        def ok(res):
            k, l, data = res
            if k != self.trange:
                return
            cur = "" if self.cbo_lang.currentText() == "All languages" else self.cbo_lang.currentText()
            if l != cur:
                return
            self.repos = data
            self._render_trending()
            self.statusBar().showMessage(f"Loaded {len(data)} repos.", 4000)

        cached = storage.get_cache(key, 60 * 60)
        if cached:
            self.repos = cached
            self._render_trending()
            if not force:
                self._run(job, ok)  # background refresh
                return
        else:
            self.statusBar().showMessage("Loading trending…")
        self._run(job, ok)

    def _sync_search_mode(self):
        """Update the ✕ button + hint line based on whether viewing trending or search results."""
        searching = bool(self.trend_query)
        self.btn_repo_clear.setVisible(searching)
        if searching:
            self.lbl_trend_hint.setText(
                f"Search Results for “{self.trend_query}” (sorted by stars). "
                "Press ✕ to return to Trending.")
        else:
            self.lbl_trend_hint.setText(
                "GitHub trending · Stars this period are shown when available.")

    def on_search_repos(self):
        q = self.txt_repo_search.text().strip()
        if not q:
            return
        if q == self.trend_query:
            return  # already viewing exactly these results
        self.trend_query = q
        self._sync_search_mode()
        self.load_trending(True)

    def clear_repo_search(self):
        if not self.trend_query:
            return
        self.trend_query = ""
        self.txt_repo_search.clear()
        self._sync_search_mode()
        self.load_trending(True)

    def _trend_error(self, e: str):
        """Errors show right inside the list (no dialog mid-search)."""
        self.repos = []
        self._render_trending()
        self.trend_state.setText(f"Repository search failed: {e}\nTry another keyword or check your network.")
        self.trend_state.setProperty("error", True)
        self.trend_state.style().unpolish(self.trend_state)
        self.trend_state.style().polish(self.trend_state)
        self.trend_state.show()
        self.statusBar().showMessage(f"Error: {e}", 10000)

    def _load_repo_search(self, force: bool):
        q = self.trend_query
        lang = "" if self.cbo_lang.currentText() == "All languages" else self.cbo_lang.currentText()
        key = f"reposearch_v1_{q.lower()}_{lang or 'all'}"
        token = storage.get_github_token()

        def job():
            data = services.search_repos(q, lang, 25, token)
            storage.set_cache(key, data)
            return q, lang, data

        def ok(res):
            qq, l, data = res
            if qq != self.trend_query:  # user searched a different term / exited search
                return
            cur = "" if self.cbo_lang.currentText() == "All languages" else self.cbo_lang.currentText()
            if l != cur:
                return
            self.repos = data
            self._render_trending()
            if data:
                self.statusBar().showMessage(f"Found {len(data)} repos for “{qq}”.", 4000)
            else:
                self.statusBar().showMessage(f"No repos match “{qq}”.", 6000)

        cached = storage.get_cache(key, 30 * 60)
        if cached:
            self.repos = cached
            self._render_trending()
            if not force:
                return
        else:
            self.statusBar().showMessage(f"Searching “{q}”…")
        w = self._run(job, ok, modal=False)
        w.failed.connect(lambda e: self._trend_error(str(e)))

    def _render_trending(self):
        previous = (self._focused_repo or {}).get("id")
        self._repo_chk = self.repo_table.set_repositories(self.repos, self.sel_repos, self._toggle_repo)
        self.trend_state.setProperty("error", False)
        self.trend_state.style().unpolish(self.trend_state)
        self.trend_state.style().polish(self.trend_state)
        self.trend_state.setVisible(not self.repos)
        if not self.repos:
            self.trend_state.setText(
                f"No repositories match “{self.trend_query}”. Try another keyword or language."
                if self.trend_query else "No repositories loaded. Press Refresh to load GitHub trending.")
            self._inspect_repo(-1)
            return
        row = next((i for i, record in enumerate(self.repos) if record["id"] == previous), 0)
        self.repo_table.setCurrentCell(row, 1)
        self._inspect_repo(row)

    def _inspect_repo(self, row: int):
        item = self.repos[row] if 0 <= row < len(self.repos) else None
        self._focused_repo = item
        if not item:
            self.lbl_repo_title.setText("Select a repository")
            self.lbl_repo_meta.setText("Inspect a project, or tick repositories to use them in AI.")
        else:
            self.lbl_repo_title.setText(str(item.get("full_name") or "Untitled repository"))
            self.lbl_repo_meta.setText(
                f"{display_count(item.get('stars'))} total stars · "
                f"{display_count(item.get('forks'))} forks · {item.get('lang') or 'Language unavailable'}"
                + (f"\n{item['desc']}" if item.get("desc") else ""))
        self.btn_repo_open.setEnabled(bool(item and item.get("url")))
        for button in (self.btn_repo_save, self.btn_repo_abstract, self.btn_repo_ideas):
            button.setEnabled(bool(item))
        self.btn_repo_save.setText("Saved repo" if item and item["id"] in self.bookmarks else "Save repo")

    def _open_repo(self):
        if self._focused_repo and self._focused_repo.get("url"):
            QDesktopServices.openUrl(QUrl(str(self._focused_repo["url"])))

    def _repo_action(self, action):
        if self._focused_repo:
            rid = self._focused_repo["id"]
            if rid not in self.sel_repos:
                self._toggle_repo(rid)
            action()

    def _toggle_repo(self, rid):
        """Chọn/bỏ chọn 1 repo — KHÔNG dựng lại cả danh sách (xem _toggle_paper:
        dựng lại làm QScrollArea kéo màn hình về đầu)."""
        self.sel_repos.discard(rid) if rid in self.sel_repos else self.sel_repos.add(rid)
        self._update_count()
        _chk = (getattr(self, "_repo_chk", None) or {}).get(rid)
        if _chk is not None:
            _want = rid in self.sel_repos
            if _chk.isChecked() != _want:
                _chk.blockSignals(True)
                _chk.setChecked(_want)
                _chk.blockSignals(False)

    # ---------- PAPERS PAGE ----------
    def _build_papers_page(self) -> QWidget:
        w = QWidget()
        w.setObjectName("papersPage")
        v = QVBoxLayout(w)
        v.setContentsMargins(28, 24, 28, 16)
        v.setSpacing(16)

        head = QHBoxLayout()
        t = text_label("Papers", "discoveryHeading")
        head.addWidget(t, 1)
        self.lbl_papers_info = QLabel("")
        self.lbl_papers_info.setObjectName("meta")
        head.addWidget(self.lbl_papers_info, 0, Qt.AlignVCenter)
        v.addLayout(head)
        v.addWidget(text_label("Find research across connected scholarly indexes.", "discoveryLead"))

        bar = QHBoxLayout()
        self.cbo_psource = QComboBox()
        self._paper_sources = {
            "arXiv — latest": "arxiv",
            "HF Daily — hot today": "hf",
            "Semantic Scholar — most cited": "semantic",
            "OpenAlex — most cited": "openalex",
        }
        for label in self._paper_sources:
            self.cbo_psource.addItem(label)
        self.cbo_psource.setAccessibleName("Paper source")
        self.cbo_ptopic = QComboBox()
        self.cbo_ptopic.addItem("Suggested topic…")
        for label in config.RESEARCH_TOPICS:
            self.cbo_ptopic.addItem(label)
        self.cbo_ptopic.setToolTip("Pick a suggested topic — fills the search box and loads right away")
        self.cbo_ptopic.setAccessibleName("Suggested research topic")
        self.cbo_ptopic.activated.connect(self._on_topic_pick)
        self.txt_pquery = QLineEdit()
        self.txt_pquery.setPlaceholderText("Search papers by topic or title…")
        self.txt_pquery.setAccessibleName("Search papers")
        self.txt_pquery.setClearButtonEnabled(True)
        self.txt_pquery.returnPressed.connect(lambda: self.load_papers(True))
        bar.addWidget(self.txt_pquery, 1)
        self.cbo_pyear = QComboBox()
        self.cbo_pyear.addItems(["All", "2026", "2025-2026", "2024-2025", "2023-2024"])
        self.cbo_pyear.setAccessibleName("Publication year")
        self.cbo_pyear.setToolTip("Publication year · All means any time")
        bar.addWidget(self.cbo_pyear)
        self.b_load = QPushButton("Load papers")
        self.b_load.setObjectName("primary")
        self.b_load.clicked.connect(lambda: self.load_papers(True))
        bar.addWidget(self.b_load)
        v.addLayout(bar)
        filters = QHBoxLayout()
        filters.addWidget(self.cbo_psource)
        filters.addWidget(self.cbo_ptopic)
        filters.addStretch(1)
        v.addLayout(filters)
        index = QWidget()
        index.setObjectName("discoveryIndex")
        results = QVBoxLayout(index)
        results.setContentsMargins(16, 20, 16, 12)
        results.setSpacing(12)
        results.addWidget(text_label("Results", "sourceHeading"))
        self.papers_scroll, self.papers_layout = self._scroll_with_layout()
        self.papers_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.papers_layout.setContentsMargins(0, 0, 0, 0)
        self.papers_layout.setSpacing(0)
        results.addWidget(self.papers_scroll, 1)
        summarize = QPushButton("Abstract selected")
        summarize.clicked.connect(self.on_summarize)
        results.addWidget(summarize)
        self._focused_paper = None
        self._paper_rows = {}
        self.paper_inspector = ItemInspector("paper")
        self.paper_inspector.bookmarkRequested.connect(lambda: self._bookmark_inspected("paper"))
        self.paper_inspector.selectionRequested.connect(lambda _: self._toggle_paper(self._focused_paper))
        self.paper_sources = SourceRail("Sources", self.cbo_psource,
                                       ["arXiv", "Hugging Face Daily", "Semantic Scholar", "OpenAlex"])
        self.paper_sources.footer.addWidget(text_label(
            "Choose a source, then search. Tick results to use them in AI.", "discoveryLead"))
        self.paper_workspace = DiscoveryWorkspace(self.paper_sources, self.cbo_psource, index, self.paper_inspector)
        v.addWidget(self.paper_workspace, 1)
        self.cbo_psource.currentIndexChanged.connect(lambda _: self.load_papers(True))
        self._render_papers()
        return w

    def _on_topic_pick(self, index: int):
        label = self.cbo_ptopic.itemText(index)
        if index <= 0 or label not in config.RESEARCH_TOPICS:
            return
        self.txt_pquery.setText(config.RESEARCH_TOPICS[label])
        self.load_papers(True)

    def load_papers(self, force: bool):
        src = self._paper_sources.get(self.cbo_psource.currentText(), "arxiv")
        query = self.txt_pquery.text().strip()
        year = self.cbo_pyear.currentText()
        key = f"papers_v2_{src}_{query.lower().strip()}_{year}"
        cached = storage.get_cache(key, 30 * 60)
        if cached:
            self.papers = cached
            self._render_papers()
            if not force:
                return
        # clear feedback: button locks + "Loading…" label during the network call (arXiv can take 5-15s)
        self.statusBar().showMessage("Loading papers…")
        self.lbl_papers_info.setText("Loading…")
        self.b_load.setEnabled(False)
        self.b_load.setText("Loading…")

        def job():
            data = services.fetch_research(src, query, 25, year)
            storage.set_cache(key, data)
            return data

        def done():
            self.b_load.setEnabled(True)
            self.b_load.setText("Load papers")

        def ok(data):
            done()
            cur = (self._paper_sources.get(self.cbo_psource.currentText(), ""),
                   self.txt_pquery.text().strip(),
                   self.cbo_pyear.currentText())
            if cur != (src, query, year):  # user changed the filters → discard this result
                self.statusBar().showMessage("Discarded result (search filters changed).", 4000)
                return
            self.papers = data
            self._render_papers()
            if data:
                self.statusBar().showMessage(f"Loaded {len(data)} papers.", 4000)
            else:
                self.lbl_papers_info.setText("0 papers — try another topic or clear the year filter")
                self.statusBar().showMessage("No papers for this topic.", 6000)

        w = self._run(job, ok, modal=False)
        w.failed.connect(lambda e: self._papers_failed(str(e)))

    def _papers_failed(self, e: str):
        self.b_load.setEnabled(True)
        self.b_load.setText("Load papers")
        self.lbl_papers_info.setText("Failed to load papers — see the status bar")
        self._clear_layout(self.papers_layout)
        self._paper_rows = {}
        self._paper_chk = {}
        self._focused_paper = None
        self.paper_inspector.show_item(None)
        err = self._empty_label(f"Failed to load papers: {e}\nTry pressing again, change the source (arXiv/HF), or check your network.")
        err.setObjectName("discoveryError")
        self.papers_layout.addWidget(err)
        self.statusBar().showMessage(f"Error: {e}", 10000)

    def _render_papers(self, reset_scroll: bool = True):
        self._clear_layout(self.papers_layout)
        # Chỉ đưa về đầu khi là KẾT QUẢ MỚI. Khi chỉ đổi chọn/checkbox thì
        # không gọi lại hàm này nữa (xem _toggle_paper) — nếu không danh sách bị
        # xây lại, chiều cao nội dung rơi về 0 rồi lại lớn, QScrollArea chặn
        # vị trí cuộn và màn hình bị kéo.
        if reset_scroll:
            self.papers_scroll.verticalScrollBar().setValue(0)
        self._paper_chk = {}
        self._paper_rows = {}
        if not self.papers:
            self.papers_layout.addWidget(self._empty_label("No papers yet. Press “Load papers” or change the topic."))
            self.lbl_papers_info.setText("")
            self._focused_paper = None
            self.paper_inspector.show_item(None)
            return
        total = len(self.papers)
        n_sel = sum(1 for x in self.papers if x["id"] in self.sel_papers)
        self.lbl_papers_info.setText(f"{total} papers · {n_sel} selected")
        if self._focused_paper not in {p["id"] for p in self.papers[:50]}:
            self._focused_paper = self.papers[0]["id"]
        for p in self.papers[:50]:
            pid = p["id"]
            authors = p.get("authors") or []
            au = ", ".join(str(a) for a in authors[:2] if a) + (" et al." if len(authors) > 2 else "")
            metadata = " · ".join(str(value) for value in (au, str(p.get("published") or "")[:4], p.get("venue")) if value)
            row = DiscoveryRow(p.get("title", ""), p.get("source", "arXiv"), metadata, pid in self.sel_papers)
            row.activated.connect(lambda i=pid: self._inspect_paper(i))
            row.checkbox.toggled.connect(lambda _=False, i=pid: self._toggle_paper(i))
            self._paper_chk[pid] = row.checkbox
            self._paper_rows[pid] = row
            if p.get("pdf_url"):
                b_pdf = QPushButton("PDF ↗")
                b_pdf.setObjectName("chipbtn")
                decorate_button(b_pdf)
                b_pdf.setToolTip("Open the PDF file")
                b_pdf.clicked.connect(lambda _=False, _u=p["pdf_url"]: QDesktopServices.openUrl(QUrl(_u)))
                row.layout().addWidget(b_pdf, 0, Qt.AlignTop)
            self.papers_layout.addWidget(row)
        self._inspect_paper(self._focused_paper)

    def _inspect_paper(self, pid):
        self._focused_paper = pid
        for key, row in self._paper_rows.items():
            row.set_active(key == pid)
        item = next((p for p in self.papers if p["id"] == pid), None)
        authors = (item or {}).get("authors") or []
        metadata = ", ".join(str(a) for a in authors if a)
        if item:
            for key, name in (("citations", "citations"), ("upvotes", "upvotes")):
                if _as_int(item.get(key)):
                    metadata += f" · {display_count(item[key])} {name}"
        self.paper_inspector.show_item(item, bookmarked=pid in self.bookmarks,
                                       selected=pid in self.sel_papers, metadata=metadata)

    def _toggle_paper(self, pid: str):
        """Chọn/bỏ chọn 1 paper — KHÔNG dựng lại cả danh sách.

        Trước đây hàm này gọi _render_papers(), xoá rồi tạo lại mọi thẻ. Chiều
        cao nội dung lập tức rơi về 0 rồi lớn lại, QScrollArea chặn thanh cuộn
        về 0 và màn hình nhảy lên đầu mỗi lần tick. Giờ chỉ cập nhật đúng ô
        checkbox và dòng đếm, nên màn hình đứng yên."""
        self.sel_papers.discard(pid) if pid in self.sel_papers else self.sel_papers.add(pid)
        self._update_count()
        _chk = (getattr(self, "_paper_chk", None) or {}).get(pid)
        if _chk is not None:
            _want = pid in self.sel_papers
            if _chk.isChecked() != _want:      # tránh lặp vô hạn với signal
                _chk.blockSignals(True)
                _chk.setChecked(_want)
                _chk.blockSignals(False)
        total = len(self.papers)
        n_sel = sum(1 for x in self.papers if x["id"] in self.sel_papers)
        self.lbl_papers_info.setText(f"{total} papers · {n_sel} selected")
        self._inspect_paper(self._focused_paper)

    # ---------- CREW PAGE (multi-agent automated research) ----------
    def _build_crew_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 14, 18, 10)
        v.setSpacing(8)

        head = QHBoxLayout()
        t = QLabel("Labs")
        t.setObjectName("pagehead")
        head.addWidget(t, 1)
        self.lbl_quota = QLabel("…")
        self.lbl_quota.setObjectName("usageSummary")
        head.addWidget(self.lbl_quota, 0, Qt.AlignVCenter)
        b_q = QPushButton("Refresh Quota")
        b_q.setObjectName("chipbtn")
        b_q.setToolTip("Read the real remaining request count from OpenRouter (does not cost a request)")
        b_q.clicked.connect(self._refresh_quota)
        head.addWidget(b_q, 0, Qt.AlignVCenter)
        self.btn_labs_focus = QPushButton("Focus results")
        self.btn_labs_focus.setCheckable(True)
        self.btn_labs_focus.setObjectName("chipbtn")
        self.btn_labs_focus.setShortcut("Ctrl+Shift+F")
        self.btn_labs_focus.setToolTip(
            "Hide setup, workspace bar, navigation and usage panel (Ctrl+Shift+F). "
            "Run, Stop and gate approvals stay available.")
        self.btn_labs_focus.toggled.connect(self._toggle_labs_focus)
        head.addWidget(self.btn_labs_focus)
        # Run controls must remain reachable while reading, using Files, or
        # focusing results — never bury Stop at the bottom of the setup scroll.
        self.btn_crew_run = QPushButton("Run Labs")
        self.btn_crew_run.setObjectName("primary")
        self.btn_crew_run.clicked.connect(self._on_crew_start)
        head.addWidget(self.btn_crew_run)
        self.btn_crew_stop = QPushButton("Stop")
        self.btn_crew_stop.setObjectName("danger")
        self.btn_crew_stop.setEnabled(False)
        self.btn_crew_stop.clicked.connect(self._on_crew_stop)
        head.addWidget(self.btn_crew_stop)
        v.addLayout(head)

        # ===================== WORKSPACE BAR =====================
        # One user-chosen local folder holds everything the app creates:
        # runs/, experiments/, exports/. With no workspace set, the same
        # subfolders live in the app's storage/ folder (still user-visible).
        ws_bar = self.labs_workspace_bar = QFrame()
        ws_bar.setObjectName("card")
        wv = QHBoxLayout(ws_bar)
        wv.setContentsMargins(12, 7, 12, 7)
        wv.setSpacing(8)
        self.lbl_workspace = QLabel("")
        self.lbl_workspace.setObjectName("hint")
        self.lbl_workspace.setWordWrap(True)
        self.lbl_workspace.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        wv.addWidget(self.lbl_workspace, 1)
        self.btn_ws_create = QPushButton("Create…")
        self.btn_ws_create.setObjectName("chipbtn")
        self.btn_ws_create.clicked.connect(self._create_workspace)
        wv.addWidget(self.btn_ws_create)
        self.btn_ws_open = QPushButton("Locate…")
        self.btn_ws_open.setObjectName("chipbtn")
        self.btn_ws_open.setToolTip(
            "Choose the local folder where run results, experiment outputs and "
            "exports are stored (subfolders runs/, experiments/, exports/)")
        self.btn_ws_open.clicked.connect(self._choose_workspace)
        wv.addWidget(self.btn_ws_open, 0)
        self.btn_ws_folder = QPushButton("Open Folder")
        self.btn_ws_folder.setObjectName("chipbtn")
        self.btn_ws_folder.setToolTip("Open the current storage folder in the file manager")
        self.btn_ws_folder.clicked.connect(self._open_workspace_folder)
        wv.addWidget(self.btn_ws_folder, 0)
        v.addWidget(ws_bar)
        self._render_workspace_label()

        self.labs_splitter = QSplitter(Qt.Horizontal)
        self.labs_splitter.setChildrenCollapsible(False)
        self.labs_splitter.setHandleWidth(9)
        self.labs_tools_host = QWidget()
        self.labs_tools_host.setMinimumWidth(0)
        self.labs_tools_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.labs_tools_host_layout = QVBoxLayout(self.labs_tools_host)
        self.labs_tools_host_layout.setContentsMargins(0, 0, 0, 0)
        self.labs_tools_host_layout.setSpacing(6)
        self.labs_tools_picker = QComboBox()
        self.labs_tools_picker.setObjectName("labsTabPicker")
        self.labs_tools_picker.setAccessibleName("Labs tools")
        self.labs_tools_picker.setVisible(False)
        self.labs_tools_host_layout.addWidget(self.labs_tools_picker)
        self.labs_tools = QTabWidget()
        self.labs_tools.setDocumentMode(True)
        self.labs_tools.setMinimumHeight(0)
        from .ui_design import labs_tabs_stylesheet
        self.labs_tools.tabBar().setDrawBase(False)
        self.labs_tools.tabBar().setUsesScrollButtons(True)
        self.labs_tools.tabBar().setExpanding(False)
        self.labs_tools.tabBar().setElideMode(Qt.ElideRight)
        self.labs_tools.setStyleSheet(labs_tabs_stylesheet())
        self.labs_tools.setMinimumWidth(0)
        self.labs_tools.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.labs_tools_host_layout.addWidget(self.labs_tools, 1)
        self.labs_splitter.addWidget(self.labs_tools_host)
        results = QWidget()
        self.labs_results_panel = results
        results.setMinimumWidth(0)
        results.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        result_layout = QVBoxLayout(results)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_layout.setSpacing(6)
        self.labs_splitter.addWidget(results)
        v.addWidget(self.labs_splitter, 1)

        # ===================== RUN SETUP CARD =====================
        setup = QFrame()
        setup.setObjectName("card")
        sv = QVBoxLayout(setup)
        sv.setContentsMargins(12, 10, 12, 10)
        sv.setSpacing(10)
        sv.setAlignment(Qt.AlignTop)

        question_label = QLabel("Research question")
        question_label.setObjectName("sectionhead")
        sv.addWidget(question_label)
        self.txt_question = ResearchQuestionInput()
        self.txt_question.setPlaceholderText(
            "Scientific research question, e.g.: “Compare local vs global attention mechanisms in Transformers for long documents?”")
        self.txt_question.sendRequested.connect(self._on_crew_start)
        sv.addWidget(self.txt_question)

        # context notice from the chat page (hidden when there is none)
        ctx_row = QHBoxLayout()
        ctx_row.setSpacing(6)
        self.lbl_crew_ctx = QLabel("")
        self.lbl_crew_ctx.setObjectName("selhint")
        self.lbl_crew_ctx.setWordWrap(True)
        ctx_row.addWidget(self.lbl_crew_ctx, 1)
        self.btn_crew_ctx_clear = QPushButton("✕")
        self.btn_crew_ctx_clear.setObjectName("chipx")
        self.btn_crew_ctx_clear.setFixedSize(18, 18)
        self.btn_crew_ctx_clear.setToolTip("Remove the chat context")
        self.btn_crew_ctx_clear.clicked.connect(self._clear_crew_context)
        ctx_row.addWidget(self.btn_crew_ctx_clear, 0, Qt.AlignTop)
        self.crew_ctx_row = QWidget()
        self.crew_ctx_row.setLayout(ctx_row)
        self.crew_ctx_row.setVisible(False)
        sv.addWidget(self.crew_ctx_row)
        self._crew_pending_ctx = ""
        self._crew_pending_seeds: list = []

        opts1 = QGridLayout()
        opts1.setSpacing(10)

        self.cbo_kind = QComboBox()
        self.cbo_kind.addItems(["Scientific Paper", "Research", "Literature Survey",
                                "Future Forecast"])
        _kind_saved = storage.get_setting("crew_task_kind", "paper")
        self.cbo_kind.setCurrentIndex(
            {"paper": 0, "research": 1, "survey": 2, "forecast": 3}.get(_kind_saved, 0))
        self.cbo_kind.setToolTip(
            "Task type: Scientific Paper (paper-style report format, document analysis) · "
            "Research (multi-angle analysis) · Literature Survey · Future Forecast.")
        self.cbo_kind.setFixedWidth(160)
        self.cbo_kind.currentIndexChanged.connect(
            lambda i: storage.set_setting(
                "crew_task_kind",
                ["paper", "research", "survey", "forecast"][max(0, i) % 4]))
        opts1.addWidget(QLabel("Task"), 0, 0)
        opts1.addWidget(self.cbo_kind, 0, 1)

        # Budget mode (Eco/Balanced/Premium)
        self.cbo_budget = QComboBox()
        self.cbo_budget.addItems(["Eco", "Balanced", "Premium"])
        _mode_saved = storage.get_setting("crew_budget_mode", "balanced")
        self.cbo_budget.setCurrentIndex(
            {"eco": 0, "balanced": 1, "premium": 2}.get(_mode_saved, 1))
        self.cbo_budget.setToolTip(
            "Eco: fast ~55 requests, no gap/verify/ensemble. "
            "Balanced: ~80 requests + gap detection. "
            "Premium: ~120 requests + verify/taxonomy/ensemble/reasoning.")
        self.cbo_budget.setFixedWidth(110)
        self.cbo_budget.currentIndexChanged.connect(
            lambda i: storage.set_setting(
                "crew_budget_mode", ["eco", "balanced", "premium"][max(0, i) % 3]))
        opts1.addWidget(QLabel("Budget"), 1, 0)
        opts1.addWidget(self.cbo_budget, 1, 1)

        self.spin_papers = QComboBox()
        self.spin_papers.addItems([f"{n} paper" for n in (4, 6, 8, 12, 16)])
        self.spin_papers.setCurrentIndex(2)
        self.spin_papers.setToolTip("Max papers kept after filtering")
        self.spin_papers.setFixedWidth(110)
        opts1.addWidget(QLabel("Sources"), 2, 0)
        opts1.addWidget(self.spin_papers, 2, 1)

        self.chk_gate = QCheckBox("Semi-autonomous research")
        self.chk_gate.setToolTip(
            "Review four decisions: research direction before discovery, selected sources, "
            "method before experiments/writing, and the final draft. Agents work automatically "
            "between reviews. Decisions and pending approvals survive Stop/Resume. "
            "Unanswered reviews pause after 15 minutes. Turn off for autonomous new runs.")
        # A new preference makes the requested workflow the default even for
        # installations that retained the former optional-gates default of False.
        self.chk_gate.setChecked(bool(storage.get_setting("crew_semi_autonomous", True)))
        self.chk_gate.toggled.connect(
            lambda on: storage.set_setting("crew_semi_autonomous", bool(on)))
        opts1.addWidget(self.chk_gate, 3, 0, 1, 2)
        sv.addLayout(opts1)

        self.chk_autonomous = QCheckBox("Agent-directed web discovery")
        self.chk_autonomous.setChecked(bool(storage.get_setting("crew_autonomous_web", True)))
        self.chk_autonomous.setToolTip(
            "Let Labs choose searches, read public websites and PDFs, follow links and collect data "
            "within the approved research scope. "
            "It checks evidence gaps and saves every action for Resume. Eco/Balanced/Premium "
            "control collection limits. Experiments remain a separate option.")
        self.chk_autonomous.toggled.connect(
            lambda on: storage.set_setting("crew_autonomous_web", bool(on)))
        sv.addWidget(self.chk_autonomous)

        # Writing controls are separate from execution and advanced research
        # settings. Selecting a long run never opts the user into running code.
        self.chk_long_run = QCheckBox("Long run")
        self.chk_long_run.setChecked(bool(storage.get_setting("crew_long_run", False)))
        self.chk_long_run.setToolTip(
            "Enable section-by-section writing and durable research context. "
            "Request and per-step time caps below still apply, as does daily quota.")
        sv.addWidget(self.chk_long_run)
        self.chk_deep_report = QCheckBox("Deep report (section-by-section)")
        self.chk_deep_report.setChecked(bool(storage.get_setting("crew_deep_report", False)))
        self.chk_deep_report.setToolTip(
            "Write an outline, then each section separately. Uses more requests; "
            "article and section lengths are targets, not guarantees.")
        self.chk_deep_report.toggled.connect(
            lambda on: storage.set_setting("crew_deep_report", bool(on)))
        sv.addWidget(self.chk_deep_report)
        self.chk_article_quality = QCheckBox("Evidence-first articles")
        self.chk_article_quality.setChecked(bool(storage.get_setting("crew_article_quality", True)))
        self.chk_article_quality.setToolTip(
            "Source-linked evidence, argument-based section outlines and targeted revisions. "
            "Enables section-by-section writing and uses extra requests; does not enable experiments.")
        sv.addWidget(self.chk_article_quality)

        def choice(values, key, default, unit):
            combo = QComboBox()
            for value in values:
                combo.addItem(f"{value:,} {unit}", value)
            saved = combo.findData(_as_int(storage.get_setting(key, default)))
            combo.setCurrentIndex(saved if saved >= 0 else combo.findData(default))
            combo.currentIndexChanged.connect(
                lambda _, w=combo, k=key: storage.set_setting(k, w.currentData()))
            return combo

        long_opts = QGridLayout()
        long_opts.setHorizontalSpacing(8)
        long_opts.setVerticalSpacing(8)
        self.cbo_article_words = choice(
            (3000, 6000, 9000, 12000, 20000, 30000), "crew_article_words", 12000, "words")
        self.cbo_section_words = choice(
            (400, 800, 1200, 1800, 2400), "crew_section_words", 1800, "words")
        self.cbo_context_chars = choice(
            (90000, 180000, 360000, 600000), "crew_context_chars", 180000, "chars")
        self.cbo_run_requests = choice(
            (150, 250, 400), "crew_long_requests", 250, "requests")
        self.cbo_run_requests.setToolTip(
            "Maximum model requests for Long run or Resume; ordinary runs use the "
            "Budget mode cap. Daily quota may stop any session sooner.")
        self.cbo_context_chars.setToolTip(
            "Research context budget in characters, not tokens. Model limits may reduce it.")
        for row, (label, widget) in enumerate((
                ("Article target", self.cbo_article_words),
                ("Section target", self.cbo_section_words),
                ("Research context", self.cbo_context_chars),
                ("Run cap", self.cbo_run_requests))):
            lab = QLabel(label)
            lab.setBuddy(widget)
            long_opts.addWidget(lab, row, 0)
            long_opts.addWidget(widget, row, 1)
        sv.addLayout(long_opts)
        long_note = QLabel(
            "Long run enables deep report, not experiments. Caps apply per session "
            "and per step, not to total wall-clock time. Targets are not guarantees.")
        long_note.setObjectName("hint")
        long_note.setWordWrap(True)
        sv.addWidget(long_note)

        self.chk_exp = QCheckBox("Experiments (allow code execution)")
        self.chk_exp.setToolTip(
            "OFF: analysis only, no code runs. ON: writes and executes experiments "
            "in the configured sandbox after AST scan. Long run never enables this.")
        self.chk_exp.setChecked(bool(storage.get_setting("crew_run_experiments", False)))
        self.chk_exp.toggled.connect(
            lambda on: storage.set_setting("crew_run_experiments", bool(on)))
        sv.addWidget(self.chk_exp)

        self.btn_labs_advanced = QPushButton("Advanced settings")
        self.btn_labs_advanced.setObjectName("chipbtn")
        self.btn_labs_advanced.setCheckable(True)
        sv.addWidget(self.btn_labs_advanced)
        self.labs_advanced = QWidget()
        advanced_layout = QVBoxLayout(self.labs_advanced)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        sv.addWidget(self.labs_advanced)
        opts2 = QGridLayout()
        opts2.setSpacing(10)
        self.chk_deep = QCheckBox("Deep (pool ~150)")
        self.chk_deep.setToolTip(
            "OFF (default): pool ~30, judge 1-2 requests. ON: each source is probed 18 "
            "(pool ~150 after dedup) + triage with mercury-decide before the judge round.")
        self.chk_deep.setChecked(bool(storage.get_setting("crew_deep", False)))
        self.chk_deep.toggled.connect(
            lambda on: storage.set_setting("crew_deep", bool(on)))
        opts2.addWidget(self.chk_deep, 0, 0, 1, 2)


        self.chk_reason = QCheckBox("Show AI thinking")
        self.chk_reason.setToolTip(
            "OFF (default): each step shows only its title + model + tokens. ON: also show "
            "the reasoning and the raw answer of each step as it runs.")
        self.chk_reason.setChecked(bool(storage.get_setting("crew_want_reasoning", False)))
        self.chk_reason.toggled.connect(
            lambda on: storage.set_setting("crew_want_reasoning", bool(on)))
        opts2.addWidget(self.chk_reason, 1, 0, 1, 2)


        self.chk_power = QCheckBox("Max effort")
        self.chk_power.setToolTip(
            "Max mode: every role uses effort=high and the maximum token budget. "
            "The hallucination filter stays enabled.")
        self.chk_power.setChecked(bool(storage.get_setting("crew_power", False)))
        opts2.addWidget(self.chk_power, 3, 0, 1, 1)

        self.spin_pow_cap = QComboBox()
        self.spin_pow_cap.addItems(["8k", "16k", "32k", "64k"])
        self.spin_pow_cap.setCurrentIndex(2)
        self.spin_pow_cap.setFixedWidth(80)
        self.spin_pow_cap.setToolTip("Token answer budget cap per step when max is on")
        opts2.addWidget(self.spin_pow_cap, 3, 1, 1, 1)

        self.spin_pow_time = choice((10, 15, 30, 60), "crew_step_minutes", 15, "min")
        self.spin_pow_time.setToolTip(
            "Timeout for each model step when Long run, Max effort or Resume is used. "
            "This is not a total run time limit.")
        long_opts.addWidget(self.spin_pow_time, 4, 1)
        long_opts.addWidget(QLabel("Step timeout"), 4, 0)
        advanced_layout.addLayout(opts2)

        def _toggle_advanced(on):
            self.labs_advanced.setVisible(on)
            self.btn_labs_advanced.setText("Hide advanced settings" if on else "Show advanced settings")
            storage.set_setting("labs_advanced_open", bool(on))
        self.btn_labs_advanced.setChecked(bool(storage.get_setting("labs_advanced_open", False)))
        self.btn_labs_advanced.toggled.connect(_toggle_advanced)
        _toggle_advanced(self.btn_labs_advanced.isChecked())

        def _writing_options():
            long_run = self.chk_long_run.isChecked()
            writing = long_run or self.chk_deep_report.isChecked() or self.chk_article_quality.isChecked()
            self.cbo_article_words.setEnabled(writing)
            self.cbo_section_words.setEnabled(writing)
            self.cbo_context_chars.setEnabled(long_run)
            resume_ready = getattr(self, "_labs_resume_available", False)
            self.cbo_run_requests.setEnabled(long_run or resume_ready)
            self.spin_pow_cap.setEnabled(self.chk_power.isChecked())
            self.spin_pow_time.setEnabled(self.chk_power.isChecked() or long_run or resume_ready)
        def _toggle_long(on):
            storage.set_setting("crew_long_run", bool(on))
            if on:
                self.chk_deep_report.setChecked(True)
            self.chk_deep_report.setEnabled(not on)
            _writing_options()
        def _toggle_quality(on):
            storage.set_setting("crew_article_quality", bool(on))
            if on:
                self.chk_deep_report.setChecked(True)
            _writing_options()
        self.chk_article_quality.toggled.connect(_toggle_quality)
        self.chk_long_run.toggled.connect(_toggle_long)
        self.chk_deep_report.toggled.connect(_writing_options)
        self.chk_power.toggled.connect(_writing_options)
        _toggle_quality(self.chk_article_quality.isChecked())
        _toggle_long(self.chk_long_run.isChecked())

        # sandbox status (checked on the background thread — docker info / wsl --list)
        self.lbl_sandbox = QLabel("Sandbox: checking…")
        self.lbl_sandbox.setObjectName("hint")
        self.lbl_sandbox.setWordWrap(True)
        sv.addWidget(self.lbl_sandbox)
        self.labs_setup_scroll = setup_scroll = QScrollArea()
        setup_scroll.setFrameShape(QFrame.NoFrame)
        setup_scroll.setWidgetResizable(True)
        setup_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        setup_scroll.setWidget(setup)
        self.labs_tools.addTab(setup_scroll, "Setup")
        from .workspace_ui import WorkspacePanel
        self.workspace_panel = WorkspacePanel()
        self.labs_tools.addTab(self.workspace_panel, "Files")
        self.labs_tools.addTab(self.workspace_panel.research_panel, "Research materials")
        from .research_authoring_ui import ConferenceAuthoringPanel,AuthoringController
        self.authoring_panel=ConferenceAuthoringPanel(lambda:self._authoring.plot(),lambda:self._authoring.compile())
        self._authoring=AuthoringController(self,self.authoring_panel)
        self.workspace_panel.research_panel.projectChanged.connect(
            lambda record:self.authoring_panel.venue.setCurrentText(record.get('venue_profile','generic')))
        self.labs_tools.addTab(self.authoring_panel,'Authoring')
        from .orchestra_ui import OrchestraControls,OrchestraController
        self.orchestra_panel=OrchestraControls();self._orchestra=OrchestraController(self,self.orchestra_panel)
        self.labs_tools.addTab(self.orchestra_panel,'Writing engine')
        from .research_quality_ui import ResearchQualityPanel,ResearchQualityController
        self.quality_panel=ResearchQualityPanel();self._quality=ResearchQualityController(self,self.quality_panel)
        self.labs_tools.addTab(self.quality_panel,'Research quality')
        self.labs_tools.currentChanged.connect(
            lambda i: self.workspace_panel.reload() if i == 1 else None)

        runs = QWidget()
        runs_layout = QVBoxLayout(runs)
        runs_layout.setAlignment(Qt.AlignTop)
        runs_layout.addWidget(QLabel("Saved runs"))
        self.cbo_labs_runs = QComboBox()
        self.cbo_labs_runs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.cbo_labs_runs.currentIndexChanged.connect(self._labs_run_selected)
        runs_layout.addWidget(self.cbo_labs_runs)
        run_actions = QHBoxLayout()
        self.btn_labs_open_run = QPushButton("Open")
        self.btn_labs_open_run.clicked.connect(self._open_labs_run)
        run_actions.addWidget(self.btn_labs_open_run)
        self.btn_labs_resume = QPushButton("Resume")
        self.btn_labs_resume.setObjectName("primary")
        self.btn_labs_resume.clicked.connect(self._resume_labs_run)
        run_actions.addWidget(self.btn_labs_resume)
        refresh_runs = QPushButton("Refresh")
        refresh_runs.clicked.connect(self._refresh_labs_runs)
        run_actions.addWidget(refresh_runs)
        runs_layout.addLayout(run_actions)
        self.lbl_labs_run = QLabel("")
        self.lbl_labs_run.setObjectName("hint")
        self.lbl_labs_run.setWordWrap(True)
        self.lbl_labs_run.setTextFormat(Qt.PlainText)
        runs_layout.addWidget(self.lbl_labs_run)
        resume_note = QLabel(
            "Open reads saved reports and artifacts. Resume uses the saved question, "
            "settings and input snapshots, with a fresh session allowance from Setup's "
            "run cap and step timeout. Saved human approvals remain required. "
            "Code runs only if Experiments is checked now.")
        resume_note.setObjectName("hint")
        resume_note.setWordWrap(True)
        runs_layout.addWidget(resume_note)
        self.labs_tools.addTab(runs, "Runs")
        self.labs_tools.currentChanged.connect(
            lambda i: self._refresh_labs_runs() if self.labs_tools.widget(i) is runs else None)
        from .pipeline_bench_ui import PipelineBenchmarkPanel
        self.pipeline_benchmark_panel = PipelineBenchmarkPanel(self)
        self.pipeline_benchmark_scroll = QScrollArea()
        self.pipeline_benchmark_scroll.setFrameShape(QFrame.NoFrame)
        self.pipeline_benchmark_scroll.setWidgetResizable(True)
        self.pipeline_benchmark_scroll.setWidget(self.pipeline_benchmark_panel)
        self.labs_tools.addTab(self.pipeline_benchmark_scroll, "Benchmark")
        self.labs_model_roles_page = self._build_labs_model_roles_page()
        self.labs_tools.addTab(self.labs_model_roles_page, "Model roles")
        self.labs_tools.currentChanged.connect(
            lambda index: self._refresh_labs_model_role_options()
            if self.labs_tools.widget(index) is self.labs_model_roles_page else None)

        for index in range(self.labs_tools.count()):
            full_label = self.labs_tools.tabText(index)
            short_label = {
                "Research materials": "Materials",
                "Writing engine": "Writing",
                "Research quality": "Quality",
            }.get(full_label, full_label)
            self.labs_tools.setTabText(index, short_label)
            self.labs_tools.setTabToolTip(index, full_label)
            self.labs_tools_picker.addItem(full_label, index)
        self.labs_tools_picker.currentIndexChanged.connect(
            lambda index: self.labs_tools.setCurrentIndex(index) if index >= 0 else None)
        self.labs_tools.currentChanged.connect(self._sync_labs_tools_picker)

        # ---- HITL gate panel (hidden until a gate fires) ----
        self.gate_panel = QFrame()
        self.gate_panel.setObjectName("card")
        gv = QVBoxLayout(self.gate_panel)
        gv.setContentsMargins(12, 9, 12, 9)
        gv.setSpacing(6)
        gh = QHBoxLayout()
        self.lbl_gate_title = QLabel("Gate")
        self.lbl_gate_title.setObjectName("crewhead")
        self.lbl_gate_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        gh.addWidget(self.lbl_gate_title, 1)
        self.btn_gate_ok = QPushButton("Approve && continue")
        self.btn_gate_ok.setObjectName("primary")
        self.btn_gate_ok.clicked.connect(lambda: self._gate_decide(True))
        gh.addWidget(self.btn_gate_ok)
        self.btn_gate_stop = QPushButton("Stop here")
        self.btn_gate_stop.setObjectName("danger")
        self.btn_gate_stop.clicked.connect(lambda: self._gate_decide(False))
        gh.addWidget(self.btn_gate_stop)
        gv.addLayout(gh)
        self.lbl_gate_body = QLabel("")
        self.lbl_gate_body.setObjectName("hint")
        self.lbl_gate_body.setTextFormat(Qt.PlainText)
        self.lbl_gate_body.setWordWrap(True)
        self.lbl_gate_body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_gate_body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_gate_body.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        gate_scroll = QScrollArea()
        gate_scroll.setWidgetResizable(True)
        gate_scroll.setFrameShape(QFrame.NoFrame)
        gate_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        gate_scroll.setMaximumHeight(160)
        gate_scroll.setWidget(self.lbl_gate_body)
        gv.addWidget(gate_scroll)
        self.gate_panel.setVisible(False)
        result_layout.addWidget(self.gate_panel)

        # ===================== RESULTS AREA (3 TABS) =====================
        self.crew_tabs = QTabWidget()
        self.crew_tabs.setDocumentMode(True)
        self.crew_tabs.tabBar().setDrawBase(False)
        self.crew_tabs.setStyleSheet(labs_tabs_stylesheet())

        # tab 1 — progress: the timeline + a detail card per step
        tab_prog = QWidget()
        tv = QVBoxLayout(tab_prog)
        tv.setContentsMargins(2, 6, 2, 2)
        tv.setSpacing(6)
        self.crew_timeline = QLabel("Not run yet. Labs has these roles: find papers → "
                                    "synthesize methods → analyze evidence → critique → "
                                    "write the scientific report → peer review.")
        self.crew_timeline.setObjectName("crewtimeline")
        self.crew_timeline.setWordWrap(True)
        # A long label must not push the page's minimum width. The timeline,
        # detail stream and existing usage panel each have a resizable pane.
        self.crew_timeline.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.crew_timeline.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_crew_run_status = QLabel("Ready — waiting for a research task.")
        self.lbl_crew_run_status.setObjectName("crewRunStatus")
        self.lbl_crew_run_status.setProperty("state", "idle")
        self.lbl_crew_run_status.setAccessibleName("Research task status")
        self._crew_status_message = "Ready — waiting for a research task."
        self._crew_status_frame = 0
        self._crew_activity_timer = QTimer(self)
        self._crew_activity_timer.setInterval(130)
        self._crew_activity_timer.timeout.connect(self._tick_crew_run_status)
        result_layout.addWidget(self.lbl_crew_run_status)
        self.labs_progress_splitter = QSplitter(Qt.Vertical)
        self.labs_progress_splitter.setHandleWidth(8)
        self.labs_progress_splitter.setChildrenCollapsible(False)
        tv.addWidget(self.labs_progress_splitter, 1)
        tl_scroll = QScrollArea()
        tl_scroll.setWidgetResizable(True)
        tl_scroll.setMinimumHeight(70)
        tl_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tl_scroll.setFrameShape(QFrame.NoFrame)
        tl_body = QWidget()
        tl_lay = QVBoxLayout(tl_body)
        tl_lay.setContentsMargins(0, 0, 6, 0)
        tl_lay.setAlignment(Qt.AlignTop)
        tl_lay.addWidget(self.crew_timeline)
        tl_scroll.setWidget(tl_body)
        self.crew_timeline_scroll = tl_scroll
        self.labs_progress_splitter.addWidget(tl_scroll)
        self.crew_scroll, self.crew_layout = self._scroll_with_layout()
        self.crew_scroll.setMinimumHeight(100)
        self.labs_progress_splitter.addWidget(self.crew_scroll)

        # Existing usage panel; focus mode hides it to give the run log room.
        hud_panel = self.labs_hud_panel = QFrame()
        hud_panel.setObjectName("card")
        hv = QVBoxLayout(hud_panel)
        hv.setContentsMargins(10, 6, 10, 8)
        hv.setSpacing(4)
        self.hud = TokenHUD(parent=hud_panel)
        hv.addWidget(self.hud)
        self.labs_progress_splitter.addWidget(hud_panel)

        self.crew_tabs.addTab(tab_prog, "Progress")

        # tab 2 — report: renders 08_report.md right inside the app
        tab_rep = QWidget()
        rv = QVBoxLayout(tab_rep)
        rv.setContentsMargins(2, 6, 2, 2)
        self.crew_rep_scroll, self.crew_report_layout = self._scroll_with_layout()
        self.crew_rep_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.crew_report_layout.setContentsMargins(24, 20, 24, 24)
        self.crew_report_layout.setSpacing(12)
        self.crew_rep_scroll.widget().setStyleSheet(
            "QLabel#msgtext, QLabel#msgli, QLabel#msgquote { font-size:15px; }"
            "QLabel#msghead { font-size:18px; } QLabel#code { font-size:13px; }")
        rv.addWidget(self.crew_rep_scroll, 1)
        self.crew_tabs.addTab(tab_rep, "Report")

        # tab 3 — artifacts: every artifact of the run
        tab_art = QWidget()
        av = QVBoxLayout(tab_art)
        av.setContentsMargins(2, 6, 2, 2)
        self.crew_art_scroll, self.crew_artifacts_layout = self._scroll_with_layout()
        self.crew_art_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.crew_artifacts_layout.setContentsMargins(16, 14, 16, 18)
        self.crew_artifacts_layout.setSpacing(10)
        av.addWidget(self.crew_art_scroll, 1)
        self.crew_tabs.addTab(tab_art, "Artifacts")
        result_layout.addWidget(self.crew_tabs, 1)

        # ---- QC & export toolbar (QC plan + LaTeX export) ----
        qc_row = QHBoxLayout()
        qc_row.setSpacing(8)
        # "&&" is Qt's escape for a literal ampersand. A single "&" is a mnemonic
        # marker, so "QC & Polish" rendered as "QC  Polish" with the & invisible.
        self.btn_polish = QPushButton("QC && Polish")
        self.btn_polish.setObjectName("primary")
        self.btn_polish.setToolTip(
            "Deterministic QC scans (0 requests) + controlled polish of flagged blocks "
            "+ Crossref reference check. Never overwrites 08_report.md.")
        self.btn_polish.clicked.connect(self._on_polish_start)
        qc_row.addWidget(self.btn_polish)
        self.cbo_polish_lang = QComboBox()
        self.cbo_polish_lang.addItem("English only", "en")
        self.cbo_polish_lang.setEnabled(False)
        self.cbo_polish_lang.setFixedWidth(160)
        qc_row.addWidget(self.cbo_polish_lang)
        self.spn_polish_rounds = QComboBox()
        self.spn_polish_rounds.addItems(["1", "2", "3", "4", "5"])
        self.spn_polish_rounds.setCurrentIndex(4)
        self.spn_polish_rounds.setFixedWidth(55)
        self.spn_polish_rounds.setToolTip("Max polish rounds (stop rules may end earlier)")
        qc_row.addWidget(self.spn_polish_rounds)
        self.cbo_latex_tpl = QComboBox()
        self.cbo_latex_tpl.addItem("LaTeX: plain", "plain")
        self.cbo_latex_tpl.addItem("NeurIPS", "neurips")
        self.cbo_latex_tpl.addItem("ICLR", "iclr")
        self.cbo_latex_tpl.addItem("ICML", "icml")
        self.cbo_latex_tpl.addItem("CVPR 2027", "cvpr")
        self.cbo_latex_tpl.setFixedWidth(120)
        self.cbo_latex_tpl.setToolTip("CVPR 2027 and ICLR 2026 export a complete project with official "
                                    "styles under the run's latex folder. Other layouts retain legacy hints.")
        self.lbl_qc = QLabel("")
        self.lbl_qc.setObjectName("hint")
        self.lbl_qc.setWordWrap(True)
        rv.insertWidget(1, self.lbl_qc)
        export_row = QHBoxLayout()
        export_row.addWidget(self.cbo_latex_tpl)
        self.btn_bib = QPushButton("BibTeX")
        self.btn_bib.setObjectName("chipbtn")
        self.btn_bib.setEnabled(False)
        self.btn_bib.clicked.connect(lambda: self._export_polish_file("bib_path", "BibTeX", "*.bib"))
        export_row.addWidget(self.btn_bib)
        self.btn_ris = QPushButton("RIS")
        self.btn_ris.setObjectName("chipbtn")
        self.btn_ris.setEnabled(False)
        self.btn_ris.clicked.connect(lambda: self._export_polish_file("ris_path", "RIS", "*.ris"))
        export_row.addWidget(self.btn_ris)
        self.btn_tex = QPushButton("LaTeX")
        self.btn_tex.setObjectName("chipbtn")
        self.btn_tex.setToolTip("Compilable LaTeX article (sections, citations, figure) + references.bib")
        self.btn_tex.setEnabled(False)
        self.btn_tex.clicked.connect(lambda: self._export_polish_file("tex_path", "LaTeX", "*.tex"))
        export_row.addWidget(self.btn_tex)
        rv.insertLayout(0, qc_row)

        foot = QHBoxLayout()
        self.lbl_crew_dir = QLabel("")
        self.lbl_crew_dir.setObjectName("hint")
        self.lbl_crew_dir.setTextFormat(Qt.PlainText)
        self.lbl_crew_dir.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_crew_dir.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        result_layout.addWidget(self.lbl_crew_dir)
        b_open = QPushButton("Results folder")
        b_open.setObjectName("chipbtn")
        b_open.clicked.connect(self._open_crew_dir)
        foot.addWidget(b_open, 0)
        b_exp = QPushButton("Export Report .md")
        b_exp.setObjectName("chipbtn")
        b_exp.clicked.connect(lambda: self._export_crew_report())
        foot.addWidget(b_exp, 0)
        self.btn_crew_pdf = QPushButton("Export PDF")
        self.btn_crew_pdf.setObjectName("chipbtn")
        self.btn_crew_pdf.setToolTip("Save a PDF copy. This does not approve the report for publication.")
        self.btn_crew_pdf.clicked.connect(self._export_crew_pdf)
        foot.addWidget(self.btn_crew_pdf, 0)
        export_row.addStretch(1)
        rv.insertLayout(2, export_row)
        result_layout.addLayout(foot)

        self._crew_stop_flag = {"stop": False}
        self._crew_worker = None
        self._polish_worker = None
        self._polish_result = {}
        self._crew_run_dir = ""
        self._crew_report = ""
        self._crew_kind = storage.get_setting("crew_task_kind", "research")
        self._render_quota_bar()
        self._quota_last_attempt = None
        self._quota_attempt_day = None
        self._quota_sync_inflight = False
        self._quota_timer = QTimer(self)
        self._quota_timer.setInterval(1000)
        self._quota_timer.timeout.connect(self._tick_quota)
        self.labs_splitter.setStretchFactor(0, 0)
        self.labs_splitter.setStretchFactor(1, 1)
        self.labs_progress_splitter.setStretchFactor(0, 0)
        self.labs_progress_splitter.setStretchFactor(1, 1)
        self.labs_progress_splitter.setStretchFactor(2, 0)
        self._labs_splitters = (
            (self.labs_splitter, "labs_panel_sizes", [520, 1200]),
            (self.labs_progress_splitter, "labs_progress_sizes", [130, 450, 240]),
            (self.workspace_panel.splitter, "labs_file_sizes", [300, 400]),
        )
        for splitter, key, defaults in self._labs_splitters:
            sizes = storage.get_setting(key, defaults)
            if not self._valid_labs_sizes(sizes, len(defaults)):
                sizes = defaults
            splitter.setSizes(sizes)
            splitter.splitterMoved.connect(
                lambda *_, s=splitter, k=key: self._save_labs_splitter(s, k))
        self._labs_normal_sizes = {}
        self.btn_labs_focus.setChecked(bool(storage.get_setting("labs_focus_results", False)))
        QTimer.singleShot(0, self._update_labs_responsive_layout)
        self._labs_run_selected()
        return w

    def _build_labs_model_roles_page(self) -> QWidget:
        """Model catalog refresh and per-role model preferences for Labs runs."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        title = QLabel("Free models & role assignments")
        title.setObjectName("sectionhead")
        layout.addWidget(title)
        note = QLabel(
            "Scan OpenRouter's live catalog, then choose a preferred free model for each Labs role. "
            "New or previously failing models are tested one at a time before joining the pool. "
            "Previously passed models are skipped until a runtime error requires another test. "
            "New choices take effect on the next run and keep the role's remaining models as fallbacks.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addWidget(note)

        self.chk_labs_model_scan = QCheckBox("Automatically sync free models")
        self.chk_labs_model_scan.setChecked(bool(storage.get_setting("models_auto_refresh", True)))
        self.chk_labs_model_scan.toggled.connect(self._set_auto_model_scan)
        layout.addWidget(self.chk_labs_model_scan)
        interval_row = QHBoxLayout()
        interval_row.addWidget(QLabel("Scan interval"))
        self.cbo_labs_model_scan_hours = QComboBox()
        from .model_catalog import scan_hours
        for hours in (1, 6, 12, 24):
            self.cbo_labs_model_scan_hours.addItem(f"Every {hours} hour(s)", hours)
        self.cbo_labs_model_scan_hours.setCurrentIndex(
            self.cbo_labs_model_scan_hours.findData(scan_hours()))
        self.cbo_labs_model_scan_hours.currentIndexChanged.connect(
            lambda _: storage.set_setting("models_scan_hours", self.cbo_labs_model_scan_hours.currentData()))
        interval_row.addWidget(self.cbo_labs_model_scan_hours, 1)
        layout.addLayout(interval_row)

        scan_row = QHBoxLayout()
        self.btn_labs_model_scan = QPushButton("Scan OpenRouter models")
        self.btn_labs_model_scan.setObjectName("chipbtn")
        self.btn_labs_model_scan.setMinimumHeight(34)
        self.btn_labs_model_scan.clicked.connect(self._on_labs_model_scan)
        scan_row.addWidget(self.btn_labs_model_scan)
        self.lbl_labs_model_catalog = QLabel("")
        self.lbl_labs_model_catalog.setObjectName("hint")
        self.lbl_labs_model_catalog.setWordWrap(True)
        scan_row.addWidget(self.lbl_labs_model_catalog, 1)
        layout.addLayout(scan_row)
        log_button = QPushButton("View model test log")
        log_button.setObjectName("chipbtn")
        log_button.clicked.connect(self._show_model_test_log)
        layout.addWidget(log_button, 0, Qt.AlignLeft)

        self.labs_model_roles_scroll = QScrollArea()
        self.labs_model_roles_scroll.setWidgetResizable(True)
        self.labs_model_roles_scroll.setFrameShape(QFrame.NoFrame)
        self.labs_model_roles_content = QWidget()
        self.labs_model_roles_layout = QGridLayout(self.labs_model_roles_content)
        self.labs_model_roles_layout.setContentsMargins(4, 6, 4, 6)
        self.labs_model_roles_layout.setHorizontalSpacing(12)
        self.labs_model_roles_layout.setVerticalSpacing(8)
        self.labs_model_roles_scroll.setWidget(self.labs_model_roles_content)
        layout.addWidget(self.labs_model_roles_scroll, 1)
        self.labs_model_role_combos = {}
        self._refresh_labs_model_role_options()
        return page

    def _refresh_labs_model_role_options(self):
        """Rebuild role pickers from the current catalog, keeping valid saved choices."""
        if not hasattr(self, "labs_model_roles_layout"):
            return
        layout = self.labs_model_roles_layout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        from . import budget as _B
        from .model_catalog import assignments
        saved = assignments()
        catalog = _B.FREE_MODELS
        eligible = sorted((info for info in catalog.values() if info.chat_eligible),
                          key=lambda info: (info.name.casefold(), info.id))
        roles = sorted(_B.ROLE_MODELS, key=lambda role: _B.ROLE_LABEL.get(role, role).casefold())
        self.labs_model_role_combos = {}
        for row, role in enumerate(roles):
            label = QLabel(_B.ROLE_LABEL.get(role, role.replace("_", " ").title()) + f" ({role})")
            label.setWordWrap(True)
            label.setObjectName("settingsFieldLabel")
            combo = QComboBox()
            combo.setObjectName("labsModelRole_" + role)
            combo.setAccessibleName("Model for " + _B.ROLE_LABEL.get(role, role))
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.setMinimumWidth(0)
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            defaults = [mid for mid in _B.ROLE_MODELS[role] if mid in catalog and catalog[mid].chat_eligible]
            default_name = catalog[defaults[0]].name if defaults else "no text model"
            combo.addItem(f"Automatic · {default_name}", "")
            for info in eligible:
                combo.addItem(f"{info.name} · {info.id}", info.id)
            selected = saved.get(role, "")
            index = combo.findData(selected) if isinstance(selected, str) else -1
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.setToolTip(combo.currentText())
            combo.currentTextChanged.connect(combo.setToolTip)
            combo.currentIndexChanged.connect(
                lambda _index, r=role, picker=combo: self._save_labs_role_model(
                    r, picker.currentData()))
            layout.addWidget(label, row, 0)
            layout.addWidget(combo, row, 1)
            self.labs_model_role_combos[role] = combo

        if hasattr(self, "lbl_labs_model_catalog"):
            from .model_catalog import CATALOG_KEY
            record = storage.get_setting(CATALOG_KEY, {})
            checked = record.get("checked_at") if isinstance(record, dict) else None
            stamp = (dt.datetime.fromtimestamp(checked).strftime("%d/%m %H:%M")
                     if isinstance(checked, (float, int)) else "bundled list; scan to verify")
            self.lbl_labs_model_catalog.setText(
                f"{len(catalog)} free model(s) · {len(eligible)} available for text roles · {stamp}")

    def _save_labs_role_model(self, role: str, model: str | None):
        from .model_catalog import set_assignment
        try:
            set_assignment(role, model or "")
        except ValueError:
            self._refresh_labs_model_role_options()
            self.lbl_labs_model_catalog.setText("That model is no longer available. Choose another model.")

    def _show_model_test_log(self):
        from .model_health import log_text
        dialog = QDialog(self)
        dialog.setWindowTitle("Free model test log")
        dialog.resize(880, 560)
        layout = QVBoxLayout(dialog)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setPlainText(log_text())
        layout.addWidget(text)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignRight)
        dialog.exec()

    def _labs_role_model_plan(self) -> dict[str, list[str]]:
        """Prefer selected models while retaining known per-role fallbacks."""
        if storage.get_api_provider() != "openrouter":
            return {}
        from .model_catalog import role_plan
        return role_plan()

    def _on_labs_model_scan(self):
        self._on_model_refresh()

    def _set_auto_model_scan(self, enabled: bool):
        storage.set_setting("models_auto_refresh", enabled)
        for name in ("chk_model_refresh", "chk_labs_model_scan"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.blockSignals(True)
                widget.setChecked(enabled)
                widget.blockSignals(False)
        if enabled and hasattr(self, "_model_scan_timer"):
            self._maybe_scan_models()

    # ---------- quota ----------
    def _render_quota_bar(self):
        s = budget.BUDGET.snapshot()
        used, cap = s.get("day_used", s["calls"]), s["cap"]
        left = s["crew_remaining"]
        # Short label to fit the header; full details are in the tooltip (hover).
        total_left = s.get("day_remaining", max(0, cap - used))
        self.lbl_quota.setText(f"UTC <b>{used}</b>/{cap} · <b>{total_left}</b> left")
        detail = [f"Today (UTC) {used}/{cap} requests",
                  f"left for labs {left}",
                  f"chat reserve {s['chat_reserve']}",
                  "Daily reset: 00:00 UTC (07:00 Vietnam time)"]
        if s.get("server_remaining") is not None:
            detail.append(f"OpenRouter reports {s['server_remaining']} remaining")
        if s.get("reset_at_utc"):
            detail.append(f"reset {s['reset_at_utc']}")
        bm = s.get("by_model") or {}
        if bm:
            top = sorted(bm.items(), key=lambda kv: -kv[1])[:3]
            detail.append(" · ".join(f"{k.split('/')[-1][:18]} ×{v}" for k, v in top))
        self.lbl_quota.setToolTip("\n".join(detail))
        if s.get("save_failed"):
            # Keep the usage readout on the shared neutral text color; make the
            # persistence failure explicit rather than relying on a bright tint.
            self.lbl_quota.setText(self.lbl_quota.text() +
                                   "  ·  ⚠ COUNTER NOT SAVED")
            self.lbl_quota.setToolTip(
                self.lbl_quota.toolTip() + f"\nSave error: {s.get('save_error', '')}")
        elif left <= 30:
            self.lbl_quota.setText(self.lbl_quota.text() + "  ·  ⚠ LOW")
        self.lbl_quota.setStyleSheet("")

    def _tick_quota(self):
        if not self.pages["crew"].isVisible():
            return
        self._render_quota_bar()
        day = budget.utc_date()
        now = time.monotonic()
        if (not self._quota_sync_inflight and
                (self._quota_attempt_day != day or self._quota_last_attempt is None
                 or now - self._quota_last_attempt >= 300)):
            self._refresh_quota(automatic=True)

    def _refresh_quota(self, _checked=False, *, automatic=False):
        if self._quota_sync_inflight:
            return
        key = storage.get_api_key()
        if not key:
            if not automatic:
                self.statusBar().showMessage("No API key yet — see Settings.", 5000)
            return
        self._quota_sync_inflight = True
        self._quota_last_attempt = time.monotonic()
        self._quota_attempt_day = budget.utc_date()
        if not automatic:
            self.statusBar().showMessage("Reading quota…")
        def job():
            return budget.BUDGET.refresh_quota(key)

        def ok(_snap):
            self._quota_sync_inflight = False
            self._render_quota_bar()
            if not automatic:
                self.statusBar().showMessage("Quota updated.", 4000)

        def failed(error):
            self._quota_sync_inflight = False
            self.statusBar().showMessage(f"Could not read quota: {error}", 6000)

        w = self._run(job, ok, modal=False)
        w.failed.connect(failed)
        self._render_quota_bar()

    # ---------- Labs layout / workspace ----------
    @staticmethod
    def _valid_labs_sizes(sizes, count):
        return (isinstance(sizes, list) and len(sizes) == count
                and all(type(n) is int and 0 < n < 100000 for n in sizes))

    def _sync_labs_tools_picker(self, index):
        if index < 0 or not hasattr(self, "labs_tools_picker"):
            return
        self.labs_tools_picker.blockSignals(True)
        self.labs_tools_picker.setCurrentIndex(index)
        self.labs_tools_picker.blockSignals(False)

    def _update_labs_responsive_layout(self):
        if not hasattr(self, "labs_tools_host"):
            return
        compact = self.labs_splitter.width() < 900
        if compact != getattr(self, "_labs_compact", None):
            self._labs_compact = compact
            self.labs_splitter.setOrientation(Qt.Vertical if compact else Qt.Horizontal)
            self.labs_tools_host.setMinimumWidth(0 if compact else 320)
            self.labs_results_panel.setMinimumWidth(0 if compact else 420)
            self.labs_tools_host.setMinimumHeight(0)
            self.labs_results_panel.setMinimumHeight(0)
            key = "labs_panel_sizes_compact" if compact else "labs_panel_sizes"
            defaults = [700, 300] if compact else [370, 1200]
            sizes = storage.get_setting(key, defaults)
            if not self._valid_labs_sizes(sizes, 2):
                sizes = defaults
            self.labs_splitter.setSizes(sizes)
        picker_visible = self.labs_tools_host.width() < 640
        self.labs_tools_picker.setVisible(picker_visible)
        self.labs_tools.tabBar().setVisible(not picker_visible)

    def _save_labs_splitter(self, splitter, key):
        self._update_labs_responsive_layout()
        sizes = splitter.sizes()
        # Hiding panes gives them zero size. Never save those over the user's
        # normal layout; exiting focus should restore the prior proportions.
        if not self.btn_labs_focus.isChecked() and self._valid_labs_sizes(sizes, splitter.count()):
            if splitter is self.labs_splitter and getattr(self, "_labs_compact", False):
                key = "labs_panel_sizes_compact"
            if not hasattr(self, "_layout_save_timer"):
                self._pending_layout = {}
                self._layout_save_timer = QTimer(self)
                self._layout_save_timer.setSingleShot(True)
                self._layout_save_timer.setInterval(250)
                self._layout_save_timer.timeout.connect(self._flush_labs_layout)
            self._pending_layout[key] = sizes
            self._layout_save_timer.start()

    def _flush_labs_layout(self):
        pending = getattr(self, "_pending_layout", {})
        if pending:
            storage.set_settings(pending)
            self._pending_layout = {}

    def closeEvent(self, event):
        # Keep QThreads alive until cancellation has saved their current work.
        # In particular a semi-autonomous run can be waiting at a review gate.
        for name in ("_stop_flag", "_crew_stop_flag"):
            flag = getattr(self, name, None)
            if isinstance(flag, dict):
                flag["stop"] = True
        polish = getattr(self, "_polish_worker", None)
        if polish is not None:
            flag = getattr(polish, "args", {}).get("stop_flag")
            if isinstance(flag, dict):
                flag["stop"] = True
        benchmark=getattr(self,'pipeline_benchmark_panel',None)
        if benchmark is not None and not benchmark.can_close():
            event.ignore();self.statusBar().showMessage('Stopping benchmark and preserving case receipts…');return
        quality=getattr(self,'_quality',None)
        if quality is not None and not quality.can_close():
            event.ignore();self.statusBar().showMessage('Stopping local review work and waiting for saved-file cleanup…');return
        orchestra=getattr(self,'_orchestra',None)
        if orchestra is not None and not orchestra.can_close():
            event.ignore();self.statusBar().showMessage('Stopping adapted engine and waiting for owned-container cleanup…');return
        authoring=getattr(self,'_authoring',None)
        if authoring is not None and not authoring.can_close():
            event.ignore()
            self.statusBar().showMessage('Cancelling isolated authoring work and waiting for cleanup…')
            return
        scan_worker = getattr(self, "_model_scan_worker", None)
        if scan_worker is not None:
            event.ignore()
            if not getattr(self, "_close_after_model_scan", False):
                self._close_after_model_scan = True
                scan_worker.finished.connect(self.close)
            self.statusBar().showMessage("Finishing the model catalog scan…")
            return
        running = [worker for worker in getattr(self, "_workers", ()) if worker.isRunning()]
        if running:
            event.ignore()
            connected = getattr(self, "_close_waiting_workers", set())
            for worker in running:
                if worker not in connected:
                    worker.finished.connect(self.close)
                    connected.add(worker)
            self._close_waiting_workers = connected
            self.statusBar().showMessage("Stopping background work and saving progress before closing…")
            return
        if hasattr(self, "_model_scan_timer"):
            self._model_scan_timer.stop()
        self._quota_timer.stop()
        self._flush_labs_layout()
        super().closeEvent(event)

    def _toggle_labs_focus(self, on):
        if on:
            self._labs_normal_sizes = {}
            for splitter, key, defaults in self._labs_splitters:
                layout_key = ("labs_panel_sizes_compact"
                              if splitter is self.labs_splitter and getattr(self, "_labs_compact", False)
                              else key)
                sizes = (splitter.sizes() if self.labs_tools_host.isVisible()
                         else storage.get_setting(layout_key, defaults))
                self._labs_normal_sizes[layout_key] = (
                    sizes if self._valid_labs_sizes(sizes, splitter.count()) else defaults)
        self.labs_tools_host.setVisible(not on)
        self.labs_workspace_bar.setVisible(not on)
        self.labs_hud_panel.setVisible(not on)
        in_labs = self.stack.currentWidget() is getattr(self, "pages", {}).get("crew")
        self.sidebar.setVisible(not (on and in_labs))
        if not on:
            for splitter, key, _ in self._labs_splitters:
                layout_key = ("labs_panel_sizes_compact"
                              if splitter is self.labs_splitter and getattr(self, "_labs_compact", False)
                              else key)
                sizes = self._labs_normal_sizes.get(layout_key)
                if sizes:
                    splitter.setSizes(sizes)
        self.btn_labs_focus.setText("Exit focus" if on else "Focus results")
        storage.set_setting("labs_focus_results", bool(on))
        QTimer.singleShot(0, self._update_labs_responsive_layout)

    def _refresh_labs_runs(self):
        """Discover recent runs without reading their input snapshots or reports."""
        from . import workspace as WS
        previous = self.cbo_labs_runs.currentData()
        paths = set()
        try:
            roots = [WS.active_base() / "runs", WS.legacy_runs_dir()]
            for root in roots:
                if root.is_dir():
                    paths.update(p for p in root.glob("run-*")
                                 if p.is_dir() and not p.is_symlink())
        except (OSError, ValueError, RuntimeError) as e:
            self.statusBar().showMessage(f"Could not list runs: {e}", 5000)
        self.cbo_labs_runs.blockSignals(True)
        self.cbo_labs_runs.clear()
        for path in sorted(paths, key=lambda p: p.name, reverse=True)[:100]:
            self.cbo_labs_runs.addItem(path.name, str(path))
            self.cbo_labs_runs.setItemData(self.cbo_labs_runs.count() - 1, str(path), Qt.ToolTipRole)
        index = self.cbo_labs_runs.findData(previous)
        self.cbo_labs_runs.setCurrentIndex(index if index >= 0 else 0)
        self.cbo_labs_runs.blockSignals(False)
        self._labs_run_selected()

    @staticmethod
    def _labs_resume_metadata(run_dir):
        """Prefer small resume metadata; support older schema-1 checkpoints."""
        if not run_dir:
            return None
        import json
        context = Path(run_dir) / "context"
        for name, cap in (("resume.json", 64 * 1024),
                          ("checkpoint.json", 32 * 1024 * 1024)):
            try:
                path = context / name
                if path.stat().st_size > cap:
                    continue
                # Bound the actual read too, in case a checkpoint grows between
                # stat and open. The small metadata avoids parsing long contexts.
                with path.open("rb") as source:
                    raw = source.read(cap + 1)
                if len(raw) > cap:
                    continue
                record = json.loads(raw)
                if isinstance(record, dict) and record.get("schema") == 1:
                    return record
            except (OSError, ValueError, TypeError):
                continue
        return None

    _RUN_LIMIT_NOTICE = "Run request limit reached; start a new run. Saved results are still available."

    @staticmethod
    def _run_request_limit_reached(snapshot):
        if not isinstance(snapshot, dict):
            return False
        cap, used = snapshot.get("max_requests"), snapshot.get("requests")
        return type(cap) is int and type(used) is int and 0 <= cap <= used

    @classmethod
    def _labs_resume_blocker(cls, run_dir, record):
        """Preflight only. The worker still validates all receipts before use."""
        from .crew_protocol import WORKFLOW_VERSION
        from . import workspace as WS
        if (not record or record.get("status") == "complete"
                or record.get("workflow_version") != WORKFLOW_VERSION):
            return "Open only - no resumable checkpoint."

        # The last gate only records the human decision. It neither revises the
        # draft nor grants publication or any further model requests.
        progress = record.get("progress") or {}
        if (record.get("status") == "awaiting_approval" and record.get("gates_required")
                and isinstance(progress, dict) and progress.get("phase") == "final_gate"
                and progress.get("pending_gates") == ["quality"] and not progress.get("revision_pending")):
            return ""

        # A node may fail after additional paid requests, so check its newer
        # usage receipt too. Never compare total calls to a per-session cap.
        if cls._run_request_limit_reached(record.get("production_budget")):
            return cls._RUN_LIMIT_NOTICE
        try:
            path = WS._jail("context/usage_checkpoint.json", base=Path(run_dir))
            if path.is_file():
                # UI caps are 400 requests; even lengthy receipts fit here.
                limit = 1024 * 1024
                with path.open("rb") as source:
                    raw = source.read(limit + 1)
                if len(raw) > limit:
                    raise ValueError("Oversized usage record")
                usage = json.loads(raw)
                if not isinstance(usage, dict):
                    raise ValueError("Invalid usage record")
                if cls._run_request_limit_reached(usage.get("production_budget")):
                    return cls._RUN_LIMIT_NOTICE
        except (OSError, ValueError, TypeError):
            return "Could not verify the saved run budget. Open the saved results or start a new run."
        return ""

    @classmethod
    def _labs_checkpoint_resumable(cls, run_dir):
        return not cls._labs_resume_blocker(run_dir, cls._labs_resume_metadata(run_dir))

    def _labs_run_selected(self, _index=-1, *, busy=None):
        run_dir = self.cbo_labs_runs.currentData()
        busy = self._workspace_busy() if busy is None else busy
        blocker = self._labs_resume_blocker(run_dir, self._labs_resume_metadata(run_dir))
        resumable = not blocker
        self._labs_resume_available = resumable
        self.cbo_run_requests.setEnabled(self.chk_long_run.isChecked() or resumable)
        self.spin_pow_time.setEnabled(
            self.chk_long_run.isChecked() or self.chk_power.isChecked() or resumable)
        self.btn_labs_open_run.setEnabled(bool(run_dir) and not busy)
        self.btn_labs_resume.setEnabled(resumable and not busy)
        self.btn_labs_resume.setToolTip(
            blocker or "Continue with the saved run limits. Execution permission must be granted again.")
        self.lbl_labs_run.setText(
            f"{run_dir}\n" + (blocker or "Checkpoint available.")
            if run_dir else "No saved runs in this workspace yet.")

    def _open_labs_run(self):
        if self._workspace_busy():
            return
        run_dir = self.cbo_labs_runs.currentData()
        if not run_dir:
            return
        try:
            import json
            info_path = Path(run_dir) / "run.json"
            info = json.loads(info_path.read_text(encoding="utf-8")) if info_path.exists() else {}
            self._crew_kind = info.get("task_kind", "research")
            self._crew_question = str(info.get("question") or "")
            self._crew_run_dir = run_dir
            self._crew_report = ""
            self._polish_result = {}
            self.lbl_qc.setText("")
            self._clear_layout(self.crew_layout)
            self._crew_timeline_lines = []
            self.crew_timeline.setText(
                f"Opened {html.escape(Path(run_dir).name)}. "
                "Saved outputs are in Report and Artifacts; session logs are in run.json.")
            for button in (self.btn_bib, self.btn_ris, self.btn_tex):
                button.setEnabled(False)
            self._clear_layout(self.crew_artifacts_layout)
            self._read_crew_artifacts(run_dir)
            if hasattr(self,'_quality'):self._quality.offer_run(run_dir)
            self._render_crew_report()
            self.lbl_crew_dir.setText(f"Results: {run_dir}")
            self.lbl_crew_dir.setToolTip(run_dir)
            self.crew_tabs.setCurrentIndex(1)
        except (OSError, ValueError, TypeError, AttributeError) as e:
            QMessageBox.warning(self, "Open run", f"Could not open the saved run: {e}")

    def _resume_labs_run(self):
        run_dir = self.cbo_labs_runs.currentData()
        if not self._labs_checkpoint_resumable(run_dir):
            self._labs_run_selected()
            return
        self._on_crew_start(resume_from=run_dir)

    def _render_workspace_label(self):
        from . import workspace as WS
        self.lbl_workspace.setText(f"<b>Workspace:</b> {html.escape(WS.label())}")
        self.lbl_workspace.setToolTip(WS.label())

    def _workspace_busy(self):
        return any(worker is not None and worker.isRunning() for worker in
                   (getattr(self, "_crew_worker", None), getattr(self, "_polish_worker", None),
                     getattr(getattr(self,'_authoring',None),'worker',None),getattr(getattr(self,'_orchestra',None),'worker',None),getattr(getattr(self,'_quality',None),'worker',None),
                     getattr(getattr(self,'pipeline_benchmark_panel',None),'worker',None)))

    def _set_workspace_busy(self, busy):
        self.btn_ws_create.setEnabled(not busy)
        self.btn_ws_open.setEnabled(not busy)
        self.workspace_panel.set_busy(busy)
        if hasattr(self,'authoring_panel'):self.authoring_panel.set_busy(busy)
        if hasattr(self,'orchestra_panel'):self.orchestra_panel.set_busy(busy)
        if hasattr(self,'pipeline_benchmark_panel'):self.pipeline_benchmark_panel.set_busy(busy)
        if hasattr(self,'quality_panel'):
            self.quality_panel.set_busy(busy)
            self.quality_panel.stop.setEnabled(busy and getattr(getattr(self,'_quality',None),'worker',None) is not None)
        self.cbo_labs_runs.setEnabled(not busy)
        if busy:
            self.btn_labs_open_run.setEnabled(False)
            self.btn_labs_resume.setEnabled(False)
        else:
            self._labs_run_selected(busy=False)

    def _create_workspace(self):
        from . import workspace as WS
        if self._workspace_busy() or not self.workspace_panel.discard_changes():
            return
        parent = QFileDialog.getExistingDirectory(self, "Choose parent folder for new workspace", str(Path.home()))
        if not parent:
            return
        name, ok = QInputDialog.getText(self, "Create workspace", "New folder name:")
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in (".", "..") or any(c in name for c in '/\\:'):
            QMessageBox.warning(self, "Workspace", "Enter a folder name, not a path.")
            return
        try:
            WS.create(Path(parent) / name)
            self._workspace_changed()
        except Exception as e:
            QMessageBox.warning(self, "Workspace", f"Could not create that folder: {e}")

    def _choose_workspace(self):
        from . import workspace as WS
        if self._workspace_busy() or not self.workspace_panel.discard_changes():
            return
        start = str(WS.root() or Path.home())
        d = QFileDialog.getExistingDirectory(self, "Locate workspace folder", start)
        if not d:
            return
        try:
            WS.set_root(d)
            self._workspace_changed()
        except Exception as e:
            QMessageBox.warning(self, "Workspace", f"Could not use that folder: {e}")

    def _workspace_changed(self):
        self._render_workspace_label()
        self.workspace_panel.reload(discard=True)
        self._refresh_labs_runs()
        self.labs_tools.setCurrentIndex(1)
        self.statusBar().showMessage("Workspace ready — runs, experiments, notes, exports and data stay here.", 8000)

    def _open_workspace_folder(self):
        from . import workspace as WS
        try:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(WS.ensure_layout())))
        except Exception as e:
            QMessageBox.warning(self, "Workspace", str(e))

    def _export_default(self, name: str) -> str:
        """Default save path for exports: <workspace>/exports/ when a workspace
        is set, else the app's storage/ folder."""
        from . import workspace as WS
        return str(WS.exports_dir() / name)

    # ---------- run ----------
    def _on_crew_start(self, _checked=False, *, resume_from=None):
        if not resume_from and hasattr(self,'orchestra_panel') and self.orchestra_panel.engine.currentData()=='paper_orchestra_adapted':
            self._orchestra.start();return
        if self._workspace_busy():
            self.statusBar().showMessage('Wait for the active workspace job or press Stop.',4000);return
        if self._crew_worker is not None and self._crew_worker.isRunning():
            self.statusBar().showMessage("Labs is running — press Stop first.", 4000)
            return
        if self._polish_worker is not None and self._polish_worker.isRunning():
            return
        from . import workspace as WS
        try:
            workspace_base = None if resume_from else WS.ensure_layout()
        except Exception as e:
            QMessageBox.warning(self, "Workspace", str(e))
            return
        if not self.workspace_panel.discard_changes():
            return
        q = self.txt_question.toPlainText().strip()
        gates_enabled = self.chk_gate.isChecked()
        project_options={}
        if not resume_from:
            try:
                project_options=self.workspace_panel.research_panel.start_options()
                if project_options:q=project_options['question']
            except (ValueError,PermissionError,OSError) as exc:
                QMessageBox.warning(self,'Research materials',str(exc))
                return
        task_kind = ["paper", "research", "survey", "forecast"][
            max(0, self.cbo_kind.currentIndex()) % 4]
        if resume_from:
            record = self._labs_resume_metadata(resume_from)
            if self._labs_resume_blocker(resume_from, record):
                self._labs_run_selected()
                return
            options = record.get("options")
            # resume.json keeps task metadata at the top level; full legacy
            # checkpoints keep the same fields inside the options object.
            options = options if isinstance(options, dict) else record
            # The draft in Setup belongs to a new run, not this saved task.
            # Keep QC/artifact state aligned with what the worker restores.
            q = str(options.get("question") or "")
            task_kind = str(options.get("task_kind") or "research")
            gates_enabled = gates_enabled or bool(record.get("semi_autonomous") or record.get("gates_required"))
        if not resume_from and len(q) < 8:
            QMessageBox.information(self, "Labs", "Enter a research question (at least a few words).")
            return
        key = storage.get_api_key()
        if not key:
            QMessageBox.information(self, "Labs", "No OpenRouter API key yet — go to Settings.")
            return
        if budget.BUDGET.remaining("crew") <= 0:
            QMessageBox.warning(
                self, "Out of quota",
                f"Used {budget.BUDGET.day_used}/{budget.BUDGET.day_cap} requests today.\n"
                f"Quota resets at {budget.reset_countdown()} — 00:00 UTC is 7:00 AM Vietnam time.")
            return
        # "Real experiments": on → run the experiment node (allow_run=True); off →
        # the DAG skips the code branch (run_experiments=False), no sandbox needed.
        run_exp = self.chk_exp.isChecked()
        if project_options.get('research_mode') in ('literature_synthesis','paper_from_existing_results'):
            run_exp=False
        storage.set_setting("crew_run_experiments", run_exp)
        allow = run_exp
        power = self.chk_power.isChecked()
        storage.set_setting("crew_power", power)
        timeout_s = 120
        max_papers = [4, 6, 8, 12, 16][self.spin_papers.currentIndex()]
        power_cap = [8192, 16384, 32768, 65536][self.spin_pow_cap.currentIndex()]
        power_step = [600, 900, 1800, 3600][self.spin_pow_time.currentIndex()]

        self._crew_stop_flag = {"stop": False}
        self._clear_layout(self.crew_layout)
        self._clear_layout(self.crew_report_layout)
        self._clear_layout(self.crew_artifacts_layout)
        self.gate_panel.setVisible(False)
        self._crew_timeline_lines = []
        self.crew_timeline.setText("Starting…")
        self.btn_crew_run.setEnabled(False)
        self.btn_crew_stop.setEnabled(True)
        self.txt_question.setReadOnly(True)
        self._set_workspace_busy(True)
        self.btn_polish.setEnabled(False)
        self._crew_report = ""
        self._crew_run_dir = ""
        self._update_crew_pdf_caption("")
        self._report_render_signature = None
        # Sample the token chart only while the crew is actually running.
        self.hud.set_active(True)
        self.crew_tabs.setCurrentIndex(0)
        chat_ctx = (getattr(self, "_crew_pending_full_ctx", "")
                    if self.chk_long_run.isChecked() else "") or getattr(self, "_crew_pending_ctx", "") or ""
        seeds = list(getattr(self, "_crew_pending_seeds", "") or [])
        if project_options:
            chat_ctx=''; seeds=[]
        self._crew_kind = task_kind  # to read the right artifact when done
        self._crew_question = q
        want_reasoning = self.chk_reason.isChecked()
        deep = self.chk_deep.isChecked()
        budget_mode = ["eco", "balanced", "premium"][
            max(0, self.cbo_budget.currentIndex()) % 3]
        w = CrewWorker(q, key, self._crew_stop_flag, allow_run=allow,
                       timeout_s=timeout_s, max_papers=max_papers,
                       power=power, power_cap=power_cap, power_step_timeout=power_step,
                       chat_context=chat_ctx, seed_papers=seeds,
                       task_kind=task_kind, want_reasoning=want_reasoning,
                       deep=deep, deep_report=self.chk_deep_report.isChecked(),
                        article_quality=self.chk_article_quality.isChecked(),
                        autonomous_web=self.chk_autonomous.isChecked(),
                       budget_mode=budget_mode,
                       run_experiments=run_exp,
                       workspace_base=workspace_base, workspace_files=[] if project_options else list(self.workspace_panel.inputs),
                       project_file=project_options.get('project_file'),research_mode=project_options.get('research_mode'),
                       long_run=self.chk_long_run.isChecked(),
                       article_words=self.cbo_article_words.currentData(),
                       section_words=self.cbo_section_words.currentData(),
                       context_chars=self.cbo_context_chars.currentData(),
                       max_requests=self.cbo_run_requests.currentData()
                        if (self.chk_long_run.isChecked() or resume_from) else 0,
                        resume_from=resume_from,
                        role_models=self._labs_role_model_plan(),
                         gates_enabled=gates_enabled,
                         preserve_resume_settings=True)
        if chat_ctx or seeds:
            self._crew_timeline_lines = [
                f"Chat Context ({len(chat_ctx)} characters"
                + (f", {len(seeds)} items selected" if seeds else "") + ")"]
            self.crew_timeline.setText("<br>".join(self._crew_timeline_lines))
        if not resume_from:
            self._clear_crew_context()
        w.step.connect(self._on_crew_step)
        w.gate.connect(self._on_gate)
        w.done.connect(self._on_crew_done)
        self._crew_worker = w
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        self._set_crew_run_status("running", "Agents are working on the research task…")
        w.start()
        self.statusBar().showMessage("Labs is running — watch the progress below.")

    def _on_crew_stop(self):
        if hasattr(self,'_quality'):self._quality.cancel()
        if hasattr(self,'_orchestra'):self._orchestra.cancel()
        if self._crew_worker is None:
            return
        self._crew_stop_flag["stop"] = True
        self.btn_gate_ok.setEnabled(False)
        self.btn_gate_stop.setEnabled(False)
        self.gate_panel.setVisible(False)
        self.statusBar().showMessage("Stopping (waiting for the current step to finish)…", 5000)
        self.btn_crew_stop.setEnabled(False)

    def _clear_crew_context(self):
        """Remove the chat context attached to the Labs page."""
        self._crew_pending_ctx = ""
        self._crew_pending_full_ctx = ""
        self._crew_pending_seeds = []
        self.lbl_crew_ctx.setText("")
        self.crew_ctx_row.setVisible(False)

    def _send_to_crew(self, answer):
        """The → Labs button on an answer: take the question + conversation + selected
        items to the Labs page as research context (does not overwrite an existing
        question if the user already typed one)."""
        if self._ai_busy:
            self.statusBar().showMessage("AI is answering — wait for it to finish, then send to Labs.", 4000)
            return
        ai_text = (getattr(answer, "text", "") or "").strip()
        if not ai_text:
            return
        user_text = (getattr(answer, "user_text", "") or "").strip()
        if not user_text:
            # reloaded from old history where the user/assistant pair is mismatched
            for m in reversed(self.conv.get("messages") or []):
                if m.get("role") == "user" and (m.get("text") or "").strip():
                    user_text = m["text"].strip()
                    break
        # context: the last few turns (old → new) + the current answer
        turns = []
        for m in (self.conv.get("messages") or [])[-6:]:
            who = "You" if m.get("role") == "user" else "AI"
            t = (m.get("text") or "").strip()
            if t:
                turns.append(f"{who}: {t[:1200]}")
        if ai_text not in "\n".join(turns[-2:]):
            turns.append(f"AI: {ai_text[:2000]}")
        n, r, p = self._chosen()
        seeds = list(n) + list(r) + list(p)
        if seeds:
            lines = ["Items selected in the app at send time:"]
            lines += [f"- [news] {x['title']} ({x['url']})" for x in n]
            lines += [f"- [repo] {x['full_name']}: {x.get('desc') or ''} ({x['url']})"
                      for x in r]
            lines += [f"- [paper] {x['title']} — {(x.get('abstract') or '')[:300]} "
                      f"({x.get('url') or ''})" for x in p]
            turns.append("\n".join(lines))
        self._crew_pending_ctx = "\n\n".join(turns)[: 6000]
        full_turns = [f"{'You' if m.get('role') == 'user' else 'AI'}: {m.get('text', '')}"
                      for m in self.conv.get("messages") or [] if m.get("text")]
        if ai_text not in "\n\n".join(full_turns[-2:]):
            full_turns.append("AI: " + ai_text)
        if seeds:
            full_turns.append("\n".join(lines))
        self._crew_pending_full_ctx = "\n\n".join(full_turns)
        self._crew_pending_seeds = seeds
        if not self.txt_question.toPlainText().strip():
            self.txt_question.setPlainText(user_text or ai_text.splitlines()[0][: 200])
        n_items = f" + {len(seeds)} items selected" if seeds else ""
        title = (self.conv.get("title") or "conversation").strip()[: 40]
        self.lbl_crew_ctx.setText(f"Chat Context “{title}” ({len(turns)} turns{n_items})")
        self.crew_ctx_row.setVisible(True)
        self._set_page("crew")
        self.statusBar().showMessage(
            "Sent the conversation to Labs — edit the question if needed, then press Run.", 6000)

    def _on_sandbox_setup(self):
        pass

    def _render_sandbox_status(self):
        """Check the sandbox backend (docker info / wsl --list) on the background
        thread — read-only, changes nothing. Results are shown on the Labs setup card."""
        def job():
            try:
                from . import sandbox as _SB
                return _SB.detect_backends()
            except Exception:
                return ["subprocess"]

        def ok(backends):
            if not backends:
                txt = "Sandbox: check unavailable"
            elif backends == ["subprocess"]:
                txt = ("Sandbox: subprocess only (weakest) — for real experiments, "
                       "please set up WSL or Docker")
            else:
                txt = "Sandbox: " + " → ".join(backends)
            self.lbl_sandbox.setText(txt)

        try:
            self._run(job, ok, modal=False)
        except Exception:
            self.lbl_sandbox.setText("Sandbox: could not be checked")

    # ---------- QC & polish ----------
    def _on_polish_start(self):
        if not self._crew_run_dir:
            self.statusBar().showMessage("Run Labs first — QC works on an existing run folder.", 5000)
            return
        if self._workspace_busy():
            return
        if not self.workspace_panel.discard_changes():
            return
        key = storage.get_api_key()
        if not key:
            QMessageBox.information(self, "QC & Polish", "No OpenRouter API key — set it in Settings.")
            return
        self.btn_polish.setEnabled(False)
        self.btn_crew_run.setEnabled(False)
        self._set_workspace_busy(True)
        self.hud.set_active(True)
        self.lbl_qc.setText("QC: scanning…")
        w = PolishWorker(getattr(self, "_crew_question", "") or
                         self.txt_question.toPlainText().strip() or "QC",
                         key, self._crew_run_dir, {"stop": False},
                         task_kind=getattr(self, "_crew_kind", "research"),
                          lang="en",
                          max_rounds=int(self.spn_polish_rounds.currentText() or 5),
                          template=self.cbo_latex_tpl.currentData() or "plain",
                          role_models=self._labs_role_model_plan())
        w.step.connect(self._on_crew_step)
        w.done.connect(self._on_polish_done)
        self._polish_worker = w
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()

    def _on_polish_done(self, result: dict):
        self.btn_polish.setEnabled(True)
        self.btn_crew_run.setEnabled(True)
        self._set_workspace_busy(False)
        self.workspace_panel.reload(discard=True)
        self.hud.set_active(False)
        self._polish_result = result or {}
        if (result or {}).get("status") == "error":
            self.lbl_qc.setText(f"QC error: {result.get('error') or result.get('stop_reason')}")
            return
        left = result.get("findings_left", 0)
        clean = "clean" if result.get("clean") else f"{left} issue(s) left"
        self.lbl_qc.setText(f"QC: {clean} · {result.get('rounds', 0)} round(s)")
        for b in (self.btn_bib, self.btn_ris, self.btn_tex):
            b.setEnabled(True)
        self._render_polish_findings()
        if result.get("report"):
            self._crew_report = result["report"]
            self._render_crew_report()
            self.crew_tabs.setCurrentIndex(1)
        self._read_crew_artifacts(self._crew_run_dir)

    # ---------- HITL gates ----------
    def _on_gate(self, payload):
        if not payload:
            return
        stage = payload.get("stage") or ""
        self.lbl_gate_title.setText(
            f"Gate · {payload.get('title') or stage}")
        lines = [payload.get("summary") or ""]
        items = payload.get("items") or []
        if items:
            lines.append("")
            lines += [f"• {x}" for x in items[:12]]
        cost = payload.get("cost_so_far") or {}
        if cost:
            lines.append(f"\nspent so far: {cost.get('calls', 0)} requests · "
                         f"{cost.get('tokens', 0):,} tokens")
        limits = payload.get("limits") or {}
        if limits:
            lines.append(f"Session cap: {limits.get('max_requests', '?')} requests · "
                         f"{limits.get('budget_mode', '')} · experiments "
                         + ("enabled" if limits.get("experiments") else "disabled"))
        if payload.get("artifacts"):
            lines.append("\nReview in Artifacts: " + ", ".join(payload["artifacts"]))
        warns = payload.get("warnings") or []
        if warns:
            lines += [f"⚠ {w}" for w in warns]
        self.lbl_gate_body.setText("\n".join(lines))
        run_dir = payload.get("run_dir")
        if run_dir:
            self._crew_run_dir = str(run_dir)
            self.lbl_crew_dir.setText(f"Results: {run_dir}")
            self._clear_layout(self.crew_artifacts_layout)
            self._read_crew_artifacts(str(run_dir))
            self._render_crew_report()
        self.gate_panel.setVisible(True)
        self.crew_tabs.setCurrentIndex(1 if stage == "quality" and run_dir else 2 if run_dir else 0)
        self.hud.set_active(False)
        self._set_crew_run_status("warning", f"Awaiting your approval: {payload.get('title') or stage}")
        self.btn_gate_ok.setEnabled(True)
        self.btn_gate_stop.setEnabled(True)
        self.statusBar().showMessage(
            f"Paused at gate “{payload.get('title') or stage}” — approve or stop.", 0)

    def _gate_decide(self, ok: bool):
        self.btn_gate_ok.setEnabled(False)
        self.btn_gate_stop.setEnabled(False)
        self.gate_panel.setVisible(False)
        self.hud.set_active(bool(ok))
        self._set_crew_run_status("running" if ok else "warning",
                                  "Approved — agents are continuing…" if ok else "Stopping after your review…")
        self.statusBar().showMessage(
            "Approved — continuing." if ok else "Rejected — stopping (artifacts kept).", 6000)
        w = self._crew_worker
        if w is not None:
            try:
                w.decide(bool(ok))
            except Exception:
                pass

    def _render_polish_findings(self):
        path = (self._polish_result or {}).get("qc_path")
        if not path:
            return
        try:
            findings = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(findings, list):
            return
        order = {"high": 0, "medium": 1, "low": 2}
        findings = sorted(findings, key=lambda f: (order.get(f.get("severity", "low"), 3),
                                                   int(f.get("line") or 0)))
        lines = [f"{f.get('line', '?')}: {f.get('message', '')}" for f in findings[:12]]
        self.lbl_qc.setToolTip("\n".join(lines) if lines else "No issues")

    def _export_polish_file(self, key: str, label: str, pattern: str):
        src = (self._polish_result or {}).get(key)
        project = (self._polish_result or {}).get("latex_project") if key == "tex_path" else None
        if project:
            src, label, pattern = project, "LaTeX project", "*.zip"
        if not src or not Path(src).exists():
            QMessageBox.information(self, f"Export {label}", "Run QC & Polish first.")
            return
        default = self._export_default(f"crew-report-{config.stamp()}" + pattern.replace("*", ""))
        path, _ = QFileDialog.getSaveFileName(self, f"Export {label}", default,
                                              f"{label} ({pattern});;All (*)")
        if not path:
            return
        try:
            if project:
                from . import crew_latex as LATEX
                LATEX.package_project(src, path)
            else:
                Path(path).write_text(Path(src).read_text(encoding="utf-8"), encoding="utf-8")
            self.statusBar().showMessage(f"Exported {label}: {path}", 6000)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Export error", str(e))

    def _on_crew_step(self, step):
        icon = "✓" if step.ok else "✗"
        color = SLATE["success" if step.ok else "error"]
        line = (f'<span style="color:{color}; font-weight:600">{icon}</span> '
                f"{time.strftime('%H:%M:%S')} "
                f"<b>{html.escape(step.title)}</b>")
        meta = []
        if step.model:
            meta.append(step.model.split("/")[-1])
        if step.seconds:
            meta.append(f"{step.seconds:.0f}s")
        if step.tokens:
            meta.append(f"{step.tokens:,} token")
        if step.note:
            meta.append(step.note[:70])
        if meta:
            line += f" <span>· {html.escape(' · '.join(meta))}</span>"
        lines = getattr(self, "_crew_timeline_lines", [])
        lines.append(line)
        self._crew_timeline_lines = lines
        self.crew_timeline.setText("<br>".join(lines[-24:]))
        self._scroll_timeline_to_end()
        self._render_quota_bar()
        # Detail card: the step's reasoning + raw answer. Only add it when
        # reasoning exists — every successful step has output, so adding cards by output
        # would fill the view with cards even with the option off (a bug we hit), opposite of the tooltip.
        if getattr(step, "reasoning", ""):
            self.crew_layout.addWidget(self._crew_detail_card(step))
            sb = self.crew_scroll.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _set_crew_run_status(self, state: str, message: str):
        """Update Labs task status and drive its accessible progress spinner."""
        label = getattr(self, "lbl_crew_run_status", None)
        if label is None:
            return
        self._crew_status_message = message
        self._crew_status_frame = 0
        label.setProperty("state", state)
        label.style().unpolish(label)
        label.style().polish(label)
        if state == "running":
            label.setText(f"{_CREW_SPINNER_FRAMES[0]}  {message}")
            self._crew_activity_timer.start()
        else:
            self._crew_activity_timer.stop()
            marker = {"success": "✓", "warning": "!", "error": "×"}.get(state, "·")
            label.setText(f"{marker}  {message}")
        label.setAccessibleDescription(message)

    def _tick_crew_run_status(self):
        if not getattr(self, "lbl_crew_run_status", None):
            return
        self._crew_status_frame = (self._crew_status_frame + 1) % len(_CREW_SPINNER_FRAMES)
        self.lbl_crew_run_status.setText(
            f"{_CREW_SPINNER_FRAMES[self._crew_status_frame]}  {self._crew_status_message}")

    def _crew_detail_card(self, step) -> QWidget:
        """A quick-view card: which model, what it thought, what it returned (truncated when saved)."""
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(10, 7, 10, 8)
        v.setSpacing(4)
        head = QLabel(f"▸ {html.escape(step.title)}"
                      + (f" · {html.escape(str(step.model).split('/')[-1])}" if step.model else ""))
        head.setObjectName("crewhead")
        head.setWordWrap(True)
        head.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(head)
        if step.reasoning:
            r = QLabel()
            r.setObjectName("code")
            r.setTextFormat(Qt.PlainText)
            r.setWordWrap(True)
            r.setTextInteractionFlags(Qt.TextSelectableByMouse)
            r.setText("💭 thinking:\n" + step.reasoning[:3000])
            v.addWidget(r)
        if step.output:
            o = QLabel()
            o.setObjectName("code")
            o.setTextFormat(Qt.PlainText)
            o.setWordWrap(True)
            o.setTextInteractionFlags(Qt.TextSelectableByMouse)
            o.setText("📝 answer:\n" + step.output[:3000])
            v.addWidget(o)
        return card

    def _crew_section(self, title: str) -> AiAnswer:
        """A collapsible artifact: long drafts no longer bury every later file."""
        toggle = QPushButton(f"Show {title}")
        toggle.setObjectName("chipbtn")
        toggle.setCheckable(True)
        toggle.setToolTip(title)
        toggle.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.crew_artifacts_layout.addWidget(toggle)
        a = AiAnswer(self.crew_artifacts_layout, "crew")
        a.toggle_btn = toggle
        a._artifact_rendered = False
        wrapper = a.frame.parentWidget()
        # Artifacts are documents, not chat bubbles: use the available width.
        spacer = wrapper.layout().takeAt(1)
        del spacer
        wrapper.setVisible(False)
        def expand(on):
            wrapper.setVisible(on)
            toggle.setText(f"{'Hide' if on else 'Show'} {title}")
        toggle.toggled.connect(expand)
        return a

    def _on_crew_done(self, summary: dict):
        self.gate_panel.setVisible(False)
        self.btn_gate_ok.setEnabled(False)
        self.btn_gate_stop.setEnabled(False)
        if hasattr(self,'_quality'):self._quality.offer_run(summary.get('dir'))
        self.btn_crew_run.setEnabled(True)
        self.btn_polish.setEnabled(True)
        self.btn_crew_stop.setEnabled(False)
        self.txt_question.setReadOnly(False)
        self._set_workspace_busy(False)
        self.workspace_panel.reload(discard=True)
        self.hud.set_active(False)
        self._crew_run_dir = summary.get("dir", "")
        self._crew_question = str(summary.get("question") or getattr(self, "_crew_question", ""))
        self._crew_kind = summary.get("task_kind") or getattr(
            self, "_crew_kind", "research")
        self.lbl_crew_dir.setText(f"Results: {self._crew_run_dir}" if self._crew_run_dir else "")
        self._render_quota_bar()
        st = summary.get("status")
        execution = summary.get("execution_status")
        at_limit = self._run_request_limit_reached(summary.get("production_usage"))
        blocked_gate = (st == "awaiting_approval" and at_limit
                        and summary.get("pending_gates") != ["quality"])
        if execution in ("error", "timeout"):
            message = self._RUN_LIMIT_NOTICE if at_limit else "The run failed. Your draft and progress were saved."
            self._set_crew_run_status("error", message)
        elif blocked_gate:
            self._set_crew_run_status("warning", self._RUN_LIMIT_NOTICE)
        elif st == "awaiting_approval":
            self._set_crew_run_status("warning", "Awaiting your approval — use Runs → Resume to review.")
        elif st == "ok" and summary.get("validation_passed") is True:
            self._set_crew_run_status("success", "Research task complete — reviewed and validated.")
        elif execution == "complete" and st in ("ok", "needs_review"):
            self._set_crew_run_status("warning", "Run complete. Draft needs review.")
        elif st in ("ok", "needs_review", "rejected"):
            self._set_crew_run_status("warning", "Research task finished — review required.")
        elif st == "error":
            self._set_crew_run_status("error", "Research task failed — check the run log.")
        else:
            self._set_crew_run_status("warning", "Research task stopped — completed work is preserved.")
        c, t = summary.get("calls", 0), summary.get("tokens", 0)
        verdict = summary.get("verdict", "")
        rounds = summary.get("revise_rounds", 0)
        tail = f" · reviewer: {verdict}" + (f" after {rounds} revise rounds" if rounds else "") \
            if verdict else ""
        audit = summary.get("article_audit") or {}
        if audit:
            tail += (f" · claim audit: {audit.get('assessed', 0)} selected claims, "
                     f"{audit.get('issues', 0)} issues ({audit.get('status', 'not_assessed')})")
        if summary.get("revision_blocked"):
            tail += " · narrower revision scope needed"
        if blocked_gate:
            self.crew_timeline.setText(f"{self.crew_timeline.text()}<br><b>{self._RUN_LIMIT_NOTICE}</b>")
        elif st == "awaiting_approval":
            self.crew_timeline.setText(
                f"{self.crew_timeline.text()}<br>"
                f"<b>Human approval required — use Runs → Resume. {c} requests · {t:,} tokens</b>")
        elif st == "rejected":
            self.crew_timeline.setText(
                f"{self.crew_timeline.text()}<br>"
                f"<b>Rejected at a gate — artifacts kept in "
                f"{html.escape(str(self._crew_run_dir))}</b>")
        elif st == "needs_review" or (st == "ok" and summary.get("validation_passed") is not True):
            self.crew_timeline.setText(
                f"{self.crew_timeline.text()}<br>"
                f"<b>Draft needs review · {c} requests · {t:,} tokens{tail}</b>")
        elif st == "ok":
            self.crew_timeline.setText(
                f"{self.crew_timeline.text()}<br>"
                f"<b>Reviewed draft in {summary.get('seconds')}s · "
                f"{c} requests · {t:,} tokens{tail}</b>")
        else:
            self.crew_timeline.setText(
                f"{self.crew_timeline.text()}<br>"
                f"<b>Stopped/error: {html.escape(str(summary.get('error'))[:200])}"
                f" · {c} requests</b>")
        self._clear_layout(self.crew_artifacts_layout)
        self._read_crew_artifacts(self._crew_run_dir)
        self._render_crew_report()
        if st == "ok" and (self._crew_report or "").strip():
            self.crew_tabs.setCurrentIndex(1)   # auto-open the Report tab when there is a paper
        self.statusBar().showMessage(
            f"Crew {st}{tail} — {c} requests, {t:,} tokens.", 10000)

    def _render_crew_report(self):
        """Render 08_report.md into the Report tab — reuses the AI page's block
        renderer (labels, not <pre>) so it stays consistent with chat and free of font errors."""
        report = self._crew_report or ""
        if not report.strip() and self._crew_run_dir:
            p = Path(self._crew_run_dir) / "08_report.md"
            if p.exists():
                try:
                    report = p.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    report = ""
        self._update_crew_pdf_caption(report)
        text = report.strip()
        signature = (self._crew_run_dir, hash(text))
        if getattr(self, "_report_render_signature", None) == signature:
            return
        self._report_render_signature = signature
        self._clear_layout(self.crew_report_layout)
        if not text:
            lbl = QLabel("No report yet — run Labs or open a past run.")
            lbl.setObjectName("hint")
            self.crew_report_layout.addWidget(lbl)
            return
        for b in chat.blocks_of(text):
            if b.kind == "code":
                l = QLabel()
                l.setObjectName("code")
                l.setTextFormat(Qt.PlainText)
                l.setWordWrap(True)
                l.setTextInteractionFlags(Qt.TextSelectableByMouse)
                l.setText(b.text)
                l.setMaximumWidth(1080)
                l.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                self.crew_report_layout.addWidget(l)
            else:
                l = QLabel()
                l.setObjectName({"head": "msghead", "bullet": "msgli", "number": "msgli",
                                 "quote": "msgquote", "hr": "msghr"}.get(b.kind, "msgtext"))
                l.setWordWrap(True)
                l.setTextFormat(Qt.RichText)
                l.setOpenExternalLinks(True)
                l.setTextInteractionFlags(Qt.TextBrowserInteraction)
                l.setText(md.block_html(b))
                l.setMaximumWidth(1080)
                l.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                self.crew_report_layout.addWidget(l)

    def _read_crew_artifacts(self, run_dir: str):
        """Read the result files and show them on the page (reopening a past run also uses this)."""
        if not run_dir:
            return
        from . import crew_graph as _G
        kind = getattr(self, "_crew_kind", "research")
        d = Path(run_dir)
        for title, name in _G.artifacts_for_kind(kind):
            p = d / name
            if not p.exists():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            if not text.strip():
                continue
            a = self._crew_section(title)
            a.text = text
            a.toggle_btn.toggled.connect(
                lambda on, answer=a, name=name, text=text:
                    self._populate_crew_artifact(answer, name, text) if on else None)
            if name == "08_report.md":
                self._crew_report = text

    def _populate_crew_artifact(self, answer, name, text):
        """Build long artifact widgets only when first expanded."""
        if answer._artifact_rendered:
            return
        if name == "evidence_ledger.json":
            import json
            try:
                data = json.loads(text)
                data["sources"] = [{**{k: v for k, v in s.items() if k != "text"},
                                    "text_chars": len(s.get("text", ""))}
                                   for s in data.get("sources", [])]
                data["preview_note"] = "Source bodies omitted from preview; full text remains in evidence_ledger.json."
                text = json.dumps(data, ensure_ascii=False, indent=2)
            except (ValueError, TypeError, AttributeError):
                text = text[:50000] + "\n[Preview bounded; open the full file in the workspace.]"
        if name.endswith((".py", ".json")):
            label = QLabel(text)
            label.setObjectName("code")
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            answer.body.addWidget(label)
        else:
            for block in chat.blocks_of(text):
                label = answer.add_block(block)
                label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        answer._artifact_rendered = True

    def _open_crew_dir(self):
        # Results now live in the Workspace (or storage/); only fall back to the
        # old hidden AppData location when it holds runs and the new base is empty.
        from . import workspace as WS
        base = WS.results_base()
        legacy = WS.legacy_runs_dir()
        if not self._crew_run_dir and not any(base.glob("run-*")) and legacy.is_dir():
            base = legacy
        d = self._crew_run_dir or str(base)
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def _crew_pdf_review_state(self, text: str) -> str:
        """Use only readiness for the exact Markdown being handed to the PDF writer."""
        from . import crew_protocol, workspace as WS

        if not self._crew_run_dir:
            return "unknown"
        try:
            p = WS._jail("readiness.json", base=Path(self._crew_run_dir))
            if not p.is_file():
                return "unknown"
            limit = 64 * 1024
            with p.open("rb") as source:
                raw = source.read(limit + 1)
            if len(raw) > limit:
                return "unknown"
            record = json.loads(raw)
            if (not isinstance(record, dict) or type(record.get("schema")) is not int
                    or record["schema"] != 1 or record.get("workflow_version") != crew_protocol.WORKFLOW_VERSION):
                return "unknown"
            state, bound = record.get("state"), record.get("report_sha256")
            if (state not in ("reviewed_draft", "needs_review")
                    or not isinstance(bound, str) or not re.fullmatch(r"[0-9a-f]{64}", bound)):
                return "unknown"
            return state if bound == crew_protocol.digest(text) else "stale"
        except (OSError, ValueError, TypeError, RecursionError):
            return "unknown"

    def _update_crew_pdf_caption(self, text: str) -> bool:
        state = self._crew_pdf_review_state(text) if text.strip() else "empty"
        draft_reasons = {
            "needs_review": "This report still needs review.",
            "stale": "The saved review is for a different report version.",
            "unknown": "No current review could be verified.",
        }
        note = draft_reasons.get(state)
        if note:
            self.btn_crew_pdf.setText("Export draft PDF")
            self.btn_crew_pdf.setToolTip("Save a local draft PDF. " + note)
        else:
            self.btn_crew_pdf.setText("Export PDF")
            self.btn_crew_pdf.setToolTip("Save a PDF copy. This does not approve the report for publication.")
        return bool(note)

    def _export_crew_pdf(self):
        text = self._crew_report
        if not text and self._crew_run_dir:
            try:
                p = Path(self._crew_run_dir) / "08_report.md"
                text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "Export PDF", f"Could not read the report: {e}")
                return
        if not text:
            QMessageBox.information(self, "Export PDF", "No report to export.")
            return
        draft = self._update_crew_pdf_caption(text)
        suffix = "-draft.pdf" if draft else ".pdf"
        default = self._export_default(f"crew-report-{config.stamp()}{suffix}")
        title = "Export draft PDF" if draft else "Export report PDF"
        path, _ = QFileDialog.getSaveFileName(self, title, default, "PDF (*.pdf);;All (*)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            report_to_pdf(text, path)
            label = "Draft PDF exported" if draft else "PDF exported"
            self.statusBar().showMessage(f"{label}: {path}", 6000)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Export error", str(e))
        from . import workspace as WS
        d = self._crew_run_dir or str(WS.results_base())
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def _export_crew_report(self):
        text = self._crew_report
        if not text and self._crew_run_dir:
            p = Path(self._crew_run_dir) / "08_report.md"
            text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        if not text:
            QMessageBox.information(self, "Export report", "No report to export.")
            return
        default = self._export_default(f"crew-report-{config.stamp()}.md")
        path, _ = QFileDialog.getSaveFileName(self, "Export report", default,
                                              "Markdown (*.md);;All (*)")
        if not path:
            return
        try:
            Path(path).write_text(text, encoding="utf-8")
            self.statusBar().showMessage(f"Exported: {path}", 6000)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Export error", str(e))

    # ---------- SAVED PAGE ----------
    # ---------- BENCHMARKS ----------
    def _build_bench_page(self) -> QWidget:
        from .bench_ui import build_benchmarks_page
        return build_benchmarks_page(self)

    def _build_saved_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 16, 18, 12)
        v.setSpacing(10)

        head = QHBoxLayout()
        t = QLabel("Saved")
        t.setObjectName("pagehead")
        head.addWidget(t, 1)
        b = QPushButton("↻ Refresh")
        b.setToolTip("Reload the data, then re-render the list")
        b.clicked.connect(self.on_refresh_all)
        head.addWidget(b, 0, Qt.AlignVCenter)
        v.addLayout(head)

        hint = QLabel("Saved stories, papers and repositories are collected here. "
                      "The list comes from data loaded in this session — press “Refresh” if something is missing.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self.saved_scroll, self.saved_layout = self._scroll_with_layout()
        v.addWidget(self.saved_scroll, 1)
        return w

    def _render_saved(self):
        if not hasattr(self, "saved_layout"):
            return
        self._clear_layout(self.saved_layout)
        items = [n for n in self.news if n.get("id") in self.bookmarks]
        papers = [p for p in self.papers if p.get("id") in self.bookmarks]
        repos = [r for r in self.repos if r.get("id") in self.bookmarks]
        if not items and not papers and not repos:
            self.saved_layout.addWidget(self._empty_label(
                "Nothing saved yet. Save a story, paper or repository from its details panel."))
            return
        for n in items:
            nid = n["id"]
            card = self._card(False)
            lay = QHBoxLayout(card)
            lay.setContentsMargins(12, 10, 8, 10)
            lay.setSpacing(10)
            body = QVBoxLayout()
            body.setSpacing(2)
            t = QLabel(f"<a href='{n['url']}' style='text-decoration:none'>{n['title']}</a>")
            t.setObjectName("title")
            t.setWordWrap(True)
            t.setOpenExternalLinks(True)
            t.setToolTip("Open in browser")
            body.addWidget(t)
            mrow = QHBoxLayout()
            mrow.setSpacing(8)
            mrow.addWidget(self._badge(n["source"]))
            meta = QLabel(f"▲ {n.get('points', 0)} · {n.get('comments', 0)} comments · "
                          f"{time_ago(n.get('published', ''))}")
            meta.setObjectName("meta")
            mrow.addWidget(meta)
            mrow.addStretch(1)
            body.addLayout(mrow)
            if n.get("desc"):
                d = QLabel(n["desc"][:200])
                d.setObjectName("desc")
                d.setWordWrap(True)
                body.addWidget(d)
            lay.addLayout(body, 1)
            b = QPushButton("★")
            decorate_button(b)
            b.setObjectName("iconbtn")
            b.setToolTip("Remove bookmark")
            b.clicked.connect(lambda _=False, _id=nid: self._unmark(_id))
            lay.addWidget(b, 0, Qt.AlignTop)
            self.saved_layout.addWidget(card)
        for p in papers:
            pid = p["id"]
            card = self._card(False)
            lay = QHBoxLayout(card)
            lay.setContentsMargins(12, 10, 8, 10)
            lay.setSpacing(10)
            body = QVBoxLayout()
            body.setSpacing(2)
            title = html.escape(p.get("title", ""))
            url = p.get("url") or ""
            if url:
                t = QLabel(f"<a href='{url}' style='text-decoration:none'>{title}</a>")
                t.setOpenExternalLinks(True)
            else:
                t = QLabel(title)
            t.setObjectName("title")
            t.setWordWrap(True)
            body.addWidget(t)
            mrow = QHBoxLayout()
            mrow.setSpacing(8)
            mrow.addWidget(self._badge(p.get("source", "arXiv")))
            bits = [(p.get("published") or "")[:4]]
            if p.get("venue"):
                bits.append(p["venue"])
            meta = QLabel(html.escape(" · ".join(b for b in bits if b)))
            meta.setObjectName("meta")
            mrow.addWidget(meta)
            mrow.addStretch(1)
            body.addLayout(mrow)
            if p.get("abstract"):
                d = QLabel(p["abstract"][:200])
                d.setObjectName("desc")
                d.setWordWrap(True)
                body.addWidget(d)
            lay.addLayout(body, 1)
            b = QPushButton("★")
            decorate_button(b)
            b.setObjectName("iconbtn")
            b.setToolTip("Remove bookmark")
            b.clicked.connect(lambda _=False, _id=pid: self._unmark(_id))
            lay.addWidget(b, 0, Qt.AlignTop)
            self.saved_layout.addWidget(card)

        for repo in repos:
            card = self._card(False)
            row = QHBoxLayout(card)
            row.setContentsMargins(16, 16, 16, 16)
            body = QVBoxLayout()
            body.addWidget(text_label(repo.get("full_name", ""), "title"))
            body.addWidget(text_label(repo.get("desc", ""), "desc"))
            body.addWidget(text_label(f"GitHub · {repo.get('lang') or 'Language unavailable'}", "meta"))
            row.addLayout(body, 1)
            open_button = QPushButton("Open GitHub")
            open_button.setEnabled(bool(repo.get("url")))
            open_button.clicked.connect(lambda _=False, url=repo.get("url", ""): QDesktopServices.openUrl(QUrl(url)))
            row.addWidget(open_button)
            remove_button = QPushButton("Remove")
            remove_button.clicked.connect(lambda _=False, rid=repo["id"]: self._unmark(rid))
            row.addWidget(remove_button)
            self.saved_layout.addWidget(card)

    def _unmark(self, nid: str):
        self.bookmarks = set(storage.toggle_bookmark(nid))
        self._update_count()
        self._render_saved()
        self._render_news()
        self._render_papers()
        self._inspect_repo(self.repo_table.currentRow())

    # ================= AI PAGE: MULTIPLE CONVERSATIONS =================
    # Three fixes compared to the old version:
    #  1. Answers appear PARAGRAPH BY PARAGRAPH — each paragraph once, no letter-by-letter
    #     typing. The network still streams (so we know the AI is alive and Stop works),
    #     but the display only receives finalized blocks (chat.BlockStream) and only
    #     appends, never redraws old content.
    #  2. Markdown is built by md.py, rendering only balanced markers → no dangling
    #     `**`, no entire following paragraph swallowed by an unclosed marker.
    #  3. History is MULTIPLE CONVERSATIONS: create / rename / export .md / delete /
    #     search; follow-up context comes from the very turns of that conversation.

    # ---------- build the page ----------
    def _build_ai_page(self) -> QWidget:
        w = QWidget()
        outer = QHBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_conv_panel())

        col = QWidget()
        v = QVBoxLayout(col)
        v.setContentsMargins(18, 14, 18, 10)
        v.setSpacing(8)

        head = QHBoxLayout()
        self.lbl_conv_title = QLabel("")
        self.lbl_conv_title.setObjectName("pagehead")
        self.lbl_conv_title.setToolTip("Currently open conversation")
        head.addWidget(self.lbl_conv_title, 1)
        b_ren = QPushButton("Rename")
        b_ren.setObjectName("chipbtn")
        b_ren.clicked.connect(self._rename_current)
        head.addWidget(b_ren, 0, Qt.AlignVCenter)
        b_del = QPushButton("Delete")
        b_del.setObjectName("chipbtn")
        b_del.setToolTip("Delete the currently open conversation")
        b_del.clicked.connect(self._delete_current)
        head.addWidget(b_del, 0, Qt.AlignVCenter)
        v.addLayout(head)

        # model + length
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.cbo_model = QComboBox()
        self.cbo_model.setEditable(True)
        # Hiện TÊN ĐẸP, không phải model id thô. Id vẫn nằm trong itemData nên
        # hàm gửi API không đổi gì; người dùng không cần biết "dots-studio/...".
        models = [mid for mid, info in budget.FREE_MODELS.items() if info.chat_eligible]
        cur = storage.get_model()
        if storage.get_api_provider() != "openrouter" and cur and cur not in models:
            models.insert(0, cur)
        for m in models:
            self.cbo_model.addItem(_pretty_model_name(m), m)
        self.cbo_model.setCurrentIndex(max(0, models.index(cur) if cur in models else 0))
        self.cbo_model.setMinimumWidth(230)
        self.cbo_model.setToolTip("AI model — pick from the list or type an OpenRouter model ID")
        self.cbo_model.activated.connect(lambda _i: self._on_model_changed(self._selected_model()))
        le = self.cbo_model.lineEdit()
        if le:
            # Gõ tay = người dùng nhập id thật, nên phải lấy text, không lấy data.
            le.returnPressed.connect(lambda: self._on_model_changed(self.cbo_model.currentText().strip()))
        row2.addWidget(self.cbo_model, 0)
        self.cbo_len = QComboBox()
        self.cbo_len.addItems(list(services.LENGTH_CHOICES))
        self.cbo_len.setCurrentText(storage.get_setting("ai_length", services.DEFAULT_LENGTH))
        self.cbo_len.setToolTip("Limits the answer length (tokens) — free models tend to ramble on without stopping")
        self.cbo_len.setFixedWidth(96)
        self.cbo_len.currentTextChanged.connect(self._on_length_changed)
        row2.addWidget(self.cbo_len, 0)
        row2.addStretch(1)
        v.addLayout(row2)

        # the "Selected" chip row — scrolls horizontally so it never breaks the chat frame width.
        # Height 46px = chip 26 + horizontal scrollbar 10, so the bar never overlaps the chips.
        chips_holder = QScrollArea()
        chips_holder.setWidgetResizable(True)
        chips_holder.setFixedHeight(46)
        chips_holder.setFrameShape(QFrame.NoFrame)
        chips_holder.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        chips_holder.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        chips_body = QWidget()
        self.sel_row = QHBoxLayout(chips_body)
        self.sel_row.setContentsMargins(0, 2, 0, 2)
        self.sel_row.setSpacing(6)
        chips_holder.setWidget(chips_body)
        v.addWidget(chips_holder)

        # chat flow

        self.chat_scroll = QScrollArea()
        self.chat_scroll.setObjectName("chatscroll")
        self.chat_scroll.setWidgetResizable(True)
        # Reserve space for the scrollbar. If it auto-hides, the moment content overflows
        # the frame the content area loses 10px of width → the whole chat history re-wraps →
        # the content gains dozens of lines of height in one frame (very jarring while the AI
        # is answering). Reserving the space means the width never changes during streaming.
        self.chat_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.chat_body = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_body)
        self.chat_layout.setAlignment(Qt.AlignTop)
        self.chat_layout.setSpacing(10)
        self.chat_scroll.setWidget(self.chat_body)
        v.addWidget(self.chat_scroll, 1)
        # Stick to bottom: content grows (a new block is finalized) → slide to the bottom
        # within the wait for the next tick, instead of jumping dozens of lines at once.
        sb = self.chat_scroll.verticalScrollBar()
        sb.rangeChanged.connect(self._on_chat_range)
        # The user scrolls on their own (wheel / bar drag / PageUp) → yield control to them.
        sb.actionTriggered.connect(self._on_chat_user)
        sb.sliderPressed.connect(self._on_chat_user)
        self._follow_bottom = True
        # Bánh xe chuột KHÔNG phát actionTriggered/sliderPressed: QAbstractScrollArea
        # xử lý wheel bằng setValue() thẳng. Nên _follow_bottom không được cập nhật
        # khi người dùng lăn chuột lên đọc lịch sử -> cờ vẫn True -> lần rangeChanged
        # kế tiếp (mở/đóng popup của combo model làm đổi layout) trượt hết xuống đáy.
        # Bắt wheel + phím ở đây để cờ luôn đúng với vị trí thật.
        self.chat_scroll.viewport().installEventFilter(self)
        self.chat_scroll.installEventFilter(self)
        # Animate 0→1 instead of calling setStart/EndValue every tick: setEndValue() emits
        # a start value jump, then start() pulls it back to the beginning → the screen jerks
        # down then up within the same frame.
        self._follow_from = 0
        self._follow_to = 0
        self._follow_anim = QVariantAnimation(self)
        self._follow_anim.setDuration(130)
        self._follow_anim.setEasingCurve(QEasingCurve.Linear)
        self._follow_anim.setStartValue(0.0)
        self._follow_anim.setEndValue(1.0)
        self._follow_anim.valueChanged.connect(self._on_follow_tick)
        self._update_chat_sb_quiet(0)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.btn_sum = QPushButton("Abstract selected")
        self.btn_sum.setObjectName("chipbtn")
        self.btn_sum.setToolTip("AI summarizes the currently selected items in detail")
        self.btn_sum.clicked.connect(self.on_summarize)
        actions.addWidget(self.btn_sum)
        self.btn_ideas = QPushButton("Suggest ideas")
        self.btn_ideas.setObjectName("chipbtn")
        self.btn_ideas.setToolTip("AI suggests feasible projects based on the selected items")
        self.btn_ideas.clicked.connect(self.on_ideas)
        actions.addWidget(self.btn_ideas)
        actions.addStretch(1)
        hint = QLabel("Enter sends · Shift+Enter for a new line")
        hint.setObjectName("selhint")
        actions.addWidget(hint)
        v.addLayout(actions)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.txt_chat = ChatInput()
        self.txt_chat.setObjectName("chatinput")
        self.txt_chat.setPlaceholderText("Ask more about the selected items…")
        self.txt_chat.setMinimumHeight(34)
        self.txt_chat.setMaximumHeight(96)
        self.txt_chat.sendRequested.connect(self.on_chat)
        # QTextDocument.sizeChanged is not exposed by PySide6 → use the layout's signal
        self.txt_chat.document().documentLayout().documentSizeChanged.connect(self._fit_chat_input)
        bar.addWidget(self.txt_chat, 1)
        self.b_send = QPushButton("Send")
        self.b_send.setObjectName("primary")
        self.b_send.setMinimumHeight(34)
        self.b_send.clicked.connect(self.on_chat)
        bar.addWidget(self.b_send, 0)
        v.addLayout(bar)

        self._ai_buttons = [self.btn_sum, self.btn_ideas, self.b_send]
        self._render_ai_selected()
        outer.addWidget(col, 1)
        return w

    def _fit_chat_input(self):
        """The input box grows with content, max 96px (~5 lines)."""
        h = self.txt_chat.document().size().height() + 14
        self.txt_chat.setFixedHeight(int(max(34, min(96, h))))

    def _build_conv_panel(self) -> QFrame:
        """Left column: conversation list + search box + new chat button."""
        side = QFrame()
        side.setObjectName("convpanel")
        side.setFixedWidth(248)
        v = QVBoxLayout(side)
        v.setContentsMargins(10, 14, 10, 10)
        v.setSpacing(8)

        b_new = QPushButton("+  New Chat")
        b_new.setObjectName("primary")
        b_new.setToolTip("Start a new conversation (separate history)")
        b_new.clicked.connect(self._new_conversation)
        v.addWidget(b_new)

        self.txt_conv_search = QLineEdit()
        self.txt_conv_search.setPlaceholderText("Search history…")
        self.txt_conv_search.setClearButtonEnabled(True)
        self.txt_conv_search.textChanged.connect(self._render_conv_list)
        v.addWidget(self.txt_conv_search)

        self.conv_scroll = QScrollArea()
        self.conv_scroll.setWidgetResizable(True)
        self.conv_scroll.setFrameShape(QFrame.NoFrame)
        self.conv_body = QWidget()
        self.conv_layout = QVBoxLayout(self.conv_body)
        self.conv_layout.setAlignment(Qt.AlignTop)
        self.conv_layout.setSpacing(4)
        self.conv_scroll.setWidget(self.conv_body)
        v.addWidget(self.conv_scroll, 1)

        self.lbl_conv_empty = QLabel("")
        self.lbl_conv_empty.setObjectName("hint")
        self.lbl_conv_empty.setWordWrap(True)
        self.lbl_conv_empty.setVisible(False)
        v.addWidget(self.lbl_conv_empty)
        return side

    # ---------- conversation management ----------
    @staticmethod
    def _fold(s: str) -> str:
        """Strip diacritics + lowercase so unaccented search matches accented text."""
        s = unicodedata.normalize("NFD", str(s or "").lower())
        s = "".join(c for c in s if not unicodedata.combining(c))
        return s.replace("đ", "d")

    def _load_conversation(self, cid: str):
        """Open conversation cid (empty = blank screen, nothing created in store yet)."""
        conv = storage.get_conversation(cid) if cid else None
        self.conv_id = conv["id"] if conv else ""
        self.conv = conv or {"id": "", "title": "New conversation", "messages": []}
        if conv:
            storage.set_current_conversation_id(conv["id"])
        self._render_conv_list()
        self._render_conversation()

    def _ensure_conversation(self) -> dict:
        """Get the open conversation, create a new one if none exists (only when a message needs sending)."""
        if not self.conv.get("id"):
            self.conv = storage.new_conversation(model=storage.get_model())
            self.conv_id = self.conv["id"]
            self._render_conv_list()
        return self.conv

    def _save_conv(self):
        self.conv = storage.save_conversation(self.conv)
        self._render_conv_list()
        self._update_conv_title()

    def _update_conv_title(self):
        title = self.conv.get("title") or "New conversation"
        n = len(self.conv.get("messages") or [])
        self.lbl_conv_title.setText(f"{title}  ·  {n} turns" if n else title)
        self.lbl_conv_title.setToolTip(self.lbl_conv_title.text())

    def _new_conversation(self):
        if self._ai_busy:
            self.statusBar().showMessage("An answer is running — stop it or wait until it finishes, then start a new chat.", 5000)
            return
        self._load_conversation("")
        self.txt_chat.setFocus()
        self.statusBar().showMessage("Opened a new conversation (not saved until the first turn).", 4000)

    def _select_conversation(self, cid: str):
        if cid == self.conv_id:
            return
        if self._ai_busy:
            self.statusBar().showMessage("AI is answering — stop it or wait until it finishes, then switch chats.", 5000)
            return
        self._save_conv()
        self._load_conversation(cid)

    def _rename_current(self):
        if self.conv.get("id"):
            self._rename_conversation(self.conv["id"])

    def _delete_current(self):
        if self.conv.get("id"):
            self._delete_conversation(self.conv["id"])

    def _delete_conversation(self, cid: str):
        conv = storage.get_conversation(cid) or {}
        title = conv.get("title", "")
        n = len(conv.get("messages") or [])
        if QMessageBox.question(self, "Delete conversation",
                                f"Delete “{title}” ({n} turns)?\nThis cannot be undone.",
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        was_current = (cid == self.conv_id)
        storage.delete_conversation(cid)
        if was_current:                     # the open chat was deleted → open the newest chat
            nxt = storage.get_conversations()
            self._load_conversation(nxt[0]["id"] if nxt else "")
        else:
            self._render_conv_list()
        self.statusBar().showMessage("Conversation deleted.", 4000)

    def _export_conversation(self, cid: str, path: str = ""):
        """Export to a .md file. An empty `path` opens the save dialog."""
        conv = storage.get_conversation(cid)
        if not conv:
            return
        if not path:
            name = "".join(c for c in (conv.get("title") or "chat")
                           if c not in '\\/:*?"<>|').strip()[:60] or "chat"
            path, _ = QFileDialog.getSaveFileName(self, "Export conversation",
                                                  self._export_default(f"{name}.md"),
                                                  "Markdown (*.md);;All (*)")
            if not path:
                return
        try:
            head = [f"# {conv.get('title') or 'Conversation'}",
                    f"_{len(conv.get('messages') or [])} turns · "
                    f"{dt.datetime.fromtimestamp(conv.get('created') or 0):%d/%m/%Y %H:%M}"
                    f" · model {conv.get('model') or storage.get_model()}_\n"]
            body = []
            for m in conv.get("messages") or []:
                who = "You" if m.get("role") == "user" else "AI"
                body.append(f"## {who} · {dt.datetime.fromtimestamp(m.get('ts') or 0):%H:%M:%S}\n\n"
                            f"{m.get('text') or ''}\n")
            Path(path).write_text("\n".join(head + body), encoding="utf-8")
            self.statusBar().showMessage(f"Exported: {path}", 6000)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Export error", str(e))

    # ---------- conversation list ----------
    def _render_conv_list(self):
        if not hasattr(self, "conv_layout"):
            return
        self._clear_layout(self.conv_layout)
        q = self._fold(self.txt_conv_search.text().strip())
        items = storage.get_conversations()
        shown = 0
        for c in items:
            title = c.get("title") or "Conversation"
            if q and q not in self._fold(title) and q not in self._fold(
                    " ".join(m.get("text", "")[:200] for m in c.get("messages") or [])):
                continue
            self.conv_layout.addWidget(self._conv_row(c))
            shown += 1
        self.conv_layout.addStretch(1)
        if not shown:
            self.lbl_conv_empty.setText(
                "No conversation matches the search." if q and items
                else "No conversations yet.\nAsk the AI or press “Abstract selected” to start.")
            self.lbl_conv_empty.setVisible(True)
        else:
            self.lbl_conv_empty.setVisible(False)

    def _conv_row(self, c: dict) -> QFrame:
        f = QFrame()
        active = c["id"] == self.conv_id
        f.setObjectName("conv_active" if active else "conv")
        f.setCursor(Qt.PointingHandCursor)
        h = QHBoxLayout(f)
        h.setContentsMargins(9, 6, 4, 6)
        h.setSpacing(4)
        left = QVBoxLayout()
        left.setSpacing(1)
        title = c.get("title") or "Conversation"
        t = QLabel(self.fontMetrics().elidedText(title, Qt.ElideRight, 150))
        t.setObjectName("convtitle_active" if active else "convtitle")
        t.setToolTip(title)
        n = len(c.get("messages") or [])
        m = QLabel(f"{n} turns · {time_ago(c.get('updated') or c.get('created') or '')}")
        m.setObjectName("convmeta")
        left.addWidget(t)
        left.addWidget(m)
        h.addLayout(left, 1)
        menu = QPushButton("⋯")
        decorate_button(menu)
        menu.setObjectName("chipx")
        menu.setFixedSize(20, 20)
        menu.setToolTip("Rename / export / delete")
        menu.clicked.connect(lambda _=False, cc=c: self._conv_menu(cc, menu))
        h.addWidget(menu, 0, Qt.AlignTop)
        for w in (f, t, m):
            w.installEventFilter(self)
        f.setProperty("cid", c["id"])
        t.setProperty("cid", c["id"])
        m.setProperty("cid", c["id"])
        return f

    def _conv_menu(self, c: dict, btn: QPushButton):
        m = QMenu(self)
        m.addAction("Rename…", lambda: self._rename_conversation(c["id"]))
        m.addAction("Export to .md", lambda: self._export_conversation(c["id"]))
        m.addSeparator()
        m.addAction("Delete conversation", lambda: self._delete_conversation(c["id"]))
        m.exec(btn.mapToGlobal(QPoint(0, btn.height())))

    def _rename_conversation(self, cid: str):
        """Rename dialog; returns the new name or None if cancelled."""
        conv = storage.get_conversation(cid)
        if not conv:
            return None
        title, ok = QInputDialog.getText(self, "Rename", "Conversation name:",
                                        text=conv.get("title", ""))
        if not ok or not title.strip():
            return None
        title = title.strip()[:120]
        storage.rename_conversation(cid, title)
        if cid == self.conv_id:
            self.conv["title"] = title
            self._update_conv_title()
        self._render_conv_list()
        return title

    # ---------- redraw the chat flow ----------
    def _render_conversation(self):
        self._stop_pump()
        self._cur = None
        self._clear_layout(self.chat_layout)
        self._welcome = None
        msgs = self.conv.get("messages") or []
        if not msgs:
            self._welcome = self._build_welcome()
            self.chat_layout.addWidget(self._welcome)
        else:
            pending_user = ""
            for m in msgs:
                if m.get("role") == "user":
                    pending_user = m.get("text", "")
                    self._append_user_msg(pending_user)
                else:
                    a = self._add_ai_msg(self.conv.get("model") or "", pending_user)
                    pending_user = ""
                    a.text = m.get("text", "") or ""
                    for b in chat.blocks_of(m.get("text", "")):
                        a.add_block(b)
        self._update_conv_title()
        QTimer.singleShot(0, lambda: self._scroll_chat_bottom(True))

    def _drop_welcome(self):
        """The first message arrives → remove the welcome screen (it lives in the same chat_layout)."""
        if getattr(self, "_welcome", None) is not None:
            self._clear_layout(self.chat_layout)
            self._welcome = None

    def _build_welcome(self) -> QWidget:
        """Blank screen: explanation + one-click suggestion prompts."""
        f = QFrame()
        f.setObjectName("msg_ai")
        v = QVBoxLayout(f)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)
        t = QLabel("Ask the AI about news, trending repos, and papers you are following")
        t.setObjectName("pagehead")
        t.setWordWrap(True)
        v.addWidget(t)
        d = QLabel("Tick to select items on the News / Trending / Papers pages to give the AI context, "
                   "then press one of the suggestions below or type your own question. "
                   "Each conversation is independent — start a new chat in the left column anytime.")
        d.setObjectName("hint")
        d.setWordWrap(True)
        v.addWidget(d)
        n, r, p = self._chosen()
        has_items, has_papers = bool(n or r or p), bool(p)
        desc = self._sel_desc(n, r, p) if has_items else "items"
        for label, need, fn in (
            (f"Summarize in detail {desc} selected", "items", self.on_summarize),
            ("Suggest feasible 2–4 week projects based on the selected items", "items", self.on_ideas),
            ("Compare the selected papers: differences, common weaknesses, directions to extend", "papers",
             lambda: self._ask(
                 "Compare the selected papers: common ground, methodological differences, "
                 "each paper's weaknesses, and research directions still unexplored.")),
            ("Anything noteworthy in today's tech news?", "any",
             lambda: self._ask(
                 "Based on the news/trending I am viewing, what is noteworthy today "
                 "and why?")),
        ):
            b = QPushButton(label)
            b.setObjectName("suggest")
            b.setCursor(Qt.PointingHandCursor)
            if (need == "items" and not has_items) or (need == "papers" and not has_papers):
                b.setEnabled(False)
                b.setToolTip("Tick to select items on the News / Trending / Papers pages first")
            else:
                b.clicked.connect(lambda _=False, ff=fn: ff())
            v.addWidget(b)
        return f

    # ---------- messages ----------
    def _append_user_msg(self, text: str):
        self._drop_welcome()
        f = QFrame()
        f.setObjectName("msg_user")
        h = QHBoxLayout(f)
        h.setContentsMargins(10, 7, 10, 7)
        l = QLabel(text or "")
        l.setObjectName("msguser")
        l.setWordWrap(True)
        l.setTextFormat(Qt.PlainText)
        l.setTextInteractionFlags(Qt.TextSelectableByMouse)
        h.addWidget(l)
        wrap = QWidget()
        hrow = QHBoxLayout(wrap)
        hrow.setContentsMargins(0, 0, 0, 0)
        hrow.addStretch(1)
        hrow.addWidget(f)
        self.chat_layout.addWidget(wrap)
        self._scroll_chat_bottom()
        return f

    def _add_ai_msg(self, model: str = "", user_text: str = "") -> AiAnswer:
        """Create a new AI answer frame at the bottom of the flow and return it to receive blocks."""
        self._drop_welcome()
        a = AiAnswer(self.chat_layout, model, on_crew=self._send_to_crew)
        a.user_text = user_text or ""
        self._scroll_chat_bottom()
        return a

    # ---------- chat scrolling ----------
    def _on_follow_tick(self, p):
        """Slide tick: interpolates between the start and target of the current stick-to-bottom run."""
        v = self._follow_from + (self._follow_to - self._follow_from) * float(p)
        self.chat_scroll.verticalScrollBar().setValue(int(v))

    def _stop_follow_anim(self):
        self._follow_anim.stop()

    def _update_chat_sb_quiet(self, _max):
        """The scrollbar always has reserved space (see _build_ai_page); when there is nothing
        to scroll yet, hide the handle for compactness (QSS: QScrollBar[quiet="yes"])."""
        sb = self.chat_scroll.verticalScrollBar()
        quiet = "yes" if _max <= 0 else "no"
        if sb.property("quiet") != quiet:
            sb.setProperty("quiet", quiet)
            sb.style().unpolish(sb)
            sb.style().polish(sb)

    def _on_chat_range(self, _min, _max):
        """Content grows (a new block was added) → slide to the bottom.

        If the AI answers fast, one tick may add several paragraphs; snapping
        straight to the bottom right then looks like the screen is 'yanked'
        each time. Sliding evenly across the wait for the next tick looks smooth.
        Long jumps (reopening an old flow) go straight there.
        """
        self._update_chat_sb_quiet(_max)
        if not self._follow_bottom:
            return
        sb = self.chat_scroll.verticalScrollBar()
        if _max - sb.value() > 3 * max(1, self.chat_scroll.viewport().height()):
            self._stop_follow_anim()
            sb.setValue(_max)
            return
        self._start_follow_anim(_max)

    def _start_follow_anim(self, target: int):
        sb = self.chat_scroll.verticalScrollBar()
        start = sb.value()
        if target <= start:
            return
        self._follow_anim.stop()
        self._follow_from, self._follow_to = start, target
        self._follow_anim.start()

    def _on_chat_user(self, *_a):
        """User scrolls themselves: stop the auto-slide immediately; they scroll near the bottom then re-stick."""
        self._stop_follow_anim()
        sb = self.chat_scroll.verticalScrollBar()
        self._follow_bottom = sb.value() >= sb.maximum() - 16

    def _scroll_chat_bottom(self, force: bool = True):
        """Bring the flow to the bottom now (a new message was just added) — no slow slide."""
        def go():
            if force or self._follow_bottom:
                self._stop_follow_anim()
                sb = self.chat_scroll.verticalScrollBar()
                sb.setValue(sb.maximum())
                self._follow_bottom = True

        QTimer.singleShot(0, go)

    def eventFilter(self, obj, ev):
        """Handle conversation selection and gestures outside actionTriggered.

        Wheel and the scrollbar's arrow keys call setValue() directly, so
        `_on_chat_user` never ran and `_follow_bottom` stayed True even though
        the user had scrolled away from the bottom. Treating those as a user
        scroll keeps the flag honest, so the next content growth does not yank
        the view back down (e.g. when the model combo popup closes).
        """
        if ev.type() == QEvent.MouseButtonPress:
            cid = obj.property("cid")
            if cid:
                self._select_conversation(str(cid))
                return True
        if ev.type() in (QEvent.Wheel, QEvent.KeyPress):
            scroll = getattr(self, "chat_scroll", None)
            if scroll is not None and (obj is scroll or obj is scroll.viewport()):
                self._on_chat_user()
        return super().eventFilter(obj, ev)

    # ---------- emit blocks (replaces "typing letter by letter") ----------
    PUMP_MS = 70          # block emission tick (~14 times/second)
    PUMP_MAX = 2          # blocks per tick → about 28 blocks/second
    PUMP_BURST = 4        # if many are queued up, emit faster

    def _start_pump(self, answer: AiAnswer):
        self._stop_pump()
        self._cur = answer
        self._cur_stream = chat.BlockStream()
        self._cur_text = ""
        self._queue = []
        self._think_phase = 0
        self._pump = QTimer(self)
        self._pump.setInterval(self.PUMP_MS)
        self._pump.timeout.connect(self._pump_tick)
        self._pump.start()

    def _stop_pump(self):
        if self._pump is not None:
            self._pump.stop()
            self._pump.deleteLater()
            self._pump = None

    def _pump_tick(self):
        """70ms tick: grab new blocks (once the AI has been quiet long enough), then emit 1-2 blocks.

        A block is only emitted when BlockStream has finalized it (enough lines + no
        open md markers), so the screen shows ONE PARAGRAPH at a time, never half a word.
        """
        if self._cur is None or self._cur_stream is None:
            self._stop_pump()
            return
        now = time.monotonic()
        if self._cur_text:
            out = self._cur_stream.feed(self._cur_text, now)
            if out:
                self._queue += out
        n = self.PUMP_BURST if len(self._queue) > 8 else self.PUMP_MAX
        for b in self._queue[:n]:
            self._cur.add_block(b)
            self._cur.text = self._cur_text
        del self._queue[:n]
        if self._queue or not self._cur_stream.is_idle():
            self._think_phase += 1
            dots = "." * (self._think_phase % 4)
            self._cur.set_thinking(f"AI is writing{dots}" if self._cur.n_blocks else f"AI is thinking{dots}")

    def _flush_pump(self, final_text: str = ""):
        """Finish: feed the last text, finalize the remainder, stop the tick.

        `final_text` must be fed BEFORE flushing: chunk and done signals arrive
        from the worker together, so flushing alone would leave the last paragraph
        (often a period or content in the final chunk) out of the blocker → lost.
        """
        if self._cur is not None and self._cur_stream is not None:
            if final_text:
                self._queue += self._cur_stream.feed(final_text)
            for b in self._queue:
                self._cur.add_block(b)
            self._queue = []
            for b in self._cur_stream.flush():
                self._cur.add_block(b)
            self._cur.set_thinking("")
        self._stop_pump()

    # ---------- context ----------
    def _chosen(self):
        n = [x for x in self.news if x["id"] in self.sel_news]
        r = [x for x in self.repos if x["id"] in self.sel_repos]
        p = [x for x in self.papers if x["id"] in self.sel_papers]
        return n, r, p

    @staticmethod
    def _sel_desc(n, r, p) -> str:
        parts = []
        if n:
            parts.append(f"{len(n)} news")
        if r:
            parts.append(f"{len(r)} repos")
        if p:
            parts.append(f"{len(p)} paper")
        return " + ".join(parts)

    def _build_ctx(self, n, r, p) -> str:
        return services.context_lines(n, r, p)

    # ----- selected chips -----
    def _render_ai_selected(self):
        if not hasattr(self, "sel_row"):
            return
        while self.sel_row.count():
            it = self.sel_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        lbl = QLabel("Selected:")
        lbl.setObjectName("selhint")
        self.sel_row.addWidget(lbl)
        n, r, p = self._chosen()
        if not n and not r and not p:
            hint = QLabel("nothing yet — tick to select on the News / Trending / Papers pages")
            hint.setObjectName("selhint")
            self.sel_row.addWidget(hint)
            self.sel_row.addStretch(1)
            return
        for x in n:
            self.sel_row.addWidget(self._chip(x["id"], x["source"], x["title"]))
        for x in r:
            self.sel_row.addWidget(self._chip(x["id"], "GitHub", x["full_name"]))
        for x in p:
            self.sel_row.addWidget(self._chip(x["id"], x.get("source", "arXiv"), x["title"]))
        self.sel_row.addStretch(1)

    def _chip(self, item_id: str, source: str, title: str) -> QFrame:
        f = QFrame()
        f.setObjectName("chip")
        h = QHBoxLayout(f)
        h.setContentsMargins(9, 3, 6, 3)
        h.setSpacing(5)
        dot = QLabel("·")
        dot.setObjectName("selhint")
        h.addWidget(dot)
        t = QLabel(html.escape(self.fontMetrics().elidedText(title, Qt.ElideRight, 210)))
        t.setObjectName("selhint")
        t.setToolTip(title)
        h.addWidget(t)
        x = QPushButton("✕")
        decorate_button(x)
        x.setObjectName("chipx")
        x.setFixedSize(18, 18)
        x.setToolTip("Deselect")
        x.clicked.connect(lambda _=False, i=item_id: self._unselect(i))
        h.addWidget(x)
        return f

    def _unselect(self, item_id: str):
        self.sel_news.discard(item_id)
        self.sel_repos.discard(item_id)
        self.sel_papers.discard(item_id)
        self._update_count()
        self._render_news()
        self._render_trending()
        self._render_papers()

    # ---------- send a turn ----------
    def _creds(self):
        return storage.get_api_key(), storage.get_model()

    def _selected_model(self) -> str:
        """Model id behind the picker: itemData for a chosen row, else the raw
        text when the user typed an id by hand. Never the pretty label."""
        data = self.cbo_model.currentData()
        if data:
            return str(data)
        return self.cbo_model.currentText().strip()

    def _on_length_changed(self, text: str):
        storage.set_setting("ai_length", text if text in services.LENGTH_CHOICES
                            else services.DEFAULT_LENGTH)

    def _set_busy(self, busy: bool):
        self._ai_busy = busy
        for b in self._ai_buttons:
            b.setEnabled(not busy)
        self.txt_chat.setReadOnly(busy)
        if busy:
            self.b_send.setObjectName("danger")
            self.b_send.setText("Stop")
            self.b_send.setToolTip("Stop the running answer")
        else:
            self.b_send.setObjectName("primary")
            self.b_send.setText("Send")
            self.b_send.setToolTip("")
        self.b_send.setEnabled(True)
        self.b_send.style().unpolish(self.b_send)
        self.b_send.style().polish(self.b_send)

    def _stop(self):
        if not self._ai_busy:
            return
        self._stop_flag["stop"] = True
        self.statusBar().showMessage("Stopping…", 3000)

    def _ask(self, question: str, label: str = ""):
        """Free-form question (used by the welcome screen and retry)."""
        self._send("chat", label or question, question)

    def on_summarize(self):
        n, r, p = self._chosen()
        if not n and not r and not p:
            QMessageBox.information(self, "AI", "Select at least 1 news item, repo, or paper first.")
            return
        self._send("summary", f"Abstract of the selected {self._sel_desc(n, r, p)}")

    def on_ideas(self):
        n, r, p = self._chosen()
        self._send("ideas", f"Suggest ideas from {self._sel_desc(n, r, p) or 'tech news'}")

    def on_chat(self):
        q = self.txt_chat.toPlainText().strip()
        if not q:
            return
        self.txt_chat.clear()
        self._fit_chat_input()
        self._send("chat", q, q)

    def _send(self, kind: str, user_text: str, question: str = ""):
        """Single entry point for every turn: save the user message, build the prompt, run the stream."""
        if self._ai_busy:
            self.statusBar().showMessage("AI is replying — press Stop or wait.", 4000)
            return
        key, model = self._creds()
        n, r, p = self._chosen()
        self._set_page("ai")
        conv = self._ensure_conversation()
        hist = conv.get("messages") or []
        if kind == "summary":
            messages = services.msgs_summarize(n, r, p, hist)
        elif kind == "ideas":
            messages = services.msgs_ideas(n, r, p, hist)
        else:
            messages = services.msgs_ask(services.context_lines(n, r, p), question, hist)
        self._retry_cmd = (kind, user_text, question)
        if len(hist) == 0:
            conv["title"] = storage.chat_title_from(question or user_text)
        conv["messages"].append({"role": "user", "text": user_text, "ts": time.time()})
        self._append_user_msg(user_text)
        self._save_conv()
        answer = self._add_ai_msg(model, user_text)
        self._run_chat(messages, answer, key, model, kind)

    def _run_chat(self, messages: list, answer: AiAnswer, key: str, model: str, kind: str):
        self._set_busy(True)
        self._stop_flag = {"stop": False}
        self._stats = {}
        self._cur_kind = kind
        self._cur_model = model
        self._last_answer = answer          # keep for tests / follow-up questions
        answer.set_thinking("AI is thinking…")
        self._start_pump(answer)
        length = storage.get_setting("ai_length", services.DEFAULT_LENGTH)
        max_tokens = services.LENGTH_CHOICES.get(length, 3000)
        self.statusBar().showMessage("AI is replying…")
        w = self._run_stream(services.chat_stream, self._on_chat_done, self._on_chat_chunk,
                             messages, key, model, max_tokens,
                             lambda: self._stop_flag["stop"], self._stats)
        w.failed.connect(lambda e: self._on_chat_failed(answer, str(e)))

    def _on_chat_chunk(self, part: str):
        """Network chunks are only stored — not drawn. _pump_tick handles display."""
        self._cur_text = part

    def _on_chat_done(self, out: str):
        self._flush_pump(out or self._cur_text)
        text = (out or "").strip()
        answer = self._cur
        if answer is not None and text:
            answer.text = text
            if not answer.n_blocks:            # stream too short, no pump tick yet
                for b in chat.blocks_of(text):
                    answer.add_block(b)
        if answer is not None and not text:
            answer.add_error("AI returned empty content.")
            answer.add_note("No answer for this turn yet.", self._retry_last, "Retry")
        if text and self.conv.get("id"):
            self.conv["messages"].append({"role": "assistant", "text": text, "ts": time.time(),
                                          "kind": self._cur_kind, "model": self._cur_model})
            self._save_conv()
        if answer is not None:
            st = self._stats or {}
            if st.get("stopped"):
                answer.add_note("You stopped mid-answer.", self._retry_last, "Retry")
            elif st.get("finish") == "length":
                answer.add_note(
                    "The answer was cut off by the length limit — increase the length combo above "
                    "or ask for the rest.",
                    lambda: self._prefill("Continue from: "), "Continue")
        self._cur = None
        self._cur_stream = None
        self._set_busy(False)
        self.statusBar().showMessage("Xong.", 4000)
        self.txt_chat.setFocus()

    def _on_chat_failed(self, answer: AiAnswer, err: str):
        self._flush_pump(self._cur_text)
        answer.add_error(err)
        answer.add_note("No answer for this turn yet.", self._retry_last, "Retry")
        self._cur = None
        self._cur_stream = None
        self._set_busy(False)
        self.statusBar().showMessage(f"Error: {err}", 8000)

    def _retry_last(self):
        """Retry: drop the broken/failed answer and resend the same request.

        Also remove the trailing user message: otherwise it is both in the sent history
        and re-added → the model sees the same question twice.
        """
        if self._ai_busy or not self._retry_cmd:
            return
        kind, user_text, question = self._retry_cmd
        msgs = self.conv.get("messages") or []
        while msgs and msgs[-1].get("role") == "assistant":
            msgs.pop()
        if msgs and msgs[-1].get("role") == "user" and msgs[-1].get("text") == user_text:
            msgs.pop()
        self._render_conversation()
        self._send(kind, user_text, question)

    def _prefill(self, prefix: str = ""):
        self.txt_chat.setPlainText(prefix)
        self.txt_chat.setFocus()
        self._fit_chat_input()

    def _on_model_changed(self, text: str):
        """Quick model switch on the AI page — saved immediately, no Settings trip."""
        m = (text or "").strip()
        if not m or m == storage.get_model():
            return
        storage.set_setting("custom_api_model" if storage.get_api_provider() == "custom"
                            else "openrouter_model", m)
        if hasattr(self, "lbl_model"):
            self.lbl_model.setText(f"{storage.get_api_provider()} · {m}")
        self.statusBar().showMessage(f"Model switched: {m}", 3000)

    # ---------- TRANG CÀI ĐẶT ----------
    def _build_settings_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("settingsPage")
        v = QVBoxLayout(content)
        v.setContentsMargins(32, 26, 32, 28)
        v.setSpacing(14)
        scroll.setWidget(content)

        def add_card(title: str, description: str = ""):
            card = QFrame()
            card.setObjectName("settingsCard")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(18, 16, 18, 16)
            layout.setSpacing(11)
            heading = QLabel(title)
            heading.setObjectName("settingsSectionTitle")
            layout.addWidget(heading)
            if description:
                note = QLabel(description)
                note.setObjectName("settingsDescription")
                note.setWordWrap(True)
                layout.addWidget(note)
            v.addWidget(card)
            return layout

        def add_form(layout):
            form = QFormLayout()
            form.setContentsMargins(0, 2, 0, 0)
            form.setHorizontalSpacing(18)
            form.setVerticalSpacing(10)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            form.setRowWrapPolicy(QFormLayout.WrapLongRows)
            form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            layout.addLayout(form)
            return form

        def add_field(form, title: str, widget: QWidget):
            label = QLabel(title)
            label.setObjectName("settingsFieldLabel")
            label.setMinimumWidth(0)
            label.setBuddy(widget)
            widget.setMinimumHeight(38)
            form.addRow(label, widget)

        title = QLabel("Settings")
        title.setObjectName("settingsTitle")
        v.addWidget(title)
        lead = QLabel("Manage your model connection, research integrations and local preferences.")
        lead.setObjectName("settingsLead")
        lead.setWordWrap(True)
        v.addWidget(lead)

        provider_form = add_form(add_card(
            "Model provider", "Choose the service that powers AI chat and research runs."))
        self.cbo_provider = QComboBox()
        self.cbo_provider.addItem("OpenRouter", "openrouter")
        if config.DISTRIBUTION != "openrouter-free":
            self.cbo_provider.addItem("Custom OpenAI-compatible API", "custom")
        self.cbo_provider.setCurrentIndex(max(0, self.cbo_provider.findData(storage.get_api_provider())))
        self.cbo_provider.currentIndexChanged.connect(self._on_provider_changed)
        add_field(provider_form, "Active provider", self.cbo_provider)

        openrouter_form = add_form(add_card(
            "OpenRouter", "Your API key is stored locally. Choose a model from the supported free catalog."))
        self.txt_key = QLineEdit()
        self.txt_key.setEchoMode(QLineEdit.Password)
        self.txt_key.setText(storage.get_openrouter_api_key())
        self.txt_key.setPlaceholderText("sk-or-v1-…")
        add_field(openrouter_form, "API key", self.txt_key)
        self.txt_model = QLineEdit()
        self.txt_model.setText(storage.get_setting("openrouter_model", "") or config.DEFAULT_MODEL)
        add_field(openrouter_form, "Model ID", self.txt_model)

        custom_form = add_form(add_card(
            "Custom API provider",
            "OpenAI-compatible chat completions endpoint. Use HTTPS; localhost HTTP is allowed for local servers."))
        self.txt_custom_base = QLineEdit(storage.get_custom_api_base_url())
        self.txt_custom_base.setPlaceholderText("https://api.example.com/v1")
        self.txt_custom_base.setToolTip("Base URL, /v1 URL, or full /chat/completions endpoint")
        add_field(custom_form, "API base URL", self.txt_custom_base)
        self.txt_custom_key = QLineEdit(storage.get_custom_api_key())
        self.txt_custom_key.setEchoMode(QLineEdit.Password)
        self.txt_custom_key.setPlaceholderText("API key")
        add_field(custom_form, "API key", self.txt_custom_key)
        self.txt_custom_model = QLineEdit(storage.get_setting("custom_api_model", ""))
        self.txt_custom_model.setPlaceholderText("Model ID provided by the API")
        add_field(custom_form, "Model ID", self.txt_custom_model)
        self.txt_custom_context = QLineEdit(str(storage.get_model_context()))
        self.txt_custom_context.setPlaceholderText("128000")
        self.txt_custom_context.setToolTip("Context size declared by your provider/model")
        add_field(custom_form, "Context tokens", self.txt_custom_context)
        self.txt_custom_output = QLineEdit(str(storage.get_model_max_output()))
        self.txt_custom_output.setPlaceholderText("8192")
        self.txt_custom_output.setToolTip("Maximum completion tokens declared by your provider/model")
        add_field(custom_form, "Max output tokens", self.txt_custom_output)
        if config.DISTRIBUTION == "openrouter-free":
            for widget in (self.txt_custom_base, self.txt_custom_key, self.txt_custom_model,
                           self.txt_custom_context, self.txt_custom_output):
                widget.hide()
            for index in range(custom_form.rowCount()):
                label_item = custom_form.itemAt(index, QFormLayout.LabelRole)
                if label_item and label_item.widget():
                    label_item.widget().hide()
            custom_form.parentWidget().hide()

        integrations_form = add_form(add_card(
            "Optional integrations", "Only add these keys if you use the related research sources."))
        self.txt_gh = QLineEdit()
        self.txt_gh.setEchoMode(QLineEdit.Password)
        self.txt_gh.setText(storage.get_github_token())
        self.txt_gh.setPlaceholderText("ghp_… (from github.com/settings/tokens)")
        add_field(integrations_form, "GitHub token", self.txt_gh)
        self.txt_aa = QLineEdit()
        self.txt_aa.setEchoMode(QLineEdit.Password)
        self.txt_aa.setText(storage.get_aa_key())
        self.txt_aa.setPlaceholderText("key from artificialanalysis.ai → account → API")
        self.txt_aa.setToolTip(
            "Optional. Used by the Artificial Analysis leaderboard page.\n"
            "Free, 1,000 requests/day, attribution required.")
        add_field(integrations_form, "Leaderboard key", self.txt_aa)

        models_layout = add_card(
            "Free model catalog", "Test new or failing free models sequentially before adding them. Previously passed models are skipped.")
        self.chk_model_refresh = QCheckBox("Automatically sync free models at launch and on schedule")
        self.chk_model_refresh.setToolTip(
            "On: the app scans the free catalog and sends one bounded test request per new or failing model. "
            "Tests use the free request quota. Healthy models already tested are skipped. Set the interval "
            "and choose preferred models in Labs → Model roles. The last successful scan is saved for offline use.")
        self.chk_model_refresh.setChecked(bool(storage.get_setting("models_auto_refresh", True)))
        self.chk_model_refresh.toggled.connect(
            self._set_auto_model_scan)
        models_layout.addWidget(self.chk_model_refresh)
        model_refresh_row = QHBoxLayout()
        model_refresh_row.setSpacing(10)
        self.btn_model_refresh = QPushButton("Scan for new models")
        self.btn_model_refresh.setObjectName("settingsAction")
        self.btn_model_refresh.setMinimumHeight(38)
        self.btn_model_refresh.setToolTip(
            "Scan and test new or failing models using free request quota; skip previous passes")
        self.btn_model_refresh.clicked.connect(self._on_model_refresh)
        model_refresh_row.addWidget(self.btn_model_refresh)
        self.lbl_models = QLabel("")
        self.lbl_models.setObjectName("settingsDescription")
        self.lbl_models.setWordWrap(True)
        model_refresh_row.addWidget(self.lbl_models, 1)
        models_layout.addLayout(model_refresh_row)

        probe_layout = add_card(
            "Quick model test", "Send a short request to check whether a model is available to your key.")
        self.txt_probe = QLineEdit()
        self.txt_probe.setText("respan/span-01-lite:free")
        self.txt_probe.setPlaceholderText("Enter an exact model ID")
        self.txt_probe.setToolTip("Enter the exact model ID from openrouter.ai, then click Test")
        self.txt_probe.setMinimumHeight(38)
        probe_layout.addWidget(self.txt_probe)
        self.btn_probe = QPushButton("Test (costs 1-2 requests)")
        self.btn_probe.setObjectName("settingsAction")
        self.btn_probe.setMinimumHeight(38)
        self.btn_probe.setToolTip("Send a short test request: tells you if the model is alive "
                                  "(404 = not found, 403 = key blocked, 429 = overloaded). "
                                  "Decision models cost 2 requests (test chat + decisions).")
        self.btn_probe.clicked.connect(self._on_probe_model)
        probe_layout.addWidget(self.btn_probe, 0, Qt.AlignLeft)
        self.lbl_probe = QLabel("")
        self.lbl_probe.setObjectName("providerStatus")
        self.lbl_probe.setWordWrap(True)
        self.lbl_probe.setTextInteractionFlags(Qt.TextSelectableByMouse)
        probe_layout.addWidget(self.lbl_probe)
        self._on_provider_changed()

        save_row = QHBoxLayout()
        save_row.setContentsMargins(2, 2, 2, 2)
        self.lbl_saved = QLabel("")
        self.lbl_saved.setObjectName("ok")
        save_row.addWidget(self.lbl_saved, 1)
        save_button = QPushButton("Save")
        save_button.setObjectName("primary")
        save_button.setMinimumHeight(42)
        save_button.setMinimumWidth(140)
        save_button.clicked.connect(self._save_settings)
        save_row.addWidget(save_button)
        v.addLayout(save_row)

        hint = QLabel("OpenRouter: get a key at <a href='https://openrouter.ai/keys'>openrouter.ai/keys</a>.<br>"
                      "The selected provider is used by AI and the live pipeline test.<br>"
                      "Values saved in the app take priority over .env.")
        hint.setTextFormat(Qt.RichText)
        hint.setOpenExternalLinks(True)
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        v.addStretch(1)
        return scroll

    def _on_model_refresh(self):
        """One background scan shared by startup, schedule, Settings and Labs."""
        if getattr(self, "_model_scan_worker", None) is not None:
            return

        def status(text):
            for name in ("lbl_models", "lbl_labs_model_catalog"):
                label = getattr(self, name, None)
                if label is not None:
                    label.setText(text)

        if storage.get_api_provider() != "openrouter":
            status("Model discovery is available for OpenRouter only.")
            return
        status("Scanning OpenRouter's free catalog…")
        for name in ("btn_model_refresh", "btn_labs_model_scan"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(False)

        from .model_catalog import sync_catalog
        worker = Worker(sync_catalog)
        self._model_scan_worker = worker

        def done(changes):
            self._refresh_model_catalog_widgets()
            summary = (f"Scan complete · {changes['count']} free model(s) · "
                       f"{len(changes['added'])} added · {len(changes['removed'])} removed · "
                       f"{len(changes.get('tested', []))} tested · {len(changes.get('skipped', []))} skipped · "
                       f"{len(changes.get('failed', []))} failed")
            status(summary)
            removed = ", ".join(changes["removed"]) or "None"
            added = ", ".join(changes["added"]) or "None"
            for name in ("lbl_models", "lbl_labs_model_catalog"):
                label = getattr(self, name, None)
                if label is not None:
                    failed = ", ".join(changes.get("failed", [])) or "None"
                    label.setToolTip(f"Added: {added}\nRemoved: {removed}\nFailed tests: {failed}\nFull log: Labs → Model roles → View model test log")

        worker.done.connect(done)
        worker.failed.connect(lambda error: status(f"Scan failed; previous catalog kept: {error}"))

        def cleanup():
            self._model_scan_worker = None
            for name in ("btn_model_refresh", "btn_labs_model_scan"):
                button = getattr(self, name, None)
                if button is not None:
                    button.setEnabled(True)
            if worker in self._workers:
                self._workers.remove(worker)

        worker.finished.connect(cleanup)
        self._workers.append(worker)
        worker.start()

    def _refresh_model_catalog_widgets(self):
        self._refresh_labs_model_role_options()
        model = storage.get_model()
        if hasattr(self, "cbo_model"):
            self.cbo_model.blockSignals(True)
            self.cbo_model.clear()
            for mid, info in budget.FREE_MODELS.items():
                if info.chat_eligible:
                    self.cbo_model.addItem(_pretty_model_name(mid), mid)
            self.cbo_model.setCurrentIndex(self.cbo_model.findData(model))
            self.cbo_model.blockSignals(False)
        if hasattr(self, "txt_model"):
            self.txt_model.setText(model)
        if hasattr(self, "lbl_model"):
            self.lbl_model.setText(f"{storage.get_api_provider()} · {model}")
        if hasattr(self, "orchestra_panel"):
            for combo in (self.orchestra_panel.writer, self.orchestra_panel.reflection):
                selected = combo.currentText()
                combo.blockSignals(True)
                combo.clear()
                for mid, info in budget.FREE_MODELS.items():
                    if info.chat_eligible and info.vision:
                        combo.addItem(mid)
                if combo.findText(selected) >= 0:
                    combo.setCurrentText(selected)
                combo.blockSignals(False)

    def _on_probe_model(self):
        """Test a model in a background worker (no UI freeze), show OK/FAIL + ms."""
        from . import services as _S
        mid = self.txt_probe.text().strip()
        if not mid:
            self.lbl_probe.setText("Enter a model id first.")
            return
        key = storage.get_api_key()
        if not key:
            self.lbl_probe.setText("No API key yet — paste it above and Save first.")
            return
        self.lbl_probe.setText(f"Testing {mid}…")
        self.btn_probe.setEnabled(False)

        def job():
            r = _S.probe_model(mid, key)
            # Decision models do not use the chat endpoint — automatically try
            # the decisions endpoint too so the user does not have to guess.
            if not r.get("ok") and "decisions" in (r.get("text") or "").lower():
                d = _S.probe_decisions(mid, key)
                d["text"] = "chat: not supported (decision model). decisions: " + d["text"]
                return d
            return r

        def ok(res: dict):
            if res.get("ok"):
                self.lbl_probe.setText(
                    f"✅ {mid} SỐNG ({res.get('ms')}ms): {res.get('text')}")
            else:
                self.lbl_probe.setText(f"❌ {mid} CHẾT: {res.get('text')}")

        w = Worker(job)
        w.done.connect(ok)
        w.failed.connect(lambda e: self.lbl_probe.setText(f"Probe failed: {e}"))

        def _cleanup():
            try:
                self.btn_probe.setEnabled(True)
            finally:
                if w in self._workers:
                    self._workers.remove(w)

        w.finished.connect(_cleanup)
        self._workers.append(w)
        w.start()

    def _save_settings(self):
        storage.set_settings({
            "openrouter_key": self.txt_key.text().strip(),
            "openrouter_model": self.txt_model.text().strip() or config.DEFAULT_MODEL,
            "api_provider": self.cbo_provider.currentData(),
            "custom_api_base_url": self.txt_custom_base.text().strip(),
            "custom_api_key": self.txt_custom_key.text().strip(),
            "custom_api_model": self.txt_custom_model.text().strip(),
            "custom_api_context": int(self.txt_custom_context.text() or 128000),
            "custom_api_max_output": int(self.txt_custom_output.text() or 8192),
        })
        model = storage.get_model()
        storage.set_setting("github_token", self.txt_gh.text().strip())
        if hasattr(self, "txt_aa"):
            storage.set_setting("aa_key", self.txt_aa.text().strip())
        import os as _os
        _os.environ["GITHUB_TOKEN"] = self.txt_gh.text().strip()  # apply immediately, no restart needed
        if hasattr(self, "cbo_model"):
            # Combo now shows pretty names; sync by ID, not by text, or a raw
            # model id would land in the visible box again.
            _idx = self.cbo_model.findData(model)
            if _idx >= 0:
                self.cbo_model.setCurrentIndex(_idx)
            else:
                self.cbo_model.setCurrentText(model)
                self.cbo_model.setCurrentIndex(-1)
        self.lbl_model.setText(f"{storage.get_api_provider()} · {model}")
        self.lbl_saved.setText("Saved!")
        self.statusBar().showMessage("Settings saved.", 3000)

    def _on_provider_changed(self, *_):
        if hasattr(self, "lbl_probe"):
            provider = self.cbo_provider.currentData()
            self.lbl_probe.setText("Custom provider test uses its configured base URL, key, and model."
                                   if provider == "custom" else "OpenRouter test uses the configured free-model catalog.")
        if hasattr(self, "txt_probe") and storage.get_api_provider() == "custom":
            self.txt_probe.setText(storage.get_model())




# Native usage display keeps Matplotlib off the startup and page-switch paths.
from .token_hud import TokenHUD
