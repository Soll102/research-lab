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
from copy import deepcopy
import html
import json
import re
import sqlite3
import hashlib
import sys
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QRect, QSize, Qt, QTimer, QUrl, QVariantAnimation, Signal, Slot,
)
from PySide6.QtGui import QDesktopServices, QIcon, QPainter, QPen, QTextOption
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QDialog, QFormLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QStatusBar,
    QStyle, QStyleOptionButton, QStyleOptionToolButton, QStylePainter, QTabWidget, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from . import budget, chat, config, credentials, md, storage, services
from . import bookmark_library as BL
from . import run_spec as RS
from .content_safety import SensitiveContentError, check_content, web_link
from .ui_design import SLATE, action_row, configure_labs_tool_scroll, configure_typography
from .ui_icons import ClearButton, IconView, NAV_ICONS, decorate_button, decorate_buttons, icon
from .discovery_ui import (
    DiscoveryRow, DiscoveryWorkspace, ItemInspector, RepositoryTable, SourceRail,
    display_count, text_label,
)
from .workers import CrewWorker, PolishWorker, Worker, StreamWorker
from .loading_skeleton import LoadingSurface, PageTransition

NAV_ITEMS = [
    ("news", "News"),
    ("trend", "Trending"),
    ("papers", "Papers"),
    ("bench", "Leaderboard"),
    ("ai", "AI Chat"),
    ("crew", "Home"),
    ("workflow", "Workflow v1.0"),
    ("saved", "Bookmarks"),
    ("settings", "Settings"),
]

_CREW_SPINNER_FRAMES = ("◴", "◷", "◶", "◵")
_DISCOVERY_CACHE_AGE = 7 * 24 * 60 * 60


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
                families = frag.charFormat().fontFamilies()
                fam = families[0] if families else ""
        if fam.lower() not in mono:
            cur = QTextCursor(block)
            cur.select(QTextCursor.BlockUnderCursor)
            fmt = QTextCharFormat()
            fmt.setFontFamilies([family])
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
    printer.setCreator(config.APP_DISPLAY_NAME)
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
        self.copy_verbatim = False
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
            self.crew_btn = QPushButton("Prepare AI run")
            self.crew_btn.setIcon(icon("flask-conical"))
            decorate_button(self.crew_btn)
            self.crew_btn.setObjectName("chipbtn")
            self.crew_btn.setToolTip(
                "Attach up to six messages ending at this answer and the currently selected "
                "items. Review the context before starting the AI run.")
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
        QApplication.clipboard().setText(self.text if self.copy_verbatim else md.to_plain(self.text))

    def _send_to_crew(self):
        fn = getattr(self, "_on_crew", None)
        if fn:
            fn(self)


ARTIFACT_READ_LIMIT = 2 * 1024 * 1024
ARTIFACT_READ_CHUNK = 64 * 1024


def _read_bounded_artifact(path_str: str, limit: int, cancel_event) -> dict:
    """Worker-side bounded read; files above limit are reported, never truncated."""
    path = Path(path_str)
    size = path.stat().st_size
    if cancel_event.is_set():
        return {"cancelled": True}
    if size > limit:
        return {"oversize": True, "size": size}
    chunks = []
    read_bytes = 0
    with path.open("rb") as source:
        while read_bytes <= limit:
            if cancel_event.is_set():
                return {"cancelled": True}
            chunk = source.read(min(ARTIFACT_READ_CHUNK, limit + 1 - read_bytes))
            if not chunk:
                break
            chunks.append(chunk)
            read_bytes += len(chunk)
    if read_bytes > limit:
        return {"oversize": True, "size": max(size, read_bytes)}
    text = b"".join(chunks).decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
    return {"text": text, "size": read_bytes}


_SIDEBAR_WIDTH = 192
_SIDEBAR_MIN = 172
_SIDEBAR_COMPACT = 56


class SidebarButton(ClearButton):
    """Reserve one fixed leading slot for icons or step numbers in every group."""

    def __init__(self, label, symbol, callback, *, name="nav", description="", number="", hint=""):
        super().__init__(label)
        self.label = label
        self.symbol = symbol
        self.number = number
        self.hint = hint
        self.setObjectName(name)
        self.setAccessibleName(description or label)
        self.setToolTip(description or label)
        self.setFixedHeight(32)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setIconSize(QSize(16, 16))
        if symbol:
            self.setIcon(icon(symbol, "nav_ink"))
        if callback is not None:
            self.clicked.connect(lambda _: callback())

    def set_icon_color(self, color):
        if self.symbol:
            self.setIcon(icon(self.symbol, color))

    def paintEvent(self, event):
        self._paint_highlight()
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.icon = QIcon()
        option.text = ""
        with QStylePainter(self) as painter:
            painter.drawControl(QStyle.CE_PushButton, option)
            x = 9 if self.text() else (self.width() - 16) // 2
            slot = QRect(x, (self.height() - 16) // 2, 16, 16)
            painter.setPen(self.palette().buttonText().color())
            if self.number:
                painter.drawText(slot, Qt.AlignCenter, self.number)
            else:
                self.icon().paint(painter, slot, Qt.AlignCenter, QIcon.Normal if self.isEnabled() else QIcon.Disabled)
            if not self.text():
                return
            label = self.rect().adjusted(34, 0, -9, 0)
            if self.hint:
                label.adjust(0, 0, -24, 0)
                painter.drawText(self.rect().adjusted(0, 0, -10, 0), Qt.AlignRight | Qt.AlignVCenter, self.hint)
            if self.objectName() == "discoverToggle":
                label.adjust(0, 0, -16, 0)
                painter.save()
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(QPen(painter.pen().color(), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.translate(self.width() - 17, self.height() // 2)
                if self.isChecked():
                    painter.rotate(90)
                painter.drawPolyline([QPoint(-2, -4), QPoint(2, 0), QPoint(-2, 4)])
                painter.restore()
            text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, label.width())
            painter.drawText(label, Qt.AlignLeft | Qt.AlignVCenter, text)


class ProjectRailButton(QToolButton):
    """Center the icon and caption as one unit regardless of row height."""

    def paintEvent(self, event):
        if self.toolButtonStyle() != Qt.ToolButtonTextUnderIcon:
            return super().paintEvent(event)

        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.icon = QIcon()
        option.text = ""
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.CC_ToolButton, option)

        size = self.iconSize()
        gap = 3
        line = self.fontMetrics().height()
        top = (self.height() - size.height() - gap - line) // 2
        self.icon().paint(painter, (self.width() - size.width()) // 2, top,
                          size.width(), size.height())
        painter.setPen(self.palette().buttonText().color())
        painter.drawText(0, top + size.height() + gap, self.width(), line,
                         Qt.AlignCenter, self.accessibleName())
        painter.end()


class MainWindow(QMainWindow):
    benchmark_tools = None
    _offline_check = False

    def __init__(self, *, benchmark_tools=None, offline_check=False):
        super().__init__()
        self.benchmark_tools = benchmark_tools
        self._offline_check = offline_check
        configure_typography(QApplication.instance())
        self.setWindowTitle(f"{config.APP_DISPLAY_NAME} — OpenRouter Free")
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
        model_catalog.restore_model_pool()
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
        self.bookmarks: set = set(BL.saved_ids(storage.get_bookmarks()))
        self._workers: list = []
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
        self._turn_requests: dict[str, dict] = {}
        self._retry_consumed: set[str] = set()
        self._last_retry_turn_id: str | None = None
        self._active_turn_id: str | None = None
        self._credential_load_errors: set[str] = set()
        self._last_answer: "AiAnswer | None" = None  # the answer turn that just finished
        self._cur_kind = ""
        self._cur_model = ""

        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Collapsed reveal rail (visible only when sidebar is hidden)
        self.sidebar_reveal_rail = QFrame()
        self.sidebar_reveal_rail.setObjectName("sidebarRail")
        self.sidebar_reveal_rail.setFixedWidth(36)
        rail_v = QVBoxLayout(self.sidebar_reveal_rail)
        rail_v.setContentsMargins(4, 12, 4, 12)
        rail_v.setSpacing(6)
        self.btn_sidebar_reveal = QPushButton("")
        self.btn_sidebar_reveal.setObjectName("sidebarReveal")
        self.btn_sidebar_reveal.setIcon(icon("panel-left-open"))
        self.btn_sidebar_reveal.setIconSize(QSize(16, 16))
        self.btn_sidebar_reveal.setToolTip("Show sidebar (Ctrl+B)")
        self.btn_sidebar_reveal.setAccessibleName("Show sidebar")
        self.btn_sidebar_reveal.clicked.connect(lambda: self._set_sidebar_mode("expanded"))
        rail_v.addWidget(self.btn_sidebar_reveal, 0, Qt.AlignHCenter)
        rail_v.addStretch(1)
        self.sidebar_reveal_rail.setVisible(False)
        layout.addWidget(self.sidebar_reveal_rail)
        self.project_rail = self._build_project_rail()
        self.project_rail.installEventFilter(self)
        layout.addWidget(self.project_rail)

        self._sidebar_mode = "expanded"
        self._sidebar_expanded_width = _SIDEBAR_WIDTH
        self.main_splitter = QSplitter(Qt.Horizontal)
        self.main_splitter.setObjectName("mainSplitter")
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setHandleWidth(2)

        self.sidebar = self._build_sidebar()
        self.sidebar.installEventFilter(self)
        self.sidebar_scroll = self._sidebar_area(self.sidebar)
        self.main_splitter.addWidget(self.sidebar_scroll)

        self.stack = QStackedWidget()
        self.main_splitter.addWidget(self.stack)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([_SIDEBAR_WIDTH, 1000])
        self.main_splitter.splitterMoved.connect(self._on_sidebar_splitter_moved)
        layout.addWidget(self.main_splitter, 1)

        from PySide6.QtGui import QShortcut, QKeySequence
        self._sc_toggle_sidebar = QShortcut(QKeySequence("Ctrl+B"), self)
        self._sc_toggle_sidebar.activated.connect(self._toggle_sidebar_hidden)
        builders = {
            "news": self._build_news_page,
            "trend": self._build_trend_page,
            "papers": self._build_papers_page,
            "bench": self._build_bench_page,
            "ai": self._build_ai_page,
            "crew": self._build_crew_page,
            "workflow": self._build_workflow_page,
            "saved": self._build_saved_page,
            "settings": self._build_settings_page,
        }
        self.pages: dict[str, QWidget] = {}
        for key, _label in NAV_ITEMS:
            page = builders[key]()
            self.pages[key] = page
            self.stack.addWidget(page)

        self._transition = PageTransition(self.stack)
        self.setStatusBar(QStatusBar())
        provider, model = storage.get_api_provider(), storage.get_model()
        self.lbl_model = QLabel(
            "OpenRouter: choose a usable model in My pool"
            if provider == "openrouter" and not self._runnable_openrouter_model(model)
            else f"{provider} · {model}")
        self.lbl_model.setObjectName("statusright")
        self.statusBar().addPermanentWidget(self.lbl_model)

        self._show_home()
        self._set_page("workflow")
        if not self._offline_check:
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
            self._on_model_refresh(automatic=True)

    def _reveal_crew_activity(self):
        """Keep the current agent visible as the detailed log grows below it."""
        sc = getattr(self, "crew_timeline_scroll", None)
        progress = getattr(self, "agent_progress", None)
        if (sc is None or progress is None or progress.last_phase is None
                or self.btn_labs_step_details.isChecked()):
            return
        sc.ensureWidgetVisible(progress.rows[progress.last_phase], 0, 4)

    def showEvent(self, event):
        # DWM owns the title bar, so it needs a per-window opt-in. Re-applied on
        # every show because winId() changes when the window is re-created.
        enable_dark_title_bar(self, self._is_jenni_dark_active())
        super().showEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_sidebar_mode", "expanded") == "expanded" and hasattr(self, "main_splitter"):
            target = max(_SIDEBAR_MIN, min(360, self._sidebar_expanded_width))
            self.main_splitter.setSizes([target, max(200, self.width() - target)])
        if hasattr(self, "labs_gate_scroll"):
            self._fit_labs_gate()

    def _fit_labs_gate(self):
        # At short desktop heights, keep more of the reviewed document visible
        # while preserving every line of the mandatory gate summary by scroll.
        self.labs_gate_scroll.setMaximumHeight(94 if self.height() < 540 else 160)

    # ---------- sidebar (Codex-style collapsible, compact & resizable) ----------

    @staticmethod
    def _sidebar_area(side):
        # Keep all global destinations reachable, even in a short Labs window.
        scroll = QScrollArea()
        scroll.setObjectName("sidebarScroll")
        side.setMinimumWidth(0)
        configure_labs_tool_scroll(scroll, side, "Application navigation")
        scroll.setMinimumWidth(_SIDEBAR_MIN)
        scroll.setMaximumWidth(360)
        scroll.resize(_SIDEBAR_WIDTH, scroll.height())
        scroll.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        return scroll

    def _build_project_rail(self):
        from .study_ui import STAGES
        rail = QFrame()
        rail.setObjectName("projectRail")
        self.rail_buttons = {}
        self._rail_links = []
        self._full_workspace = False
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(0)

        def add(title, symbol, callback):
            control = ProjectRailButton()
            control.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            control.setText(title.replace("&", "&&"))
            control.setObjectName("railLink")
            control.setIcon(icon(symbol, "nav_ink"))
            control.setIconSize(QSize(18, 18))
            control.setAccessibleName(title)
            control.setToolTip(title)
            control.setMinimumHeight(26)
            control.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            self._rail_links.append(control)
            control.clicked.connect(lambda _: callback())
            layout.addWidget(control, 1)
            return control

        add("Home", "flask-conical", self._show_home)
        for stage, (name, symbol) in enumerate(zip(("Overview", *STAGES),
                ("folder-open", "star", "book-open", "flask-conical", "chart-no-axes-combined",
                 "pencil", "check")), -1):
            btn = add(name, symbol, lambda i=stage: self.study.go(i))
            btn.setCheckable(True)
            self.rail_buttons[stage] = btn
        add("Workspace", "panel-left-close", self._toggle_workspace)
        rail.hide()
        return rail

    def _fit_project_rail(self):
        # Measure rendered labels, including the literal ampersand in Review & Export.
        links = self._rail_links
        width = max(b.fontMetrics().horizontalAdvance(b.accessibleName()) for b in links)
        self.project_rail.setFixedWidth(max(116, width + 24))
        available = self.project_rail.contentsRect().height() - 8
        stacked = available >= len(links) * (links[0].fontMetrics().height() + 32)
        style = Qt.ToolButtonTextUnderIcon if stacked else Qt.ToolButtonTextOnly
        for link in links:
            link.setToolButtonStyle(style)

    def _toggle_workspace(self):
        self._full_workspace = not self._full_workspace
        self._sync_studio_shortcuts()

    def _sync_project_rail(self, stage):
        if not hasattr(self, "project_rail"):
            return
        project = stage is not None and getattr(self, "_active_page", None) == "crew" and self.study.linked
        if not project:
            self._full_workspace = False
        show = project and not self._full_workspace and self._sidebar_mode == "expanded"
        if show:
            self._fit_project_rail()
        self.project_rail.setVisible(show)
        self.sidebar_scroll.setVisible(not show and self._sidebar_mode != "hidden")
        self.rail_switch.setVisible(project and self._full_workspace)
        for index, btn in self.rail_buttons.items():
            btn.setChecked(index == stage)

    def _build_sidebar(self) -> QFrame:
        side = QFrame()
        side.setObjectName("sidebar")
        side.resize(_SIDEBAR_WIDTH, side.height())
        v = QVBoxLayout(side)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(2)

        # Header row: Brand + Compact toggle + Hide toggle (like Codex sidebar top controls)
        brand_row = QHBoxLayout()
        brand_row.setSpacing(0)
        mark = self._sidebar_mark = QFrame()
        mark.setObjectName("brandMark")
        mark.setFixedSize(34, 32)
        mark_layout = QHBoxLayout(mark)
        mark_layout.setContentsMargins(0, 0, 0, 0)
        self._brand_icon = IconView("flask-conical")
        mark_layout.addWidget(self._brand_icon, 0, Qt.AlignCenter)
        brand_row.addWidget(mark)
        brand = self._sidebar_brand_lbl = QLabel(config.APP_DISPLAY_NAME)
        brand.setObjectName("brand")
        brand.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        brand_row.addWidget(brand, 1)

        self.btn_sidebar_compact = QPushButton("")
        self.btn_sidebar_compact.setObjectName("sidebarCtrl")
        self.btn_sidebar_compact.setIcon(icon("ellipsis", "nav_ink"))
        self.btn_sidebar_compact.setIconSize(QSize(15, 15))
        self.btn_sidebar_compact.setToolTip("Compact / Expand sidebar")
        self.btn_sidebar_compact.setAccessibleName("Compact sidebar")
        self.btn_sidebar_compact.clicked.connect(self._toggle_sidebar_compact)
        brand_row.addWidget(self.btn_sidebar_compact)

        self.btn_sidebar_hide = QPushButton("")
        self.btn_sidebar_hide.setObjectName("sidebarCtrl")
        self.btn_sidebar_hide.setIcon(icon("panel-left-close", "nav_ink"))
        self.btn_sidebar_hide.setIconSize(QSize(15, 15))
        self.btn_sidebar_hide.setToolTip("Hide sidebar (Ctrl+B)")
        self.btn_sidebar_hide.setAccessibleName("Hide sidebar")
        self.btn_sidebar_hide.clicked.connect(self._toggle_sidebar_hidden)
        brand_row.addWidget(self.btn_sidebar_hide)
        v.addLayout(brand_row)

        from .study_ui import STAGES
        self.nav = {}
        self._sidebar_items = []

        def add(layout, label, symbol, callback, **options):
            item = SidebarButton(label, symbol, callback, **options)
            self._sidebar_items.append(item)
            layout.addWidget(item)
            return item

        titles = dict(NAV_ITEMS)

        def destination(key, label=None):
            callback = self._show_home if key == "crew" else lambda: self._set_page(key)
            item = add(v, label or titles[key], NAV_ICONS[key], callback, description=titles[key])
            item.setCheckable(True)
            self.nav[key] = item

        v.addSpacing(4)
        self.btn_new_study = add(v, "New project", "plus", self._new_study,
                                 name="primary", description="New research project")
        destination("workflow", "Workflow")
        destination("crew")

        self._sidebar_quick_box = QWidget()
        self._sidebar_quick_box.setObjectName("studioShortcuts")
        shortcuts = QVBoxLayout(self._sidebar_quick_box)
        shortcuts.setContentsMargins(0, 0, 0, 0)
        shortcuts.setSpacing(2)
        self._sidebar_quick_buttons = {}
        for key, label, title, symbol in (
                ("projects", "Projects", "Projects & Library", "folder-open"),
                ("runs", "Runs", "Saved runs", "refresh-cw"),
                ("files", "Files", "Workspace files", "copy")):
            item = add(shortcuts, label, symbol, lambda k=key: self._open_labs_destination(k),
                       name="sidebarSubNav", description=title)
            item.setCheckable(True)
            self._sidebar_quick_buttons[key] = item
        self._project_nav = QWidget()
        self._project_nav.setObjectName("projectNav")
        shortcuts.addWidget(self._project_nav)
        project = QVBoxLayout(self._project_nav)
        project.setContentsMargins(0, 6, 0, 0)
        project.setSpacing(2)
        self._project_heading = QLabel("CURRENT PROJECT")
        self._project_heading.setObjectName("navGroup")
        self._project_heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        project.addWidget(self._project_heading)
        overview = add(project, "Overview", "chart-no-axes-combined", lambda: self.study.go(-1),
                       name="sidebarSubNav")
        overview.setCheckable(True)
        self._sidebar_quick_buttons["overview"] = overview
        for i, key in enumerate(("idea", "research", "experiment", "analysis", "writer", "reviewer")):
            item = add(project, STAGES[i], None, lambda stage=i: self.study.go(stage),
                       name="studyStep", number=str(i + 1), description=f"Step {i+1} · {STAGES[i]}")
            item.setCheckable(True)
            self._sidebar_quick_buttons[key] = item
        self._project_nav.hide()
        v.addWidget(self._sidebar_quick_box)

        v.addSpacing(6)
        destination("ai", "Chat")
        self.btn_discover = add(v, "Discover", "search", None, name="discoverToggle")
        self.btn_discover.setCheckable(True)
        self.btn_discover.toggled.connect(self._sync_discover)
        for key in ("papers", "saved", "news", "trend", "bench"):
            destination(key)
        self._sync_discover()
        v.addStretch(1)
        self.btn_sidebar_guide = add(v, "Guide", "book-open", self._show_labs_guide,
                                     name="sidebarSubNav", description="Quick guide (F1)", hint="F1")
        destination("settings")
        return side

    def _sync_discover(self):
        expanded = self.btn_discover.isChecked()
        title = "Hide discovery feeds" if expanded else "Show discovery feeds"
        self.btn_discover.setToolTip(title)
        self.btn_discover.setAccessibleName(title)
        for key in ("papers", "saved", "news", "trend", "bench"):
            self.nav[key].setVisible(expanded or getattr(self, "_active_page", None) == key)

    def _build_workflow_page(self):
        page = QWidget()
        self.workflow_layout = QVBoxLayout(page)
        self.workflow_layout.setContentsMargins(0, 0, 0, 0)
        self.workflow = None
        self._bind_workflow()
        return page

    def _bind_workflow(self):
        from . import workspace
        from .workflow_store import WorkflowStore
        from .workflow_v1_ui import WorkflowV1Widget
        was_dark = bool(getattr(self, "workflow", None) and self.workflow._jenni_dark)
        while self.workflow_layout.count():
            self.workflow_layout.takeAt(0).widget().deleteLater()
        self.workflow = None
        try:
            base = workspace.active_base()
            # SQLite is private profile state. Keep it out of synchronized output folders.
            identity = hashlib.sha256(str(base).casefold().encode("utf-8")).hexdigest()
            store = WorkflowStore(config.data_dir() / "workflow-v1.sqlite3")
            self.workflow = WorkflowV1Widget(
                store=store, run_root=base / "exports" / "workflow", workspace_id=identity,
                settings=self._show_model_pool_settings, workspace_base=base)
            self.workflow.darkModeChanged.connect(self._sync_jenni_dark)
            self.workflow_layout.addWidget(self.workflow)
            if was_dark:
                self.workflow._dark_toggle.setChecked(True)
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            notice = QLabel("Cannot open workflow history. Check your workspace and profile, then retry.")
            notice.setWordWrap(True)
            self.workflow_layout.addWidget(notice, 0, Qt.AlignCenter)
            retry = QPushButton("Retry")
            retry.clicked.connect(self._bind_workflow)
            self.workflow_layout.addWidget(retry, 0, Qt.AlignCenter)
        self._sync_jenni_dark()

    def _is_jenni_dark_active(self) -> bool:
        return bool(
            getattr(self, "_active_page", None) == "workflow"
            and getattr(self, "workflow", None) is not None
            and getattr(self.workflow, "_jenni_dark", False)
        )

    def _sidebar_icon_color(self) -> str:
        return "#A1A1AA" if self._is_jenni_dark_active() else "nav_ink"

    def _sync_jenni_dark(self, _enabled=None) -> None:
        dark = self._is_jenni_dark_active()
        changed = bool(self.property("jenniDark")) != dark
        self.setProperty("jenniDark", dark)
        if not hasattr(self, "sidebar"):
            return
        ic = "#A1A1AA" if dark else "nav_ink"
        ic_strong = "#F4F4F5" if dark else "nav_ink"
        if hasattr(self, "_brand_icon"):
            self._brand_icon.set_color("#E4E4E7" if dark else "nav_ink")
        if hasattr(self, "btn_sidebar_compact"):
            compact = getattr(self, "_sidebar_mode", "expanded") == "compact"
            self.btn_sidebar_compact.setIcon(icon("panel-left-open" if compact else "ellipsis", ic))
        if hasattr(self, "btn_sidebar_hide"):
            self.btn_sidebar_hide.setIcon(icon("panel-left-close", ic))
        if hasattr(self, "btn_sidebar_reveal"):
            self.btn_sidebar_reveal.setIcon(icon("panel-left-open", "#D4D4D8" if dark else None))
        for item in getattr(self, "_sidebar_items", ()):
            active = item.objectName() in ("nav_active", "primary") or item.isChecked()
            item.set_icon_color(ic_strong if (dark and active) else ic)
        if not changed and not dark:
            return
        targets = [self, self.centralWidget(), self.main_splitter, self.sidebar_scroll,
                   self.sidebar_scroll.viewport(), self.sidebar, self.sidebar_reveal_rail, self.project_rail]
        if hasattr(self, "lbl_model"):
            bar = self.statusBar()
            targets.append(bar)
            targets.extend(bar.findChildren(QWidget))
        targets.extend(self.sidebar.findChildren(QWidget))
        targets.extend(self.sidebar_reveal_rail.findChildren(QWidget))
        for widget in targets:
            if widget is not None:
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.update()
        if self.isVisible():
            enable_dark_title_bar(self, dark)

    def _show_home(self):
        self.study.flush()
        self._set_page("crew")
        self._show_labs_tool(self.study_home)

    def _new_study(self):
        self._set_page("crew")
        self.study.new()

    def _open_labs_destination(self, key: str) -> None:
        self._set_page("crew")
        pages = {"projects": self.labs_projects_panel, "runs": self.labs_runs_page,
                 "files": self.workspace_panel}
        if key in pages:
            return self._show_labs_tool(pages[key])
        if key == "materials":
            return self._labs_open_materials()
        if key == "experiments":
            return self._labs_show_experiments()
        action = self.labs_more_actions.get(key)
        if action is not None:
            action.trigger()

    def _open_labs_studio_tab(self, tab_index: int) -> None:
        self._set_page("crew")
        studio = getattr(self, "labs_studio_panel", None)
        if studio is not None:
            self._show_labs_tool(studio)
            if 0 <= tab_index < studio.tabs.count():
                studio.tabs.setCurrentIndex(tab_index)

    def _fit_sidebar_brand(self, width):
        # A vertical scrollbar can reduce the viewport even without a splitter drag.
        label = self._sidebar_brand_lbl
        required = (self.sidebar.layout().contentsMargins().left() + self.sidebar.layout().contentsMargins().right()
                    + self._sidebar_mark.width() + self.btn_sidebar_compact.sizeHint().width()
                    + self.btn_sidebar_hide.sizeHint().width() + label.fontMetrics().horizontalAdvance(label.text()))
        self._sidebar_mark.setVisible(self._sidebar_mode == "expanded" and width >= required)

    def _on_sidebar_splitter_moved(self, _pos: int, _index: int) -> None:
        if getattr(self, "_sidebar_mode", "expanded") == "expanded":
            w = self.sidebar_scroll.width()
            if w >= _SIDEBAR_MIN:
                self._sidebar_expanded_width = w

    def _toggle_sidebar_hidden(self) -> None:
        if getattr(self, "_sidebar_mode", "expanded") == "hidden":
            self._set_sidebar_mode("expanded")
        else:
            self._set_sidebar_mode("hidden")

    def _toggle_sidebar_compact(self) -> None:
        if getattr(self, "_sidebar_mode", "expanded") == "compact":
            self._set_sidebar_mode("expanded")
        else:
            self._set_sidebar_mode("compact")

    def _set_sidebar_mode(self, mode: str) -> None:
        if mode not in ("expanded", "compact", "hidden"):
            return
        self._sidebar_mode = mode
        if hasattr(self, "study"):
            self.study.sync_navigation()
        if mode == "hidden":
            self.sidebar_scroll.setVisible(False)
            self.sidebar_reveal_rail.setVisible(True)
            return

        self.sidebar_reveal_rail.setVisible(False)
        self.sidebar_scroll.setVisible(self.project_rail.isHidden())
        compact = (mode == "compact")

        self._sidebar_brand_lbl.setVisible(not compact)
        self._fit_sidebar_brand(self.sidebar.width())
        self.btn_sidebar_compact.setAccessibleName("Expand sidebar" if compact else "Compact sidebar")
        self.btn_sidebar_compact.setIcon(icon("panel-left-open" if compact else "ellipsis", self._sidebar_icon_color()))
        self.btn_sidebar_hide.setVisible(not compact)
        self._project_heading.setVisible(not compact)
        for item in self._sidebar_items:
            item.setText("" if compact else item.label)
        self._sync_discover()
        if compact:
            self.sidebar_scroll.setFixedWidth(_SIDEBAR_COMPACT)
            self.main_splitter.setSizes([_SIDEBAR_COMPACT, max(400, self.width() - _SIDEBAR_COMPACT)])
        else:
            target = max(_SIDEBAR_MIN, min(360, self._sidebar_expanded_width))
            self.sidebar_scroll.setMinimumWidth(_SIDEBAR_MIN)
            self.sidebar_scroll.setMaximumWidth(360)
            self.main_splitter.setSizes([target, max(400, self.width() - target)])

    def _set_page(self, key: str):
        if key != "crew" and hasattr(self, "_cancel_run_catalog"):
            self._cancel_run_catalog()
        if key != "crew" and hasattr(self, "_cancel_artifact_loads"):
            self._cancel_artifact_loads()
        self.stack.setCurrentWidget(self.pages[key])
        if hasattr(self, "lbl_model"):
            self.lbl_model.setVisible(key == "ai")
        # Hidden discovery pages must not impose their height on the Labs workspace.
        self.stack.setSizePolicy(QSizePolicy.Preferred,
                                 QSizePolicy.Ignored if key in ("crew", "workflow") else QSizePolicy.Preferred)
        if key == "news" and hasattr(self, "cbo_source") and self.isVisible() and not getattr(self, "_news_loaded", False):
            self._news_loaded = True
            self.load_news(False)
        if key == "ai" and not getattr(self, "_ai_history_loaded", False):
            self._ai_history_loaded = True
            migrated = storage.migrate_legacy_history()
            self._load_conversation(migrated or storage.current_conversation_id())
        if key == "trend" and not getattr(self, "_trending_loaded", False):
            self._trending_loaded = True
            self.load_trending(False)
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
        if key == "settings" and hasattr(self, "model_pool_panel"):
            self._refresh_model_pool_panel()
        if key == "saved":
            self._render_saved()
        if key == "crew":
            self._quota_timer.start()
            self._tick_quota()
            if (previous != key and getattr(self, "_catalog_suspended", False)
                    and self.labs_work_area.currentWidget() is self.labs_tools_host
                    and self.labs_tools.currentWidget() is self.labs_runs_page):
                self._refresh_labs_runs()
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
        if hasattr(self, "btn_discover"):
            self._sync_discover()
        if key == "crew":
            self._sync_setup_model_hint()
        self._sync_studio_shortcuts()
        self._sync_jenni_dark()

    def _sync_studio_shortcuts(self):
        buttons = getattr(self, "_sidebar_quick_buttons", {})
        if hasattr(self, "study"):
            self.study.sync_navigation()
        if not buttons or not hasattr(self, "study"):
            return
        current = getattr(self, "_active_page", None) == "crew"
        active = self.study.active_key if current else None
        self._project_nav.setVisible(self.study.linked and active != "home")
        self._project_heading.setText(self.study.panel.project["project_id"][:22].upper()
                                       if self.study.linked else "CURRENT PROJECT")
        for key, button in buttons.items():
            button.setChecked(key == active)
        home = self.nav["crew"]
        home.setChecked(active == "home")
        style = "nav_active" if home.isChecked() else "nav"
        if home.objectName() != style:
            home.setObjectName(style)
            home.style().unpolish(home)
            home.style().polish(home)

    # ---------- helpers ----------
    def _set_page_loading(self, page, active):
        surface = getattr(self, f"_{page}_loading_view", None)
        if surface is not None:
            surface.set_loading(active)

    def _run(self, fn, ok, *args, modal=True, on_error=None, on_finished=None, **kw):
        w = Worker(fn, *args, **kw)
        w.done.connect(ok)
        if on_error is not None:
            w.failed.connect(on_error)
        else:
            w.failed.connect(lambda e: self.statusBar().showMessage(f"Error: {e}", 6000))
        if modal:
            w.failed.connect(lambda e: QMessageBox.warning(self, "Error", e))
        self._workers.append(w)
        if on_finished is not None:
            w.finished.connect(on_finished)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()
        return w

    def _run_stream(self, gen_fn, done, on_chunk, *args, on_error=None, **kw):
        """Run StreamWorker: on_chunk(part) as the AI streams its answer, done(out) when finished."""
        w = StreamWorker(gen_fn, *args, **kw)
        w.done.connect(done)
        if on_chunk:
            w.chunk.connect(on_chunk)
        # A stream can fail before start() returns. Attach cleanup first.
        if on_error is not None:
            w.failed.connect(on_error)
        else:
            w.failed.connect(lambda e: self.statusBar().showMessage(f"Error: {e}", 6000))
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()
        return w

    def _update_news_selection_count(self):
        if hasattr(self, "lbl_count"):
            selected = len(self.sel_news)
            self.lbl_count.setText(
                f"{selected} {'story' if selected == 1 else 'stories'} selected for AI"
                if selected else "")
            self.lbl_count.setToolTip("Selected stories across News feeds. Papers and repositories are not counted here.")
            self.lbl_count.setVisible(bool(selected) and self.cbo_source.currentText() not in {"X", "Reddit"})

    def _update_count(self):
        n = len(self.sel_news) + len(self.sel_repos) + len(self.sel_papers)
        self._update_news_selection_count()
        if hasattr(self, "btn_sum_news"):
            self.btn_sum_news.setText(f"Abstract all selected ({n})" if n else "Abstract selected")
        self._render_ai_selected()

    def _card(self, selected: bool) -> QFrame:
        f = QFrame()
        f.setObjectName("card_selected" if selected else "card")
        return f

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
        from . import news_feeds
        from .news_social_ui import NewsSocialPanel

        index = QWidget()
        index.setObjectName("discoveryIndex")
        v = QVBoxLayout(index)
        v.setContentsMargins(20, 24, 20, 16)
        v.setSpacing(12)
        v.addWidget(text_label("News", "discoveryHeading"))
        self._news_lead = text_label("AI research and engineering from four publisher feeds. X and Reddit are source links.", "discoveryLead")
        v.addWidget(self._news_lead)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("meta")
        self._news_toolbar = QWidget()
        bar = QHBoxLayout(self._news_toolbar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)
        self.btn_news_source_site = QPushButton("Open publisher")
        self.btn_news_source_site.setToolTip("Read directly on the official publisher site")
        self.btn_news_source_site.clicked.connect(self._open_news_publisher)
        bar.addWidget(self.btn_news_source_site)
        bar.addStretch(1)
        reload_button = QPushButton("Refresh")
        reload_button.setToolTip("Reload the selected publisher, or all four in All feeds")
        reload_button.clicked.connect(lambda: self.load_news(True, selected_only=True))
        bar.addWidget(reload_button)
        v.addWidget(self._news_toolbar)
        self.cbo_source = QComboBox()
        self.cbo_source.addItems(["All", *news_feeds.BY_LABEL, "X", "Reddit"])
        self.cbo_source.setAccessibleName("News source")
        self.cbo_source.currentIndexChanged.connect(lambda _: self._render_news())
        self.cbo_source.currentIndexChanged.connect(lambda _: self._render_news_feed_status())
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
        self.news_state = text_label("", "discoveryState")
        self.news_state.hide()
        self._news_feed_status_visible = False
        self._news_refreshing_keys = set()
        self._news_source_results = {}
        self._news_source_from_cache = set()
        v.addWidget(self.news_state)
        self.news_scroll, self.news_layout = self._scroll_with_layout()
        self.news_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.news_layout.setContentsMargins(0, 0, 0, 0)
        self.news_layout.setSpacing(0)
        self._news_loading_view = LoadingSurface(self.news_scroll, "stories", "Loading news…")
        v.addWidget(self._news_loading_view, 1)
        self.news_social = NewsSocialPanel()
        self.news_social.hide()
        v.addWidget(self.news_social, 1)
        v.addWidget(self.lbl_count)
        self.btn_sum_news = QPushButton("Abstract selected")
        self.btn_sum_news.setObjectName("primary")
        self.btn_sum_news.setToolTip("Summarize checked items from News, Papers and Trending together.")
        self.btn_sum_news.clicked.connect(self.on_summarize)
        v.addWidget(self.btn_sum_news)
        self._focused_news = None
        self._news_rows = {}
        self._news_chk = {}
        self._news_saved_only = False
        self.news_inspector = ItemInspector("news")
        self.news_inspector.bookmarkRequested.connect(lambda: self._bookmark_inspected("news"))
        self.news_inspector.selectionRequested.connect(lambda _: self._toggle_news(self._focused_news))
        self.news_sources = SourceRail("Sources", self.cbo_source,
                                      ["All feeds", *news_feeds.BY_LABEL, "X profiles", "Reddit communities"])
        self.btn_saved_stories = QPushButton("Saved in this feed")
        self.btn_saved_stories.setObjectName("sourceLink")
        self.btn_saved_stories.setCheckable(True)
        self.btn_saved_stories.toggled.connect(self._set_saved_stories)
        self.news_sources.footer.addWidget(self.btn_saved_stories)
        # The same saved view is reachable when the source rail is collapsed.
        self.btn_saved_stories_compact = QCheckBox("Saved stories in this feed only")
        self.btn_saved_stories_compact.toggled.connect(self.btn_saved_stories.setChecked)
        saved_slot = QWidget()
        saved_layout = QVBoxLayout(saved_slot)
        saved_layout.setContentsMargins(0, 0, 0, 0)
        saved_layout.addWidget(self.btn_saved_stories_compact)
        v.insertWidget(5, saved_slot)
        self._render_news()
        return DiscoveryWorkspace(self.news_sources, self.cbo_source, index, self.news_inspector,
                                  compact_controls=(saved_slot,))

    def _set_saved_stories(self, checked: bool):
        self._news_saved_only = checked
        self.btn_saved_stories_compact.blockSignals(True)
        self.btn_saved_stories_compact.setChecked(checked)
        self.btn_saved_stories_compact.blockSignals(False)
        self._render_news()

    def _open_news_publisher(self):
        from . import news_feeds
        current = news_feeds.BY_LABEL.get(self.cbo_source.currentText())
        if current:
            QDesktopServices.openUrl(QUrl(current.page))
        elif self.cbo_source.currentText() == "All":
            menu = QMenu(self.btn_news_source_site)
            for publisher in news_feeds.PUBLISHERS:
                action = menu.addAction(publisher.label)
                action.triggered.connect(
                    lambda _=False, url=publisher.page: QDesktopServices.openUrl(QUrl(url)))
            self._news_site_menu = menu
            menu.popup(self.btn_news_source_site.mapToGlobal(QPoint(0, self.btn_news_source_site.height())))

    def _show_news_feed_status(self, show: bool):
        self._news_feed_status_visible = show
        self.news_state.setVisible(show and self.cbo_source.currentText() not in {"X", "Reddit"})

    def _render_news_feed_status(self):
        from . import news_feeds
        current = self.cbo_source.currentText()
        if current in {"X", "Reddit"}:
            self._show_news_feed_status(False)
            return
        publisher = news_feeds.BY_LABEL.get(current)
        displayed = [publisher] if publisher else news_feeds.PUBLISHERS
        lines = []
        for source in displayed:
            key = source.key
            result = self._news_source_results.get(key)
            cached = key in self._news_source_from_cache
            if key in self._news_refreshing_keys:
                message = "Refreshing (showing saved articles)" if cached else "Refreshing"
            elif result and result.status != "ready":
                message = result.label
                if result.http_status and result.status not in news_feeds.TERMINAL:
                    message += f" (HTTP {result.http_status})"
                if cached:
                    message += " · showing last good articles"
                if result.status not in news_feeds.TERMINAL:
                    message += " · use Open publisher"
            elif cached:
                message = "Showing saved articles"
            else:
                continue
            lines.append(f"{source.label}: {message}")
        self.news_state.setText("\n".join(lines))
        self._show_news_feed_status(bool(lines))

    def load_news(self, force: bool, *, selected_only: bool = False):
        from . import news_feeds
        current = self.cbo_source.currentText()
        if selected_only and current in {"X", "Reddit"}:
            return
        publisher = news_feeds.BY_LABEL.get(current) if selected_only else None
        keys = {publisher.key} if publisher else set(news_feeds.BY_KEY)
        # Populate only new per-publisher cache entries. Old HN/Dev.to cache
        # and bookmarks are left for Saved, never imported into active News.
        available = news_feeds.active_items(self.news)
        for source in news_feeds.PUBLISHERS:
            if not any(item["source_key"] == source.key for item in available):
                cached = news_feeds.active_items(storage.get_cache(
                    news_feeds.cache_key(source.key), 90 * 24 * 60 * 60), source.key)
                if cached:
                    available.extend(cached)
                    self._news_source_from_cache.add(source.key)
        self.news = sorted(available, key=lambda item: item["published"], reverse=True)
        self.sel_news.intersection_update(item["id"] for item in self.news)
        self._news_refreshing_keys = set(keys)
        self._render_news()
        self._render_news_feed_status()
        request = self._news_load_token = object()

        def job():
            return news_feeds.fetch_publishers(keys)

        def ok(results):
            if request is not self._news_load_token:
                return
            merged = news_feeds.active_items(self.news)
            self._news_source_results.update(results)
            self._news_refreshing_keys.clear()
            for key, result in results.items():
                if result.status in news_feeds.TERMINAL:
                    valid = news_feeds.active_items(result.items, key)
                    merged = [item for item in merged if item["source_key"] != key] + valid
                    self._news_source_from_cache.discard(key)
                    try:
                        storage.set_cache(news_feeds.cache_key(key), valid)
                    except (OSError, TypeError, ValueError):
                        # A storage failure does not erase articles already received.
                        pass
                elif any(item["source_key"] == key for item in merged):
                    self._news_source_from_cache.add(key)
            self.news = sorted(merged, key=lambda item: item["published"], reverse=True)
            self.sel_news.intersection_update(item["id"] for item in self.news)
            self._news_loaded = any(result.status in news_feeds.TERMINAL
                                    for result in self._news_source_results.values())
            self._render_news()
            self._render_news_feed_status()
            self._render_saved()
            self._update_count()
            successes = sum(result.status in news_feeds.TERMINAL for result in results.values())
            self.statusBar().showMessage(
                f"Updated {successes}/{len(keys)} news sources. {len(self.news)} articles available.", 6000)

        def failed(_error):
            if request is not self._news_load_token:
                return
            self._news_refreshing_keys.clear()
            for key in keys:
                self._news_source_results[key] = news_feeds.FeedResult(news_feeds.BY_KEY[key], "unavailable")
                if any(item["source_key"] == key for item in self.news):
                    self._news_source_from_cache.add(key)
            self._render_news()
            self._render_news_feed_status()

        def finished():
            if request is self._news_load_token and self._news_refreshing_keys:
                # Accepted result/error already clears its request. A finished
                # worker with no result (e.g. cancellation) must do the same.
                self._news_refreshing_keys.clear()
                self._render_news()
                self._render_news_feed_status()

        self._run(job, ok, modal=False, on_error=failed, on_finished=finished)

    def _filtered_news(self) -> list[dict]:
        from . import news_feeds
        src = self.cbo_source.currentText()
        q = self.txt_search.text().strip().lower()
        out = []
        for n in self.news:
            if n.get("source") not in news_feeds.BY_LABEL:
                continue
            if src != "All" and n.get("source") != src:
                continue
            if self._news_saved_only and not self._is_bookmarked(n, "news"):
                continue
            if q and q not in n.get("title", "").lower() and q not in (n.get("desc") or "").lower():
                continue
            out.append(n)
        return out

    def _render_news(self):
        from . import news_feeds
        source = self.cbo_source.currentText()
        social = source in {"X", "Reddit"}
        for widget in (self._news_lead, self._news_toolbar, self.txt_search, self._news_loading_view,
                       self.btn_sum_news, self.news_inspector,
                       self.btn_saved_stories, self.btn_saved_stories_compact):
            widget.setVisible(not social)
        self._update_news_selection_count()
        self._show_news_feed_status(self._news_feed_status_visible)
        self.news_social.setVisible(social)
        if social:
            self._set_page_loading("news", False)
            self.news_social.configure(source)
            return
        publisher = news_feeds.BY_LABEL.get(source)
        waiting = (publisher.key in self._news_refreshing_keys if publisher
                   else bool(self._news_refreshing_keys))
        has_rows = any(item.get("source") == source for item in self.news) if publisher else bool(self.news)
        # Search/saved filters are local and must never trigger network loading.
        self._set_page_loading("news", waiting and not has_rows)
        self._clear_layout(self.news_layout)
        items = self._filtered_news()
        self._news_rows = {}
        self._news_chk = {}
        if not items:
            if self._news_saved_only:
                empty = "No matching saved stories in this feed. Open Saved for the whole library."
            elif self.news:
                empty = "No matching stories. Clear the search or choose another source."
            else:
                empty = "No stories loaded. Press Refresh to get the latest news."
            self.news_layout.addWidget(self._empty_label(empty))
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
        self.news_inspector.show_item(item, bookmarked=self._is_bookmarked(item, "news"),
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

    def _bookmark_ids_for(self, item, kind):
        if not isinstance(item, dict):
            return ()
        ids = getattr(self, "_saved_aliases", {}).get(BL.library_key(kind, item))
        if ids:
            return ids
        bid = BL.bookmark_id(item.get("id"))
        return (bid,) if bid and bid in self.bookmarks else ()

    def _is_bookmarked(self, item, kind):
        return bool(self._bookmark_ids_for(item, kind))

    def _bookmark_inspected(self, kind: str):
        item = (self.news_inspector.item if kind == "news" else self.paper_inspector.item
                if kind == "paper" else self._focused_repo)
        if not isinstance(item, dict):
            return
        was_saved = self._is_bookmarked(item, kind)
        if not self._refresh_saved_index():
            self.statusBar().showMessage("Could not read the Saved library. No bookmarks changed.", 8000)
            return
        try:
            ids = self._bookmark_ids_for(item, kind)
            if was_saved:
                storage.remove_bookmarks(ids)
            elif not ids:
                storage.save_bookmark(kind, item)
        except (OSError, TypeError, ValueError):
            self.statusBar().showMessage("Could not update the Saved library. No bookmarks changed.", 8000)
        self._render_saved()

    def _sync_saved_bookmark_controls(self):
        if hasattr(self, "news_inspector"):
            if self._news_saved_only:
                self._render_news()
            else:
                self._inspect_news(self._focused_news)
        if hasattr(self, "paper_inspector"):
            self._inspect_paper(self._focused_paper)
        if hasattr(self, "repo_table"):
            self._inspect_repo(self.repo_table.currentRow())

    # ---------- TRENDING PAGE ----------
    def _build_trend_page(self) -> QWidget:
        w = QWidget()
        w.setObjectName("trendingPage")
        v = QVBoxLayout(w)
        v.setContentsMargins(28, 28, 28, 20)
        v.setSpacing(16)
        heading = QHBoxLayout()
        heading.addWidget(text_label("Trending repositories", "discoveryHeading"), 1)
        self.btn_trend_refresh = QPushButton("Refresh")
        self.btn_trend_refresh.setAccessibleName("Refresh Trending repositories")
        self.btn_trend_refresh.setToolTip("Refresh the current GitHub trending view or repository search.")
        self.btn_trend_refresh.clicked.connect(lambda: self.load_trending(True))
        heading.addWidget(self.btn_trend_refresh, 0, Qt.AlignVCenter)
        v.addLayout(heading)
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
        self._trend_loading_view = LoadingSurface(self.repo_table, "repositories", "Loading GitHub repositories…")
        v.addWidget(self._trend_loading_view, 1)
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
        request = self._repo_load_token = object()

        def current():
            cur = "" if self.cbo_lang.currentText() == "All languages" else self.cbo_lang.currentText()
            return request is self._repo_load_token and not self.trend_query and (rng, lg) == (self.trange, cur)

        def job():
            data = services.fetch_trending(rng, lg, 25, token)
            storage.set_cache(key, data)
            return rng, lg, data

        def ok(res):
            k, l, data = res
            if not current():
                return
            self.repos = data
            self._render_trending()
            self._trending_loaded = True
            self.statusBar().showMessage(f"Loaded {len(data)} repos.", 4000)

        self._run_repo_load(key, request, current, job, ok)

    def _run_repo_load(self, key, request, current, job, accepted):
        self._prepare_repo_load(key)
        settled = False

        def ok(result):
            nonlocal settled
            settled = True
            if current():
                accepted(result)
                self._set_page_loading("trend", False)

        def failed(error):
            nonlocal settled
            settled = True
            if current():
                self._trend_error(services.feed_error_message(error))
                self._set_page_loading("trend", False)

        def finished():
            if request is self._repo_load_token:
                self._set_page_loading("trend", False)
                if not settled:
                    self._render_trending()

        try:
            self._run(job, ok, modal=False, on_error=failed, on_finished=finished)
        except (OSError, RuntimeError):
            failed("Could not start the repository refresh.")
            finished()

    def _prepare_repo_load(self, key):
        same_view = getattr(self, "_repos_data_key", key) == key
        if not (same_view and self.repos and self.repo_table.rowCount()):
            cached = storage.get_cache(key, _DISCOVERY_CACHE_AGE)
            if cached:
                self.repos = cached
            elif not same_view:
                self.repos = []
            self._render_trending()
        self._repos_data_key = key
        self.trend_state.setProperty("error", False)
        self.trend_state.style().unpolish(self.trend_state)
        self.trend_state.style().polish(self.trend_state)
        self.trend_state.setText("Showing loaded repositories — refreshing.")
        self.trend_state.setVisible(bool(self.repos))
        self._set_page_loading("trend", not self.repos)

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
        if q == self.trend_query and not self.trend_state.property("error"):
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
        """Keep results from this query when a refresh cannot reach GitHub."""
        self.trend_state.setText(f"Could not refresh GitHub: {e}"
                                 + (" Showing previously loaded repositories." if self.repos else ""))
        self.trend_state.setProperty("error", True)
        self.trend_state.style().unpolish(self.trend_state)
        self.trend_state.style().polish(self.trend_state)
        self.trend_state.show()
        self._trending_loaded = False
        self.statusBar().showMessage(f"Error: {e}", 10000)

    def _load_repo_search(self, force: bool):
        q = self.trend_query
        lang = "" if self.cbo_lang.currentText() == "All languages" else self.cbo_lang.currentText()
        key = f"reposearch_v1_{q.lower()}_{lang or 'all'}"
        token = storage.get_github_token()
        request = self._repo_load_token = object()

        def current():
            cur = "" if self.cbo_lang.currentText() == "All languages" else self.cbo_lang.currentText()
            return request is self._repo_load_token and (q, lang) == (self.trend_query, cur)

        def job():
            data = services.search_repos(q, lang, 25, token)
            storage.set_cache(key, data)
            return q, lang, data

        def ok(res):
            qq, l, data = res
            if not current():
                return
            self.repos = data
            self._render_trending()
            self._trending_loaded = True
            if data:
                self.statusBar().showMessage(f"Found {len(data)} repos for “{qq}”.", 4000)
            else:
                self.statusBar().showMessage(f"No repos match “{qq}”.", 6000)

        self._run_repo_load(key, request, current, job, ok)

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
        self.btn_repo_open.setEnabled(bool(item and web_link(item.get("url"))))
        for button in (self.btn_repo_save, self.btn_repo_abstract, self.btn_repo_ideas):
            button.setEnabled(bool(item))
        self.btn_repo_save.setText("Saved repo" if self._is_bookmarked(item, "repo") else "Save repo")

    def _open_repo(self):
        url = web_link((self._focused_repo or {}).get("url"))
        if url:
            QDesktopServices.openUrl(QUrl(url))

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
            "Semantic Scholar — relevance, then citations": "semantic",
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
        self.paper_state = text_label("", "discoveryState")
        self.paper_state.hide()
        v.addWidget(self.paper_state)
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
        self._papers_loading_view = LoadingSurface(self.papers_scroll, "papers", "Loading papers…")
        results.addWidget(self._papers_loading_view, 1)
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
        same_view = getattr(self, "_papers_data_key", key) == key
        if not (same_view and self.papers and self._paper_rows):
            cached = storage.get_cache(key, _DISCOVERY_CACHE_AGE)
            if cached:
                self.papers = cached
            elif not same_view:
                self.papers = []
            self._render_papers()
        self._papers_data_key = key
        request = self._paper_load_token = object()
        self.paper_state.setText("Showing loaded papers — refreshing.")
        self.paper_state.setVisible(bool(self.papers))
        self._set_page_loading("papers", not self.papers)
        # clear feedback: button locks + "Loading…" label during the network call (arXiv can take 5-15s)
        self.statusBar().showMessage("Loading papers…")
        if not self.papers:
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
            self._set_page_loading("papers", False)

        def ok(data):
            if request is not self._paper_load_token:
                return
            done()
            cur = (self._paper_sources.get(self.cbo_psource.currentText(), ""),
                   self.txt_pquery.text().strip(),
                   self.cbo_pyear.currentText())
            if cur != (src, query, year):  # user changed the filters → discard this result
                self.statusBar().showMessage("Discarded result (search filters changed).", 4000)
                self.paper_state.hide()
                self.lbl_papers_info.setText("Filters changed — press Load papers.")
                return
            self.papers = data
            self._render_papers()
            self.paper_state.hide()
            self._papers_loaded = True
            if data:
                self.statusBar().showMessage(f"Loaded {len(data)} papers.", 4000)
            else:
                self.lbl_papers_info.setText("0 papers — try another topic or clear the year filter")
                self.statusBar().showMessage("No papers for this topic.", 6000)

        def failed(error):
            if request is not self._paper_load_token:
                return
            done()
            cur = (self._paper_sources.get(self.cbo_psource.currentText(), ""),
                   self.txt_pquery.text().strip(), self.cbo_pyear.currentText())
            if cur == (src, query, year):
                self._papers_failed(services.feed_error_message(error))
            else:
                self.paper_state.hide()
                self.lbl_papers_info.setText("Filters changed — press Load papers.")

        def finished():
            if request is self._paper_load_token and not self.b_load.isEnabled():
                done()
                self.paper_state.hide()
                self._render_papers(reset_scroll=False)

        try:
            self._run(job, ok, modal=False, on_error=failed, on_finished=finished)
        except (OSError, RuntimeError):
            failed("Could not start the paper refresh.")
            finished()

    def _papers_failed(self, e: str):
        self.b_load.setEnabled(True)
        self.b_load.setText("Load papers")
        if not self.papers:
            self.lbl_papers_info.setText("Failed to load papers")
        else:
            selected = sum(item["id"] in self.sel_papers for item in self.papers)
            self.lbl_papers_info.setText(f"{len(self.papers)} papers · {selected} selected")
        self.paper_state.setText(f"Could not refresh papers: {e}"
                                 + (" Showing previously loaded papers." if self.papers else ""))
        self.paper_state.show()
        self._papers_loaded = False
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
            if web_link(p.get("pdf_url")):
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
        self.paper_inspector.show_item(item, bookmarked=self._is_bookmarked(item, "paper"),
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
        head.setSpacing(6)
        self.study_path = QLabel()
        self.study_path.setObjectName("workspacePath")
        self.study_path.setTextFormat(Qt.PlainText)
        self.study_path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.rail_switch = QPushButton("Project view")
        self.rail_switch.clicked.connect(self._toggle_workspace)
        self.rail_switch.hide()
        head.addWidget(self.rail_switch)
        head.addWidget(self.study_path, 1)
        from .study_ui import STAGES
        self.project_jump = QPushButton("Project")
        self.project_jump.setAccessibleName("Navigate project steps")
        self.project_jump.setIcon(icon("folder-open"))
        self.project_jump.setMinimumHeight(34)
        jump = QMenu(self.project_jump)
        jump.setObjectName("labsMenu")
        for i, title in enumerate(("Overview", *STAGES), -1):
            action = jump.addAction(title.replace("&", "&&"))
            action.triggered.connect(lambda _=False, stage=i: self.study.go(stage))
        self.project_jump.setMenu(jump)
        self.project_jump.hide()
        head.addWidget(self.project_jump)
        self.btn_labs_setup = QPushButton("Configure AI run")
        self.btn_labs_setup.clicked.connect(lambda: self._show_labs_tool(self.labs_setup_scroll))
        self.btn_labs_saved_runs = QPushButton("Resume in Saved runs")
        self.btn_labs_saved_runs.clicked.connect(lambda: self._open_labs_destination("runs"))
        self.btn_labs_saved_runs.hide()
        self.btn_labs_progress = QPushButton("View progress")
        self.btn_labs_progress.clicked.connect(lambda: self._show_labs_result(0))
        self.btn_labs_review = QPushButton("Run report")
        self.btn_labs_review.clicked.connect(self._show_labs_review)
        for action in (self.btn_labs_setup, self.btn_labs_saved_runs, self.btn_labs_progress, self.btn_labs_review):
            action.setMinimumHeight(34)
            action.setObjectName("guideLink")
            head.addWidget(action)
        self.btn_crew_run = QPushButton("Start research")
        self.btn_crew_run.setObjectName("primary")
        self.btn_crew_run.setMinimumHeight(34)
        self.btn_crew_run.clicked.connect(self._on_crew_start)
        head.addWidget(self.btn_crew_run)
        self.btn_crew_stop = QPushButton("Stop")
        self.btn_crew_stop.setObjectName("danger")
        self.btn_crew_stop.setMinimumHeight(34)
        self.btn_crew_stop.setEnabled(False)
        self.btn_crew_stop.hide()
        self.btn_crew_stop.clicked.connect(self._on_crew_stop)
        head.addWidget(self.btn_crew_stop)
        self.btn_labs_more = QPushButton("Advanced tools")
        self.btn_labs_more.setMinimumHeight(34)
        from PySide6.QtGui import QShortcut, QKeySequence
        self._guide_shortcut = QShortcut(QKeySequence("F1"), self)
        self._guide_shortcut.activated.connect(self._show_labs_guide)
        self.btn_labs_more.setIcon(icon("settings-2"))
        self.labs_more_menu = QMenu(self.btn_labs_more)
        self.labs_more_menu.setObjectName("labsMenu")
        self.btn_labs_more.setMenu(self.labs_more_menu)
        self.labs_more_actions = {}
        head.addWidget(self.btn_labs_more)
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
        self._render_workspace_label()

        # The work area's outer stack owns the only visible surface.
        self.labs_work_area = QStackedWidget()
        self.labs_work_area.setObjectName("labsWorkArea")
        self.labs_work_area.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.labs_tools_host = QWidget()
        self.labs_tools_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        tool_layout = QVBoxLayout(self.labs_tools_host)
        tool_layout.setContentsMargins(0, 0, 0, 0)
        tool_layout.setSpacing(6)
        self.lbl_labs_tool_page = QLabel("")
        self.lbl_labs_tool_page.setObjectName("sectionhead")
        self.lbl_labs_tool_page.hide()
        tool_layout.addWidget(self.lbl_labs_tool_page)
        self.labs_tools = QTabWidget()
        self.labs_tools.setDocumentMode(True)
        self.labs_tools.tabBar().hide()
        self.labs_tools.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        tool_layout.addWidget(self.labs_tools, 1)
        self.labs_work_area.addWidget(self.labs_tools_host)
        results = QWidget()
        self.labs_results_panel = results
        results.setMinimumWidth(0)
        results.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        result_layout = QVBoxLayout(results)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_layout.setSpacing(6)
        self.labs_work_area.addWidget(results)

        # ===================== RUN SETUP CARD =====================
        from .labs_ui import LabsSetup
        self.txt_question = ResearchQuestionInput()
        self.txt_question.sendRequested.connect(self._on_crew_start)
        setup = self.labs_setup = LabsSetup(self.txt_question)
        sv = setup.layout()
        setup.guide.clicked.connect(self._show_labs_guide)
        def _open_setup_plan():
            panel = self.workspace_panel.research_panel
            if self.study.linked:
                self.study.go(1)
            elif panel.project and panel.base == self.workspace_panel.base:
                panel.use_project.setChecked(True)
                self.study.go(1)
            else:
                self.study.new(2 if setup.choices.checkedId() == 1 else 0, copy_question=True)

        setup.plan.clicked.connect(_open_setup_plan)
        setup.choose_model.clicked.connect(self._show_model_pool_settings)
        setup.review_existing.clicked.connect(lambda: self._open_labs_studio_tab(0))
        setup.projects.clicked.connect(lambda: self._open_labs_destination("projects"))
        setup.saved_runs.clicked.connect(lambda: self._open_labs_destination("runs"))
        setup.open_history.clicked.connect(lambda: self._open_labs_studio_tab(1))
        setup.attachRequested.connect(self._labs_attach_files)
        setup.materialsRequested.connect(self._labs_open_materials)
        setup.removeRequested.connect(self._labs_remove_input)
        setup.retentionRequested.connect(self._labs_open_retention)
        setup.start_run.clicked.connect(self._on_crew_start)

        # context notice from the chat page (hidden when there is none)
        ctx_row = QHBoxLayout()
        ctx_row.setSpacing(6)
        self.lbl_crew_ctx = QLabel("")
        self.lbl_crew_ctx.setTextFormat(Qt.PlainText)
        self.lbl_crew_ctx.setObjectName("selhint")
        self.lbl_crew_ctx.setWordWrap(True)
        ctx_row.addWidget(self.lbl_crew_ctx, 1)
        self.btn_crew_ctx_preview = QPushButton("Preview")
        self.btn_crew_ctx_preview.clicked.connect(self._preview_crew_context)
        ctx_row.addWidget(self.btn_crew_ctx_preview)
        self.btn_crew_ctx_clear = QPushButton("✕")
        self.btn_crew_ctx_clear.setObjectName("chipx")
        self.btn_crew_ctx_clear.setFixedSize(18, 18)
        self.btn_crew_ctx_clear.setToolTip("Remove the chat context")
        self.btn_crew_ctx_clear.setAccessibleName("Remove attached chat and selected items")
        self.btn_crew_ctx_clear.clicked.connect(self._clear_crew_context)
        ctx_row.addWidget(self.btn_crew_ctx_clear, 0, Qt.AlignTop)
        self.crew_ctx_row = QWidget()
        self.crew_ctx_row.setLayout(ctx_row)
        self.crew_ctx_row.setVisible(False)
        sv.insertWidget(sv.indexOf(self.txt_question) + 1, self.crew_ctx_row)
        self._crew_pending_ctx = ""
        self._crew_pending_seeds: list = []

        # Sandbox details live with the experiment tools, outside ordinary Setup.
        self.lbl_sandbox = QLabel("Experiments run in a sandbox only after you approve them.")
        self.lbl_sandbox.setObjectName("hint")
        self.lbl_sandbox.setWordWrap(True)
        self.lbl_sandbox.setVisible(False)
        self.labs_setup_scroll = setup_scroll = QScrollArea()
        configure_labs_tool_scroll(setup_scroll, setup, "Setup form")
        self.labs_tools.addTab(setup_scroll, "Setup")
        from .workspace_ui import WorkspacePanel
        self.workspace_panel = WorkspacePanel()
        self.workspace_panel.layout().insertWidget(0, ws_bar)
        self.labs_tools.addTab(self.workspace_panel, "Workspace files")
        self.labs_tools.addTab(self.workspace_panel.research_panel, "Research materials")
        from .research_authoring_ui import ConferenceAuthoringPanel,AuthoringController
        self.authoring_panel=ConferenceAuthoringPanel(lambda:self._authoring.plot(),lambda:self._authoring.compile())
        self._authoring=AuthoringController(self,self.authoring_panel)
        self.workspace_panel.research_panel.confirm_send_preview = self._confirm_send_preview
        self.workspace_panel.research_panel.projectChanged.connect(
            lambda record:self.authoring_panel.venue.setCurrentText(record.get('venue_profile','generic')))
        from .orchestra_ui import OrchestraControls,OrchestraController
        self.orchestra_panel=OrchestraControls();self._orchestra=OrchestraController(self,self.orchestra_panel)
        self.btn_run_optional_engine = self.orchestra_panel.run
        self.btn_run_optional_engine.clicked.connect(self._labs_run_optional_engine)
        from .research_quality_ui import ResearchQualityController, ResearchQualityPanel

        self.quality_panel = ResearchQualityPanel()
        self._quality = ResearchQualityController(
            self, self.quality_panel, benchmark_tools=self.benchmark_tools
        )

        runs = QWidget()
        runs_layout = QVBoxLayout(runs)
        runs_layout.setAlignment(Qt.AlignTop)
        runs_layout.addWidget(QLabel("Saved runs"))
        self.txt_labs_runs_search = QLineEdit()
        self.txt_labs_runs_search.setPlaceholderText("Search question or run name…")
        self.txt_labs_runs_search.setAccessibleName("Search saved runs")
        self.txt_labs_runs_search.setClearButtonEnabled(True)
        self.txt_labs_runs_search.setMinimumWidth(0)
        self.txt_labs_runs_search.textChanged.connect(self._labs_runs_filter_edited)
        runs_layout.addWidget(self.txt_labs_runs_search)
        run_filters = QHBoxLayout()
        self.cbo_labs_runs_project = QComboBox()
        self.cbo_labs_runs_project.setAccessibleName("Filter runs by project")
        self.cbo_labs_runs_project.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.cbo_labs_runs_project.setMinimumWidth(0)
        self.cbo_labs_runs_project.currentIndexChanged.connect(self._labs_runs_filter_edited)
        run_filters.addWidget(self.cbo_labs_runs_project, 1)
        self.cbo_labs_runs_status = QComboBox()
        self.cbo_labs_runs_status.setAccessibleName("Filter runs by status")
        self.cbo_labs_runs_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.cbo_labs_runs_status.setMinimumWidth(0)
        self.cbo_labs_runs_status.currentIndexChanged.connect(self._labs_runs_filter_edited)
        run_filters.addWidget(self.cbo_labs_runs_status, 1)
        runs_layout.addLayout(run_filters)
        self.cbo_labs_runs = QComboBox()
        self.cbo_labs_runs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.cbo_labs_runs.setMinimumWidth(0)
        self.cbo_labs_runs.currentIndexChanged.connect(self._labs_run_selected)
        runs_layout.addWidget(self.cbo_labs_runs)
        run_pages = QHBoxLayout()
        self.btn_labs_runs_prev = QPushButton("Previous")
        self.btn_labs_runs_prev.clicked.connect(lambda: self._labs_runs_step_page(-1))
        run_pages.addWidget(self.btn_labs_runs_prev)
        self.lbl_labs_runs_page = QLabel("Page 1 of 1")
        self.lbl_labs_runs_page.setObjectName("hint")
        self.lbl_labs_runs_page.setAlignment(Qt.AlignCenter)
        self.lbl_labs_runs_page.setTextFormat(Qt.PlainText)
        run_pages.addWidget(self.lbl_labs_runs_page, 1)
        self.btn_labs_runs_next = QPushButton("Next")
        self.btn_labs_runs_next.clicked.connect(lambda: self._labs_runs_step_page(1))
        run_pages.addWidget(self.btn_labs_runs_next)
        runs_layout.addLayout(run_pages)
        run_actions = QHBoxLayout()
        self.btn_labs_open_run = QPushButton("Open")
        self.btn_labs_open_run.clicked.connect(self._open_labs_run)
        run_actions.addWidget(self.btn_labs_open_run)
        self.btn_labs_resume = QPushButton("Resume")
        self.btn_labs_resume.setObjectName("primary")
        self.btn_labs_resume.clicked.connect(self._resume_labs_run)
        run_actions.addWidget(self.btn_labs_resume)
        self.btn_labs_rerun = QPushButton("Preview rerun")
        self.btn_labs_rerun.setToolTip("Check the steps, permissions and remaining budget. Nothing is sent.")
        self.btn_labs_rerun.clicked.connect(self._preview_selected_rerun)
        run_actions.addWidget(self.btn_labs_rerun)
        self.btn_labs_restore = QPushButton("Restore as new run")
        self.btn_labs_restore.setObjectName("labsRestoreRun")
        self.btn_labs_restore.clicked.connect(self._restore_labs_run)
        run_actions.addWidget(self.btn_labs_restore)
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
            "Resume keeps the topic, settings, budget, and saved data. "
            "Review decisions still apply to the content you reviewed. "
            "Legacy experiment runs can be opened, but code requires a new reviewed job.")
        resume_note.setObjectName("hint")
        resume_note.setWordWrap(True)
        runs_layout.addWidget(resume_note)
        self.labs_tools.addTab(runs, "Runs")
        self.labs_runs_page = runs
        self.labs_model_roles_page = self._build_labs_model_roles_page()
        self.labs_utility_stack = QStackedWidget()
        self.labs_utility_stack.setMinimumSize(0, 0)
        self.labs_utility_stack.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        experiment_tools = QScrollArea()
        experiment_body = QWidget()
        experiment_layout = QVBoxLayout(experiment_body)
        experiment_intro = QLabel("Choose a reviewed local job. Neither option starts until you approve its exact snapshot.")
        experiment_intro.setObjectName("hint")
        experiment_intro.setWordWrap(True)
        experiment_layout.addWidget(experiment_intro)
        self.btn_start_experiment = QPushButton("Review and run a script...")
        self.btn_start_experiment.clicked.connect(self._labs_open_isolated_experiment)
        self.btn_regression_batch = QPushButton("Run fixed CSV regression batch...")
        self.btn_regression_batch.clicked.connect(self._labs_open_regression_batch)
        experiment_layout.addWidget(self.lbl_sandbox)
        self.lbl_sandbox.setVisible(True)
        self.btn_new_experiment = QPushButton("Create experiment notes (no code runs)")
        self.btn_new_experiment.clicked.connect(self._labs_new_experiment)
        action_row(experiment_layout, (self.btn_start_experiment, "Review script…"),
                   (self.btn_regression_batch, "Run CSV batch…"), (self.btn_new_experiment, "Create notes"))
        for button in (self.btn_new_experiment, self.btn_start_experiment, self.btn_regression_batch):
            button.setMinimumHeight(34)
        experiment_layout.addStretch(1)
        configure_labs_tool_scroll(experiment_tools, experiment_body, "Experiment controls")
        self.labs_utility_pages = {
            "experiments": (experiment_tools, "Experiments"),
            "authoring": (self.authoring_panel, "Export and formatting"),
            "roles": (self.labs_model_roles_page, "Models and roles"),
            "quality": (self.quality_panel, "Writing evaluation"),
        }
        if self.benchmark_tools is not None:
            self.pipeline_benchmark_panel = self.benchmark_tools.create_panel(self)
            self.pipeline_benchmark_scroll = QScrollArea()
            configure_labs_tool_scroll(self.pipeline_benchmark_scroll, self.pipeline_benchmark_panel, "Benchmark controls")
            self.labs_utility_pages["benchmark"] = (self.pipeline_benchmark_scroll, "Benchmark")
        self.labs_utility_pages["engine"] = (self.orchestra_panel, "Experimental engine")
        for panel, _ in self.labs_utility_pages.values():
            self.labs_utility_stack.addWidget(panel)
        self.labs_tools.addTab(self.labs_utility_stack, "Tools")

        self.labs_usage_page = QScrollArea()
        usage_body = QWidget()
        usage_layout = QVBoxLayout(usage_body)
        self.lbl_quota = QLabel("")
        self.lbl_quota.setObjectName("usageSummary")
        self.lbl_quota.setWordWrap(True)
        usage_layout.addWidget(self.lbl_quota)
        refresh_quota = QPushButton("Refresh OpenRouter quota")
        refresh_quota.setToolTip("Read the current request allowance. This does not run a model.")
        refresh_quota.clicked.connect(self._refresh_quota)
        usage_layout.addWidget(refresh_quota, 0, Qt.AlignLeft)
        self.hud = TokenHUD(parent=usage_body)
        usage_layout.addWidget(self.hud)
        usage_layout.addStretch(1)
        configure_labs_tool_scroll(self.labs_usage_page, usage_body, "Request usage")
        self.labs_tools.addTab(self.labs_usage_page, "Request usage")

        from .research_projects_ui import ResearchProjectsPanel
        self.labs_projects_panel = ResearchProjectsPanel(
            recipient_fn=self._labs_recipient,
            parent=self.labs_tools,
        )
        self.labs_projects_panel.reviewSourceRequested.connect(self._review_library_source)
        self.labs_projects_panel.openMaterialsRequested.connect(self._labs_open_project_in_materials)
        self.labs_projects_panel.openRunRequested.connect(self._labs_open_run_path)
        self.labs_projects_panel.resumeRunRequested.connect(self._labs_resume_run_path)
        self.labs_projects_panel.openSetupRequested.connect(lambda path: self.study_home.open_project(path))
        self.workspace_panel.baseChanged.connect(lambda base: self.labs_projects_panel.set_workspace(base))
        self.labs_tools.addTab(self.labs_projects_panel, "Projects")

        from .research_studio_ui import ResearchStudioPanel
        self.labs_studio_panel = ResearchStudioPanel(
            recipient_fn=self._labs_recipient,
            render_pdf=self._render_studio_pdf,
            parent=self.labs_tools,
        )
        self.workspace_panel.baseChanged.connect(lambda base: self.labs_studio_panel.set_workspace(base))
        self.labs_studio_panel.tasks.busyChanged.connect(self._set_workspace_busy)
        self.labs_studio_panel.rerunRequested.connect(self._confirm_selective_rerun)
        self.labs_tools.addTab(self.labs_studio_panel, "Research Studio")
        self.labs_studio_panel.tabs.currentChanged.connect(self._sync_studio_shortcuts)
        self.labs_studio_panel.w_ms_path.textChanged.connect(self._sync_studio_shortcuts)
        self.labs_studio_panel.rev_ms_path.textChanged.connect(self._sync_studio_shortcuts)
        from .study_ui import StudyDesk, StudyHome
        self.study = StudyDesk(self)
        self.labs_studio_panel.btn_find_papers.clicked.connect(self.study.open_paper_search)
        self.study_home = StudyHome(self)
        self.labs_tools.addTab(self.study_home, "Home")
        self.labs_tools.addTab(self.study, "Project overview")
        self.study.install_navigation(tool_layout)
        self.workspace_panel.research_panel.steps.currentChanged.connect(self._sync_studio_shortcuts)
        self.workspace_panel.research_panel.use_project.toggled.connect(self._sync_studio_shortcuts)
        self.workspace_panel.research_panel.projectChanged.connect(self.study.project_changed)
        self.workspace_panel.baseChanged.connect(self.study.project_changed)
        setup.workflowChanged.connect(self.study.project_changed)

        advanced = self.labs_more_menu
        for key, action, title in (("setup", self.btn_labs_setup, "Configure AI run"),
                                   ("progress", self.btn_labs_progress, "Run progress"),
                                   ("report", self.btn_labs_review, "Run report")):
            self.labs_more_actions[key] = advanced.addAction(title, action.click)
        advanced.addSeparator()
        symbols = {"authoring": "download", "roles": "settings-2", "quality": "check",
                   "benchmark": "leaderboard", "engine": "flask-conical"}
        for key, (_, label) in self.labs_utility_pages.items():
            if key != "experiments":
                action = advanced.addAction(icon(symbols[key]), label)
                action.triggered.connect(lambda _=False, k=key: self._show_labs_utility(k))
                self.labs_more_actions[key] = action
        usage = advanced.addAction(icon("chart-no-axes-combined"), "Request usage")
        usage.triggered.connect(lambda: self._show_labs_tool(self.labs_usage_page))
        self.labs_more_actions["usage"] = usage
        advanced.addSeparator()
        for key, label, symbol, tab in (("rerun", "Selective rerun", "play", 2),
                                        ("agent", "Agent pilot", "flask-conical", 3)):
            action = advanced.addAction(icon(symbol), label)
            action.triggered.connect(lambda _=False, i=tab: self._open_labs_studio_tab(i))
            self.labs_more_actions[key] = action
        self.labs_tools.currentChanged.connect(self._labs_tools_changed)

        # ---- HITL gate panel (hidden until a gate fires) ----
        self.gate_panel = QFrame()
        self.gate_panel.setObjectName("card")
        gv = QVBoxLayout(self.gate_panel)
        gv.setContentsMargins(12, 9, 12, 9)
        gv.setSpacing(6)
        gh = QHBoxLayout()
        self.lbl_gate_title = QLabel("Gate")
        self.lbl_gate_title.setTextFormat(Qt.PlainText)
        self.lbl_gate_title.setObjectName("crewhead")
        self.lbl_gate_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        gh.addWidget(self.lbl_gate_title, 1)
        self.btn_gate_ok = QPushButton("Approve && continue")
        self.btn_gate_ok.setObjectName("primary")
        self.btn_gate_ok.clicked.connect(lambda: self._gate_decide(True))
        gh.addWidget(self.btn_gate_ok)
        self.btn_gate_later = QPushButton("Review later")
        self.btn_gate_later.clicked.connect(self._on_crew_stop)
        gh.addWidget(self.btn_gate_later)
        self.btn_gate_stop = QPushButton("Reject and stop")
        self.btn_gate_stop.setObjectName("danger")
        self.btn_gate_stop.clicked.connect(lambda: self._gate_decide(False))
        gh.addWidget(self.btn_gate_stop)
        gv.addLayout(gh)
        self.btn_gate_experiment = QPushButton("Pause and create experiment notes...")
        self.btn_gate_experiment.clicked.connect(self._labs_new_experiment)
        self.btn_gate_experiment.setVisible(False)
        gv.addWidget(self.btn_gate_experiment)
        self.lbl_gate_body = QLabel("")
        self.lbl_gate_body.setObjectName("hint")
        self.lbl_gate_body.setTextFormat(Qt.PlainText)
        self.lbl_gate_body.setWordWrap(True)
        self.lbl_gate_body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_gate_body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_gate_body.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        gate_scroll = self.labs_gate_scroll = QScrollArea()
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
        self.crew_tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.crew_tabs.setDocumentMode(True)
        self.crew_tabs.tabBar().hide()

        # tab 1 — progress: the timeline + a detail card per step
        tab_prog = QWidget()
        tv = QVBoxLayout(tab_prog)
        tv.setContentsMargins(2, 6, 2, 2)
        tv.setSpacing(6)
        from .labs_ui import AgentProgress
        self.agent_progress = AgentProgress()
        self.crew_timeline = QLabel("Start a task from Setup to see its progress here.")
        self.crew_timeline.setObjectName("crewtimeline")
        self.crew_timeline.setWordWrap(True)
        self.crew_timeline.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.crew_timeline.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_crew_run_status = QLabel("Ready — waiting for a research task.")
        self.lbl_crew_run_status.setObjectName("crewRunStatus")
        self.lbl_crew_run_status.setProperty("state", "idle")
        self.lbl_crew_run_status.setAccessibleName("Research task status")
        self.lbl_crew_run_status.setTextFormat(Qt.PlainText)
        self.lbl_crew_run_status.setWordWrap(True)
        self.lbl_crew_run_status.hide()
        self._crew_status_message = "Ready — waiting for a research task."
        self._crew_status_frame = 0
        self._crew_activity_timer = QTimer(self)
        self._crew_activity_timer.setInterval(130)
        self._crew_activity_timer.timeout.connect(self._tick_crew_run_status)
        v.addWidget(self.lbl_crew_run_status)
        from .labs_ui import DraftReader, SaveNotice

        self.save_notice = SaveNotice(self._run)
        self.save_notice.open_folder.clicked.connect(self._open_crew_dir)
        v.addWidget(self.save_notice)
        v.addWidget(self.labs_work_area, 1)
        progress_area = QScrollArea()
        progress_body = QWidget()
        progress_layout = QVBoxLayout(progress_body)
        progress_layout.setContentsMargins(12, 12, 12, 12)
        progress_layout.setSpacing(10)
        progress_layout.addWidget(self.agent_progress)
        progress_layout.addWidget(self.crew_timeline)
        self.btn_labs_step_details = QPushButton("Step details")
        self.btn_labs_step_details.setCheckable(True)
        self.btn_labs_step_details.setEnabled(False)
        progress_layout.addWidget(self.btn_labs_step_details, 0, Qt.AlignLeft)
        self.crew_detail_body = QWidget()
        self.crew_layout = QVBoxLayout(self.crew_detail_body)
        self.crew_layout.setContentsMargins(0, 0, 0, 0)
        self.crew_detail_body.hide()
        progress_layout.addWidget(self.crew_detail_body)
        progress_layout.addStretch(1)
        self.btn_labs_step_details.toggled.connect(self.crew_detail_body.setVisible)
        configure_labs_tool_scroll(progress_area, progress_body, "Run progress")
        tv.addWidget(progress_area, 1)
        self.crew_timeline_scroll = progress_area

        self.crew_tabs.addTab(tab_prog, "Progress")

        # tab 2 — report: renders 08_report.md right inside the app
        tab_rep = QWidget()
        rv = QVBoxLayout(tab_rep)
        rv.setContentsMargins(2, 6, 2, 2)
        from .labs_ui import StartPanel
        self.crew_rep_scroll = DraftReader()
        self.empty_report = StartPanel(
            "Choose a draft to review",
            "Open a saved run to read its report, or check a manuscript on this device with Reviewer.")
        self.btn_report_runs = self.empty_report.add_button(
            "Open saved runs", "folder-open", lambda: self._show_labs_tool(self.labs_runs_page))
        self.btn_report_local = self.empty_report.add_button(
            "Review local file", "check", lambda: self._open_labs_studio_tab(0))
        placeholder = QVBoxLayout(self.crew_rep_scroll.viewport())
        placeholder.setContentsMargins(0, 0, 0, 0)
        placeholder.addWidget(self.empty_report, 0, Qt.AlignTop)
        placeholder.addStretch()
        rv.addWidget(self.crew_rep_scroll, 1)
        self.crew_tabs.addTab(tab_rep, "Report")
        self.cbo_report_version = QComboBox()
        self.cbo_report_version.setAccessibleName("Report version")
        self.cbo_report_version.setToolTip("Preview and export use the same selected version.")
        self.cbo_report_version.addItem("Original draft", "original")
        self.cbo_report_version.currentIndexChanged.connect(self._select_labs_report_version)
        self.cbo_report_version.hide()
        self.lbl_report_version = QLabel("No report selected")
        self.lbl_report_version.setTextFormat(Qt.PlainText)
        self.lbl_report_version.setWordWrap(True)
        self.lbl_report_version.setObjectName("hint")
        version_row = QHBoxLayout()
        version_row.addWidget(self.lbl_report_version, 1)
        version_row.addWidget(self.cbo_report_version)
        self.btn_studio_report = QPushButton("Open in Reviewer")
        self.btn_studio_report.clicked.connect(self._review_selected_report)
        version_row.addWidget(self.btn_studio_report)
        self.btn_report_history = QPushButton("Draft history")
        self.btn_report_history.setToolTip("Open this report in Writing to view or export local edits.")
        self.btn_report_history.clicked.connect(lambda: self._review_selected_report(history=True))
        version_row.addWidget(self.btn_report_history)
        rv.insertLayout(0, version_row)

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
        self.crew_tabs.currentChanged.connect(self._labs_result_changed)
        result_layout.addWidget(self.crew_tabs, 1)
        artifact_head = QHBoxLayout()
        artifacts_title = QLabel("Run artifacts")
        artifacts_title.setObjectName("sectionhead")
        artifact_head.addWidget(artifacts_title, 1)
        b_open = QPushButton("Results folder")
        b_open.setObjectName("chipbtn")
        b_open.clicked.connect(self._open_crew_dir)
        artifact_head.addWidget(b_open)
        av.insertLayout(0, artifact_head)
        self.lbl_crew_artifact_status = QLabel("Artifacts are read only when you open them (up to 2 MiB per file).")
        self.lbl_crew_artifact_status.setObjectName("hint")
        self.lbl_crew_artifact_status.setWordWrap(True)
        self.lbl_crew_artifact_status.setTextFormat(Qt.PlainText)
        av.insertWidget(1, self.lbl_crew_artifact_status)

        # These secondary controls replace the current result surface on demand.
        draft_tools = QScrollArea()
        draft_body = QWidget()
        draft_layout = QVBoxLayout(draft_body)
        draft_layout.setAlignment(Qt.AlignTop)
        draft_title = QLabel("Draft checks and formats")
        draft_title.setObjectName("sectionhead")
        draft_layout.addWidget(draft_title)
        qc_row = QHBoxLayout()
        qc_row.setSpacing(8)
        self.btn_check_draft = QPushButton("Check draft locally")
        self.btn_check_draft.setToolTip("Check the selected draft without network or model requests.")
        self.btn_check_draft.clicked.connect(self._on_local_report_check)
        qc_row.addWidget(self.btn_check_draft)
        self.btn_polish = QPushButton("Polish original with AI...")
        self.btn_polish.setToolTip("With your confirmation, check references online and send original-draft excerpts to the configured model for editing in academic English.")
        self.btn_polish.clicked.connect(self._on_polish_start)
        qc_row.addWidget(self.btn_polish)
        self.spn_polish_rounds = QComboBox()
        self.spn_polish_rounds.addItems(["1", "2", "3", "4", "5"])
        self.spn_polish_rounds.setCurrentIndex(0)
        self.spn_polish_rounds.setFixedWidth(55)
        self.spn_polish_rounds.setToolTip("Max polish rounds (stop rules may end earlier)")
        self.spn_polish_rounds.setAccessibleName("Maximum AI polish rounds")
        rounds_label = QLabel("Rounds")
        rounds_label.setBuddy(self.spn_polish_rounds)
        qc_row.addWidget(rounds_label)
        qc_row.addWidget(self.spn_polish_rounds)
        self.cbo_latex_tpl = QComboBox()
        self.cbo_latex_tpl.addItem("LaTeX: plain", "plain")
        self.cbo_latex_tpl.addItem("NeurIPS (plain)", "neurips")
        self.cbo_latex_tpl.addItem("ICLR 2026", "iclr")
        self.cbo_latex_tpl.addItem("ICML (plain)", "icml")
        self.cbo_latex_tpl.addItem("CVPR 2027", "cvpr")
        self.cbo_latex_tpl.setAccessibleName("LaTeX template")
        self.cbo_latex_tpl.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.cbo_latex_tpl.setToolTip("Local LaTeX projects include references and figures. "
                                      "CVPR and ICLR include bundled styles. NeurIPS and ICML use plain "
                                      "article layout and require separate official styles.")
        self.lbl_qc = QLabel("")
        self.lbl_qc.setTextFormat(Qt.PlainText)
        self.lbl_qc.setObjectName("hint")
        self.lbl_qc.setWordWrap(True)
        export_row = QHBoxLayout()
        export_row.addWidget(self.cbo_latex_tpl)
        self.btn_bib = QPushButton("BibTeX")
        self.btn_bib.setObjectName("chipbtn")
        self.btn_bib.setEnabled(False)
        self.btn_bib.clicked.connect(lambda: self._export_draft_format("bib_path", "BibTeX"))
        export_row.addWidget(self.btn_bib)
        self.btn_ris = QPushButton("RIS")
        self.btn_ris.setObjectName("chipbtn")
        self.btn_ris.setEnabled(False)
        self.btn_ris.clicked.connect(lambda: self._export_draft_format("ris_path", "RIS"))
        export_row.addWidget(self.btn_ris)
        self.btn_tex = QPushButton("LaTeX")
        self.btn_tex.setObjectName("chipbtn")
        self.btn_tex.setEnabled(False)
        self.btn_tex.clicked.connect(lambda: self._export_draft_format("tex_path", "LaTeX"))
        self.cbo_latex_tpl.currentIndexChanged.connect(self._update_draft_formats)
        export_row.addWidget(self.btn_tex)
        self.chk_regenerate_formats = QCheckBox("Regenerate locally")
        self.chk_regenerate_formats.setToolTip(
            "Create new copies from this draft and its sources. Saved files stay unchanged. No AI requests.")
        self.chk_regenerate_formats.hide()
        self.chk_regenerate_formats.toggled.connect(self._update_draft_formats)
        export_row.addWidget(self.chk_regenerate_formats)
        qc_row.addStretch(1)
        draft_layout.addLayout(qc_row)
        draft_layout.addWidget(self.lbl_qc)
        export_row.addStretch(1)
        draft_layout.addLayout(export_row)
        configure_labs_tool_scroll(draft_tools, draft_body, "Draft checks and formats")
        self.crew_tabs.addTab(draft_tools, "Draft tools")
        self.lbl_crew_dir = QLabel("")
        self.lbl_crew_dir.setObjectName("hint")
        self.lbl_crew_dir.setTextFormat(Qt.PlainText)
        self.lbl_crew_dir.setWordWrap(True)
        self.lbl_crew_dir.setTextInteractionFlags(Qt.TextSelectableByMouse)
        av.insertWidget(1, self.lbl_crew_dir)

        report_actions = QHBoxLayout()
        self.btn_claim_evidence = QPushButton("Claim evidence")
        self.btn_claim_evidence.setEnabled(False)
        self.btn_claim_evidence.clicked.connect(self._show_claim_evidence)
        report_actions.addWidget(self.btn_claim_evidence)
        report_actions.addStretch(1)
        self.btn_crew_markdown = QPushButton("Export Report .md")
        self.btn_crew_markdown.setObjectName("chipbtn")
        self.btn_crew_markdown.clicked.connect(lambda: self._export_crew_report())
        report_actions.addWidget(self.btn_crew_markdown)
        self.btn_crew_pdf = QPushButton("Export PDF")
        self.btn_crew_pdf.setObjectName("primary")
        self.btn_crew_pdf.setToolTip("Save a PDF copy. This does not approve the report for publication.")
        self.btn_crew_pdf.clicked.connect(self._export_crew_pdf)
        report_actions.addWidget(self.btn_crew_pdf)
        self.btn_labs_report_actions = QPushButton("Report options")
        report_menu = QMenu(self.btn_labs_report_actions)
        self.labs_report_actions = {
            "draft_tools": report_menu.addAction("Draft checks and formats"),
            "artifacts": report_menu.addAction("Run artifacts"),
        }
        self.labs_report_actions["draft_tools"].triggered.connect(lambda: self._show_labs_result(3))
        self.labs_report_actions["artifacts"].triggered.connect(lambda: self._show_labs_result(2))
        self.btn_labs_report_actions.setMenu(report_menu)
        report_actions.addWidget(self.btn_labs_report_actions)
        rv.insertLayout(1, report_actions)

        self._crew_stop_flag = {"stop": False}
        self._crew_worker = None
        self._polish_worker = None
        self._polish_result = {}
        self._crew_run_dir = ""
        self._crew_report = ""
        self._crew_kind = storage.get_setting("crew_task_kind", "research")
        self._report_versions = {}
        self._draft_has_citations = {}
        self._report_version_key = "original"
        self._render_quota_bar()
        self._quota_last_attempt = None
        self._quota_attempt_day = None
        self._quota_sync_inflight = False
        self._quota_timer = QTimer(self)
        self._quota_timer.setInterval(1000)
        self._quota_timer.timeout.connect(self._tick_quota)
        # Preserve the file editor split; obsolete Labs split/focus settings
        # are intentionally neither loaded nor overwritten.
        file_splitter = self.workspace_panel.splitter
        file_sizes = storage.get_setting("labs_file_sizes", [300, 400])
        if self._valid_labs_sizes(file_sizes, file_splitter.count()):
            file_splitter.setSizes(file_sizes)
        file_splitter.splitterMoved.connect(
            lambda *_: self._save_labs_splitter(file_splitter, "labs_file_sizes"))
        self._labs_run_selected()
        from .labs_presenter import LabsPresenter
        self.labs_presenter = LabsPresenter(self)
        self._show_labs_tool(self.labs_setup_scroll)
        self._refresh_labs_sandbox()
        self._render_crew_report()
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
            "Choose preferred models for each research role from the enabled, compatible models in My pool. "
            "Scanning refreshes the public list only. Add and test models in Settings. "
            "Role changes apply on your next run.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addWidget(note)

        self.chk_labs_model_scan = QCheckBox("Automatically refresh the public catalog")
        self.chk_labs_model_scan.setMinimumHeight(34)
        self.chk_labs_model_scan.setChecked(bool(storage.get_setting("models_auto_refresh", True)))
        self.chk_labs_model_scan.toggled.connect(self._set_auto_model_scan)
        layout.addWidget(self.chk_labs_model_scan)
        interval_row = QHBoxLayout()
        interval_row.addWidget(QLabel("Scan interval"))
        self.cbo_labs_model_scan_hours = QComboBox()
        self.cbo_labs_model_scan_hours.setMinimumHeight(34)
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
        self.btn_labs_model_scan = QPushButton("Refresh free catalog")
        self.btn_labs_model_scan.setObjectName("chipbtn")
        self.btn_labs_model_scan.setMinimumHeight(34)
        self.btn_labs_model_scan.clicked.connect(self._on_labs_model_scan)
        scan_row.addWidget(self.btn_labs_model_scan)
        self.lbl_labs_model_catalog = QLabel("")
        self.lbl_labs_model_catalog.setObjectName("hint")
        self.lbl_labs_model_catalog.setWordWrap(True)
        scan_row.addWidget(self.lbl_labs_model_catalog, 1)
        layout.addLayout(scan_row)
        pool_link = QPushButton("Manage my pool in Settings")
        pool_link.setMinimumHeight(34)
        pool_link.clicked.connect(self._show_model_pool_settings)
        layout.addWidget(pool_link, 0, Qt.AlignLeft)
        log_button = QPushButton("View model test log")
        log_button.setObjectName("chipbtn")
        log_button.setMinimumHeight(34)
        log_button.clicked.connect(self._show_model_test_log)
        layout.addWidget(log_button, 0, Qt.AlignLeft)

        self.labs_model_roles_content = QWidget()
        self.labs_model_roles_layout = QGridLayout(self.labs_model_roles_content)
        self.labs_model_roles_layout.setContentsMargins(4, 6, 4, 6)
        self.labs_model_roles_layout.setHorizontalSpacing(12)
        self.labs_model_roles_layout.setVerticalSpacing(8)
        layout.addWidget(self.labs_model_roles_content)
        layout.addStretch(1)
        self.labs_model_roles_scroll = QScrollArea()
        configure_labs_tool_scroll(self.labs_model_roles_scroll, page, "Models and role assignments")
        self.labs_model_role_combos = {}
        self._refresh_labs_model_role_options()
        return self.labs_model_roles_scroll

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
        eligible = sorted((info for info in catalog.values()
                           if info.chat_eligible and self._runnable_openrouter_model(info.id)),
                          key=lambda info: (info.name.casefold(), info.id))
        eligible_ids = {info.id for info in eligible}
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
            combo.setMinimumHeight(34)
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            defaults = [mid for mid in _B.ROLE_MODELS[role] if mid in eligible_ids]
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
                     if isinstance(checked, (float, int)) and checked > 0 else "scan to refresh listings")
            self.lbl_labs_model_catalog.setText(
                f"{len(eligible)} enabled compatible model(s) · {stamp}")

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
        elif not enabled:
            worker = getattr(self, "_model_scan_worker", None)
            if worker is not None and getattr(worker, "_automatic_scan", False):
                worker.requestInterruption()

    # ---------- quota ----------
    def _render_quota_bar(self):
        s = budget.BUDGET.snapshot()
        source = s.get("quota_source")
        if source == "unavailable":
            self.lbl_quota.setText("Quota unavailable")
            self.lbl_quota.setToolTip("Quota refresh applies only to the current OpenRouter account.")
            self.lbl_quota.setStyleSheet("")
            return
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
        if source == "local-only":
            self.lbl_quota.setText("Local estimate: " + self.lbl_quota.text())
            detail.insert(0, "Local estimate only; not verified by OpenRouter.")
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
        if self._offline_check:
            return
        scope = storage.openrouter_quota_scope()
        if scope is None:
            return
        day = budget.utc_date()
        now = time.monotonic()
        if (not self._quota_sync_inflight and
                (getattr(self, "_quota_attempt_scope", scope) != scope
                 or self._quota_attempt_day != day or self._quota_last_attempt is None
                 or now - self._quota_last_attempt >= 300)):
            self._refresh_quota(automatic=True)

    def _refresh_quota(self, _checked=False, *, automatic=False):
        if self._quota_sync_inflight:
            return
        scope = storage.openrouter_quota_scope()
        if scope is None:
            if not automatic:
                self.statusBar().showMessage("Quota refresh is available only for OpenRouter.", 5000)
            return
        self._quota_sync_inflight = True
        self._quota_last_attempt = time.monotonic()
        self._quota_attempt_day = budget.utc_date()
        self._quota_attempt_scope = scope
        if not automatic:
            self.statusBar().showMessage("Reading OpenRouter quota.")
        worker = Worker(budget.BUDGET.refresh_quota)

        def ok(_snap):
            if storage.openrouter_quota_scope() != scope:
                return
            self._render_quota_bar()
            if not automatic:
                self.statusBar().showMessage("Quota updated.", 4000)

        def failed(error):
            if not automatic and storage.openrouter_quota_scope() == scope:
                self.statusBar().showMessage(f"Could not read quota: {error}", 6000)

        def cleanup():
            self._quota_sync_inflight = False
            if worker in self._workers:
                self._workers.remove(worker)
            self._render_quota_bar()

        worker.done.connect(ok)
        worker.failed.connect(failed)
        worker.finished.connect(cleanup)
        self._workers.append(worker)
        worker.start()
        self._render_quota_bar()

    @staticmethod
    def _valid_labs_sizes(sizes, count):
        return (isinstance(sizes, list) and len(sizes) == count
                and all(type(n) is int and 0 < n < 100000 for n in sizes))

    def _sync_setup_model_hint(self):
        if hasattr(self, "labs_setup") and hasattr(self, "model_pool_panel"):
            self.labs_setup.model_hint.setVisible(self._openrouter_pool_empty())

    def _show_labs_guide(self):
        from .labs_ui import LabsGuide
        if not hasattr(self, "labs_guide"):
            self.labs_guide = LabsGuide(self)
            self.labs_guide.navigate.connect(self._guide_destination)
        page = self.labs_tools.currentWidget()
        key = "setup"
        if page is self.study_home:
            key = "home"
        elif page is self.study:
            key = {1: "plan", 2: "experiment", 3: "analysis"}.get(page.stage, "home")
        if self.labs_work_area.currentWidget() is self.labs_results_panel or page is self.labs_runs_page:
            key = "runs"
        elif page is self.labs_studio_panel:
            key = ("reviewer", "writer", "rerun", "agent")[page.tabs.currentIndex()]
        elif (page in (self.workspace_panel.research_panel, self.labs_projects_panel)
              or (page is self.labs_setup_scroll and self.labs_setup.choices.checkedId() == 1)):
            key = "materials"
        self.labs_guide.show_topic(key)

    def _guide_destination(self, key):
        self._set_page("crew")
        if key == "home":
            self._show_home()
        elif key in ("plan", "experiment", "analysis"):
            self.study.go({"plan": 1, "experiment": 2, "analysis": 3}[key])
        elif key in ("setup", "materials"):
            self._show_labs_tool(self.labs_setup_scroll)
            choice = self.labs_setup.choices.button(int(key == "materials"))
            if not choice.isChecked():
                choice.click()
            self.txt_question.setFocus()
            self.labs_setup_scroll.verticalScrollBar().setValue(0)
        elif key in ("reviewer", "writer"):
            self.study.go(4 if key == "writer" else 5)
        elif key in ("agent", "rerun"):
            studio = self.labs_studio_panel
            if (key == "agent" and self.study.linked and not studio._agent_plan
                    and not studio.a_sources.text().strip() and not self._workspace_busy()):
                self.study.open_project_pilot()
            else:
                self._open_labs_studio_tab(3 if key == "agent" else 2)
        elif key == "runs":
            self._show_labs_tool(self.labs_runs_page)

    def _show_labs_tool(self, page):
        if self.labs_tools.indexOf(page) >= 0:
            if self.labs_tools.currentWidget() is page:
                self._labs_tools_changed(self.labs_tools.currentIndex())
            else:
                self.labs_tools.setCurrentWidget(page)

    def _labs_tools_changed(self, index):
        page = self.labs_tools.widget(index)
        if page is not getattr(self, "labs_runs_page", None):
            self._cancel_run_catalog()
        if page is None:
            return
        if page is self.study_home:
            self.study_home.refresh()
        elif page is self.workspace_panel:
            self.workspace_panel.reload()
        elif page is self.labs_runs_page:
            self._refresh_labs_runs()
        elif page is getattr(self, "labs_projects_panel", None):
            self.labs_projects_panel.set_workspace(self.workspace_panel.base)
        elif page is getattr(self, "labs_studio_panel", None):
            self.labs_studio_panel.set_workspace(self.workspace_panel.base)
        elif page is self.labs_usage_page:
            self._render_quota_bar()
        if page is self.labs_utility_stack:
            current = self.labs_utility_stack.currentWidget()
            title = next((label for widget, label in self.labs_utility_pages.values()
                          if widget is current), "Tools")
        else:
            title = self.labs_tools.tabText(index)
        self.lbl_labs_tool_page.setText(title)
        self.lbl_labs_tool_page.hide()
        self.labs_work_area.setCurrentWidget(self.labs_tools_host)
        self._update_labs_navigation()

    def _show_labs_utility(self, key):
        page, _ = self.labs_utility_pages[key]
        if key == "roles":
            self._refresh_labs_model_role_options()
        self.labs_utility_stack.setCurrentWidget(page)
        self._show_labs_tool(self.labs_utility_stack)

    @staticmethod
    def _labs_recipient():
        if storage.get_api_provider() != "custom":
            return "openrouter"
        from .providers import profile_config
        return profile_config(storage._get_custom_api_profile_settings()).recipient

    def _review_library_source(self, path, digest):
        if self.workspace_panel.base != self.labs_projects_panel.base:
            return
        self._open_labs_studio_tab(0)
        self.labs_studio_panel.add_library_source(path, digest)

    @staticmethod
    def _render_studio_pdf(text, path):
        from .crew import CJK_RE, _has_vietnamese
        if _has_vietnamese(text) or CJK_RE.search(text):
            raise ValueError("Draft PDF requires English text. Use Markdown to preserve the original language.")
        # Never read provider credentials or translate a local manuscript.
        report_to_pdf(text, path, api_key="")

    def _review_selected_report(self, *, history=False):
        from .manuscript_reviewer import load_manuscript_and_sources
        base = self.workspace_panel.base
        if not base or not self._crew_run_dir:
            return
        name = "08_report_polished.md" if self._report_version_key == "revised" else "08_report.md"
        try:
            path = (Path(self._crew_run_dir) / name).relative_to(base).as_posix()
            text, _, _ = load_manuscript_and_sources(base, path)
            if text != self._crew_report:
                raise ValueError("The displayed report has changed.")
        except (OSError, ValueError):
            self.statusBar().showMessage("Reopen this report in its original workspace before reviewing it.", 8000)
            return
        studio = self.labs_studio_panel
        if history:
            self._show_labs_tool(studio)
            studio.open_report_history(path, text)
            return
        self._open_labs_studio_tab(0)
        if studio.rev_ms_path.text().strip() != path:
            studio.rev_sources_path.clear()
        studio.rev_ms_path.setText(path)
        studio.rev_version.setCurrentIndex(1)
        studio.rev_filter.setCurrentIndex(0)
        studio._run_local_review()

    def _show_labs_review(self):
        self._show_labs_result(self._labs_gate_result_index if not self.gate_panel.isHidden() else 1)

    def _show_labs_result(self, index):
        if self.crew_tabs.currentIndex() == index:
            self._labs_result_changed(index)
        else:
            self.crew_tabs.setCurrentIndex(index)

    def _labs_result_changed(self, _index):
        self._cancel_run_catalog()
        self.labs_work_area.setCurrentWidget(self.labs_results_panel)
        self._update_labs_navigation()

    def _update_labs_navigation(self):
        self._sync_studio_shortcuts()
        in_results = self.labs_work_area.currentWidget() is self.labs_results_panel
        current_tool = self.labs_tools.currentWidget()
        setup = not in_results and current_tool is self.labs_setup_scroll
        on_project_desk = not in_results and current_tool is self.study and self.study.linked
        on_materials_unlinked = (not in_results and current_tool is self.workspace_panel.research_panel
                                 and not self.study.linked)
        waiting = not self.gate_panel.isHidden()
        running = not self.btn_crew_stop.isHidden()
        stopped_or_resumable = (in_results and not running and not waiting and bool(self._crew_run_dir)
                                and (self.lbl_crew_run_status.property("state") == "warning"
                                     or any(r.state == "paused" for r in self.agent_progress.rows)))
        self.btn_labs_setup.setVisible((in_results or on_materials_unlinked) and not running and not waiting)
        if hasattr(self, "btn_labs_saved_runs"):
            self.btn_labs_saved_runs.setVisible(stopped_or_resumable)
        self.btn_labs_progress.setVisible((running or in_results) and not waiting
                                          and not (in_results and self.crew_tabs.currentIndex() == 0))
        self.btn_labs_review.setVisible(waiting or (bool(self._crew_report) and in_results
                                                    and self.crew_tabs.currentIndex() != 1))
        self.btn_labs_review.setText("Review required" if waiting else "Run report")
        self.btn_crew_run.setVisible((setup or on_project_desk) and self.btn_crew_stop.isHidden())
        if hasattr(self, "labs_setup") and hasattr(self.labs_setup, "start_run"):
            self.labs_setup.start_run.setText(self.btn_crew_run.text())
            self.labs_setup.start_run.setEnabled(self.btn_crew_run.isEnabled() and not running)
        # Finished/stopped results belong to the bound run, not Home or an
        # unrelated project. Keep live progress and review gates visible.
        state = self.lbl_crew_run_status.property("state")
        run_context = in_results or running or waiting or state == "running"
        self.lbl_crew_run_status.setVisible(run_context and state != "idle")
        if not run_context:
            notice = getattr(self, "_crew_completion_notice_text", "")
            if notice and self.statusBar().currentMessage() == notice:
                self.statusBar().clearMessage()

    def _clear_labs_step_details(self):
        self._clear_layout(self.crew_layout)
        self.btn_labs_step_details.setChecked(False)
        self.btn_labs_step_details.setEnabled(False)

    def _labs_show_experiments(self):
        self._show_labs_utility("experiments")

    def _labs_open_isolated_experiment(self):
        from .experiment_ui import ExperimentDialog
        self._labs_open_experiment_dialog(ExperimentDialog, "approved-jobs")

    def _labs_open_regression_batch(self):
        from .experiment_batch_ui import RegressionBatchDialog
        self._labs_open_experiment_dialog(RegressionBatchDialog, "approved-batches")

    def _labs_open_experiment_dialog(self, dialog_class, subfolder):
        from . import experiment_settings as S, workspace as WS
        if self._workspace_busy() or getattr(self, "_isolated_experiment_dialog", None) is not None:
            return
        try:
            S.require_enabled()
            base = WS.active_base()
            dialog = dialog_class(base / "experiments" / subfolder, self)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Isolated experiment unavailable", str(exc))
            return
        self._isolated_experiment_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._isolated_experiment_dialog = None
            dialog.deleteLater()

    def _labs_open_project_in_materials(self, relative_path: str, *, setup=False):
        panel = self.workspace_panel.research_panel
        try:
            if self._workspace_busy():
                raise ValueError("Wait for the current run to finish before changing projects.")
            if not relative_path:
                self._labs_open_materials()
                return
            panel.load_project(relative_path)
            self._show_labs_tool(self.labs_setup_scroll if setup and panel.project["mode"] != "new_experiment" else panel)
        except (ValueError, OSError) as exc:
            self.labs_projects_panel.lbl_notice.setText(str(exc))
            self.labs_projects_panel.lbl_notice.show()

    def _labs_open_run_path(self, run_dir: str):
        if not run_dir:
            return
        self._open_labs_run(run_dir=run_dir)

    def _labs_resume_run_path(self, run_dir: str):
        if not run_dir:
            return
        self._on_crew_start(resume_from=run_dir)

    def _labs_open_materials(self):
        from . import workspace as WS
        from uuid import uuid4
        panel = self.workspace_panel.research_panel
        try:
            base = WS.ensure_layout()
            if base != self.workspace_panel.base:
                self.workspace_panel.reload()
            self.labs_presenter.check_workspace(base)
            if not panel.project and not panel.project_id.text():
                identifier = "project-" + uuid4().hex[:12]
                panel.project_id.setText(identifier)
                panel.project_path.setText(f"research/{identifier}.json")
                panel.mode.setCurrentIndex(panel.mode.findData(self.labs_setup.workflow()))
                panel.question.setText(self.txt_question.toPlainText().strip())
            self._show_labs_tool(panel)
        except (ValueError, OSError) as exc:
            self.labs_setup.show_error(str(exc))

    def _labs_materials_blocker(self, exc):
        """Leave the blocking issue visible on the next actionable step."""
        panel = self.workspace_panel.research_panel
        message = str(exc).rstrip(". ")
        lower = message.lower()
        is_writing = self.labs_setup.workflow() == "paper_from_existing_results"
        action_verb = "writing" if is_writing else "research"
        cta_label = "Start writing" if is_writing else "Start research"
        tip = f"Check the saved project and try {cta_label} again."
        index = 0
        if not panel.relative:
            tip = ("Save a Write from results project, then add and validate its data."
                   if is_writing else "Save a project first, then add and validate its inputs.")
        elif "reviewer" in lower:
            index, tip = 3, "Enter your name in the Reviewer field on Sharing, then click Grant selected."
        elif "derived context" in lower:
            index, tip = 3, "Review the derived context option before granting access. You can keep analysis local."
        elif "share" in lower or "recipient" in lower or "consent" in lower:
            index, tip = 3, "Select the artifacts to authorize, enter your Reviewer name, and click Grant selected."
        elif "approval" in lower or "observation" in lower:
            index, tip = 2, "Review and approve the observations for this exact input snapshot."
        elif "validat" in lower or "material" in lower or "inventory" in lower:
            if panel.relative:
                index, tip = 1, "Check the files, then click Validate / freeze inputs."
            else:
                tip = ("Save a Write from results project, then add and validate its data."
                       if is_writing else "Save a project first, then add and validate its inputs.")
        self._labs_open_materials()
        panel.steps.setCurrentIndex(index)
        panel._set_feedback(f"Can't start {action_verb}: {message}. {tip}", "error")

    def _labs_attach_files(self):
        from .labs_ui import attach_text_files
        from . import workspace as WS
        if self._workspace_busy() or self.workspace_panel.research_panel.use_project.isChecked():
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose attachments", "",
                                               "Text and data (*.md *.txt *.csv *.tsv *.json *.jsonl *.log *.bib *.ris)")
        if not paths:
            return
        try:
            base = WS.ensure_layout()
            if self.workspace_panel.base != base:
                self.workspace_panel.reload()
                if self.workspace_panel.base != base:
                    return
            if self.labs_setup.workflow() == "paper_from_existing_results":
                self._labs_open_materials()
                panel = self.workspace_panel.research_panel
                if panel.mode.currentData() != "paper_from_existing_results":
                    raise ValueError("The current project has a different purpose. Create or open a write-from-results project.")
                from PySide6.QtWidgets import QTableWidgetItem
                staged = attach_text_files(paths, base, [])
                existing = {panel.materials.item(i, 2).text() for i in range(panel.materials.rowCount())
                            if panel.materials.item(i, 2)}
                for rel in staged:
                    if rel in existing:
                        continue
                    row = panel.materials.rowCount()
                    panel.materials.insertRow(row)
                    suffix = Path(rel).suffix.lower()
                    role = ("measurements" if suffix in (".csv", ".json", ".jsonl") else
                            "idea" if suffix == ".md" else "experiment_log")
                    values = ("input-" + Path(rel).name[:16], role, rel, "", "")
                    for column, value in enumerate(values):
                        panel.materials.setItem(row, column, QTableWidgetItem(value))
                panel.steps.setCurrentIndex(1)
                panel._set_feedback("Files added. Save the project, review the measurements, then approve their use.")
            else:
                selected = attach_text_files(paths, base, list(self.workspace_panel.inputs))
                self.workspace_panel.set_inputs(selected)
            self.labs_setup.show_error()
        except (ValueError, OSError, UnicodeError) as exc:
            self.labs_setup.show_error(str(exc))
            if self.labs_setup.workflow() == "paper_from_existing_results":
                self._labs_materials_blocker(exc)

    def _labs_remove_input(self, rel):
        if self.workspace_panel.allow_inputs and not self._workspace_busy():
            self.workspace_panel.set_inputs(p for p in self.workspace_panel.inputs if p != rel)

    def _labs_retention_mode(self, resume_from=None):
        from . import privacy_retention as PR
        if resume_from:
            return PR.retention_for(resume_from).mode
        mode = storage.get_setting("labs_retention_mode_v1", PR.DEFAULT_RETENTION_MODE)
        return mode if mode in PR.RETENTION_MODES else PR.DEFAULT_RETENTION_MODE

    def _labs_open_retention(self):
        from . import privacy_retention_ui as PRUI
        from . import workspace as WS
        PRUI.open_retention(self, run_dir=getattr(self, "_crew_run_dir", "") or None,
                            workspace_base=WS.active_base())

    def _labs_new_experiment(self):
        if self._workspace_busy():
            answer = QMessageBox.question(self, "Create a separate experiment",
                "Pause this run and save a separate notes project? No experiment code will execute.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes:
                return
            self._crew_stop_flag["stop"] = True
            worker = self._crew_worker
            if worker and worker.isRunning():
                worker.finished.connect(self._labs_new_experiment)
                return
        from uuid import uuid4
        from . import workspace as WS, research_project as RP
        try:
            base = WS.ensure_layout()
            identifier = "experiment-" + uuid4().hex[:12]
            project = {"schema": 1, "project_id": identifier, "mode": "new_experiment",
                       "question": getattr(self, "_crew_question", "") or self.txt_question.toPlainText().strip(),
                       "materials": []}
            RP.validate_project(project)
            rel = f"research/{identifier}.json"
            WS.atomic_write(WS._jail(rel, base=base), RP.canonical(project))
            panel = self.workspace_panel.research_panel
            panel.set_base(base)
            panel.load_project(rel)
            panel._set_feedback("Notes saved. Code has not run. Use Experiment > Experiment tools to review a script or fixed batch.")
            self._show_labs_tool(panel)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Experiments", str(exc))

    def _labs_start_experiment(self):
        panel = self.workspace_panel.research_panel
        project = panel.project or {}
        if project.get("mode") == "new_experiment":
            QMessageBox.information(
                self, "Saved experiment project",
                "This project is not sent to a model or executed automatically. Its question, methods and "
                "data remain in Materials. To run a separate script, choose Experiment > Experiment tools > "
                "Review and run a script, then explicitly select the script and data for that job.")
            return
        self._labs_open_isolated_experiment()

    def _labs_run_optional_engine(self):
        if self.orchestra_panel.engine.currentData() != "paper_orchestra_adapted":
            self.orchestra_panel.status.setText("Select PaperOrchestra to run the experimental engine. To start an AI run, use the start button.")
            return
        self._orchestra.start()

    def _save_labs_splitter(self, splitter, key):
        sizes = splitter.sizes()
        if self._valid_labs_sizes(sizes, splitter.count()):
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
        workflow = getattr(self, "workflow", None)
        if workflow and not workflow.can_close(self.close):
            event.ignore()
            self.statusBar().showMessage("Stopping Workflow and saving progress…")
            return
        if hasattr(self, "study") and not self.study.flush():
            if QMessageBox.question(self, "Unsaved research notes",
                    "The notebook could not be saved. Close and discard unsaved edits?",
                    QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Discard:
                event.ignore()
                return
        self._cancel_run_catalog()
        studio = getattr(self, "labs_studio_panel", None)
        if studio and studio.tasks.worker is not None:
            studio.tasks.cancel()
            if studio.tasks.worker.isRunning():
                studio.tasks.worker.finished.connect(self.close)
                event.ignore()
                self.statusBar().showMessage("Stopping Research Studio and saving receipts…")
                return
        search = getattr(getattr(self, "study", None), "search_dialog", None)
        if search is not None:
            search.reject()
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
        experiment = getattr(self, "_isolated_experiment_dialog", None)
        if experiment is not None and not experiment.can_close():
            event.ignore()
            self.statusBar().showMessage("Cancelling experiment and waiting for owned-container cleanup.")
            return
        authoring=getattr(self,'_authoring',None)
        if authoring is not None and not authoring.can_close():
            event.ignore()
            self.statusBar().showMessage('Cancelling isolated authoring work and waiting for cleanup…')
            return
        scan_worker = getattr(self, "_model_scan_worker", None)
        if scan_worker is not None:
            scan_worker.requestInterruption()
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

    _LABS_RUNS_PAGE_SIZE = 50

    def _ensure_labs_runs_state(self):
        if not hasattr(self, "_labs_runs_all"):
            self._labs_runs_all = []
        if not hasattr(self, "_labs_run_headers"):
            self._labs_run_headers = {}
        if not hasattr(self, "_labs_runs_page"):
            self._labs_runs_page = 1
        if not hasattr(self, "_labs_runs_filtered"):
            self._labs_runs_filtered = []
        if not hasattr(self, "_labs_runs_filter_updating"):
            self._labs_runs_filter_updating = False
        if not hasattr(self, "_crew_open_seq"):
            self._crew_open_seq = 0

    def _run_display_header(self, path, header):
        # A resumed worker can be waiting at its actual gate while the last
        # completed attempt's run.json still says Stopped. Only overlay the
        # exact active run with a visible, current gate; never rewrite receipts.
        if not isinstance(header, dict) or not header or header.get("problem"):
            return header
        worker = getattr(self, "_crew_worker", None)
        stage = getattr(self, "_labs_pending_gate", "")
        if (worker is not None and worker.isRunning() and stage
                and not getattr(self, "_crew_stop_flag", {}).get("stop")
                and not self.gate_panel.isHidden() and self._crew_run_dir
                and Path(path) == Path(self._crew_run_dir)):
            return {**header, "status": "awaiting_approval",
                    "execution_status": "awaiting_approval", "pending_gates": [stage]}
        return header

    def _catalog_row(self, path, header):
        from .run_presentation import status_label, pending_gate_label
        question = " ".join(str(header.get("search_question") or header.get("question") or "").split())
        display = self._run_display_header(path, header)
        status = status_label(display)
        gate = pending_gate_label(display)
        prefix = f"{status} · {gate}" if gate else status
        label = f"{prefix} · {question[:74]} | {path.name}" if question else f"{prefix} · {path.name}"
        return {"path": str(path), "name": path.name, "header": header, "label": label,
                "status": status, "question": question, "project_id": str(header.get("project_id") or "")}

    def _cancel_run_catalog(self):
        self._catalog_suspended = True
        self._catalog_loading = False
        cancel = getattr(self, "_catalog_cancel", None)
        if cancel is not None:
            cancel.set()
            self._catalog_cancel = None

    def _complete_run_catalog(self):
        from . import run_history
        if getattr(self, "_catalog_suspended", False) or getattr(self, "_catalog_cancel", None) is not None:
            return
        searching = bool(self.txt_labs_runs_search.text().strip())
        headers = self._labs_run_headers
        pending = {path: h for path, h in headers.items()
                   if h.get("deferred") or (searching and run_history.needs_question(h))}
        if not pending:
            return
        cancel = self._catalog_cancel = threading.Event()

        def loaded(results):
            if cancel.is_set() or self._labs_run_headers is not headers:
                return
            self._catalog_cancel = None
            for index, row in enumerate(self._labs_runs_all):
                path = row["path"]
                if path in results and headers.get(path) is pending[path]:
                    headers[path] = results[path]
                    self._labs_runs_all[index] = self._catalog_row(Path(path), results[path])
            self._populate_labs_runs_filters()
            self._apply_labs_runs_filter()

        def failed(reason):
            loaded({path: {"problem": f"Cannot load run metadata: {reason}"} for path in pending})

        self._run(run_history.complete_catalog, loaded, pending, cancel, modal=False, on_error=failed)

    def _refresh_labs_runs(self, *, select_run=None):
        """Load multi-page catalogs in the background, without caching stale headers."""
        from . import run_history, workspace as WS
        previous = str(select_run) if select_run else self.cbo_labs_runs.currentData()
        self._cancel_run_catalog()
        self._ensure_labs_runs_state()
        self._catalog_suspended = False
        # Legacy runs may have no attempt ID. Never apply an earlier detail
        # response to a refreshed catalog, even when the folder name matches.
        self._crew_open_seq += 1
        try:
            roots = (WS.active_base() / "runs", WS.legacy_runs_dir())
            paths = run_history.catalog_paths(roots, limit=self._LABS_RUNS_PAGE_SIZE)
        except (OSError, ValueError, RuntimeError) as e:
            self._catalog_error(str(e))
            return
        if paths is not None:
            headers = {str(path): self._labs_run_header(path) for path in paths}
            self._display_run_catalog(headers, previous, select_run)
            return

        self._catalog_loading = True
        cancel = self._catalog_cancel = threading.Event()
        self._labs_run_headers = {}
        self._labs_runs_all = []
        self._labs_runs_filtered = []
        self.cbo_labs_runs.clear()
        self.btn_labs_runs_prev.setEnabled(False)
        self.btn_labs_runs_next.setEnabled(False)
        self.lbl_labs_runs_page.setText("Loading saved runs…")
        self._labs_run_selected()

        def loaded(headers):
            if cancel.is_set() or self._catalog_cancel is not cancel:
                return
            self._catalog_cancel = None
            self._catalog_loading = False
            self._display_run_catalog(headers, previous, select_run)

        def failed(reason):
            if not cancel.is_set() and self._catalog_cancel is cancel:
                self._catalog_error(reason)

        self._run(run_history.load_catalog, loaded, roots, cancel, modal=False, on_error=failed)

    def _catalog_error(self, reason):
        self._catalog_cancel = None
        self._catalog_loading = False
        self._display_run_catalog({}, None, None)
        self.lbl_labs_run.setText("Could not list saved runs. Check the workspace and refresh.")
        self.statusBar().showMessage(f"Could not list runs: {reason}", 5000)

    def _display_run_catalog(self, headers, previous, select_run):
        self._labs_runs_all = [self._catalog_row(Path(path), header) for path, header in headers.items()]
        self._labs_run_headers = headers
        self._populate_labs_runs_filters()
        self._labs_runs_filter_updating = True
        try:
            if select_run and all(row["path"] != previous for row in self._filtered_labs_runs()):
                self.txt_labs_runs_search.clear()
                self.cbo_labs_runs_project.setCurrentIndex(0)
                self.cbo_labs_runs_status.setCurrentIndex(0)
            self._apply_labs_runs_filter(previous=previous)
        finally:
            self._labs_runs_filter_updating = False

    def _populate_labs_runs_filters(self):
        current_project = getattr(self, "_requested_study_filter", "") or self.cbo_labs_runs_project.currentData() or ""
        self._requested_study_filter = ""
        current_status = self.cbo_labs_runs_status.currentData() or ""
        projects = sorted({row["project_id"] for row in self._labs_runs_all if row["project_id"]})
        has_unlinked = any(not row["project_id"] for row in self._labs_runs_all)
        statuses = sorted({row["status"] for row in self._labs_runs_all})
        self.cbo_labs_runs_project.blockSignals(True)
        self.cbo_labs_runs_status.blockSignals(True)
        try:
            self.cbo_labs_runs_project.clear()
            self.cbo_labs_runs_project.addItem("All projects", "")
            for project_id in projects:
                self.cbo_labs_runs_project.addItem(project_id, f"project:{project_id}")
            if projects and has_unlinked:
                self.cbo_labs_runs_project.addItem("No linked project", "__none__")
            index = self.cbo_labs_runs_project.findData(current_project)
            self.cbo_labs_runs_project.setCurrentIndex(index if index >= 0 else 0)
            self.cbo_labs_runs_status.clear()
            self.cbo_labs_runs_status.addItem("All statuses", "")
            for status in statuses:
                self.cbo_labs_runs_status.addItem(status, status)
            index = self.cbo_labs_runs_status.findData(current_status)
            self.cbo_labs_runs_status.setCurrentIndex(index if index >= 0 else 0)
        finally:
            self.cbo_labs_runs_project.blockSignals(False)
            self.cbo_labs_runs_status.blockSignals(False)

    def _labs_runs_filter_edited(self, *_args):
        self._ensure_labs_runs_state()
        if self._labs_runs_filter_updating or getattr(self, "_catalog_loading", False):
            return
        self._apply_labs_runs_filter(reset_page=True)

    def _filtered_labs_runs(self):
        query = " ".join(self.txt_labs_runs_search.text().split()).casefold()
        project = self.cbo_labs_runs_project.currentData() or ""
        status = self.cbo_labs_runs_status.currentData() or ""
        result = []
        for row in self._labs_runs_all:
            if project == "__none__":
                if row["project_id"]:
                    continue
            elif project.startswith("project:"):
                if row["project_id"] != project.removeprefix("project:"):
                    continue
            if status and row["status"] != status:
                continue
            if query and query not in row["question"].casefold() and query not in row["name"].casefold():
                continue
            result.append(row)
        return result

    def _apply_labs_runs_filter(self, *, previous=None, reset_page=False):
        self._ensure_labs_runs_state()
        if previous is None:
            previous = self.cbo_labs_runs.currentData()
        rows = self._filtered_labs_runs()
        self._labs_runs_filtered = rows
        size = self._LABS_RUNS_PAGE_SIZE
        pages = max(1, (len(rows) + size - 1) // size)
        if reset_page:
            self._labs_runs_page = 1
        previous_index = next((i for i, row in enumerate(rows) if row["path"] == previous), None)
        if previous_index is not None:
            self._labs_runs_page = previous_index // size + 1
        self._labs_runs_page = max(1, min(self._labs_runs_page, pages))
        start = (self._labs_runs_page - 1) * size
        page_rows = rows[start:start + size]
        self.cbo_labs_runs.blockSignals(True)
        try:
            self.cbo_labs_runs.clear()
            for row in page_rows:
                self.cbo_labs_runs.addItem(row["label"], row["path"])
                self.cbo_labs_runs.setItemData(
                    self.cbo_labs_runs.count() - 1, row["path"], Qt.ToolTipRole)
            index = self.cbo_labs_runs.findData(previous)
            self.cbo_labs_runs.setCurrentIndex(index if index >= 0 else 0)
        finally:
            self.cbo_labs_runs.blockSignals(False)
        self.btn_labs_runs_prev.setEnabled(self._labs_runs_page > 1)
        self.btn_labs_runs_next.setEnabled(self._labs_runs_page < pages)
        suffix = "matching run" if len(rows) == 1 else "matching runs"
        self._complete_run_catalog()
        if getattr(self, "_catalog_cancel", None) is not None:
            suffix += " · Loading older runs…"
        self.lbl_labs_runs_page.setText(
            f"Page {self._labs_runs_page} of {pages} · {len(rows)} {suffix}")
        self._labs_run_selected()

    def _labs_runs_step_page(self, delta):
        self._ensure_labs_runs_state()
        pages = max(1, (len(self._labs_runs_filtered) + self._LABS_RUNS_PAGE_SIZE - 1) // self._LABS_RUNS_PAGE_SIZE)
        target = max(1, min(self._labs_runs_page + delta, pages))
        if target == self._labs_runs_page:
            return
        self._labs_runs_page = target
        self._apply_labs_runs_filter(previous="")

    @staticmethod
    def _labs_run_header(run_dir):
        from .run_history import read_run_header
        return read_run_header(run_dir)

    @staticmethod
    def _labs_resume_metadata(run_dir):
        from .run_history import read_resume_metadata
        return read_resume_metadata(run_dir)

    _RUN_LIMIT_NOTICE = "Run request limit reached; start a new run. Saved results are still available."
    _LEGACY_EXPERIMENT_NOTICE = ("Open only: this saved experiment used the old generate-and-run workflow. "
                                 "To run code, prepare and approve a new isolated job in Experiment > Experiment tools.")

    @staticmethod
    def _labs_legacy_experiment(record):
        if not isinstance(record, dict):
            return False
        options = record.get("options")
        options = options if isinstance(options, dict) else {}
        project = record.get("research_project")
        return bool(record.get("run_experiments") or options.get("run_experiments")
                    or record.get("research_mode") == "new_experiment"
                    or options.get("research_mode") == "new_experiment"
                    or (isinstance(project, dict) and project.get("mode") == "new_experiment"))

    @staticmethod
    def _run_request_limit_reached(snapshot):
        if not isinstance(snapshot, dict):
            return False
        cap, used = snapshot.get("max_requests"), snapshot.get("requests")
        return type(cap) is int and type(used) is int and 0 <= cap <= used

    @classmethod
    def _labs_resume_blocker(cls, run_dir, record):
        """Preflight only. The worker still validates all receipts before use."""
        from . import workspace as WS, workspace_branch as WB
        reasons = [cls._labs_checkpoint_blocker(run_dir, record)]
        if record:
            identity = WB.checkpoint_workspace_id(record)
            try:
                if not identity:
                    reasons.append("Legacy run has no workspace_id; view only until reconciled")
                elif (identity != RS.workspace_identity(WS.active_base())
                      or (record.get("workspace_root") and Path(record["workspace_root"]).resolve() != WS.active_base().resolve())):
                    reasons.append("Run belongs to another workspace; open read-only or restore as a new run")
            except (OSError, ValueError, TypeError, RuntimeError):
                reasons.append("Workspace identity could not be verified")
        return " · ".join(filter(None, reasons))

    @classmethod
    def _labs_checkpoint_blocker(cls, run_dir, record):
        from .crew_protocol import WORKFLOW_VERSION
        from . import workspace as WS
        if (not record or record.get("status") == "complete"
                or record.get("workflow_version") != WORKFLOW_VERSION):
            return "Open only - no resumable checkpoint."
        if cls._labs_legacy_experiment(record):
            return cls._LEGACY_EXPERIMENT_NOTICE

        # The last gate only records the human decision. It neither revises the
        # draft nor grants publication or any further model requests.
        from .crew_state import final_review_only
        if final_review_only(record):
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

    def _preview_selected_rerun(self):
        selected = self.cbo_labs_runs.currentData()
        if not selected or self._workspace_busy():
            return
        self._open_labs_studio_tab(2)
        studio = self.labs_studio_panel
        index = studio.r_run_combo.findData(selected)
        studio.r_run_combo.setCurrentIndex(index)
        studio.r_change_kind.setCurrentIndex(studio.r_change_kind.findData("review_only"))
        if index < 0:
            studio._invalidate_rerun()
            studio.r_status.setText("Checkpoint unavailable. Refresh Saved runs or open the original workspace.")
            return
        studio._run_rerun_preview()

    def _labs_run_selected(self, _index=-1, *, busy=None):
        from .run_presentation import status_label, pending_gate_label
        self._ensure_labs_runs_state()
        run_dir = self.cbo_labs_runs.currentData()
        busy = self._workspace_busy() if busy is None else busy
        record = self._labs_resume_metadata(run_dir)
        blocker = self._labs_resume_blocker(run_dir, record)
        resumable = not blocker
        self._labs_resume_available = resumable
        self.btn_labs_open_run.setEnabled(bool(run_dir) and not busy)
        from .crew_state import final_review_only
        local_review = final_review_only(record)
        self.btn_labs_resume.setText("Review draft" if local_review else
                                     "Reassess draft" if (record or {}).get("status") == "needs_review"
                                     else "Resume")
        self.btn_labs_resume.setEnabled(resumable and not busy)
        self.btn_labs_rerun.setEnabled(bool(record and not busy and self.workspace_panel.base
                                          and not self._labs_legacy_experiment(record)
                                          and Path(run_dir).parent == self.workspace_panel.base / "runs"))
        self.btn_labs_restore.setEnabled(bool(run_dir) and not busy)
        self.btn_labs_resume.setToolTip(
            blocker or ("Record a local decision without model requests." if local_review else
                        "Continue the document workflow with the saved run limits. Model requests may be sent."))
        if run_dir:
            header = self._labs_run_headers.get(run_dir)
            display = self._run_display_header(run_dir, header)
            status = status_label(display) if isinstance(display, dict) else "Status unavailable"
            gate = pending_gate_label(display)
            if gate:
                status += f" · {gate}"
            note = (header or {}).get("problem") or blocker or "Checkpoint available."
            if record and record.get("branch_id"):
                note += (" Restored branch. Check the project files in this workspace and review "
                         "sharing in Research materials before resuming. No permissions were copied.")
            self.lbl_labs_run.setText(f"{status}\n{run_dir}\n{note}")
        elif getattr(self, "_catalog_loading", False):
            self.lbl_labs_run.setText("Reading run details…")
        else:
            self.lbl_labs_run.setText("No matching runs." if self._labs_runs_all
                                      else "No saved runs in this workspace yet.")

    def _bind_labs_run(self, run_dir):
        """Keep the write permission and the version being viewed on the same run."""
        from . import workspace_branch as WB
        self._crew_open_seq = getattr(self, "_crew_open_seq", 0) + 1
        self._crew_run_dir = str(run_dir or "")
        self._crew_run_read_only = True
        self._polish_result = {}
        if not run_dir:
            return ""
        try:
            WB.writable_checkpoint(run_dir)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            return str(exc)
        self._crew_run_read_only = False
        return ""

    def _open_labs_run(self, _checked=False, *, run_dir: str | None = None):
        if self._workspace_busy():
            return
        run_dir = run_dir or self.cbo_labs_runs.currentData()
        if not run_dir:
            return
        try:
            from .run_presentation import usage_text
            self._ensure_labs_runs_state()
            info = self._labs_run_header(run_dir)
            self._labs_run_headers[run_dir] = info
            self.save_notice.show_result(run_dir, info, reopened=True)
            self._crew_kind = info.get("task_kind") or "research"
            self._crew_question = str(info.get("question") or "")
            read_only_reason = self._bind_labs_run(run_dir)
            open_seq = self._crew_open_seq
            self._crew_report = ""
            self.lbl_qc.setText("")
            self._clear_labs_step_details()
            self.agent_progress.reset()
            checkpoint = self._labs_resume_metadata(run_dir) or {}
            progress = checkpoint.get("progress")
            if isinstance(progress, dict):
                self.agent_progress.restore(progress)
            self._load_labs_report_versions()
            active = self._crew_pdf_review_state(self._crew_report) if self._crew_report.strip() else "empty"
            if active == "reviewed_draft":
                self._set_crew_run_status("success", "Saved run: original draft was reviewed. Check the selected version before export.")
            elif active == "empty":
                self._set_crew_run_status("warning", "Saved run: no report yet. Open Report options → Run artifacts or use Saved runs → Resume.")
            else:
                self._set_crew_run_status("warning", "Saved run: draft needs review.")
            self._crew_timeline_lines = []
            read_only_note = (
                "<br><b>Open read-only:</b> " + html.escape(read_only_reason)
                + " Use “Restore as new run” to continue in the current workspace."
                if self._crew_run_read_only else "")
            self.crew_timeline.setText(
                f"Opened {html.escape(Path(run_dir).name)}. {usage_text(info)}<br>"
                "Saved outputs are under Review → Report options → Run artifacts." + read_only_note)
            self._read_crew_artifacts(run_dir)
            if hasattr(self,'_quality'):self._quality.offer_run(run_dir)
            self._render_crew_report()
            self.lbl_crew_dir.setText(f"Results: {run_dir}")
            self.lbl_crew_dir.setToolTip(run_dir)
            self._show_labs_result(1)
            if info.get("question_truncated") or info.get("deferred") or info.get("header_pending"):
                self._load_labs_run_detail(run_dir, open_seq)
        except (OSError, ValueError, TypeError, AttributeError) as e:
            QMessageBox.warning(self, "Open run", f"Could not open the saved run: {e}")

    def _load_labs_run_detail(self, run_dir, open_seq):
        """Fetch full question/kind from run.json on a worker for long or compact-only headers."""
        from .run_history import read_run_header, same_attempt
        expected = self._labs_run_headers.get(run_dir, {})

        def loaded(detail):
            if self._crew_open_seq != open_seq or self._crew_run_dir != run_dir:
                return
            if not isinstance(detail, dict) or detail.get("problem"):
                return
            headers = self._labs_run_headers
            if not same_attempt(expected, detail) or not same_attempt(headers.get(run_dir, {}), detail):
                self.statusBar().showMessage("Saved run changed. Refresh and open it again.", 5000)
                return
            question = detail.get("question")
            if isinstance(question, str) and question:
                self._crew_question = question
            kind = detail.get("task_kind")
            if isinstance(kind, str) and kind:
                self._crew_kind = kind
            if run_dir in headers:
                headers[run_dir] = detail
                for index, row in enumerate(self._labs_runs_all):
                    if row["path"] == run_dir:
                        self._labs_runs_all[index] = self._catalog_row(Path(run_dir), detail)
                        self._populate_labs_runs_filters()
                        self._apply_labs_runs_filter()
                        break
            identity = (str(detail.get("run_id") or Path(run_dir).name),
                        str(detail.get("attempt_id") or ""))
            current = getattr(self, "_crew_artifact_selection", None)
            if (current is None or current[:2] != identity
                    or getattr(self, "_crew_artifact_kind", None) != self._crew_kind):
                self._read_crew_artifacts(run_dir)
            if self.cbo_labs_runs.currentData() == run_dir:
                self._labs_run_selected()

        def failed(_reason):
            return None

        self._run(read_run_header, loaded, run_dir, detail=True, modal=False, on_error=failed)

    def _resume_labs_run(self):
        run_dir = self.cbo_labs_runs.currentData()
        if not self._labs_checkpoint_resumable(run_dir):
            self._labs_run_selected()
            return
        if getattr(self, "_crew_run_read_only", False) and self._crew_run_dir == run_dir:
            QMessageBox.information(
                self, "Open read-only",
                "This run belongs to another workspace or has no workspace identity. "
                "Use “Restore as new run” to continue in the current workspace.")
            return
        self._on_crew_start(resume_from=run_dir)

    def _restore_labs_run(self):
        if self._workspace_busy():
            return
        run_dir = self.cbo_labs_runs.currentData()
        if not run_dir:
            return
        from . import workspace as WS, workspace_branch as WB
        try:
            base = WS.active_base()
            assessment = WB.assess_restore(run_dir, base)
            text = assessment["impact"]
            text += "\n\nChecks:\n" + "\n".join(
                f"- {key}: {value}" for key, value in assessment["checks"].items())
            if assessment["reasons"]:
                text += "\n\nCannot restore:\n" + "\n".join("- " + r for r in assessment["reasons"])
            answer = QMessageBox.question(
                self, "Restore as new run", text, QMessageBox.Ok | QMessageBox.Cancel,
                QMessageBox.Ok if assessment["ok"] else QMessageBox.Cancel)
            if answer != QMessageBox.Ok or not assessment["ok"]:
                return
            result = WB.restore_as_new_run(run_dir, base, expected_source_id=assessment["source_workspace_id"])
            if not result["ok"]:
                QMessageBox.warning(
                    self, "Restore as new run", "\n".join(result["assessment"]["reasons"]))
                return
            self._refresh_labs_runs(select_run=result["branch_dir"])
            self.statusBar().showMessage(
                "Created branch " + result["branch_id"] + " without changing the original.", 6000)
        except (OSError, ValueError, PermissionError) as exc:
            QMessageBox.warning(self, "Restore as new run", str(exc))

    def _render_workspace_label(self):
        from . import workspace as WS
        self.lbl_workspace.setText(f"<b>Workspace:</b> {html.escape(WS.label())}")
        self.lbl_workspace.setToolTip(WS.label())

    def _workspace_busy(self):
        if getattr(self, "workflow", None) and self.workflow.busy:
            return True
        return any(worker is not None and worker.isRunning() for worker in
                   (getattr(self, "_crew_worker", None), getattr(self, "_polish_worker", None),
                     getattr(getattr(getattr(self, "labs_studio_panel", None), "tasks", None), "worker", None),
                     getattr(getattr(self,'_authoring',None),'worker',None),getattr(getattr(self,'_orchestra',None),'worker',None),getattr(getattr(self,'_quality',None),'worker',None),
                     getattr(getattr(self,'pipeline_benchmark_panel',None),'worker',None)))

    def _set_workspace_busy(self, busy):
        if hasattr(self, "labs_studio_panel"):
            self.labs_studio_panel.set_external_busy(busy)
        self.labs_setup.set_busy(busy)
        self.labs_setup.plan.setEnabled(not busy)
        self.btn_new_experiment.setEnabled(not busy)
        self._refresh_labs_sandbox(busy=busy)
        self.btn_run_optional_engine.setEnabled(not busy)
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
        if hasattr(self, "workflow_layout"):
            self._bind_workflow()
        self._cancel_run_catalog()
        self._display_run_catalog({}, None, None)
        self.txt_labs_runs_search.clear()
        self._bind_labs_run("")
        self._crew_question = ""
        self.lbl_crew_dir.clear()
        self.lbl_qc.clear()
        self.crew_timeline.clear()
        self.agent_progress.reset()
        self._clear_labs_step_details()
        self._reset_crew_artifacts()
        self._load_labs_report_versions()
        self._render_crew_report()
        if hasattr(self, "_quality"):
            self._quality.run = self._quality.packet = None
            self.quality_panel.path.clear()
            self.quality_panel.clear_run("Select a saved run in this workspace.")
        self.save_notice.clear()
        self._render_workspace_label()
        self.workspace_panel.reload(discard=True)
        self._refresh_labs_runs()
        self._show_labs_tool(self.workspace_panel)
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
    def _build_run_preview(self, *, resume_from=None, project_options=None, record=None):
        spec, _ = self._prepare_labs_start(resume_from=resume_from, project_options=project_options,
                                           record=record)
        return spec

    def _prepare_labs_start(self, *, resume_from=None, project_options=None, record=None):
        """Keep the confirmation attached to its own immutable RunSpec."""
        from . import research_project as RP
        from . import workspace as WS
        if resume_from:
            record = record if isinstance(record, dict) else self._labs_resume_metadata(resume_from)
            saved = record.get("options") if isinstance(record, dict) else None
            saved = saved if isinstance(saved, dict) else (record or {})
            gates = RS.APPROVAL_GATES if bool(record.get("semi_autonomous")
                                              or record.get("gates_required")) else ()
            return RS.build_run_spec(
                workspace_base=WS.active_base(),
                workflow=self.labs_setup.workflow(),
                question=str(saved.get("question") or ""),
                words=self.labs_setup.words.currentData(),
                requests=self.labs_setup.requests.value(),
                role_models=self._labs_role_model_plan(),
                resume_from=str(resume_from),
                resume_task_kind=str(saved.get("task_kind") or "research"),
                resume_gates=gates,
                retention=self._labs_retention_mode(resume_from),
            ), None
        base = WS.ensure_layout()
        self.labs_presenter.check_workspace(base)
        if project_options is None:
            try:
                project_options = self.labs_presenter.project_options(
                    self.txt_question.toPlainText().strip())
            except ValueError as exc:
                raise RS.RunSpecError(str(exc)) from exc
        project = None
        material_paths = []
        approval_sha256 = sharing_sha256 = project_version = payload_sha256 = ""
        from . import send_preview as SP
        from .providers import current_config
        recipient = current_config().recipient
        preview = None
        if project_options:
            project_file = project_options.get("project_file", "")
            project = RP.load_project(base, project_file)
            if project is None:
                raise RS.RunSpecError("The saved project is missing. Reload it in Materials.")
            project_version = RS.fingerprint_bytes(RP.canonical(project))
            material_paths = [str(m.get("path") or "") for m in project.get("materials", [])]
            panel = self.workspace_panel.research_panel
            approval = RP.load_approval(base, project_file, project, panel.inventory)
            if approval != panel.project_state.get("approval"):
                raise RS.RunSpecError("Approval changed. Reopen the project in Research materials.")
            if approval is not None:
                approval_sha256 = RP.sha(approval)
            sharing_path = RP.unlinked(base, "research_sharing.json")
            if sharing_path.is_file():
                sharing_sha256 = RS.fingerprint_bytes(RP.read_record(sharing_path))
            if panel.inventory is None or panel.registry is None or panel.project != project:
                raise RS.RunSpecError("Validate this project in Research materials before starting.")
            preview = SP.build_send_preview(
                project=project, inventory=panel.inventory, registry=panel.registry,
                approval=panel.project_state.get("approval"), base=base, recipient=recipient)
            payload_sha256 = preview["payload_sha256"]
        use_context = not project_options
        spec = RS.build_run_spec(
            workspace_base=base,
            workflow=self.labs_setup.workflow(),
            question=self.txt_question.toPlainText().strip(),
            words=self.labs_setup.words.currentData(),
            requests=self.labs_setup.requests.value(),
            workspace_files=list(self.workspace_panel.inputs) if use_context else [],
            project=project,
            project_file=project_options.get("project_file", "") if project_options else "",
            project_version=project_version,
            material_paths=material_paths,
            approval_sha256=approval_sha256,
            sharing_sha256=sharing_sha256,
            payload_sha256=payload_sha256,
            recipient=recipient,
            chat_context=self._crew_pending_ctx if use_context else "",
            seed_papers=deepcopy(self._crew_pending_seeds) if use_context else [],
            role_models=self._labs_role_model_plan(),
            retention=self._labs_retention_mode(),
        )
        return spec, SP.for_new_run(spec, preview)

    def _confirm_send_preview(self, summary, *, title="Confirm data to send"):
        """Explicit pre-send confirmation; no worker or key is touched if refused."""
        from . import send_preview_ui
        return send_preview_ui.confirm_send_preview(self, summary, title=title)

    def _verify_run_preview(self, spec, *, resume_from=None, record=None):
        """Block Start when setup, project, permissions or pinned inputs changed."""
        current = self._build_run_preview(resume_from=resume_from, record=record)
        changed = spec.changed_reason(current)
        if changed:
            self.labs_setup.show_error(
                "The run changed after preview (" + str(changed)
                + "). Review the current setup and start again.")
            return False
        return True

    def _confirm_selective_rerun(self, plan):
        from .selective_rerun import verify_retry

        panel = self.labs_studio_panel
        if panel.base != plan.base or self._workspace_busy():
            panel.r_status.setText("Wait for the current job or reopen the original workspace.")
            return
        try:
            verify_retry(plan)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            panel.r_status.setText(f"Preview again · {exc}")
            return
        if self._approve_rerun(plan):
            self._on_crew_start(resume_from=str(plan.run_dir), retry_plan=plan)
        else:
            panel.r_status.setText("Cancelled. Nothing was sent.")

    def _approve_rerun(self, plan):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Confirm selective rerun")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText("Review the saved draft?" if plan.node == "reviewer" else "Archive and rewrite this draft?")
        scope = ("The text stays unchanged. Previous decisions remain in history."
                 if plan.node == "reviewer" else
                 "A new writer pass will replace the active draft. The old version stays in history.")
        time_left = f"  ·  {int(plan.seconds)} s" if plan.seconds is not None else ""
        dialog.setInformativeText(
            f"{plan.run_dir.name}  ·  {plan.report_sha256[:12] or 'No draft yet'}\n"
            + " → ".join(plan.repeat) + "\n" + scope
            + "\n\nOpenRouter  ·  verified free models\n"
            + f"Up to {plan.remaining} requests  ·  {plan.tokens_remaining:,} tokens{time_left}\n"
            + "Includes the saved question, evidence and analysis"
            + (" and manuscript." if plan.node == "reviewer" else "."))
        dialog.setDetailedText("\n".join([*plan.materials, "", "Permitted model pool", *plan.models]))
        dialog.setStandardButtons(QMessageBox.Cancel)
        confirm = dialog.addButton("Start rerun", QMessageBox.AcceptRole)
        dialog.setDefaultButton(QMessageBox.Cancel)
        dialog.exec()
        approved = dialog.clickedButton() == confirm
        dialog.deleteLater()
        return approved

    def _on_crew_start(self, _checked=False, *, resume_from=None, experiment=False, retry_plan=None):
        if experiment:
            self._labs_start_experiment()
            return
        if resume_from and self._labs_legacy_experiment(self._labs_resume_metadata(resume_from)):
            self.labs_setup.show_error(self._LEGACY_EXPERIMENT_NOTICE)
            return
        if self._workspace_busy():
            self.statusBar().showMessage('Wait for the active workspace job or press Stop.',4000);return
        if self._crew_worker is not None and self._crew_worker.isRunning():
            self.statusBar().showMessage("A run is active. Press Stop first.", 4000)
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
        from .labs_ui import run_options
        options = run_options(self.labs_setup.workflow(), self.labs_setup.words.currentData(),
                              self.labs_setup.requests.value())
        self.labs_setup.show_error()
        project_options = {}
        if not resume_from:
            try:
                self.labs_presenter.check_workspace(workspace_base)
                project_options = self.labs_presenter.project_options(q)
            except (ValueError, OSError) as exc:
                self.labs_setup.show_error(str(exc))
                if self.labs_tools.currentWidget() is self.study:
                    self._show_labs_tool(self.labs_setup_scroll)
                if self.labs_setup.workflow() == "paper_from_existing_results" or self.study.linked:
                    self._labs_materials_blocker(exc)
                return
        task_kind = options['task_kind']
        record = None
        if resume_from:
            record = self._labs_resume_metadata(resume_from)
            if retry_plan is not None:
                from .selective_rerun import verify_retry
                try:
                    if Path(resume_from).absolute() != retry_plan.run_dir:
                        raise ValueError("The selected run changed.")
                    verify_retry(retry_plan)
                    from . import crew_state
                    record = crew_state.read_json(retry_plan.run_dir, "context/checkpoint.json")
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    self.labs_studio_panel.r_status.setText(f"Preview again · {exc}")
                    return
            elif self._labs_resume_blocker(resume_from, record):
                self._labs_run_selected()
                return
            saved_options = record.get("options")
            # resume.json keeps task metadata at the top level; full legacy
            # checkpoints keep the same fields inside the options object.
            saved_options = saved_options if isinstance(saved_options, dict) else record
            # The draft in Setup belongs to a new run, not this saved task.
            # Keep QC/artifact state aligned with what the worker restores.
            q = str(saved_options.get("question") or "")
            task_kind = str(saved_options.get("task_kind") or "research")
            options['gates_enabled'] = bool(record.get("semi_autonomous") or record.get("gates_required"))
        if not resume_from and len(q) < 8:
            self.labs_setup.show_error("Enter a research question and scope (at least 8 characters).")
            return
        if not resume_from and self._openrouter_pool_empty():
            message = "No runnable OpenRouter model. In Settings → Free model catalog, add and test a model in My pool."
            self.labs_setup.show_error(message)
            self.statusBar().showMessage(message, 10000)
            return
        try:
            spec, summary = self._prepare_labs_start(resume_from=resume_from,
                                                     project_options=project_options, record=record)
        except (RS.RunSpecError, ValueError, OSError) as exc:
            self.labs_setup.show_error(str(exc))
            return
        use_context = not resume_from and not project_options
        chat_ctx = spec.chat_context
        seeds = spec.seed_papers
        from .crew_state import final_review_only
        review_only = bool(resume_from) and retry_plan is None and final_review_only(record)
        try:
            key = "" if review_only else storage.get_api_key()
            if not review_only:
                check_content((q, chat_ctx, seeds), key)
        except (credentials.CredentialStoreError, SensitiveContentError) as exc:
            self.labs_setup.show_error(str(exc))
            return
        if not review_only and not key:
            QMessageBox.information(self, "AI run", "No OpenRouter API key yet — go to Settings.")
            return
        if not review_only and budget.BUDGET.remaining("crew") <= 0:
            QMessageBox.warning(
                self, "Out of quota",
                f"Used {budget.BUDGET.day_used}/{budget.BUDGET.day_cap} requests today.\n"
                f"Quota resets at {budget.reset_countdown()} — 00:00 UTC is 7:00 AM Vietnam time.")
            return
        try:
            if not resume_from:
                if not summary or not self._confirm_send_preview(summary):
                    return
                options["autonomous_web"] = spec.search_mode == "web"
            if not self._verify_run_preview(spec, resume_from=resume_from, record=record):
                return
        except (RS.RunSpecError, ValueError, OSError) as exc:
            self.labs_setup.show_error(str(exc))
            return
        self._crew_stop_flag = {"stop": False}
        self.save_notice.clear()
        self.agent_progress.reset()
        if resume_from:
            progress = record.get("progress") or {}
            if retry_plan is not None:
                progress = {"completed_nodes": list(retry_plan.kept), "phase": "layers"}
            self.agent_progress.restore(progress)
        self._clear_labs_step_details()
        self.crew_rep_scroll.clear()
        self._reset_crew_artifacts()
        self.gate_panel.setVisible(False)
        self._crew_timeline_lines = []
        self.crew_timeline.setText("Starting…")
        self.btn_crew_run.setEnabled(False)
        self.btn_crew_stop.setEnabled(True)
        self.btn_crew_stop.show()
        self._set_workspace_busy(True)
        self.btn_polish.setEnabled(False)
        self.btn_check_draft.setEnabled(False)
        self._crew_report = ""
        self._bind_labs_run("")
        self._load_labs_report_versions()
        self._update_crew_pdf_caption("")
        self._report_render_signature = None
        # Sample the token chart only while the crew is actually running.
        self.hud.set_active(True)
        self._show_labs_result(0)
        self._crew_kind = task_kind  # to read the right artifact when done
        self._crew_question = q
        options['task_kind'] = task_kind
        expected_workspace_id = spec.workspace_id if resume_from else ""
        w = CrewWorker(q, key, self._crew_stop_flag, **options,
                       chat_context=chat_ctx, seed_papers=seeds,
                        workspace_base=workspace_base, workspace_files=spec.input_rels if use_context else [],
                       project_file=project_options.get('project_file'),research_mode=project_options.get('research_mode'),
                         resume_from=resume_from,
                         preserve_resume_settings=True,
                         review_only=review_only,
                         retry_plan=retry_plan,
                         role_models=spec.role_models_dict,
                         retention=spec.retention,
                         expected_workspace_id=expected_workspace_id,
                         run_spec=spec)
        if chat_ctx or seeds:
            self._crew_timeline_lines = [
                f"Chat Context ({len(chat_ctx)} characters"
                + (f", {len(seeds)} items selected" if seeds else "") + ")"]
            self.crew_timeline.setText("<br>".join(self._crew_timeline_lines))
        if use_context:
            self._clear_crew_context()
        w.step.connect(self._on_crew_step)
        w.gate.connect(self._on_gate)
        w.done.connect(self._on_crew_done)
        self._crew_worker = w
        self._workers.append(w)
        w.finished.connect(self._release_labs_worker)
        self._set_crew_run_status("running", "Agents are working on the research task…")
        w.start()
        self.statusBar().showMessage("Follow the run progress below.")

    @Slot()
    def _release_labs_worker(self):
        # A previous thread can finish after its replacement has already started.
        worker = self.sender()
        if worker in self._workers:
            self._workers.remove(worker)
        if self._crew_worker is worker:
            self._crew_worker = None
            # If the user stopped a review from Saved runs, replace the live
            # waiting overlay immediately with the finalized saved status.
            if self.labs_tools.currentWidget() is self.labs_runs_page:
                self._refresh_labs_runs(select_run=self.cbo_labs_runs.currentData())
        if self._polish_worker is worker:
            self._polish_worker = None

    def _on_crew_stop(self):
        if hasattr(self,'_quality'):self._quality.cancel()
        if hasattr(self,'_orchestra'):self._orchestra.cancel()
        polish = getattr(self, "_polish_worker", None)
        if polish is not None and polish.isRunning():
            polish.args["stop_flag"]["stop"] = True
            self.lbl_qc.setText("Stopping polish. The original draft is unchanged.")
            self.btn_crew_stop.setEnabled(False)
            return
        if self._crew_worker is None:
            return
        self._crew_stop_flag["stop"] = True
        self.agent_progress.finish("paused")
        self._set_crew_run_status("warning", "Stopping. Your progress will be saved.")
        self.btn_gate_ok.setEnabled(False)
        self.btn_gate_stop.setEnabled(False)
        self.gate_panel.setVisible(False)
        self._update_labs_navigation()
        self.statusBar().showMessage("Stopping (waiting for the current step to finish)…", 5000)
        self.btn_crew_stop.setEnabled(False)

    def _clear_crew_context(self):
        """Remove the chat context attached to the Labs page."""
        self._crew_pending_ctx = ""
        self._crew_pending_seeds = []
        self.lbl_crew_ctx.setText("")
        self.crew_ctx_row.setVisible(False)

    def _preview_crew_context(self):
        """Show exactly what will be saved with a new topic run and available to its model."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Chat and selected items for this run")
        dialog.resize(650, 470)
        layout = QVBoxLayout(dialog)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setPlainText(self._crew_pending_ctx + (
            "\n\nSelected source records\n" + json.dumps(self._crew_pending_seeds, ensure_ascii=False, indent=2)
            if self._crew_pending_seeds else ""))
        layout.addWidget(text)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def _send_to_crew(self, answer):
        """The → Labs button on an answer: take the question + conversation + selected
        items to the Labs page as research context (does not overwrite an existing
        question if the user already typed one)."""
        if self._workspace_busy():
            self.statusBar().showMessage("Wait for the current Labs task before attaching chat.", 4000)
            return
        if self._ai_busy:
            self.statusBar().showMessage("AI is answering — wait for it to finish, then prepare your run.", 4000)
            return
        ai_text = (getattr(answer, "text", "") or "").strip()
        if not ai_text:
            return
        user_text = (getattr(answer, "user_text", "") or "").strip()
        # Never attach messages written after the selected answer. If the saved
        # turn is ambiguous, only use the question and answer shown on its card.
        messages = self.conv.get("messages") or []
        end = getattr(answer, "message_index", -1)
        if (0 <= end < len(messages) and messages[end].get("role") == "assistant"
                and str(messages[end].get("text") or "").strip() == ai_text
                and getattr(answer, "conversation_id", None) == self.conv.get("id")):
            selected = messages[max(0, end - 5):end + 1]
        else:
            selected = [{"role": "user", "text": user_text}, {"role": "assistant", "text": ai_text}]
        turns = []
        for m in selected:
            who = "You" if m.get("role") == "user" else "AI"
            t = (m.get("text") or "").strip()
            if t:
                turns.append(f"{who}: {t[:1200]}" + ("…" if len(t) > 1200 else ""))
        n, r, p = self._chosen()
        seeds = deepcopy(list(n) + list(r) + list(p))
        count = len(turns)
        if seeds:
            lines = ["Items selected in the app at send time:"]
            lines += [f"- [news] {x['title']} ({x['url']})" for x in n]
            lines += [f"- [repo] {x['full_name']}: {x.get('desc') or ''} ({x['url']})"
                      for x in r]
            lines += [f"- [paper] {x['title']} — {(x.get('abstract') or '')[:300]} "
                      f"({x.get('url') or ''})" for x in p]
            turns.append("\n".join(lines))
        self.labs_presenter.select_topic()
        self._crew_pending_ctx = "\n\n".join(turns)[:12000]
        self._crew_pending_seeds = seeds
        if not self.txt_question.toPlainText().strip():
            self.txt_question.setPlainText(user_text or ai_text.splitlines()[0][: 200])
        self.lbl_crew_ctx.setText(
            f"Chat excerpts from {count} messages · {len(seeds)} selected items. "
            "Saved with this topic and shared with the model when you start.")
        self.crew_ctx_row.setVisible(True)
        self._set_page("crew")
        self._show_labs_tool(self.labs_setup_scroll)
        self.statusBar().showMessage(
            "Review the chat excerpts and selected items before starting the run.", 6000)

    def _refresh_labs_sandbox(self, *, busy=None):
        from . import experiment_settings as S
        try:
            preferences = S.read()
            enabled = preferences.enabled
            message = (f"Sandbox on: {preferences.dependency_profile.label}, "
                       f"{S.RUNTIME_LABELS[preferences.runtime]}. Each job requires approval."
                       if enabled else "Experiments are off. Turn them on in Settings > Sandbox.")
        except (OSError, ValueError, TypeError):
            enabled = False
            message = "Sandbox settings could not be read. Open Settings > Sandbox before running."
        if hasattr(self, "btn_start_experiment"):
            allowed = enabled and not (self._workspace_busy() if busy is None else busy)
            for button in (self.btn_start_experiment, self.btn_regression_batch):
                button.setEnabled(allowed)
                button.setToolTip(message)
        if hasattr(self, "lbl_sandbox"):
            self.lbl_sandbox.setText(message)

    # ---------- local check & AI polish ----------
    def _show_claim_evidence(self):
        from .research_quality_data import claim_review
        from .research_quality_ui import ClaimReviewDialog
        selected = (self._crew_run_dir, self._report_version_key, self._crew_report)
        if not selected[0] or not selected[2]:
            return

        def current():
            return selected == (self._crew_run_dir, self._report_version_key, self._crew_report)

        def show(record):
            if current():
                ClaimReviewDialog(record, self).exec()

        def failed(error):
            if current():
                self.statusBar().showMessage(f"Claim evidence unavailable. {error}", 9000)

        self._run(claim_review, show, *selected, modal=False, on_error=failed)

    def _on_local_report_check(self):
        from .crew_polish import check_local_report
        if not self._crew_run_dir or not self._crew_report.strip() or self._workspace_busy():
            return
        identity = (self._crew_run_dir, self._crew_report)
        self.btn_check_draft.setEnabled(False)
        self.lbl_qc.setText("Checking this draft locally (0 model requests).")

        def finish(findings):
            if identity != (self._crew_run_dir, self._crew_report):
                return
            lines = [f"Line {f.get('line', '?')}: {f.get('message', '')}" for f in findings[:6]]
            note = f"Local check: {len(findings)} finding(s). 0 model requests. Not evidence verification."
            self.lbl_qc.setText("\n".join([note, *lines]))

        def failed(error):
            if identity == (self._crew_run_dir, self._crew_report):
                self.lbl_qc.setText(f"Local check could not read this draft's references: {error}")

        w = Worker(check_local_report, identity[1], Path(identity[0]))
        w.done.connect(finish)
        w.failed.connect(failed)
        self._workers.append(w)
        def cleanup():
            if w in self._workers:
                self._workers.remove(w)
            self.btn_check_draft.setEnabled(bool(self._crew_report.strip()) and not self._workspace_busy())
        w.finished.connect(cleanup)
        w.start()

    def _on_polish_start(self):
        if not self._crew_run_dir:
            self.statusBar().showMessage("Open a saved run before checking its draft.", 5000)
            return
        if self._workspace_busy():
            return
        from . import providers, workspace_branch
        try:
            workspace_branch.writable_checkpoint(self._crew_run_dir)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            self._crew_run_read_only = True
            self.btn_polish.setEnabled(False)
            self.lbl_qc.setText(f"Cannot polish this saved run. {exc}")
            return
        if self._openrouter_pool_empty():
            self.lbl_qc.setText("No runnable OpenRouter model. Add and test one in Settings → Free model catalog.")
            return
        if not self.workspace_panel.discard_changes():
            return
        try:
            key = storage.get_api_key()
        except credentials.CredentialStoreError as exc:
            self.lbl_qc.setText(f"AI polish is unavailable: {exc}")
            return
        if not key:
            self.lbl_qc.setText("Add your provider key in Settings. Local draft checks still work without a key.")
            return
        if not self._report_versions.get("original"):
            self.lbl_qc.setText("Open an original draft before starting AI polish.")
            return
        rounds = int(self.spn_polish_rounds.currentText() or 1)
        provider = providers.current_config().recipient
        from .crew_protocol import digest
        original_digest = digest(self._report_versions["original"])
        run_dir = self._crew_run_dir
        if QMessageBox.question(self, "Polish the original draft with AI?",
                f"Check reference metadata online. Send flagged blocks and findings to {provider} "
                "(up to 20,000 characters per edit). After an edit, the reviewer may receive "
                "the first 12,000 characters of the revised draft and the previous findings. "
                f"Up to {rounds} round(s) and {2 * rounds} model requests. "
                "Edits use academic English. The original stays unchanged. Revisions need their own review.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        if run_dir != self._crew_run_dir or self._workspace_busy():
            return
        self.btn_polish.setEnabled(False)
        self.btn_check_draft.setEnabled(False)
        self.btn_crew_run.setEnabled(False)
        self.btn_crew_stop.setEnabled(True)
        self.btn_crew_stop.show()
        self._set_workspace_busy(True)
        self._update_labs_navigation()
        self.hud.set_active(True)
        self.lbl_qc.setText("AI polish: checking references and flagged sections.")
        w = PolishWorker(getattr(self, "_crew_question", "") or
                         self.txt_question.toPlainText().strip() or "QC",
                         key, self._crew_run_dir, {"stop": False},
                         task_kind=getattr(self, "_crew_kind", "research"),
                         max_rounds=rounds, expected_report_sha256=original_digest, expected_recipient=provider,
                         template=self.cbo_latex_tpl.currentData() or "plain",
                         role_models=self._labs_role_model_plan())
        w.step.connect(self._on_crew_step)
        w.done.connect(self._on_polish_done)
        self._polish_worker = w
        self._workers.append(w)
        w.finished.connect(self._release_labs_worker)
        w.start()

    def _on_polish_done(self, result: dict):
        self.btn_polish.setEnabled(bool(self._report_versions.get("original"))
                                   and not getattr(self, "_crew_run_read_only", True))
        self.btn_check_draft.setEnabled(bool(self._crew_report.strip()))
        self.btn_crew_run.setEnabled(True)
        self.btn_crew_stop.setEnabled(False)
        self.btn_crew_stop.hide()
        self._set_workspace_busy(False)
        self._update_labs_navigation()
        self.workspace_panel.reload(discard=True)
        self.hud.set_active(False)
        self._polish_result = result or {}
        if (result or {}).get("status") == "error":
            self.lbl_qc.setText(f"QC error: {result.get('error') or result.get('stop_reason')}")
            return
        left = result.get("findings_left", 0)
        clean = "clean" if result.get("clean") else f"{left} issue(s) left"
        outcome = result.get("status")
        state = "Polish stopped; saved drafts are kept" if outcome in ("cancelled", "stopped") else f"Polish: {clean}"
        used = f"{result.get('requests', 0)} model requests, {result.get('tokens', 0):,} tokens"
        self.lbl_qc.setText(f"{state}. {used}.")
        self._read_crew_artifacts(self._crew_run_dir)
        if isinstance(result.get("report"), str) and result["report"].strip():
            self._load_labs_report_versions(preferred="revised", revised=result["report"])
            self._render_crew_report()
            if self.labs_work_area.currentWidget() is self.labs_results_panel and self.crew_tabs.currentIndex() == 3:
                self._show_labs_result(1)

    # ---------- HITL gates ----------
    def _on_gate(self, payload):
        if (not payload or (payload.get("gate_id") and (
                self.sender() is not self._crew_worker or self._crew_stop_flag.get("stop")))):
            return
        stage = payload.get("stage") or ""
        self._labs_gate_id = payload.get("gate_id")
        self._labs_pending_gate = stage
        self.btn_gate_ok.setText("Approve draft" if stage == "quality" else "Approve && continue")
        self.agent_progress.gate(stage)
        self.btn_gate_experiment.setVisible(stage == "plan")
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
            self._bind_labs_run(run_dir)
            self.lbl_crew_dir.setText(f"Results: {run_dir}")
            self._read_crew_artifacts(str(run_dir))
            self._load_labs_report_versions()
            self._render_crew_report()
        self._fit_labs_gate()
        self.gate_panel.setVisible(True)
        self.cbo_report_version.setEnabled(stage != "quality")
        if stage == "quality" and run_dir:
            self.lbl_report_version.setText(self.lbl_report_version.text() + " Final review applies to the original shown here.")
        self._labs_gate_result_index = 1 if stage == "quality" and run_dir else 2 if run_dir else 0
        self._show_labs_result(self._labs_gate_result_index)
        self.hud.set_active(False)
        self._set_crew_run_status("warning", f"Awaiting your approval: {payload.get('title') or stage}")
        self.btn_gate_ok.setEnabled(True)
        self.btn_gate_stop.setEnabled(True)
        self.statusBar().showMessage(
            f"Paused at gate “{payload.get('title') or stage}” — approve, review later or reject.", 0)

    def _gate_decide(self, ok: bool):
        if type(ok) is not bool or not self.btn_gate_ok.isEnabled():
            return
        worker = self._crew_worker
        gate_id = getattr(self, "_labs_gate_id", None)
        if worker is not None:
            accepted = worker.decide(ok, gate_id=gate_id) if gate_id else worker.decide(ok)
            if accepted is False:
                self.statusBar().showMessage("This review has expired. Check the current run before continuing.", 6000)
                return
        self._labs_gate_id = None
        self.cbo_report_version.setEnabled(True)
        self.agent_progress.gate(getattr(self, "_labs_pending_gate", ""),
                                  "succeeded" if ok else "paused")
        self.btn_gate_ok.setEnabled(False)
        self.btn_gate_stop.setEnabled(False)
        self.gate_panel.setVisible(False)
        self.hud.set_active(bool(ok))
        self._set_crew_run_status("running" if ok else "warning",
                                  "Approved — agents are continuing…" if ok else "Stopping after your review…")
        if ok:
            self._show_labs_result(0)
        self.statusBar().showMessage(
            "Approved — continuing." if ok else "Rejected — stopping (artifacts kept).", 6000)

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

    def _format_source(self, key):
        result = self._polish_result
        if not self._crew_report or self._report_versions.get(self._report_version_key) != self._crew_report:
            return "none"
        if key != "tex_path" and not self._draft_has_citations.get(self._report_version_key):
            return "uncited"
        receipt = result.get("receipt") or {}
        if (not self.chk_regenerate_formats.isChecked() and result.get("report") == self._crew_report
                and key in receipt.get("files", {})):
            if key != "tex_path" or self.cbo_latex_tpl.currentData() == receipt.get("template"):
                return "saved" if result.get(key) and Path(result[key]).is_file() else "stale"
        return "local"

    def _update_draft_formats(self, *_args):
        self.chk_regenerate_formats.setVisible(
            bool(self._polish_result.get("receipt")) and self._polish_result.get("report") == self._crew_report)
        version = "revised" if self._report_version_key == "revised" else "original"
        for button, key in ((self.btn_bib, "bib_path"), (self.btn_ris, "ris_path"), (self.btn_tex, "tex_path")):
            mode = self._format_source(key)
            button.setEnabled(mode in ("local", "saved"))
            label = button.text()
            if key == "tex_path" and (mode == "local" or self._polish_result.get("latex_project")):
                label += " source ZIP"
            tip = {
                "none": "Open a saved draft to export.",
                "uncited": "No numbered publication citations in this draft.",
                "stale": "The saved format changed or is missing. Select Regenerate locally to make a new copy.",
                "saved": f"Copy the verified {label} for the {version} draft.",
                "local": f"Create {label} from the {version} draft locally. No AI or web requests.",
            }
            button.setToolTip(tip[mode])

    def _export_draft_format(self, key, label):
        from . import draft_formats
        from .atomic_io import atomic_write
        from .crew_polish import verified_format

        mode = self._format_source(key)
        if mode not in ("local", "saved"):
            return
        selected = (self._crew_run_dir, self._report_version_key, self._crew_report)
        result = self._polish_result
        template = self.cbo_latex_tpl.currentData()
        suffix = draft_formats.SUFFIXES[key]
        if mode == "saved" and key == "tex_path" and not result.get("latex_project"):
            suffix = ".tex"
        try:
            if mode == "local":
                style = template if template in ("cvpr", "iclr") else "plain"
                plan = draft_formats.prepare(*selected, key, style)
                if plan.figures:
                    names = "\n".join(name for name, _ in plan.figures)
                    confirm = QMessageBox(self)
                    confirm.setTextFormat(Qt.PlainText)
                    confirm.setWindowTitle("Local LaTeX project")
                    confirm.setText("Include these files from the run in your ZIP?\n\n" + names)
                    confirm.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
                    confirm.setDefaultButton(QMessageBox.No)
                    if confirm.exec() != QMessageBox.Yes:
                        return
                if key == "tex_path":
                    label = f"LaTeX draft ZIP ({style.upper()})"
            default = self._export_default(f"crew-{selected[1]}-{config.stamp()}{suffix}")
            path, _ = QFileDialog.getSaveFileName(self, f"Export {label} · {selected[1]} draft", default,
                                                  f"{label} (*{suffix})")
            if not path:
                return
            if (selected != (self._crew_run_dir, self._report_version_key, self._crew_report)
                    or mode != self._format_source(key)
                    or (key == "tex_path" and template != self.cbo_latex_tpl.currentData())):
                raise ValueError("The selected draft changed. Choose the destination again.")
            if mode == "local":
                draft_formats.save(plan, selected[2], path)
            else:
                verified = verified_format(*selected, result, key)
                target = draft_formats.destination(selected[0], path, suffix)
                if suffix == ".zip":
                    from . import crew_latex
                    verified = crew_latex.project_bytes(
                        verified, expected_manifest_sha256=result["receipt"]["manifest_sha256"])
                atomic_write(target, verified)
            self.statusBar().showMessage(f"Exported {label}: {path}", 6000)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Export error", str(e))

    def _on_crew_step(self, step):
        if getattr(step, "node", "") and getattr(step, "state", ""):
            self.agent_progress.activity(step.node, step.state, step.title)
        icon = "✓" if step.ok else "×"
        color = SLATE["success" if step.ok else "error"]
        if getattr(step, "state", "") == "running":
            icon, color = "·", SLATE["working"]
        elif getattr(step, "state", "") == "paused":
            icon, color = "·", SLATE["muted"]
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
        if getattr(step, "node", "") and getattr(step, "state", ""):
            QTimer.singleShot(0, self._reveal_crew_activity)
        self._render_quota_bar()
        # Detail card: the step's reasoning + raw answer. Only add it when
        # reasoning exists — every successful step has output, so adding cards by output
        # would fill the view with cards even with the option off (a bug we hit), opposite of the tooltip.
        if getattr(step, "reasoning", ""):
            self.crew_layout.addWidget(self._crew_detail_card(step))
            self.btn_labs_step_details.setEnabled(True)

    def _set_crew_run_status(self, state: str, message: str):
        """Update Labs task status and drive its accessible progress spinner."""
        from .labs_ui import reduced_motion
        label = getattr(self, "lbl_crew_run_status", None)
        if label is None:
            return
        self._crew_status_message = message
        self._crew_status_frame = 0
        label.setProperty("state", state)
        label.style().unpolish(label)
        label.style().polish(label)
        self._crew_activity_timer.stop()
        if state == "running":
            label.setText(f"{_CREW_SPINNER_FRAMES[0]}  {message}")
            if not reduced_motion():
                self._crew_activity_timer.start()
        else:
            marker = {"success": "✓", "warning": "!", "error": "×"}.get(state, "·")
            label.setText(f"{marker}  {message}")
        label.setAccessibleDescription(message)
        self._update_labs_navigation()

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
        self._labs_gate_id = None
        self.cbo_report_version.setEnabled(True)
        self.gate_panel.setVisible(False)
        self.btn_gate_ok.setEnabled(False)
        self.btn_gate_stop.setEnabled(False)
        if hasattr(self,'_quality'):self._quality.offer_run(summary.get('dir'))
        self.btn_crew_run.setEnabled(True)
        self.btn_crew_stop.setEnabled(False)
        self.btn_crew_stop.hide()
        self._set_workspace_busy(False)
        self.workspace_panel.reload(discard=True)
        self.hud.set_active(False)
        self._bind_labs_run(summary.get("dir"))
        self._crew_question = str(summary.get("question") or getattr(self, "_crew_question", ""))
        self._crew_kind = summary.get("task_kind") or getattr(
            self, "_crew_kind", "research")
        self.lbl_crew_dir.setText(f"Results: {self._crew_run_dir}" if self._crew_run_dir else "")
        self._render_quota_bar()
        from .run_presentation import completion

        st, execution = summary.get("status"), summary.get("execution_status")
        result = completion(
            summary, at_limit=self._run_request_limit_reached(summary.get("production_usage")),
            limit_notice=self._RUN_LIMIT_NOTICE,
        )
        if result.waiting:
            gate = (summary.get("pending_gates") or [getattr(self, "_labs_pending_gate", "")])[0]
            self.agent_progress.gate(gate)
        else:
            self.agent_progress.finish(result.progress)
        self._set_crew_run_status(result.state, result.message)
        self.save_notice.show_result(self._crew_run_dir, summary)
        self.crew_timeline.setText(
            f"{self.crew_timeline.text()}<br><b>{html.escape(result.timeline)}</b>")
        if usage := summary.get("selective_usage"):
            comparison = (f" vs {usage['original_http']} original"
                          if usage.get("original_http") is not None else "")
            cost = (f"Rerun · {usage['attempt_http']} requests{comparison} · {usage['total_http']} total"
                    f" · {usage['attempt_known_tokens']:,} known tokens")
            if usage["attempt_unknown_usage"]:
                cost += f" · {usage['attempt_unknown_usage']} with usage unavailable"
            self.crew_timeline.setText(self.crew_timeline.text() + "<br>" + html.escape(cost))
        self._update_labs_navigation()
        self._read_crew_artifacts(self._crew_run_dir)
        self._load_labs_report_versions()
        self._render_crew_report()
        if (self.labs_work_area.currentWidget() is self.labs_results_panel
                and self.crew_tabs.currentIndex() == 0 and self._crew_report.strip()
                and (st == "ok" or (st == "needs_review" and execution == "complete"))):
            self._show_labs_result(1)
        # A completion arriving while the user is elsewhere is a short,
        # explicitly attributed update rather than an unrelated project banner.
        notice = result.timeline
        if self.labs_work_area.currentWidget() is not self.labs_results_panel:
            run_name = Path(self._crew_run_dir).name if self._crew_run_dir else "Research run"
            notice = f"{run_name}: {notice}"
        self._crew_completion_notice_text = notice
        self.statusBar().showMessage(notice, 10000)

    def _load_labs_report_versions(self, preferred="original", *, revised=None):
        from . import workspace as WS
        versions = {}
        if self._crew_run_dir:
            for key, name in (("original", "08_report.md"), ("revised", "08_report_polished.md")):
                try:
                    path = WS._jail(name, base=Path(self._crew_run_dir))
                    with path.open("rb") as src:
                        raw = src.read(2 * 1024 * 1024 + 1)
                    if len(raw) <= 2 * 1024 * 1024 and raw.strip():
                        # Preserve the app's existing universal-newline review semantics.
                        versions[key] = raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
                except (OSError, ValueError):
                    continue
        # Polish must display a persisted version, never a different result held only in memory.
        if revised is not None and revised != versions.get("revised"):
            preferred = "original"
        if versions.get("original") == versions.get("revised"):
            versions.pop("revised", None)
        self._report_versions = versions
        from . import crew_latex
        self._draft_has_citations = {}
        for key, text in versions.items():
            try:
                self._draft_has_citations[key] = bool(crew_latex.indices(text))
            except ValueError:
                # The export dialog explains invalid markers instead of silently hiding them.
                self._draft_has_citations[key] = True
        from .crew_polish import saved_formats
        formats = saved_formats(self._crew_run_dir, versions) if versions else {}
        self._polish_result = {"qc_path": self._polish_result.get("qc_path"), **formats}
        self._report_version_key = preferred if preferred in versions else next(iter(versions), "original")
        self._crew_report = versions.get(self._report_version_key, "")
        self.chk_regenerate_formats.setChecked(False)
        template = (formats.get("receipt") or {}).get("template")
        if template and self.cbo_latex_tpl.findData(template) >= 0:
            self.cbo_latex_tpl.setCurrentIndex(self.cbo_latex_tpl.findData(template))
        combo = self.cbo_report_version
        combo.blockSignals(True)
        try:
            combo.clear()
            for key in versions:
                combo.addItem("Original draft" if key == "original" else "Revised draft", key)
            combo.setCurrentIndex(combo.findData(self._report_version_key))
            combo.setVisible(len(versions) > 1)
        finally:
            combo.blockSignals(False)

    def _select_labs_report_version(self, _index):
        key = self.cbo_report_version.currentData()
        if not self.cbo_report_version.isEnabled():
            self.cbo_report_version.setCurrentIndex(self.cbo_report_version.findData(self._report_version_key))
            return
        if key in self._report_versions:
            self._report_version_key = key
            self._crew_report = self._report_versions[key]
            self.lbl_qc.setText("")
            self._render_crew_report()

    def _render_crew_report(self):
        """Render the selected version; artifact discovery cannot change it."""
        report = self._crew_report or ""
        self._update_crew_pdf_caption(report)
        text = report.strip()
        signature = (self._crew_run_dir, self._report_version_key, report)
        if getattr(self, "_report_render_signature", None) == signature:
            return
        self._report_render_signature = signature
        self.crew_rep_scroll.show_draft(text)

    def _ensure_artifact_state(self):
        if not hasattr(self, "_artifact_selection_seq"):
            self._artifact_selection_seq = 0
        if not hasattr(self, "_crew_artifact_selection"):
            self._crew_artifact_selection = None
        if not hasattr(self, "_artifact_sections"):
            self._artifact_sections = {}
        if not hasattr(self, "_artifact_cancel_event"):
            self._artifact_cancel_event = threading.Event()
        if not hasattr(self, "_artifact_stale_dropped"):
            self._artifact_stale_dropped = 0

    def _reset_crew_artifacts(self):
        """Cancel pending reads, detach old sections and clear selection identity."""
        self._ensure_artifact_state()
        self._artifact_cancel_event.set()
        self._artifact_cancel_event = threading.Event()
        self._artifact_sections = {}
        self._crew_artifact_selection = None
        self._crew_artifact_kind = None
        self._clear_layout(self.crew_artifacts_layout)

    def _cancel_artifact_loads(self):
        self._ensure_artifact_state()
        self._artifact_cancel_event.set()
        self._artifact_cancel_event = threading.Event()
        for answer in list(self._artifact_sections.values()):
            self._clear_artifact_loading(answer)
        if hasattr(self, "lbl_crew_artifact_status"):
            self.lbl_crew_artifact_status.setText("Loading cancelled. Open a section to read it again.")

    @staticmethod
    def _clear_artifact_loading(answer):
        answer._artifact_loading = False
        answer._artifact_request = None
        try:
            answer.set_thinking("")
        except RuntimeError:
            pass

    @staticmethod
    def _clear_artifact_notice(answer):
        for widget in getattr(answer, "_artifact_notice_widgets", ()):
            try:
                widget.setParent(None)
                widget.deleteLater()
            except RuntimeError:
                pass
        answer._artifact_notice_widgets = []

    def _show_artifact_notice(self, answer, message, folder):
        self._clear_artifact_notice(answer)
        answer.set_thinking(message)
        if hasattr(self, "lbl_crew_artifact_status"):
            self.lbl_crew_artifact_status.setText(message)
        button = QPushButton("Open results folder")
        button.setObjectName("chipbtn")
        button.clicked.connect(
            lambda _=False, path=folder: QDesktopServices.openUrl(QUrl.fromLocalFile(path)))
        answer.body.addWidget(button)
        answer._artifact_notice_widgets = [button]

    def _ensure_artifact_answer_current(self, answer, name):
        context = getattr(answer, "_artifact_context", None)
        if context is None or getattr(self, "_crew_artifact_selection", None) != context:
            return False
        if getattr(self, "_artifact_sections", {}).get(name) is not answer:
            return False
        widget = answer.toggle_btn
        try:
            if widget.parentWidget() is None:
                return False
            props = (widget.property("run_id"), widget.property("attempt_id"),
                     widget.property("selection_id"))
        except RuntimeError:
            return False
        return props == context

    def _read_crew_artifacts(self, run_dir: str):
        """List artifact sections from metadata only; read bodies on expand in a worker."""
        self._ensure_labs_runs_state()
        self._ensure_artifact_state()
        if not run_dir:
            self._reset_crew_artifacts()
            return
        from . import crew_graph as _G
        self._reset_crew_artifacts()
        kind = getattr(self, "_crew_kind", "research")
        d = Path(run_dir)
        header = self._labs_run_headers.get(str(run_dir))
        if not isinstance(header, dict):
            header = self._labs_run_header(run_dir)
            self._labs_run_headers[str(run_dir)] = header
        run_id = str(header.get("run_id") or d.name)
        attempt_id = str(header.get("attempt_id") or "")
        self._artifact_selection_seq += 1
        selection_id = f"selection-{self._artifact_selection_seq}"
        context = (run_id, attempt_id, selection_id)
        self._crew_artifact_selection = context
        self._crew_artifact_kind = kind
        sections = {}
        for title, name in _G.artifacts_for_kind(kind):
            p = d / name
            try:
                if not p.is_file() or p.is_symlink() or p.stat().st_size <= 0:
                    continue
            except OSError:
                continue
            a = self._crew_section(title)
            wrapper = a.frame.parentWidget()
            a._artifact_rendered = False
            a._artifact_loading = False
            a._artifact_request = None
            a._artifact_text = None
            a._artifact_oversize = None
            a._artifact_notice_widgets = []
            a._artifact_context = context
            a._artifact_path = str(p)
            a._artifact_name = name
            a._artifact_wrapper = wrapper
            for widget in (a.toggle_btn, a.frame):
                widget.setProperty("run_id", run_id)
                widget.setProperty("attempt_id", attempt_id)
                widget.setProperty("selection_id", selection_id)
            a.toggle_btn.toggled.connect(
                lambda on, answer=a, name=name:
                    self._toggle_crew_artifact(answer, name, on))
            sections[name] = a
        self._artifact_sections = sections
        listed = len(sections)
        if hasattr(self, "lbl_crew_artifact_status"):
            self.lbl_crew_artifact_status.setText(
                f"{listed} artifact sections. Open one to read it (up to 2 MiB per file)."
                if listed else "No artifact files in this run yet.")

    def _toggle_crew_artifact(self, answer, name, on):
        if not on or not self._ensure_artifact_answer_current(answer, name):
            return
        if answer._artifact_rendered:
            return
        oversize = getattr(answer, "_artifact_oversize", None)
        if oversize:
            if hasattr(self, "lbl_crew_artifact_status"):
                self.lbl_crew_artifact_status.setText(oversize)
            return
        if answer._artifact_text is not None:
            self._populate_crew_artifact(answer, name, answer._artifact_text)
            return
        if answer._artifact_loading:
            return
        token = object()
        cancel_event = self._artifact_cancel_event
        context = answer._artifact_context
        path_str = answer._artifact_path
        answer._artifact_request = token
        answer._artifact_loading = True
        self._clear_artifact_notice(answer)
        answer.set_thinking("Reading artifact…")
        limit = ARTIFACT_READ_LIMIT

        def current():
            if getattr(self, "_crew_artifact_selection", None) != context:
                return False
            if getattr(self, "_artifact_sections", {}).get(name) is not answer:
                return False
            if getattr(answer, "_artifact_request", None) is not token or not answer._artifact_loading:
                return False
            return self._ensure_artifact_answer_current(answer, name)

        def stale():
            self._artifact_stale_dropped = getattr(self, "_artifact_stale_dropped", 0) + 1

        def loaded(result):
            if not current():
                stale()
                return
            if not isinstance(result, dict) or result.get("cancelled"):
                self._clear_artifact_loading(answer)
                return
            if result.get("oversize"):
                self._clear_artifact_loading(answer)
                size = int(result.get("size") or 0)
                message = (f"This artifact is {size:,} bytes, above the {limit:,}-byte preview limit. "
                           "Open the results folder to read the full file.")
                answer._artifact_oversize = message
                self._show_artifact_notice(answer, message, str(Path(path_str).parent))
                return
            text = str(result.get("text") or "")
            self._clear_artifact_loading(answer)
            if not text.strip():
                answer._artifact_text = None
                answer.toggle_btn.hide()
                answer._artifact_wrapper.setVisible(False)
                return
            self._populate_crew_artifact(answer, name, text)
            if hasattr(self, "lbl_crew_artifact_status"):
                self.lbl_crew_artifact_status.setText(
                    f"Showing {name} ({int(result.get('size') or 0):,} bytes).")

        def failed(reason):
            if not current():
                stale()
                return
            self._clear_artifact_loading(answer)
            message = (f"Could not read this artifact: {str(reason)[:160]}. "
                       "Open the results folder to inspect it.")
            self._show_artifact_notice(answer, message, str(Path(path_str).parent))

        self._run(_read_bounded_artifact, loaded, path_str, limit, cancel_event,
                  modal=False, on_error=failed)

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
            except (ValueError, TypeError, AttributeError, RecursionError):
                text = "Cannot safely preview this evidence ledger. Open the file in the workspace."
        # Cache and copy only what the preview exposes, including after re-expansion.
        answer._artifact_text = answer.text = text
        answer.copy_verbatim = name.endswith((".py", ".json"))
        if answer.copy_verbatim:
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
        if self._crew_run_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._crew_run_dir)))
            return
        base = WS.results_base()
        legacy = WS.legacy_runs_dir()
        if not any(WS.saved_run_dirs(base)) and legacy.is_dir():
            base = legacy
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(base)))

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
        if hasattr(self, "_authoring"):
            self._authoring.refresh_draft()
        state = self._crew_pdf_review_state(text) if text.strip() else "empty"
        draft_reasons = {
            "needs_review": "This report still needs review.",
            "stale": "The saved review is for a different report version.",
            "unknown": "No current review could be verified.",
        }
        note = draft_reasons.get(state)
        version = "Revised draft" if self._report_version_key == "revised" else "Original draft"
        detail = (note or "Reviewed draft; not publication approval.") if text.strip() else "No report selected"
        self.empty_report.setVisible(not text.strip())
        for control in (self.lbl_report_version, self.btn_studio_report, self.btn_crew_markdown,
                        self.btn_claim_evidence, self.btn_crew_pdf):
            control.setVisible(bool(text.strip()))
        self.btn_report_history.setVisible(bool(self._crew_run_dir and text.strip()))
        self.lbl_report_version.setText(
            f"{version} · {detail}\nExports here use the run report. For local edits, open Draft history."
            if text.strip() and self._crew_run_dir else (f"{version} · {detail}" if text.strip() else detail))
        self._update_draft_formats()
        self.btn_studio_report.setEnabled(bool(self._crew_run_dir and text.strip()))
        self.btn_crew_markdown.setEnabled(bool(text.strip()))
        self.btn_claim_evidence.setEnabled(bool(self._crew_run_dir and text.strip()))
        self.btn_crew_pdf.setEnabled(bool(text.strip()))
        if not self._workspace_busy():
            self.btn_check_draft.setEnabled(bool(text.strip()))
            self.btn_polish.setEnabled(bool(self._report_versions.get("original"))
                                       and not getattr(self, "_crew_run_read_only", True))
        self.btn_crew_markdown.setText("Export draft .md" if note else "Export Report .md")
        self.btn_crew_markdown.setToolTip(
            f"Save the selected Markdown ({version}). " + (note or "Verify claims before publication."))
        if note:
            self.btn_crew_pdf.setText("Export draft PDF")
            self.btn_crew_pdf.setToolTip("Save a local draft PDF. " + note)
        else:
            self.btn_crew_pdf.setText("Export PDF")
            self.btn_crew_pdf.setToolTip("Save a PDF copy. This does not approve the report for publication.")
        return bool(note)

    def _export_crew_pdf(self):
        text = self._crew_report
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

    def _export_crew_report(self):
        text = self._crew_report
        if not text:
            QMessageBox.information(self, "Export report", "No report to export.")
            return
        draft = self._update_crew_pdf_caption(text)
        suffix = "-draft" if draft else ""
        default = self._export_default(f"crew-report-{config.stamp()}{suffix}.md")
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
        self.btn_saved_refresh = QPushButton("Refresh")
        self.btn_saved_refresh.setToolTip("Reload the local Saved library. No feeds are fetched.")
        self.btn_saved_refresh.clicked.connect(self._render_saved)
        head.addWidget(self.btn_saved_refresh, 0, Qt.AlignVCenter)
        v.addLayout(head)

        self.lbl_saved_count = QLabel("")
        self.lbl_saved_count.setTextFormat(Qt.PlainText)
        self.lbl_saved_count.setObjectName("hint")
        self.lbl_saved_count.setWordWrap(True)
        v.addWidget(self.lbl_saved_count)

        self.saved_scroll, self.saved_layout = self._scroll_with_layout()
        self.saved_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        v.addWidget(self.saved_scroll, 1)
        self._render_saved()
        return w

    @staticmethod
    def _saved_title(item: dict) -> QLabel:
        title = str(item.get("title") or "Untitled saved item")
        label = text_label(title, "title")
        url = web_link(item.get("url"))
        if url:
            label.setTextFormat(Qt.RichText)
            label.setText(f"<a href='{html.escape(url)}' style='text-decoration:none'>{html.escape(title)}</a>")
            label.setOpenExternalLinks(True)
            label.setToolTip(url)
        return label

    def _refresh_saved_index(self):
        try:
            ids, rows = storage.get_bookmark_library(
                (("news", self.news), ("paper", self.papers), ("repo", self.repos)))
        except (OSError, TypeError, ValueError):
            return False
        self.bookmarks = set(ids)
        self._saved_rows = rows
        self._saved_aliases = {
            BL.library_key(item["kind"], item): tuple(item["ids"])
            for item in rows if item["kind"] != "past"
        }
        return True

    def _render_saved(self):
        if not hasattr(self, "saved_layout"):
            return
        refreshed = self._refresh_saved_index()
        previous_scroll = self.saved_scroll.verticalScrollBar().value()
        self._clear_layout(self.saved_layout)
        rows = getattr(self, "_saved_rows", [])
        total = len(rows)
        past = sum(row["kind"] == "past" for row in rows)
        if past:
            detailed = total - past
            summary = (f"{detailed} saved item{'s' if detailed != 1 else ''} with details · "
                       f"{past} older bookmark{'s' if past != 1 else ''} without details")
        else:
            summary = f"{total} saved item{'s' if total != 1 else ''}"
        if not refreshed:
            summary = "Could not read the Saved library. No bookmarks were changed." + (f" {summary}" if rows else "")
        self.lbl_saved_count.setText(summary)
        if not rows:
            if refreshed:
                self.saved_layout.addWidget(self._empty_label(
                    "Nothing saved yet. Save a story, paper or repository from its details panel."))
        old_section_added = False
        for item in sorted(rows, key=lambda row: row["kind"] == "past"):
            kind, bid = item["kind"], item["id"]
            if kind == "past" and not old_section_added:
                self.saved_layout.addWidget(text_label("Older bookmarks", "sourceHeading"))
                old_section_added = True
            card = self._card(False)
            lay = QHBoxLayout(card)
            lay.setContentsMargins(12, 10, 10, 10)
            lay.setSpacing(10)
            body = QVBoxLayout()
            body.setSpacing(4)
            body.addWidget(self._saved_title(item))
            meta = " · ".join(value for value in (BL.KINDS.get(kind, ""),
                                                  item["source"], item["published"][:10]) if value)
            if kind == "past":
                meta = f"Original ID: {bid}. The title/link are no longer in the local discovery cache."
            body.addWidget(text_label(meta, "meta"))
            lay.addLayout(body, 1)
            remove = QPushButton("Remove")
            remove.setAccessibleName(f"Remove bookmark {item.get('title') or bid}")
            remove.setToolTip("Remove from Saved. The original article, paper or repository is unchanged.")
            remove.clicked.connect(lambda _=False, ids=tuple(item["ids"]): self._remove_saved_ids(ids))
            lay.addWidget(remove, 0, Qt.AlignTop)
            self.saved_layout.addWidget(card)
        self.saved_scroll.verticalScrollBar().setValue(previous_scroll)
        if refreshed:
            self._sync_saved_bookmark_controls()

    def _remove_saved_ids(self, ids):
        try:
            storage.remove_bookmarks(ids)
        except (OSError, TypeError, ValueError):
            self.statusBar().showMessage("Could not remove the bookmark. Nothing was deleted.", 8000)
        self._render_saved()

    def _unmark(self, nid: str):
        # Retain the old single-ID action for compatibility with the app smoke.
        self._remove_saved_ids((nid,))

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
        self.cbo_model.setCurrentIndex(models.index(cur) if cur in models else -1)
        self.cbo_model.setMinimumWidth(230)
        self.cbo_model.setToolTip("Pick an enabled compatible OpenRouter model from My pool.")
        self.cbo_model.activated.connect(lambda _i: self._on_model_changed(self._selected_model()))
        le = self.cbo_model.lineEdit()
        if le:
            # Gõ tay = người dùng nhập id thật, nên phải lấy text, không lấy data.
            le.setPlaceholderText("Choose a model from My pool")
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
            for message_index, m in enumerate(msgs):
                if m.get("role") == "user":
                    pending_user = m.get("text", "")
                    self._append_user_msg(pending_user)
                else:
                    a = self._add_ai_msg(self.conv.get("model") or "", pending_user)
                    a.message_index = message_index
                    a.conversation_id = self.conv.get("id")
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
        if ev.type() == QEvent.Resize and obj is getattr(self, "project_rail", None):
            self._fit_project_rail()
        if ev.type() == QEvent.Resize and obj is getattr(self, "sidebar", None):
            self._fit_sidebar_brand(ev.size().width())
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
        if self._send("chat", q, q):
            self.txt_chat.clear()
            self._fit_chat_input()

    def _send(self, kind: str, user_text: str, question: str = "", *, _retry_record: dict | None = None):
        """Single entry point for every turn: save the user message, build the prompt, run the stream."""
        if self._ai_busy:
            self.statusBar().showMessage("AI is replying — press Stop or wait.", 4000)
            return False
        if storage.get_api_provider() == "openrouter":
            chosen = (_retry_record or {}).get("model") or storage.get_model()
            if not self._runnable_openrouter_model(chosen):
                self.statusBar().showMessage(
                    "Choose an enabled compatible model in Settings → Free model catalog → My pool.", 10000)
                return False
        try:
            key, model = self._creds()
        except credentials.CredentialStoreError as exc:
            self.statusBar().showMessage(f"Credential store unavailable: {exc}", 8000)
            return False
        self._set_page("ai")
        conv = self._ensure_conversation()
        if _retry_record is not None:
            if conv.get("id") != _retry_record.get("session_id"):
                return False
            messages = deepcopy(_retry_record["messages"])
            model = str(_retry_record.get("model") or model)
            max_tokens = int(_retry_record.get("max_tokens") or 3000)
        else:
            n, r, p = self._chosen()
            hist = conv.get("messages") or []
            if kind == "summary":
                messages = services.msgs_summarize(n, r, p, hist)
            elif kind == "ideas":
                messages = services.msgs_ideas(n, r, p, hist)
            else:
                messages = services.msgs_ask(services.context_lines(n, r, p), question, hist)
            length = storage.get_setting("ai_length", services.DEFAULT_LENGTH)
            max_tokens = services.LENGTH_CHOICES.get(length, 3000)
        try:
            check_content((user_text, messages), key)
        except SensitiveContentError as exc:
            self.statusBar().showMessage(str(exc), 10000)
            return False
        turn_id = uuid.uuid4().hex
        if _retry_record is None:
            # Only the latest turn in a conversation can be retried. Retire older
            # snapshots when a new request starts, bounding in-memory prompt copies.
            for old_id, old_record in list(self._turn_requests.items()):
                if old_record.get("session_id") == conv["id"]:
                    self._turn_requests.pop(old_id, None)
                    self._retry_consumed.discard(old_id)
        else:
            self._turn_requests.pop(str(_retry_record.get("turn_id")), None)
        request_record = {
            "session_id": conv["id"], "turn_id": turn_id,
            "kind": kind, "user_text": user_text, "question": question,
            "messages": deepcopy(messages), "model": model, "max_tokens": max_tokens,
        }
        self._turn_requests[turn_id] = request_record
        self._active_turn_id = turn_id
        self._retry_cmd = (kind, user_text, question)
        if not (conv.get("messages") or []):
            conv["title"] = storage.chat_title_from(question or user_text)
        conv["messages"].append({"role": "user", "text": user_text, "ts": time.time(),
                                 "turn_id": turn_id,
                                 **({"retry_of": _retry_record["turn_id"]}
                                    if _retry_record is not None else {})})
        self._append_user_msg(user_text)
        self._save_conv()
        answer = self._add_ai_msg(model, user_text)
        self._run_chat(messages, answer, key, model, kind, max_tokens)
        return True

    def _run_chat(self, messages: list, answer: AiAnswer, key: str, model: str, kind: str,
                  max_tokens: int | None = None):
        self._set_busy(True)
        self._stop_flag = {"stop": False}
        self._stats = {}
        self._cur_kind = kind
        self._cur_model = model
        self._last_answer = answer          # keep for tests / follow-up questions
        answer.set_thinking("AI is thinking…")
        self._start_pump(answer)
        if max_tokens is None:
            length = storage.get_setting("ai_length", services.DEFAULT_LENGTH)
            max_tokens = services.LENGTH_CHOICES.get(length, 3000)
        self.statusBar().showMessage("AI is replying…")
        self._run_stream(services.chat_stream, self._on_chat_done, self._on_chat_chunk,
                         messages, key, model, max_tokens,
                         lambda: self._stop_flag["stop"], self._stats,
                         on_error=lambda e: self._on_chat_failed(answer, str(e)))

    def _on_chat_chunk(self, part: str):
        """Network chunks are only stored — not drawn. _pump_tick handles display."""
        self._cur_text = part

    def _on_chat_done(self, out: str):
        self._flush_pump(out or self._cur_text)
        text = (out or "").strip()
        answer = self._cur
        turn_id = self._active_turn_id
        if answer is not None and text:
            answer.text = text
            if not answer.n_blocks:            # stream too short, no pump tick yet
                for b in chat.blocks_of(text):
                    answer.add_block(b)
        if answer is not None and not text:
            answer.add_error("AI returned empty content.")
            self._add_retry_note(answer, turn_id, "No answer for this turn yet.")
        if text and self.conv.get("id"):
            if answer is not None:
                answer.message_index = len(self.conv["messages"])
                answer.conversation_id = self.conv["id"]
            self.conv["messages"].append({"role": "assistant", "text": text, "ts": time.time(),
                                          "kind": self._cur_kind, "model": self._cur_model,
                                          "turn_id": turn_id or ""})
            self._save_conv()
        if answer is not None:
            st = self._stats or {}
            if st.get("stopped"):
                self._add_retry_note(answer, turn_id, "You stopped mid-answer.")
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
        turn_id = self._active_turn_id
        answer.add_error(err)
        self._add_retry_note(answer, turn_id, "No answer for this turn yet.")
        self._cur = None
        self._cur_stream = None
        self._set_busy(False)
        self.statusBar().showMessage(f"Error: {err}", 8000)

    def _add_retry_note(self, answer: AiAnswer, turn_id: str | None, message: str):
        if not turn_id or turn_id not in self._turn_requests:
            return
        self._last_retry_turn_id = turn_id
        answer.add_note(message, lambda t=turn_id: self._retry_turn(t), "Retry")

    def _retry_turn(self, turn_id: str):
        """Retry only this card's latest failed turn, using its original prompt snapshot.

        Attempts remain in conversation history. The latest-turn check prevents an old
        card from modifying or replaying after another turn has been sent or completed.
        """
        record = self._turn_requests.get(turn_id)
        if not record or self._ai_busy or turn_id in self._retry_consumed:
            return
        session_id = str(record["session_id"])
        if self.conv_id != session_id or self.conv.get("id") != session_id:
            return
        messages = self.conv.get("messages") or []
        if not messages or messages[-1].get("turn_id") != turn_id:
            return
        self._retry_consumed.add(turn_id)
        if not self._send(record["kind"], record["user_text"], record["question"],
                          _retry_record=record):
            self._retry_consumed.discard(turn_id)

    def _retry_last(self):
        """Compatibility wrapper for older callers; cards bind directly to a turn ID."""
        if self._last_retry_turn_id:
            self._retry_turn(self._last_retry_turn_id)

    def _prefill(self, prefix: str = ""):
        self.txt_chat.setPlainText(prefix)
        self.txt_chat.setFocus()
        self._fit_chat_input()

    def _on_model_changed(self, text: str):
        """Quick model switch on the AI page — saved immediately, no Settings trip."""
        m = (text or "").strip()
        if not m or m == storage.get_model():
            return
        if storage.get_api_provider() == "openrouter" and not self._runnable_openrouter_model(m):
            self._refresh_model_catalog_widgets()
            self.statusBar().showMessage("Choose a model that is enabled and compatible in My pool.", 6000)
            return
        storage.set_setting("custom_api_model" if storage.get_api_provider() == "custom"
                            else "openrouter_model", m)
        if hasattr(self, "lbl_model"):
            self.lbl_model.setText(f"{storage.get_api_provider()} · {m}")
        if hasattr(self, "txt_model") and storage.get_api_provider() == "openrouter":
            self.txt_model.setText(m)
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
        lead = QLabel(f"Manage model connections, research integrations and preferences for {config.APP_DISPLAY_NAME}.")
        lead.setObjectName("settingsLead")
        lead.setWordWrap(True)
        v.addWidget(lead)

        self._credential_load_errors = set()

        def read_credential(field: str, getter) -> str:
            try:
                return getter()
            except credentials.CredentialStoreError:
                # Keep the settings page usable while preventing a blank field
                # from overwriting an inaccessible but recoverable credential.
                self._credential_load_errors.add(field)
                return ""

        from . import experiment_settings as sandbox_settings
        sandbox_card = add_card(
            "Sandbox", "Run only reviewed local experiments. Turning this off blocks experiment execution; "
            "research and writing still work. Each run needs separate approval.")
        sandbox_form = add_form(sandbox_card)
        self.lbl_sandbox_settings = QLabel("")
        self.lbl_sandbox_settings.setTextFormat(Qt.PlainText)
        self.lbl_sandbox_settings.setWordWrap(True)
        self.lbl_sandbox_settings.setObjectName("settingsDescription")
        try:
            sandbox = sandbox_settings.read()
        except (OSError, ValueError):
            from dataclasses import replace as with_changes
            sandbox = with_changes(sandbox_settings.defaults(), enabled=False)
            self.lbl_sandbox_settings.setText("Saved settings could not be read. Experiments are blocked until saved.")
        self.chk_labs_sandbox = QCheckBox("Enable reviewed experiments")
        self.chk_labs_sandbox.setChecked(sandbox.enabled)
        sandbox_form.addRow(self.chk_labs_sandbox)
        self.cbo_sandbox_profile = QComboBox()
        for profile in sandbox_settings.PROFILES.values():
            self.cbo_sandbox_profile.addItem(profile.label, profile.key)
        self.cbo_sandbox_profile.setCurrentIndex(self.cbo_sandbox_profile.findData(sandbox.profile))
        add_field(sandbox_form, "Dependency profile", self.cbo_sandbox_profile)
        self.cbo_sandbox_runtime = QComboBox()
        for key, label in sandbox_settings.runtime_choices(sandbox):
            self.cbo_sandbox_runtime.addItem(label, key)
        self.cbo_sandbox_runtime.setCurrentIndex(self.cbo_sandbox_runtime.findData(sandbox.runtime))
        add_field(sandbox_form, "Local container runtime", self.cbo_sandbox_runtime)
        sandbox_hint = QLabel("Uses a pinned local image. If the chosen environment or image is missing, the "
                              "run is blocked. No automatic install, image pull or host execution.")
        sandbox_hint.setWordWrap(True)
        sandbox_hint.setObjectName("settingsDescription")
        sandbox_card.addWidget(sandbox_hint)
        from .experiment_profiles import availability_hint
        sandbox_availability = QLabel()
        sandbox_availability.setTextFormat(Qt.PlainText)
        sandbox_availability.setWordWrap(True)
        sandbox_availability.setObjectName("settingsDescription")
        def update_availability(*_):
            status = availability_hint(self.cbo_sandbox_profile.currentData(), self.cbo_sandbox_runtime.currentData())
            sandbox_availability.setText(status["message"])
        self.cbo_sandbox_profile.currentIndexChanged.connect(update_availability)
        self.cbo_sandbox_runtime.currentIndexChanged.connect(update_availability)
        update_availability()
        sandbox_card.addWidget(sandbox_availability)
        self.btn_save_sandbox = QPushButton("Save sandbox settings")
        self.btn_save_sandbox.setObjectName("settingsAction")
        self.btn_save_sandbox.setMinimumHeight(38)
        self.btn_save_sandbox.clicked.connect(self._save_sandbox_settings)
        sandbox_card.addWidget(self.btn_save_sandbox, 0, Qt.AlignLeft)
        sandbox_card.addWidget(self.lbl_sandbox_settings)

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
            "OpenRouter", "Your API key is kept in the operating-system credential store. Choose the chat model under My pool."))
        self.txt_key = QLineEdit()
        self.txt_key.setEchoMode(QLineEdit.Password)
        self.txt_key.setText(read_credential("openrouter_key", storage.get_openrouter_api_key))
        self.txt_key.setPlaceholderText("sk-or-v1-…")
        add_field(openrouter_form, "API key", self.txt_key)
        self.txt_model = QLineEdit()
        self.txt_model.setReadOnly(True)
        self.txt_model.setPlaceholderText("Select an enabled compatible model in My pool")
        self.txt_model.setText(storage.get_setting("openrouter_model", "") or "")
        add_field(openrouter_form, "Chat model ID", self.txt_model)

        from .workflow_runtime import limits
        workflow_form = add_form(add_card(
            "Workflow v1.0", "Screening uses the Reviewer model and design uses the Writer model. "
            "Each defaults to your chat model. Limits apply to the whole study, including retries."))
        requests, tokens = limits()
        self.workflow_requests = QSpinBox()
        self.workflow_requests.setRange(1, 500)
        self.workflow_requests.setValue(requests)
        self.workflow_tokens = QSpinBox()
        self.workflow_tokens.setRange(1000, 5_000_000)
        self.workflow_tokens.setSingleStep(10_000)
        self.workflow_tokens.setValue(tokens)
        add_field(workflow_form, "Maximum requests", self.workflow_requests)
        add_field(workflow_form, "Maximum tokens", self.workflow_tokens)

        custom_form = add_form(add_card(
            "Custom API provider",
            "OpenAI-compatible chat completions endpoint. Use HTTPS; localhost HTTP is allowed for local servers."))
        self.txt_custom_base = QLineEdit(storage.get_custom_api_base_url())
        self.txt_custom_base.setPlaceholderText("https://api.example.com/v1")
        self.txt_custom_base.setToolTip("Base URL, /v1 URL, or full /chat/completions endpoint")
        add_field(custom_form, "API base URL", self.txt_custom_base)
        self.txt_custom_key = QLineEdit(read_credential("custom_api_key", storage.get_custom_api_key))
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
        self.txt_gh.setText(read_credential("github_token", storage.get_github_token))
        self.txt_gh.setPlaceholderText("ghp_… (from github.com/settings/tokens)")
        add_field(integrations_form, "GitHub token", self.txt_gh)
        self.txt_aa = QLineEdit()
        self.txt_aa.setEchoMode(QLineEdit.Password)
        self.txt_aa.setText(read_credential("aa_key", storage.get_aa_key))
        self.txt_aa.setPlaceholderText("key from artificialanalysis.ai → account → API")
        self.txt_aa.setToolTip(
            "Optional. Used by the Artificial Analysis leaderboard page.\n"
            "Free, 1,000 requests/day, attribution required.")
        add_field(integrations_form, "Leaderboard key", self.txt_aa)

        models_layout = add_card(
            "Free model catalog", "Browse public OpenRouter listings separately from the models you choose to use.")
        self.chk_model_refresh = QCheckBox("Refresh the public catalog at launch and on schedule")
        self.chk_model_refresh.setToolTip(
            "This reads public metadata only. It needs no API key, does not use inference quota, "
            "and does not add models. Change the refresh interval under Advanced tools → Models and roles.")
        self.chk_model_refresh.setChecked(bool(storage.get_setting("models_auto_refresh", True)))
        self.chk_model_refresh.toggled.connect(self._set_auto_model_scan)
        models_layout.addWidget(self.chk_model_refresh)
        from .free_model_pool_ui import FreeModelPoolPanel
        self.model_pool_panel = panel = FreeModelPoolPanel()
        models_layout.addWidget(panel)
        self.btn_model_refresh = panel.scan
        self.lbl_models = panel.scan_status
        panel.scanRequested.connect(self._on_model_refresh)
        panel.addRequested.connect(lambda mid: self._update_pool_membership(mid, True, add=True))
        panel.enableRequested.connect(self._update_pool_membership)
        panel.removeRequested.connect(lambda mid: self._update_pool_membership(mid, None))
        panel.verifyRequested.connect(self._on_verify_pool_model)
        panel.useRequested.connect(self._use_pool_model_for_chat)
        self._refresh_model_pool_panel(initial=True)

        probe_layout = add_card(
            "Custom provider test", "Send a short request to the saved custom provider.")
        self.custom_probe_card = probe_layout.parentWidget()
        self.txt_probe = QLineEdit()
        self.txt_probe.setPlaceholderText("Enter an exact model ID")
        self.txt_probe.setToolTip("Enter the exact model ID for your saved custom provider.")
        self.txt_probe.setMinimumHeight(38)
        probe_layout.addWidget(self.txt_probe)
        self.btn_probe = QPushButton("Test (costs 1-2 requests)")
        self.btn_probe.setObjectName("settingsAction")
        self.btn_probe.setMinimumHeight(38)
        self.btn_probe.setToolTip("Send a short test request to the saved custom provider.")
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
        if self._credential_load_errors:
            self.lbl_saved.setText("Could not load a saved key from the OS credential store; re-enter it before saving.")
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

    @staticmethod
    def _runnable_openrouter_model(mid):
        from .model_policy import require_free_model
        try:
            require_free_model(mid)
        except ValueError:
            return False
        return True

    def _openrouter_pool_empty(self):
        return (storage.get_api_provider() == "openrouter" and
                not any(self._runnable_openrouter_model(mid) for mid in budget.FREE_MODELS))

    def _show_model_pool_settings(self):
        if "settings" in self.pages and hasattr(self, "model_pool_panel"):
            self._set_page("settings")
            self.pages["settings"].ensureWidgetVisible(self.model_pool_panel, 0, 12)

    def _refresh_model_pool_panel(self, *, initial=False):
        panel = getattr(self, "model_pool_panel", None)
        if panel is None:
            return
        from . import model_catalog
        catalog, pool = model_catalog.catalog_rows(), model_catalog.pool_rows()
        panel.set_scan_allowed(storage.get_api_provider() == "openrouter")
        panel.update_rows(catalog, pool)
        self._sync_setup_model_hint()
        panel.set_busy(getattr(self, "_model_scan_worker", None) is not None)
        if initial:
            record = storage.get_setting(model_catalog.CATALOG_KEY, {})
            checked = record.get("metadata_checked_at") if isinstance(record, dict) else None
            if catalog and type(checked) in (int, float) and checked > 0:
                stamp = dt.datetime.fromtimestamp(checked).strftime("%d/%m %H:%M")
                panel.scan_status.setText(f"Saved catalog: {len(catalog)} listed at {stamp}. Scan to update.")
            if storage.get_api_provider() != "openrouter":
                panel.scan_status.setText("Select and save OpenRouter as the active provider to scan or test models.")

    def _update_pool_membership(self, mid, enabled, *, add=False):
        from . import model_catalog
        panel = self.model_pool_panel
        try:
            if enabled is None:
                model_catalog.remove_pool_model(mid)
                label = "Removed from My pool"
            else:
                model_catalog.set_pool_model(mid, enabled=enabled)
                label = "Added to My pool" if add else "Enabled" if enabled else "Disabled"
        except (OSError, ValueError, TypeError) as exc:
            panel.show_action(f"Pool not changed: {exc}")
            self._refresh_model_pool_panel()
            return
        self._refresh_model_catalog_widgets()
        if add:
            panel.select_pool(mid)
        panel.show_action(f"{label}: {mid}")

    def _use_pool_model_for_chat(self, mid):
        panel = self.model_pool_panel
        if storage.get_api_provider() != "openrouter" or not self._runnable_openrouter_model(mid):
            panel.show_action("This model cannot be selected for OpenRouter chat.")
            return
        try:
            storage.set_setting("openrouter_model", mid)
        except (OSError, ValueError) as exc:
            panel.show_action(f"Chat model not saved: {exc}")
            return
        self._refresh_model_catalog_widgets()
        panel.show_action(f"Chat model selected: {mid}")

    def _set_model_catalog_busy(self, busy):
        panel = getattr(self, "model_pool_panel", None)
        if panel is not None:
            panel.set_busy(busy)
        button = getattr(self, "btn_labs_model_scan", None)
        if button is not None:
            button.setEnabled(not busy)

    def _model_catalog_job(self, operation, done, failed):
        if getattr(self, "_model_scan_worker", None) is not None:
            return
        worker = Worker(lambda: operation(worker.isInterruptionRequested))
        self._model_scan_worker = worker
        self._set_model_catalog_busy(True)
        worker.done.connect(done)
        worker.failed.connect(failed)

        def cleanup():
            self._model_scan_worker = None
            self._set_model_catalog_busy(False)
            if worker in self._workers:
                self._workers.remove(worker)

        worker.finished.connect(cleanup)
        self._workers.append(worker)
        worker.start()

    def _on_model_refresh(self, _checked=False, *, automatic=False):
        """Refresh public metadata only, shared by Settings, Labs and the schedule."""
        if getattr(self, "_model_scan_worker", None) is not None:
            return
        panel = getattr(self, "model_pool_panel", None)

        def status(text, detail=""):
            for name in ("lbl_models", "lbl_labs_model_catalog"):
                label = getattr(self, name, None)
                if label is not None:
                    label.setText(text)
                    label.setToolTip(detail)

        if storage.get_api_provider() != "openrouter":
            status("Select and save OpenRouter as the active provider to scan.")
            return
        if panel is not None and not automatic:
            panel.show_catalog()
        status("Scanning the public OpenRouter catalog (no API key or model requests)…")
        from .model_catalog import scan_available_models

        def done(changes):
            self._refresh_model_catalog_widgets()
            outcome = changes.get("status", "partial")
            label = {"complete": "Catalog updated", "partial": "Catalog partially updated",
                     "cancelled": "Scan stopped"}.get(outcome, "Scan finished")
            pending = len(changes.get("pending", []))
            summary = (f"{label}: {changes.get('known_count', 0)} listed, {changes.get('count', 0)} runnable in My pool, "
                       f"{pending} not tested, {len(changes.get('removed', []))} no longer listed.")
            added = ", ".join(changes.get("added", [])) or "None"
            retired = ", ".join(changes.get("removed", [])) or "None"
            status(summary, f"New listings: {added}\nNo longer listed: {retired}\nScanning did not add any pool members.")

        def failed(_error):
            status("Could not refresh the OpenRouter service. The last saved catalog and My pool were kept.")

        self._model_catalog_job(
            lambda stop: scan_available_models(automatic=automatic, should_stop=stop), done, failed)

    def _on_verify_pool_model(self, mid):
        if getattr(self, "_model_scan_worker", None) is not None:
            return
        panel = self.model_pool_panel
        if storage.get_api_provider() != "openrouter":
            panel.show_action("Select and save OpenRouter before testing compatibility.")
            return
        from .model_catalog import PoolVerificationError, verify_pool_model
        from .free_model_pool_ui import describe_verification, verification_failure_message
        if QMessageBox.question(
                self, "Test free model", f"Send one fixed compatibility test to OpenRouter for {mid}? "
                "This uses your API key and may count as one request. No workspace data is sent.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        panel.show_action(f"Testing compatibility: {mid}")

        def failure_copy(category):
            return f"{verification_failure_message(category)} Model: {mid}."

        def operation(stop):
            # Worker.failed emits str(exc); transfer only fixed status copy
            # rather than raw exceptions or the provider's response body.
            try:
                result = verify_pool_model(mid, should_stop=stop)
            except PoolVerificationError as exc:
                return failure_copy(exc.category)
            except Exception:
                return failure_copy("internal")
            if not isinstance(result, dict):
                return failure_copy("internal")
            reason = result.get("verification_reason")
            if result.get("verification") != "verified" and reason:
                return failure_copy(reason)
            return f"{describe_verification(result)}: {mid}"

        def done(message):
            self._refresh_model_catalog_widgets()
            panel.show_action(message)

        def failed(_error):
            panel.show_action(failure_copy("internal"))

        self._model_catalog_job(operation, done, failed)

    def _refresh_model_catalog_widgets(self):
        self._refresh_labs_model_role_options()
        self._refresh_model_pool_panel()
        provider, model = storage.get_api_provider(), storage.get_model()
        if hasattr(self, "cbo_model"):
            self.cbo_model.blockSignals(True)
            self.cbo_model.clear()
            if provider == "custom":
                if model:
                    self.cbo_model.addItem(model, model)
            else:
                for mid, info in budget.FREE_MODELS.items():
                    if info.chat_eligible and self._runnable_openrouter_model(mid):
                        self.cbo_model.addItem(_pretty_model_name(mid), mid)
            self.cbo_model.setCurrentIndex(self.cbo_model.findData(model))
            self.cbo_model.blockSignals(False)
        if hasattr(self, "txt_model"):
            self.txt_model.setText(storage.get_setting("openrouter_model", "") or "")
        if hasattr(self, "lbl_model"):
            if provider == "openrouter" and not self._runnable_openrouter_model(model):
                self.lbl_model.setText("OpenRouter: choose a usable model in My pool")
                self.lbl_model.setToolTip("Only enabled, compatible pool members can be used for chat.")
            else:
                self.lbl_model.setText(f"{provider} | {model}")
                self.lbl_model.setToolTip("")
        if hasattr(self, "orchestra_panel"):
            for combo in (self.orchestra_panel.writer, self.orchestra_panel.reflection):
                selected = combo.currentText()
                combo.blockSignals(True)
                combo.clear()
                for mid, info in budget.FREE_MODELS.items():
                    if info.chat_eligible and info.vision and self._runnable_openrouter_model(mid):
                        combo.addItem(mid)
                if combo.findText(selected) >= 0:
                    combo.setCurrentText(selected)
                combo.blockSignals(False)

    def _on_probe_model(self):
        """Test a model in a background worker (no UI freeze), show OK/FAIL + ms."""
        from . import services as _S
        if storage.get_api_provider() != "custom":
            self.lbl_probe.setText("Save the Custom provider settings before testing.")
            return
        mid = self.txt_probe.text().strip()
        if not mid:
            self.lbl_probe.setText("Enter a model id first.")
            return
        try:
            key = storage.get_api_key()
        except credentials.CredentialStoreError as exc:
            self.lbl_probe.setText(f"Credential store unavailable: {exc}")
            return
        if not key:
            self.lbl_probe.setText("No API key yet — paste it above and Save first.")
            return
        self.lbl_probe.setText(f"Testing {mid}…")
        self.btn_probe.setEnabled(False)

        def job():
            return _S.probe_model(mid, key)

        def ok(res: dict):
            if res.get("ok"):
                self.lbl_probe.setText(
                    f"✅ {mid} available ({res.get('ms')}ms): {res.get('text')}")
            else:
                self.lbl_probe.setText(f"❌ {mid} unavailable: {res.get('text')}")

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

    def _save_sandbox_settings(self):
        from . import experiment_settings as S
        try:
            prefs = S.save(self.chk_labs_sandbox.isChecked(), self.cbo_sandbox_profile.currentData(),
                           self.cbo_sandbox_runtime.currentData())
        except (OSError, ValueError) as exc:
            self.lbl_sandbox_settings.setText(f"Sandbox settings not saved: {exc}")
            return
        self.lbl_sandbox_settings.setText("Saved. Sandbox is on for experiments." if prefs.enabled
                                          else "Saved. Experiment execution is off.")
        self._refresh_labs_sandbox()

    def _save_settings(self):
        fields = {
            "openrouter_key": self.txt_key.text().strip(),
            "custom_api_key": self.txt_custom_key.text().strip(),
            "github_token": self.txt_gh.text().strip(),
            "aa_key": self.txt_aa.text().strip() if hasattr(self, "txt_aa") else "",
        }
        widget_names = {"openrouter_key": "txt_key", "custom_api_key": "txt_custom_key",
                        "github_token": "txt_gh", "aa_key": "txt_aa"}
        inaccessible = [field for field in self._credential_load_errors
                        if not fields.get(field) and hasattr(self, widget_names[field])]
        if inaccessible:
            message = "Credential store is unavailable. Re-enter the affected key(s) before saving."
            self.lbl_saved.setText(message)
            self.statusBar().showMessage(message, 8000)
            return
        try:
            storage.set_settings({
                **fields,
                "workflow_requests": self.workflow_requests.value(),
                "workflow_tokens": self.workflow_tokens.value(),
                "api_provider": self.cbo_provider.currentData(),
                "custom_api_base_url": self.txt_custom_base.text().strip(),
                "custom_api_model": self.txt_custom_model.text().strip(),
                "custom_api_context": int(self.txt_custom_context.text() or 128000),
                "custom_api_max_output": int(self.txt_custom_output.text() or 8192),
            })
        except credentials.CredentialStoreError as exc:
            message = f"Could not save credentials: {exc}"
            self.lbl_saved.setText(message)
            self.statusBar().showMessage(message, 8000)
            return
        # Compatibility receipts are scoped to the saved key. Changing keys
        # must remove stale verified choices from the visible routing lists.
        from .model_catalog import restore_model_pool
        restore_model_pool()
        self._refresh_model_catalog_widgets()
        self.lbl_saved.setText("Saved!")
        self._credential_load_errors.clear()
        self.statusBar().showMessage("Settings saved.", 3000)

    def _on_provider_changed(self, *_):
        if hasattr(self, "lbl_probe"):
            custom = self.cbo_provider.currentData() == "custom"
            self.custom_probe_card.setVisible(custom)
            self.lbl_probe.setText("A test uses the saved Custom base URL, key and model.")
            if custom and storage.get_api_provider() == "custom":
                self.txt_probe.setText(storage.get_model())


# Native usage display keeps Matplotlib off the startup and page-switch paths.
from .token_hud import TokenHUD
