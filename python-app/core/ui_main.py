"""Cửa sổ chính PySide6 — layout sidebar + QStackedWidget (thiết kế mới, nhánh design).

Cấu trúc:
- Thanh điều hướng bên trái thay cho tab trên đầu
- Trang mới "Đã lưu" tập hợp các tin đã bookmark
- Card tin tức: badge nguồn màu + nút lưu dạng biểu tượng
- Trang AI: nhiều cuộc trò chuyện, câu trả lời hiện theo đoạn (không in từng chữ),
  markdown dựng bằng core/md.py nên không lộ dấu thừa
"""
from __future__ import annotations
import datetime as dt
import html
import time
import unicodedata
from pathlib import Path
from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, Qt, QTimer, QUrl, QVariantAnimation, Signal,
)
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QStatusBar, QTextEdit,
    QVBoxLayout, QWidget,
)

from . import budget, chat, config, md, storage, services
from .workers import CrewWorker, Worker, StreamWorker

SOURCE_COLORS = {
    "HackerNews": "#EF9F27",
    "Dev.to": "#97C459",
    "GitHub": "#85B7EB",
    "arXiv": "#E24B4A",
    "HF Daily": "#FAC775",
    "Semantic Scholar": "#85B7EB",
    "OpenAlex": "#C9A9EC",
}

NAV_ITEMS = [
    ("news", "Tin tức"),
    ("trend", "Trending"),
    ("papers", "Papers"),
    ("ai", "AI"),
    ("crew", "Labs"),
    ("saved", "Đã lưu"),
    ("settings", "Cài đặt"),
]


def time_ago(iso) -> str:
    """'2026-01-02T10:00:00' hoặc mốc epoch (float) → '3 giờ trước'."""
    try:
        if isinstance(iso, (int, float)):
            d = dt.datetime.fromtimestamp(iso)
        else:
            d = dt.datetime.fromisoformat(str(iso).replace("Z", ""))
        if d.tzinfo is not None:
            d = d.replace(tzinfo=None)
        secs = (dt.datetime.now() - d).total_seconds()
        if secs < 60:
            return "vừa xong"
        mins = int(secs // 60)
        if mins < 60:
            return f"{mins} phút trước"
        h = mins // 60
        if h < 24:
            return f"{h} giờ trước"
        return f"{h // 24} ngày trước"
    except Exception:
        return ""


def _as_int(v) -> int:
    """Ép số an toàn — store.json dùng chung cho nhiều biến thể app nên cache
    có thể chứa kiểu/string lạ; không được để crash khi render."""
    try:
        return int(str(v).replace(",", "").strip())
    except Exception:
        return 0


def report_to_pdf(markdown_text: str, path: str) -> str:
    """Báo cáo Markdown → file PDF, làm ngay trong app (không cài thêm gì).

    Dùng lib `markdown` (đã có trong requirements) dựng HTML rồi in qua QPrinter
    của PySide6. Lỗi font tiếng Việt không xảy ra vì QPrinter dùng font hệ thống.
    Trả về đường dẫn file (raise nếu QPrinter không ghi được file).
    """
    import markdown as _md
    from PySide6.QtCore import QMarginsF
    from PySide6.QtGui import QPageLayout, QTextDocument
    from PySide6.QtPrintSupport import QPrinter
    body = _md.markdown(markdown_text or "", extensions=["fenced_code", "tables"])
    doc = QTextDocument()
    doc.setDefaultStyleSheet(
        "body{font-size:11pt;line-height:1.35}"
        "h1{font-size:18pt}h2{font-size:14pt}h3{font-size:12pt}"
        "pre,code{font-size:9pt}blockquote{color:#555}")
    doc.setHtml(f"<html><body>{body}</body></html>")
    printer = QPrinter(QPrinter.HighResolution)
    printer.setOutputFormat(QPrinter.PdfFormat)
    printer.setOutputFileName(path)
    printer.setPageMargins(QMarginsF(15, 15, 15, 15), QPageLayout.Millimeter)
    doc.print_(printer)
    if not Path(path).is_file() or Path(path).stat().st_size == 0:
        raise RuntimeError(f"QPrinter không ghi được file: {path}")
    return path


class ChatInput(QTextEdit):
    """Ô nhập nhiều dòng: Enter gửi, Shift+Enter xuống dòng (quen tay như web chat)."""

    sendRequested = Signal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Ẩn thanh cuộn dọc cho gọn — lăn chuột/phím vẫn cuộn được, ô tự co
        # giãn theo nội dung (xem _fit_chat_input) nên không cần thanh kéo.
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            self.sendRequested.emit()
            e.accept()
            return
        super().keyPressEvent(e)


class AiAnswer:
    """Một lượt trả lời AI: nhận khối markdown và hiện ra, mỗi khối MỘT LẦN.

    Khác bản cũ (vẽ lại cả nhãn mỗi 90ms → AI "in từng chữ"): ở đây chỉ thêm
    widget mới, không bao giờ sửa nội dung đã hiện. Hệ quả: không giật, không nhảy
    layout giữa chừng, và bản sao chép/đọc lại luôn khớp đúng những gì đã thấy.
    """

    def __init__(self, vbox: QVBoxLayout, model: str = "", on_crew=None):
        self._v = vbox
        self.text = ""      # toàn bộ text thô AI trả về (để lưu + copy)
        self.model = model
        self.user_text = ""  # câu hỏi đã sinh ra lượt trả lời này (để đưa sang Crew)
        self._on_crew = on_crew
        self.n_blocks = 0
        f = QFrame()
        f.setObjectName("msg_ai")
        v = QVBoxLayout(f)
        v.setContentsMargins(11, 8, 11, 9)
        v.setSpacing(5)
        head = QHBoxLayout()
        lb = QLabel("AI · " + model if model else "AI")
        lb.setObjectName("ailabel")
        head.addWidget(lb)
        head.addStretch(1)
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setObjectName("chipbtn")
        self.copy_btn.setToolTip("Copy câu trả lời (đã bỏ dấu markdown thừa)")
        self.copy_btn.clicked.connect(self.copy)
        head.addWidget(self.copy_btn)
        if on_crew is not None:
            self.crew_btn = QPushButton("→ Labs")
            self.crew_btn.setObjectName("chipbtn")
            self.crew_btn.setToolTip(
                "Đưa lượt hỏi-đáp này sang trang Labs: câu hỏi + hội thoại + "
                "các mục đang chọn thành ngữ cảnh nghiên cứu")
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

    # ---- trạng thái "đang nghĩ / đang viết" ----
    def set_thinking(self, text: str):
        """Dòng trạng thái khi chưa có khối nào kịp chốt (thay cho việc in chữ tạm)."""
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

    # ---- nội dung ----
    def add_block(self, b):
        self.n_blocks += 1
        self.set_thinking("")
        if b.kind == "code":
            l = QLabel()
            l.setObjectName("code")
            l.setTextFormat(Qt.PlainText)   # code không escape, giữ nguyên khoảng trắng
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
        l = QLabel(md.render_inline(f"**Lỗi:** {msg}"))
        l.setObjectName("msgerr")
        l.setWordWrap(True)
        l.setTextFormat(Qt.RichText)
        l.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.body.addWidget(l)
        self._notes.append("error")
        return l

    def add_note(self, msg: str, action=None, action_label: str = "Thử lại"):
        """Ghi chú nhỏ cuối câu trả lời (đã dừng, bị cắt độ dài…) + nút hành động."""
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
        self.setWindowTitle("NewsReports — Radar công nghệ")
        self.resize(1180, 780)
        # Quét model :free mới trên OpenRouter ở nền (không chặn UI, không tốn
        # quota; lỗi mạng thì im lặng dùng list chốt). Test đặt env
        # NEWSREPORTS_NO_AUTO_MODEL_REFRESH=1 để không chạm mạng.
        try:
            from .budget import refresh_models_async as _refresh_models
            _refresh_models()
        except Exception:
            pass

        self.news: list[dict] = []
        self.repos: list[dict] = []
        self.papers: list[dict] = []
        self.sel_news: set = set()
        self.sel_repos: set = set()
        self.sel_papers: set = set()
        self._papers_loaded = False
        self.bookmarks: set = set(storage.get_bookmarks())
        self._workers: list = []
        self.hn_kind = "top"
        self.trange = "daily"
        self.trend_query = ""  # rỗng = xem trending; có chữ = đang xem kết quả tìm kiếm
        # --- trạng thái AI ---
        self.conv_id: str = ""            # cuộc trò chuyện đang mở
        self.conv: dict = {}              # nội dung nó (nạp từ storage)
        self._ai_busy = False             # đang có câu trả lời chạy
        self._stop_flag = {"stop": False} # cờ cho services.chat_stream
        self._stats: dict = {}            # kết quả stream (đã dừng / bị cắt)
        self._cur: "AiAnswer | None" = None   # khối trả lời đang chạy
        self._cur_stream: chat.BlockStream | None = None
        self._queue: list = []            # khối đã chốt, chờ nhả ra (mỗi nhịp 1-2 khối)
        self._pump: QTimer | None = None  # nhịp nhả khối
        self._retry_cmd: tuple | None = None   # ("summary"/"ideas"/"chat", ...) để Thử lại
        self._last_answer: "AiAnswer | None" = None  # lượt trả lời vừa xong
        self._cur_kind = ""
        self._cur_model = ""

        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_sidebar())

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        builders = {
            "news": self._build_news_page,
            "trend": self._build_trend_page,
            "papers": self._build_papers_page,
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
        self.statusBar().showMessage("Sẵn sàng.")
        self.lbl_model = QLabel(f"OpenRouter · {storage.get_model()}")
        self.lbl_model.setObjectName("statusright")
        self.statusBar().addPermanentWidget(self.lbl_model)

        self._set_page("news")
        self.load_news(False)
        self.load_trending(False)
        # lịch sử của bản cũ (1 luồng) → 1 cuộc trò chuyện, chỉ chạy 1 lần
        migrated = storage.migrate_legacy_history()
        self._load_conversation(migrated or storage.current_conversation_id())
        self._update_count()

    # ---------- sidebar ----------
    def _build_sidebar(self) -> QFrame:
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(200)
        v = QVBoxLayout(side)
        v.setContentsMargins(12, 16, 12, 12)
        v.setSpacing(4)

        brand = QLabel("◎ NewsReports")
        brand.setObjectName("brand")
        v.addWidget(brand)
        sub = QLabel("Radar công nghệ")
        sub.setObjectName("brandsub")
        v.addWidget(sub)
        v.addSpacing(14)

        self.nav: dict[str, QPushButton] = {}
        for key, label in NAV_ITEMS:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setObjectName("nav")
            b.clicked.connect(lambda _=False, k=key: self._set_page(k))
            self.nav[key] = b
            v.addWidget(b)

        v.addStretch(1)
        btn_refresh = QPushButton("↻ Làm mới")
        btn_refresh.setObjectName("refresh")
        btn_refresh.setToolTip("Tải lại tin tức và trending")
        btn_refresh.clicked.connect(self.on_refresh_all)
        v.addWidget(btn_refresh)
        return side

    def _set_page(self, key: str):
        self.stack.setCurrentWidget(self.pages[key])
        if key == "papers" and not self._papers_loaded:
            self._papers_loaded = True
            self.load_papers(False)  # tải lần đầu khi mở trang (lazy)
        for k, b in self.nav.items():
            active = (k == key)
            b.setChecked(active)
            b.setObjectName("nav_active" if active else "nav")
            b.style().unpolish(b)
            b.style().polish(b)

    def on_refresh_all(self):
        self.load_news(True)
        self.load_trending(True)

    # ---------- helpers ----------
    def _run(self, fn, ok, *args, modal=True, **kw):
        w = Worker(fn, *args, **kw)
        w.done.connect(ok)
        w.failed.connect(lambda e: self.statusBar().showMessage(f"Lỗi: {e}", 6000))
        if modal:
            w.failed.connect(lambda e: QMessageBox.warning(self, "Lỗi", e))
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()
        return w

    def _run_stream(self, gen_fn, done, on_chunk, *args, **kw):
        """Chạy StreamWorker: on_chunk(part) khi AI trả lời dần, done(out) khi xong."""
        w = StreamWorker(gen_fn, *args, **kw)
        w.done.connect(done)
        if on_chunk:
            w.chunk.connect(on_chunk)
        w.failed.connect(lambda e: self.statusBar().showMessage(f"Lỗi: {e}", 6000))
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()
        return w

    def _update_count(self):
        n = len(self.sel_news) + len(self.sel_repos) + len(self.sel_papers)
        if hasattr(self, "lbl_count"):
            self.lbl_count.setText(f"{n} đã chọn · {len(self.bookmarks)} đã lưu")
        if hasattr(self, "btn_sum_news"):
            self.btn_sum_news.setText(f"Tóm tắt ({n})" if n else "Tóm tắt đã chọn")
        if hasattr(self, "nav"):
            self.nav["saved"].setText(f"Đã lưu · {len(self.bookmarks)}")
        self._render_ai_selected()

    def _card(self, selected: bool) -> QFrame:
        f = QFrame()
        f.setObjectName("card_selected" if selected else "card")
        return f

    def _badge(self, source: str) -> QLabel:
        c = SOURCE_COLORS.get(source, "#8B909A")
        b = QLabel(f"<span style='color:{c}'>●</span>&nbsp; {source}")
        b.setObjectName("badge")
        return b

    def _empty_label(self, text: str) -> QLabel:
        l = QLabel(text)
        l.setObjectName("desc")
        l.setWordWrap(True)
        return l
    def _clear_layout(self, lay):
        """Gỡ mọi item khỏi layout ngay (takeAt) + rời cây widget + hẹn giờ hủy.

        setParent(None) là bước quan trọng: deleteLater để yêu cầu xóa tới lúc event
        loop quay lại, nên widget vẫn còn là con của cha → nó vẫn được vẽ đè lên chỗ
        mới (ma quỷ) và findChildren vẫn thấy. Rời cha ngay là sạch thật sự.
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

    # ---------- TRANG TIN TỨC ----------
    def _build_news_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 16, 18, 12)
        v.setSpacing(10)

        head = QHBoxLayout()
        t = QLabel("Tin tức")
        t.setObjectName("pagehead")
        head.addWidget(t, 1)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("meta")
        head.addWidget(self.lbl_count, 0, Qt.AlignVCenter)
        v.addLayout(head)

        bar = QHBoxLayout()
        self.seg_news: dict[str, QPushButton] = {}
        for key, label in [("top", "Top"), ("new", "Mới"), ("best", "Hay")]:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setObjectName("seg_active" if key == "top" else "seg")
            b.clicked.connect(lambda _=False, k=key: self._set_hn_kind(k))
            self.seg_news[key] = b
            bar.addWidget(b)
        self.cbo_source = QComboBox()
        self.cbo_source.addItems(["Tất cả", "HackerNews", "Dev.to"])
        self.cbo_source.currentIndexChanged.connect(lambda _: self._render_news())
        bar.addWidget(self.cbo_source)
        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText("Tìm kiếm… (vd: AI, Rust, React)")
        self._search_timer = QTimer(self)  # debounce: đợi ngừng gõ 300ms mới lọc
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._render_news)
        self.txt_search.textChanged.connect(lambda _: self._search_timer.start(300))
        bar.addWidget(self.txt_search, 1)
        self.btn_sum_news = QPushButton("Tóm tắt đã chọn")
        self.btn_sum_news.setObjectName("primary")
        self.btn_sum_news.clicked.connect(self.on_summarize)
        bar.addWidget(self.btn_sum_news)
        v.addLayout(bar)

        self.news_scroll, self.news_layout = self._scroll_with_layout()
        v.addWidget(self.news_scroll, 1)
        return w

    def _set_hn_kind(self, k: str):
        self.hn_kind = k
        for key, b in self.seg_news.items():
            b.setChecked(key == k)
            b.setObjectName("seg_active" if key == k else "seg")
            b.style().unpolish(b)
            b.style().polish(b)
        self.load_news(True)

    def load_news(self, force: bool):
        # Có cache → hiện ngay lập tức, tải mới chạy ngầm bên dưới
        cached = storage.get_cache("news_" + self.hn_kind, 30 * 60)
        if cached:
            self.news = cached
            self._render_news()
            if not force:
                self._refresh_news_bg()
                return
        elif not force:
            self.statusBar().showMessage("Đang tải tin lần đầu…")
        else:
            self.statusBar().showMessage("Đang tải tin…")

        kind = self.hn_kind  # chốt kind để tránh race khi bấm liên tục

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
            if k != self.hn_kind:  # user đã chuyển kind khác → bỏ kết quả cũ
                return
            self.news = data
            self._render_news()
            self._render_saved()
            self.statusBar().showMessage(f"Đã tải {len(data)} tin.", 4000)

        self._run(job, ok)

    def _refresh_news_bg(self):
        """Tải ngầm, xong thì cập nhật lặng lẽ, không báo loading."""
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
            if src != "Tất cả" and n.get("source") != src:
                continue
            if q and q not in n.get("title", "").lower() and q not in (n.get("desc") or "").lower():
                continue
            out.append(n)
        return out

    def _render_news(self):
        self._clear_layout(self.news_layout)
        items = self._filtered_news()
        if not items:
            self.news_layout.addWidget(self._empty_label("Chưa có tin. Bấm “Làm mới”."))
            return
        for n in items[:80]:
            nid = n["id"]
            card = self._card(nid in self.sel_news)
            lay = QHBoxLayout(card)
            lay.setContentsMargins(12, 10, 8, 10)
            lay.setSpacing(10)
            chk = QCheckBox()
            chk.setChecked(nid in self.sel_news)
            chk.setToolTip("Chọn để AI tóm tắt")
            chk.stateChanged.connect(lambda _=0, _id=nid: self._toggle_news(_id))
            lay.addWidget(chk, 0, Qt.AlignTop)
            body = QVBoxLayout()
            body.setSpacing(2)
            t = QLabel(f"<a href='{n['url']}' style='text-decoration:none;color:#F2F4F8'>{n['title']}</a>")
            t.setObjectName("title")
            t.setWordWrap(True)
            t.setOpenExternalLinks(True)
            t.setToolTip("Mở trong trình duyệt")
            body.addWidget(t)
            mrow = QHBoxLayout()
            mrow.setSpacing(8)
            mrow.addWidget(self._badge(n["source"]))
            meta = QLabel(f"▲ {n.get('points', 0)} · {n.get('comments', 0)} bình luận · "
                          f"{n.get('author', '')} · {time_ago(n.get('published', ''))}")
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
            b_mark = QPushButton("★" if nid in self.bookmarks else "☆")
            b_mark.setObjectName("iconbtn")
            b_mark.setToolTip("Bỏ lưu" if nid in self.bookmarks else "Lưu lại")
            b_mark.clicked.connect(lambda _=False, _id=nid, _b=b_mark: self._toggle_mark(_id, _b))
            lay.addWidget(b_mark, 0, Qt.AlignTop)
            self.news_layout.addWidget(card)

    def _toggle_news(self, nid: str):
        self.sel_news.discard(nid) if nid in self.sel_news else self.sel_news.add(nid)
        self._update_count()
        self._render_news()

    def _toggle_mark(self, nid: str, btn: QPushButton):
        self.bookmarks = set(storage.toggle_bookmark(nid))
        btn.setText("★" if nid in self.bookmarks else "☆")
        btn.setToolTip("Bỏ lưu" if nid in self.bookmarks else "Lưu lại")
        self._update_count()
        self._render_saved()

    # ---------- TRANG TRENDING ----------
    def _build_trend_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 16, 18, 12)
        v.setSpacing(10)

        t = QLabel("Trending")
        t.setObjectName("pagehead")
        v.addWidget(t)

        bar = QHBoxLayout()
        self.seg_range: dict[str, QPushButton] = {}
        for key, label in [("daily", "Ngày"), ("weekly", "Tuần"), ("monthly", "Tháng")]:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setObjectName("seg_active" if key == "daily" else "seg")
            b.clicked.connect(lambda _=False, k=key: self._set_range(k))
            self.seg_range[key] = b
            bar.addWidget(b)
        self.cbo_lang = QComboBox()
        self.cbo_lang.addItems(["Mọi ngôn ngữ"] + [x for x in config.POPULAR_LANGUAGES if x])
        self.cbo_lang.currentIndexChanged.connect(lambda _: self.load_trending(True))
        bar.addWidget(self.cbo_lang)
        b_sum = QPushButton("Tóm tắt")
        b_sum.setObjectName("primary")
        b_sum.setToolTip("AI tóm tắt chi tiết các repo đã chọn")
        b_sum.clicked.connect(self.on_summarize)
        bar.addWidget(b_sum)
        b_ideas = QPushButton("Gợi ý ý tưởng")
        b_ideas.setToolTip("AI gợi ý ý tưởng từ các mục đã chọn")
        b_ideas.clicked.connect(self.on_ideas)
        bar.addWidget(b_ideas)
        bar.addStretch(1)
        v.addLayout(bar)

        srow = QHBoxLayout()
        srow.setSpacing(8)
        self.txt_repo_search = QLineEdit()
        self.txt_repo_search.setPlaceholderText("Tìm repo GitHub… (vd: rag chatbot, Enter để tìm)")
        self.txt_repo_search.returnPressed.connect(self.on_search_repos)
        srow.addWidget(self.txt_repo_search, 1)
        b_find = QPushButton("Tìm")
        b_find.setToolTip("Tìm repo theo từ khoá (GitHub Search API)")
        b_find.clicked.connect(self.on_search_repos)
        srow.addWidget(b_find)
        self.btn_repo_clear = QPushButton("✕")
        self.btn_repo_clear.setObjectName("chipbtn")
        self.btn_repo_clear.setFixedSize(26, 26)
        self.btn_repo_clear.setToolTip("Xoá tìm kiếm, về lại Trending")
        self.btn_repo_clear.clicked.connect(self.clear_repo_search)
        self.btn_repo_clear.setVisible(False)
        srow.addWidget(self.btn_repo_clear)
        v.addLayout(srow)

        self.lbl_trend_hint = QLabel("Ngày: repo phổ biến có cập nhật mới. Tuần/Tháng: repo tạo gần đây nhiều sao nhất.")
        self.lbl_trend_hint.setObjectName("hint")
        self.lbl_trend_hint.setWordWrap(True)
        v.addWidget(self.lbl_trend_hint)

        self.trend_scroll, self.trend_layout = self._scroll_with_layout()
        v.addWidget(self.trend_scroll, 1)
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
        lang = "" if self.cbo_lang.currentText() == "Mọi ngôn ngữ" else self.cbo_lang.currentText()
        key = f"trend_v4_{self.trange}_{lang or 'all'}"  # v4: scrape trang trending thật; v3 bị biến thể khác dùng schema lạ
        rng, lg = self.trange, lang  # chốt để tránh race
        token = storage.get_github_token()

        def job():
            data = services.fetch_trending(rng, lg, 25, token)
            storage.set_cache(key, data)
            return rng, lg, data

        def ok(res):
            k, l, data = res
            if k != self.trange:
                return
            cur = "" if self.cbo_lang.currentText() == "Mọi ngôn ngữ" else self.cbo_lang.currentText()
            if l != cur:
                return
            self.repos = data
            self._render_trending()
            self.statusBar().showMessage(f"Đã tải {len(data)} repo.", 4000)

        cached = storage.get_cache(key, 60 * 60)
        if cached:
            self.repos = cached
            self._render_trending()
            if not force:
                self._run(job, ok)  # refresh ngầm
                return
        else:
            self.statusBar().showMessage("Đang tải trending…")
        self._run(job, ok)

    def _sync_search_mode(self):
        """Cập nhật nút ✕ + dòng hint theo đang xem trending hay kết quả tìm kiếm."""
        searching = bool(self.trend_query)
        self.btn_repo_clear.setVisible(searching)
        if searching:
            self.lbl_trend_hint.setText(
                f"Kết quả tìm kiếm cho “{self.trend_query}” (sắp theo sao). "
                "Bấm ✕ để về lại Trending.")
        else:
            self.lbl_trend_hint.setText(
                "Ngày: repo phổ biến có cập nhật mới. Tuần/Tháng: repo tạo gần đây nhiều sao nhất.")

    def on_search_repos(self):
        q = self.txt_repo_search.text().strip()
        if not q:
            return
        if q == self.trend_query:
            return  # đang xem đúng kết quả này rồi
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
        """Lỗi hiện ngay trong danh sách (không bật dialog giữa lúc đang tìm)."""
        self._clear_layout(self.trend_layout)
        err = self._empty_label(f"Tìm repo lỗi: {e}\nThử từ khoá khác hoặc kiểm tra mạng.")
        err.setStyleSheet("color: #F09595;")
        self.trend_layout.addWidget(err)
        self.statusBar().showMessage(f"Lỗi: {e}", 10000)

    def _load_repo_search(self, force: bool):
        q = self.trend_query
        lang = "" if self.cbo_lang.currentText() == "Mọi ngôn ngữ" else self.cbo_lang.currentText()
        key = f"reposearch_v1_{q.lower()}_{lang or 'all'}"
        token = storage.get_github_token()

        def job():
            data = services.search_repos(q, lang, 25, token)
            storage.set_cache(key, data)
            return q, lang, data

        def ok(res):
            qq, l, data = res
            if qq != self.trend_query:  # user đã tìm từ khác / đã thoát tìm kiếm
                return
            cur = "" if self.cbo_lang.currentText() == "Mọi ngôn ngữ" else self.cbo_lang.currentText()
            if l != cur:
                return
            self.repos = data
            self._render_trending()
            if data:
                self.statusBar().showMessage(f"Tìm thấy {len(data)} repo cho “{qq}”.", 4000)
            else:
                self.statusBar().showMessage(f"Không có repo nào khớp “{qq}”.", 6000)

        cached = storage.get_cache(key, 30 * 60)
        if cached:
            self.repos = cached
            self._render_trending()
            if not force:
                return
        else:
            self.statusBar().showMessage(f"Đang tìm “{q}”…")
        w = self._run(job, ok, modal=False)
        w.failed.connect(lambda e: self._trend_error(str(e)))

    def _render_trending(self):
        self._clear_layout(self.trend_layout)
        if not self.repos:
            if self.trend_query:
                self.trend_layout.addWidget(self._empty_label(
                    f"Không có repo nào khớp “{self.trend_query}”.\nThử từ khoá khác hoặc bỏ lọc ngôn ngữ."))
            else:
                self.trend_layout.addWidget(self._empty_label("Chưa có repo. Bấm “Làm mới”."))
            return
        for idx, r in enumerate(self.repos, 1):
            rid = r["id"]
            card = self._card(rid in self.sel_repos)
            lay = QHBoxLayout(card)
            lay.setContentsMargins(12, 10, 12, 10)
            lay.setSpacing(10)
            chk = QCheckBox()
            chk.setChecked(rid in self.sel_repos)
            chk.setToolTip("Chọn để AI gợi ý ý tưởng")
            chk.stateChanged.connect(lambda _=0, _id=rid: self._toggle_repo(_id))
            lay.addWidget(chk, 0, Qt.AlignTop)
            body = QVBoxLayout()
            body.setSpacing(2)
            t = QLabel(f"<a href='{r['url']}' style='text-decoration:none;color:#F2F4F8'>"
                       f"#{idx} {r['full_name']}</a>")
            t.setObjectName("title")
            t.setOpenExternalLinks(True)
            t.setWordWrap(True)
            t.setToolTip("Mở trên GitHub")
            body.addWidget(t)
            if r.get("desc"):
                d = QLabel(r["desc"][:220])
                d.setObjectName("desc")
                d.setWordWrap(True)
                body.addWidget(d)
            mrow = QHBoxLayout()
            mrow.setSpacing(8)
            mrow.addWidget(self._badge("GitHub"))
            _period_vn = {"today": "hôm nay", "this week": "tuần này", "this month": "tháng này"}
            note = ""
            if _as_int(r.get("stars_period")):
                note = (f" · <span style='color:#378ADD'>+{_as_int(r['stars_period']):,}</span> "
                        f"sao {_period_vn.get(str(r.get('period')), 'hôm nay')}")
            meta = QLabel(f"⭐ {_as_int(r.get('stars', 0)):,}{note} · "
                          f"⑂ {_as_int(r.get('forks', 0)):,} · {r.get('lang', '?')}")
            meta.setObjectName("meta")
            mrow.addWidget(meta)
            mrow.addStretch(1)
            body.addLayout(mrow)
            lay.addLayout(body, 1)
            self.trend_layout.addWidget(card)

    def _toggle_repo(self, rid):
        self.sel_repos.discard(rid) if rid in self.sel_repos else self.sel_repos.add(rid)
        self._update_count()
        self._render_trending()

    # ---------- TRANG PAPERS ----------
    def _build_papers_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 16, 18, 12)
        v.setSpacing(10)

        head = QHBoxLayout()
        t = QLabel("Papers")
        t.setObjectName("pagehead")
        head.addWidget(t, 1)
        self.lbl_papers_info = QLabel("")
        self.lbl_papers_info.setObjectName("meta")
        head.addWidget(self.lbl_papers_info, 0, Qt.AlignVCenter)
        v.addLayout(head)

        bar = QHBoxLayout()
        self.cbo_psource = QComboBox()
        self._paper_sources = {
            "arXiv — mới nhất": "arxiv",
            "HF Daily — hot trong ngày": "hf",
            "Semantic Scholar — nhiều trích dẫn": "semantic",
            "OpenAlex — nhiều trích dẫn": "openalex",
        }
        for label in self._paper_sources:
            self.cbo_psource.addItem(label)
        bar.addWidget(self.cbo_psource)
        self.cbo_ptopic = QComboBox()
        self.cbo_ptopic.addItem("Chủ đề gợi ý…")
        for label in config.RESEARCH_TOPICS:
            self.cbo_ptopic.addItem(label)
        self.cbo_ptopic.setToolTip("Chọn chủ đề gợi ý — tự điền vào ô tìm kiếm và tải luôn")
        self.cbo_ptopic.activated.connect(self._on_topic_pick)
        bar.addWidget(self.cbo_ptopic)
        self.txt_pquery = QLineEdit()
        self.txt_pquery.setPlaceholderText("Chủ đề… (vd: LLM, RAG, diffusion)")
        self.txt_pquery.returnPressed.connect(lambda: self.load_papers(True))
        bar.addWidget(self.txt_pquery, 1)
        self.cbo_pyear = QComboBox()
        self.cbo_pyear.addItems(["Tất cả", "2026", "2025-2026", "2024-2025", "2023-2024"])
        bar.addWidget(self.cbo_pyear)
        self.b_load = QPushButton("Tải papers")
        self.b_load.setObjectName("primary")
        self.b_load.clicked.connect(lambda: self.load_papers(True))
        bar.addWidget(self.b_load)
        v.addLayout(bar)

        hint = QLabel("Tick chọn paper rồi sang trang AI bấm “Tóm tắt” — hoặc mở PDF trực tiếp từ thẻ.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self.papers_scroll, self.papers_layout = self._scroll_with_layout()
        v.addWidget(self.papers_scroll, 1)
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
        # feedback rõ: nút khóa + nhãn "Đang tải…" trong lúc gọi mạng (arXiv có thể chậm 5-15s)
        self.statusBar().showMessage("Đang tải papers…")
        self.lbl_papers_info.setText("Đang tải…")
        self.b_load.setEnabled(False)
        self.b_load.setText("Đang tải…")

        def job():
            data = services.fetch_research(src, query, 25, year)
            storage.set_cache(key, data)
            return data

        def done():
            self.b_load.setEnabled(True)
            self.b_load.setText("Tải papers")

        def ok(data):
            done()
            cur = (self._paper_sources.get(self.cbo_psource.currentText(), ""),
                   self.txt_pquery.text().strip(),
                   self.cbo_pyear.currentText())
            if cur != (src, query, year):  # user đã đổi điều kiện → bỏ kết quả cũ
                self.statusBar().showMessage("Đã bỏ kết quả (điều kiện tìm đã đổi).", 4000)
                return
            self.papers = data
            self._render_papers()
            if data:
                self.statusBar().showMessage(f"Đã tải {len(data)} paper.", 4000)
            else:
                self.lbl_papers_info.setText("0 paper — thử chủ đề khác hoặc bỏ lọc năm")
                self.statusBar().showMessage("Không có paper nào cho chủ đề này.", 6000)

        w = self._run(job, ok, modal=False)
        w.failed.connect(lambda e: self._papers_failed(str(e)))

    def _papers_failed(self, e: str):
        self.b_load.setEnabled(True)
        self.b_load.setText("Tải papers")
        self.lbl_papers_info.setText("Lỗi tải papers — xem thanh trạng thái")
        self._clear_layout(self.papers_layout)
        err = self._empty_label(f"Lỗi tải papers: {e}\nThử bấm lại, đổi nguồn (arXiv/HF), hoặc kiểm tra mạng.")
        err.setStyleSheet("color: #F09595;")
        self.papers_layout.addWidget(err)
        self.statusBar().showMessage(f"Lỗi: {e}", 10000)

    def _render_papers(self):
        self._clear_layout(self.papers_layout)
        if not self.papers:
            self.papers_layout.addWidget(self._empty_label("Chưa có paper. Bấm “Tải papers” hoặc đổi chủ đề."))
            self.lbl_papers_info.setText("")
            return
        total = len(self.papers)
        n_sel = sum(1 for x in self.papers if x["id"] in self.sel_papers)
        self.lbl_papers_info.setText(f"{total} paper · {n_sel} đã chọn")
        for p in self.papers[:50]:
            pid = p["id"]
            card = self._card(pid in self.sel_papers)
            lay = QHBoxLayout(card)
            lay.setContentsMargins(12, 10, 8, 10)
            lay.setSpacing(10)
            chk = QCheckBox()
            chk.setChecked(pid in self.sel_papers)
            chk.setToolTip("Chọn để AI tóm tắt / gợi ý ý tưởng")
            chk.stateChanged.connect(lambda _=0, _id=pid: self._toggle_paper(_id))
            lay.addWidget(chk, 0, Qt.AlignTop)
            body = QVBoxLayout()
            body.setSpacing(2)
            url = p.get("url") or ""
            title = html.escape(p.get("title", ""))
            if url:
                t = QLabel(f"<a href='{url}' style='text-decoration:none;color:#F2F4F8'>{title}</a>")
                t.setOpenExternalLinks(True)
                t.setToolTip("Mở trang paper")
            else:
                t = QLabel(title)
            t.setObjectName("title")
            t.setWordWrap(True)
            body.addWidget(t)
            authors = p.get("authors") or []
            au = ", ".join(a for a in authors[:3] if a) + ("…" if len(authors) > 3 else "")
            year = (p.get("published") or "")[:4]
            bits = [au, year] if au or year else []
            if _as_int(p.get("citations")):
                bits.append(f"{_as_int(p['citations']):,} trích dẫn")
            if _as_int(p.get("upvotes")):
                bits.append(f"{_as_int(p['upvotes']):,} upvotes")
            if p.get("venue"):
                bits.append(p["venue"])
            mrow = QHBoxLayout()
            mrow.setSpacing(8)
            mrow.addWidget(self._badge(p.get("source", "arXiv")))
            meta = QLabel(html.escape(" · ".join(bits)))
            meta.setObjectName("meta")
            mrow.addWidget(meta)
            mrow.addStretch(1)
            body.addLayout(mrow)
            if p.get("abstract"):
                d = QLabel(p["abstract"][:220])
                d.setObjectName("desc")
                d.setWordWrap(True)
                body.addWidget(d)
            lay.addLayout(body, 1)
            if p.get("pdf_url"):
                b_pdf = QPushButton("PDF ↗")
                b_pdf.setObjectName("chipbtn")
                b_pdf.setToolTip("Mở file PDF")
                b_pdf.clicked.connect(lambda _=False, _u=p["pdf_url"]: QDesktopServices.openUrl(QUrl(_u)))
                lay.addWidget(b_pdf, 0, Qt.AlignTop)
            b_mark = QPushButton("★" if pid in self.bookmarks else "☆")
            b_mark.setObjectName("iconbtn")
            b_mark.setToolTip("Bỏ lưu" if pid in self.bookmarks else "Lưu paper vào Đã lưu")
            b_mark.clicked.connect(lambda _=False, _id=pid, _b=b_mark: self._toggle_mark(_id, _b))
            lay.addWidget(b_mark, 0, Qt.AlignTop)
            self.papers_layout.addWidget(card)

    def _toggle_paper(self, pid: str):
        self.sel_papers.discard(pid) if pid in self.sel_papers else self.sel_papers.add(pid)
        self._update_count()
        self._render_papers()

    # ---------- TRANG CREW (nghiên cứu tự động nhiều agent) ----------
    def _build_crew_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 14, 18, 10)
        v.setSpacing(8)

        head = QHBoxLayout()
        t = QLabel("Labs · nghiên cứu khoa học")
        t.setObjectName("pagehead")
        head.addWidget(t, 1)
        self.lbl_quota = QLabel("…")
        self.lbl_quota.setObjectName("meta")
        head.addWidget(self.lbl_quota, 0, Qt.AlignVCenter)
        b_q = QPushButton("Làm mới hạn mức")
        b_q.setObjectName("chipbtn")
        b_q.setToolTip("Đọc số request còn lại thật từ OpenRouter (không tốn request)")
        b_q.clicked.connect(self._refresh_quota)
        head.addWidget(b_q, 0, Qt.AlignVCenter)
        v.addLayout(head)

        self.txt_question = ChatInput()
        self.txt_question.setObjectName("chatinput")
        self.txt_question.setPlaceholderText(
            "Câu hỏi nghiên cứu khoa học, vd: “So sánh cơ chế attention cục bộ và toàn cục trong Transformer cho tài liệu dài?”")
        self.txt_question.setFixedHeight(62)
        self.txt_question.sendRequested.connect(self._on_crew_start)
        v.addWidget(self.txt_question)

        # chỉ báo ngữ cảnh từ trang chat (ẩn khi không có)
        ctx_row = QHBoxLayout()
        ctx_row.setSpacing(6)
        self.lbl_crew_ctx = QLabel("")
        self.lbl_crew_ctx.setObjectName("selhint")
        self.lbl_crew_ctx.setWordWrap(True)
        ctx_row.addWidget(self.lbl_crew_ctx, 1)
        self.btn_crew_ctx_clear = QPushButton("✕")
        self.btn_crew_ctx_clear.setObjectName("chipx")
        self.btn_crew_ctx_clear.setFixedSize(18, 18)
        self.btn_crew_ctx_clear.setToolTip("Bỏ ngữ cảnh từ chat")
        self.btn_crew_ctx_clear.clicked.connect(self._clear_crew_context)
        ctx_row.addWidget(self.btn_crew_ctx_clear, 0, Qt.AlignTop)
        self.crew_ctx_row = QWidget()
        self.crew_ctx_row.setLayout(ctx_row)
        self.crew_ctx_row.setVisible(False)
        v.addWidget(self.crew_ctx_row)
        self._crew_pending_ctx = ""
        self._crew_pending_seeds: list = []

        opts1 = QHBoxLayout()
        opts1.setSpacing(10)

        self.cbo_kind = QComboBox()
        self.cbo_kind.addItems(["Bài báo khoa học", "Nghiên cứu", "Tổng quan nghiên cứu",
                                "Dự báo tương lai"])
        _kind_saved = storage.get_setting("crew_task_kind", "paper")
        self.cbo_kind.setCurrentIndex(
            {"paper": 0, "research": 1, "survey": 2, "forecast": 3}.get(_kind_saved, 0))
        self.cbo_kind.setToolTip(
            "Loại nhiệm vụ: Bài báo khoa học (khung bài báo khoa học, phân tích tài liệu) · "
            "Nghiên cứu (phân tích đa chiều) · Tổng quan nghiên cứu · Dự báo tương lai.")
        self.cbo_kind.setFixedWidth(160)
        self.cbo_kind.currentIndexChanged.connect(
            lambda i: storage.set_setting(
                "crew_task_kind",
                ["paper", "research", "survey", "forecast"][max(0, i) % 4]))
        opts1.addWidget(self.cbo_kind)

        # Chế độ ngân sách (Eco/Balanced/Premium)
        self.cbo_budget = QComboBox()
        self.cbo_budget.addItems(["Eco", "Balanced", "Premium"])
        _mode_saved = storage.get_setting("crew_budget_mode", "balanced")
        self.cbo_budget.setCurrentIndex(
            {"eco": 0, "balanced": 1, "premium": 2}.get(_mode_saved, 1))
        self.cbo_budget.setToolTip(
            "Eco: nhanh ~55 requests, không gap/verify/ensemble. "
            "Balanced: ~80 requests + gap detection. "
            "Premium: ~120 requests + verify/taxonomy/ensemble/reasoning.")
        self.cbo_budget.setFixedWidth(110)
        self.cbo_budget.currentIndexChanged.connect(
            lambda i: storage.set_setting(
                "crew_budget_mode", ["eco", "balanced", "premium"][max(0, i) % 3]))
        opts1.addWidget(self.cbo_budget)

        self.spin_papers = QComboBox()
        self.spin_papers.addItems([f"{n} paper" for n in (4, 6, 8, 12, 16)])
        self.spin_papers.setCurrentIndex(2)
        self.spin_papers.setToolTip("Số paper tối đa giữ lại sau khi lọc")
        self.spin_papers.setFixedWidth(110)
        opts1.addWidget(self.spin_papers)

        opts1.addStretch(1)
        self.btn_crew_run = QPushButton("▶  Chạy Labs")
        self.btn_crew_run.setObjectName("primary")
        self.btn_crew_run.clicked.connect(self._on_crew_start)
        opts1.addWidget(self.btn_crew_run)
        self.btn_crew_stop = QPushButton("Dừng")
        self.btn_crew_stop.setObjectName("danger")
        self.btn_crew_stop.setEnabled(False)
        self.btn_crew_stop.clicked.connect(self._on_crew_stop)
        opts1.addWidget(self.btn_crew_stop)
        v.addLayout(opts1)

        opts2 = QHBoxLayout()
        opts2.setSpacing(10)
        self.chk_deep = QCheckBox("Deep (pool ~150)")
        self.chk_deep.setToolTip(
            "TẮT (mặc định): pool ~30, judge 1-2 request. BẬT: mỗi nguồn tra 18 "
            "(pool ~150 sau khử trùng) + triage bằng mercury-decide trước vòng judge.")
        self.chk_deep.setChecked(bool(storage.get_setting("crew_deep", False)))
        self.chk_deep.toggled.connect(
            lambda on: storage.set_setting("crew_deep", bool(on)))
        opts2.addWidget(self.chk_deep)

        self.chk_reason = QCheckBox("Hiện suy nghĩ AI")
        self.chk_reason.setToolTip(
            "TẮT (mặc định): mỗi bước chỉ hiện tiêu đề + model + token. BẬT: hiện thêm "
            "suy nghĩ (reasoning) và câu trả lời thô của từng bước ngay khi chạy.")
        self.chk_reason.setChecked(bool(storage.get_setting("crew_want_reasoning", False)))
        self.chk_reason.toggled.connect(
            lambda on: storage.set_setting("crew_want_reasoning", bool(on)))
        opts2.addWidget(self.chk_reason)

        self.chk_power = QCheckBox("max")
        self.chk_power.setToolTip(
            "Chế độ max: mọi vai trò dùng effort=high và ngân sách token tối đa. "
            "Bộ lọc chống bịa vẫn bật.")
        self.chk_power.setChecked(bool(storage.get_setting("crew_power", False)))
        opts2.addWidget(self.chk_power)

        self.spin_pow_cap = QComboBox()
        self.spin_pow_cap.addItems(["8k", "16k", "32k", "64k"])
        self.spin_pow_cap.setCurrentIndex(2)
        self.spin_pow_cap.setFixedWidth(80)
        self.spin_pow_cap.setToolTip("Trần ngân sách trả lời mỗi bước khi bật max (token)")
        opts2.addWidget(self.spin_pow_cap)

        self.spin_pow_time = QComboBox()
        self.spin_pow_time.addItems(["10", "15", "30", "60"])
        self.spin_pow_time.setCurrentIndex(1)
        self.spin_pow_time.setFixedWidth(80)
        self.spin_pow_time.setToolTip("Trần thời gian chờ mỗi bước khi bật max (phút)")
        opts2.addWidget(self.spin_pow_time)
        opts2.addStretch(1)
        v.addLayout(opts2)

        def _toggle_pow(on: bool):
            self.spin_pow_cap.setEnabled(on)
            self.spin_pow_time.setEnabled(on)
        self.chk_power.toggled.connect(_toggle_pow)
        _toggle_pow(self.chk_power.isChecked())

        self.crew_timeline = QLabel("Chưa chạy lần nào. Labs gồm các vai trò: tìm paper → "
                                    "tổng hợp phương pháp → phân tích dẫn chứng → phản biện → "
                                    "viết báo cáo khoa học → bình duyệt (peer review).")
        self.crew_timeline.setObjectName("crewtimeline")
        self.crew_timeline.setWordWrap(True)
        # Nhãn dài không được đẩy chiều rộng tối thiểu của trang (màn hình
        # 1920x1080: cửa sổ mặc định 1180px phải vừa, không clip control).
        self.crew_timeline.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.crew_timeline.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.crew_timeline)

        self.crew_scroll, self.crew_layout = self._scroll_with_layout()
        v.addWidget(self.crew_scroll, 1)

        foot = QHBoxLayout()
        self.lbl_crew_dir = QLabel("")
        self.lbl_crew_dir.setObjectName("hint")
        foot.addWidget(self.lbl_crew_dir, 1)
        b_open = QPushButton("Mở thư mục kết quả")
        b_open.setObjectName("chipbtn")
        b_open.clicked.connect(self._open_crew_dir)
        foot.addWidget(b_open, 0)
        b_exp = QPushButton("Xuất báo cáo .md")
        b_exp.setObjectName("chipbtn")
        b_exp.clicked.connect(lambda: self._export_crew_report())
        foot.addWidget(b_exp, 0)
        b_pdf = QPushButton("Xuất PDF")
        b_pdf.setObjectName("chipbtn")
        b_pdf.setToolTip("Xuất báo cáo ra file PDF (làm ngay trong app, không cần cài thêm)")
        b_pdf.clicked.connect(lambda: self._export_crew_pdf())
        foot.addWidget(b_pdf, 0)
        v.addLayout(foot)

        self._crew_stop_flag = {"stop": False}
        self._crew_worker = None
        self._crew_run_dir = ""
        self._crew_report = ""
        self._crew_kind = storage.get_setting("crew_task_kind", "research")
        self._render_quota_bar()
        return w

    # ---------- hạn mức ----------
    def _render_quota_bar(self):
        s = budget.BUDGET.snapshot()
        used, cap = s["calls"], s["cap"]
        left = s["crew_remaining"]
        # Nhãn ngắn để vừa header; chi tiết đầy đủ nằm ở tooltip (hover).
        # Nhãn ngắn để vừa header; chi tiết đầy đủ nằm ở tooltip (hover).
        self.lbl_quota.setText(f"UTC <b>{used}</b>/{cap} · labs <b>{left}</b>")
        detail = [f"Hôm nay (UTC) {used}/{cap} request",
                  f"còn cho labs {left}",
                  f"phần chat giữ lại {s['chat_reserve']}"]
        if s.get("server_remaining") is not None:
            detail.append(f"OpenRouter báo còn {s['server_remaining']}")
        if s.get("reset_at_utc"):
            detail.append(f"reset {s['reset_at_utc']}")
        bm = s.get("by_model") or {}
        if bm:
            top = sorted(bm.items(), key=lambda kv: -kv[1])[:3]
            detail.append(" · ".join(f"{k.split('/')[-1][:18]} ×{v}" for k, v in top))
        self.lbl_quota.setToolTip("\n".join(detail))
        if s.get("save_failed"):
            # mất bộ đếm = không còn biết còn bao nhiêu request → phải báo đỏ
            self.lbl_quota.setText(self.lbl_quota.text() +
                                   f"  ⚠ KHÔNG LƯU ĐƯỢC BỘ ĐẾM ({s.get('save_error', '')})")
            self.lbl_quota.setStyleSheet("color:#F09595;")
        elif left <= 30:
            self.lbl_quota.setStyleSheet("color:#F09595;")
        elif used > 0.6 * cap:
            self.lbl_quota.setStyleSheet("color:#EF9F27;")
        else:
            self.lbl_quota.setStyleSheet("")

    def _refresh_quota(self):
        key = storage.get_api_key()
        if not key:
            self.statusBar().showMessage("Chưa có API key — mục Cài đặt.", 5000)
            return
        self.statusBar().showMessage("Đang đọc hạn mức…")
        def job():
            return budget.BUDGET.refresh_quota(key)

        def ok(_snap):
            self._render_quota_bar()
            self.statusBar().showMessage("Đã cập nhật hạn mức.", 4000)

        w = self._run(job, ok, modal=False)
        w.failed.connect(lambda e: self.statusBar().showMessage(f"Không đọc được hạn mức: {e}", 6000))
        self._render_quota_bar()

    # ---------- chạy ----------
    def _on_crew_start(self):
        if self._crew_worker is not None and self._crew_worker.isRunning():
            self.statusBar().showMessage("Labs đang chạy — bấm Dừng trước.", 4000)
            return
        q = self.txt_question.toPlainText().strip()
        if len(q) < 8:
            QMessageBox.information(self, "Labs", "Nhập câu hỏi nghiên cứu (ít nhất vài từ).")
            return
        key = storage.get_api_key()
        if not key:
            QMessageBox.information(self, "Labs", "Chưa có OpenRouter API key — vào mục Cài đặt.")
            return
        if budget.BUDGET.remaining("crew") <= 0:
            QMessageBox.warning(
                self, "Hết hạn mức",
                f"Đã dùng {budget.BUDGET.day_used}/{budget.BUDGET.day_cap} request hôm nay.\n"
                f"Quota reset lúc {budget.reset_countdown()} — 0h UTC là 7h sáng giờ Việt Nam.")
            return
        allow = False
        storage.set_setting("crew_allow_run", False)
        power = self.chk_power.isChecked()
        storage.set_setting("crew_power", power)
        timeout_s = 120
        max_papers = [4, 6, 8, 12, 16][self.spin_papers.currentIndex()]
        power_cap = [8192, 16384, 32768, 65536][self.spin_pow_cap.currentIndex()]
        power_step = [600, 900, 1800, 3600][self.spin_pow_time.currentIndex()]

        self._crew_stop_flag = {"stop": False}
        self._clear_layout(self.crew_layout)
        self._crew_timeline_lines = []
        self.crew_timeline.setText("Đang khởi động…")
        self.btn_crew_run.setEnabled(False)
        self.btn_crew_stop.setEnabled(True)
        self.txt_question.setReadOnly(True)
        chat_ctx = getattr(self, "_crew_pending_ctx", "") or ""
        seeds = list(getattr(self, "_crew_pending_seeds", "") or [])
        task_kind = ["paper", "research", "survey", "forecast"][
            max(0, self.cbo_kind.currentIndex()) % 4]
        self._crew_kind = task_kind  # để đọc đúng artifact khi xong
        want_reasoning = self.chk_reason.isChecked()
        deep = self.chk_deep.isChecked()
        budget_mode = ["eco", "balanced", "premium"][
            max(0, self.cbo_budget.currentIndex()) % 3]
        w = CrewWorker(q, key, self._crew_stop_flag, allow_run=False,
                       timeout_s=timeout_s, max_papers=max_papers,
                       power=power, power_cap=power_cap, power_step_timeout=power_step,
                       chat_context=chat_ctx, seed_papers=seeds,
                       task_kind=task_kind, want_reasoning=want_reasoning,
                       deep=deep, budget_mode=budget_mode)
        if chat_ctx or seeds:
            self._crew_timeline_lines = [
                f"Ngữ cảnh từ chat ({len(chat_ctx)} ký tự"
                + (f", {len(seeds)} mục đã chọn" if seeds else "") + ")"]
            self.crew_timeline.setText("<br>".join(self._crew_timeline_lines))
        self._clear_crew_context()
        w.step.connect(self._on_crew_step)
        w.done.connect(self._on_crew_done)
        self._crew_worker = w
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()
        self.statusBar().showMessage("Labs đang chạy — theo dõi tiến độ bên dưới.")

    def _on_crew_stop(self):
        if self._crew_worker is None:
            return
        self._crew_stop_flag["stop"] = True
        self.statusBar().showMessage("Đang dừng (chờ bước hiện tại xong)…", 5000)
        self.btn_crew_stop.setEnabled(False)

    def _clear_crew_context(self):
        """Bỏ ngữ cảnh từ chat đã gắn vào trang Labs."""
        self._crew_pending_ctx = ""
        self._crew_pending_seeds = []
        self.lbl_crew_ctx.setText("")
        self.crew_ctx_row.setVisible(False)

    def _send_to_crew(self, answer):
        """Nút → Labs trên 1 câu trả lời: mang câu hỏi + hội thoại + mục đã chọn
        sang trang Labs làm ngữ cảnh nghiên cứu (không ghi đè câu hỏi có sẵn
        nếu người dùng đã gõ)."""
        if self._ai_busy:
            self.statusBar().showMessage("AI đang trả lời — chờ xong rồi đưa sang Labs.", 4000)
            return
        ai_text = (getattr(answer, "text", "") or "").strip()
        if not ai_text:
            return
        user_text = (getattr(answer, "user_text", "") or "").strip()
        if not user_text:
            # mở lại từ lịch sử cũ mà cặp user/assistant lệch nhau
            for m in reversed(self.conv.get("messages") or []):
                if m.get("role") == "user" and (m.get("text") or "").strip():
                    user_text = m["text"].strip()
                    break
        # ngữ cảnh: vài lượt gần nhất (cũ → mới) + câu trả lời hiện tại
        turns = []
        for m in (self.conv.get("messages") or [])[-6:]:
            who = "Bạn" if m.get("role") == "user" else "AI"
            t = (m.get("text") or "").strip()
            if t:
                turns.append(f"{who}: {t[:1200]}")
        if ai_text not in "\n".join(turns[-2:]):
            turns.append(f"AI: {ai_text[:2000]}")
        n, r, p = self._chosen()
        seeds = list(n) + list(r) + list(p)
        if seeds:
            lines = ["Mục đã chọn trong app lúc đưa sang:"]
            lines += [f"- [tin] {x['title']} ({x['url']})" for x in n]
            lines += [f"- [repo] {x['full_name']}: {x.get('desc') or ''} ({x['url']})"
                      for x in r]
            lines += [f"- [paper] {x['title']} — {(x.get('abstract') or '')[:300]} "
                      f"({x.get('url') or ''})" for x in p]
            turns.append("\n".join(lines))
        self._crew_pending_ctx = "\n\n".join(turns)[: 6000]
        self._crew_pending_seeds = seeds
        if not self.txt_question.toPlainText().strip():
            self.txt_question.setPlainText(user_text or ai_text.splitlines()[0][: 200])
        n_items = f" + {len(seeds)} mục đã chọn" if seeds else ""
        title = (self.conv.get("title") or "cuộc trò chuyện").strip()[: 40]
        self.lbl_crew_ctx.setText(f"Ngữ cảnh từ chat “{title}” ({len(turns)} đoạn{n_items})")
        self.crew_ctx_row.setVisible(True)
        self._set_page("crew")
        self.statusBar().showMessage(
            "Đã đưa hội thoại sang Labs — sửa câu hỏi nếu cần rồi bấm Chạy.", 6000)

    def _on_sandbox_setup(self):
        pass

    def _render_sandbox_status(self):
        pass

    def _on_crew_step(self, step):
        icon = "✓" if step.ok else "✗"
        line = (f"{icon} <span style='color:#606572'>{time.strftime('%H:%M:%S')}</span> "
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
            line += f" <span style='color:#8B909A'>· {html.escape(' · '.join(meta))}</span>"
        lines = getattr(self, "_crew_timeline_lines", [])
        lines.append(line)
        self._crew_timeline_lines = lines
        self.crew_timeline.setText("<br>".join(lines[-24:]))
        self._render_quota_bar()
        # Thẻ chi tiết: suy nghĩ + câu trả lời thô của bước. Chỉ thêm khi có
        # reasoning — output luôn có ở mọi bước thành công, thêm card theo nó thì
        # tắt option vẫn đầy card (bug đã gặp), trái tooltip.
        if getattr(step, "reasoning", ""):
            self.crew_layout.addWidget(self._crew_detail_card(step))
            sb = self.crew_scroll.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _crew_detail_card(self, step) -> QWidget:
        """Một thẻ xem nhanh: model nào, nghĩ gì, trả ra gì (đã cắt ngắn lúc ghi)."""
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(10, 7, 10, 8)
        v.setSpacing(4)
        head = QLabel(f"▸ {html.escape(step.title)}"
                      + (f" · {html.escape(str(step.model).split('/')[-1])}" if step.model else ""))
        head.setObjectName("crewhead")
        head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(head)
        if step.reasoning:
            r = QLabel()
            r.setObjectName("code")
            r.setTextFormat(Qt.PlainText)
            r.setWordWrap(True)
            r.setTextInteractionFlags(Qt.TextSelectableByMouse)
            r.setText("💭 suy nghĩ:\n" + step.reasoning[:3000])
            v.addWidget(r)
        if step.output:
            o = QLabel()
            o.setObjectName("code")
            o.setTextFormat(Qt.PlainText)
            o.setWordWrap(True)
            o.setTextInteractionFlags(Qt.TextSelectableByMouse)
            o.setText("📝 trả lời:\n" + step.output[:3000])
            v.addWidget(o)
        return card

    def _crew_section(self, title: str) -> AiAnswer:
        """Thêm một mục kết quả (dùng lại bộ render khối markdown của trang AI)."""
        lbl = QLabel(title)
        lbl.setObjectName("crewhead")
        self.crew_layout.addWidget(lbl)
        a = AiAnswer(self.crew_layout, "crew")
        return a

    def _on_crew_done(self, summary: dict):
        self.btn_crew_run.setEnabled(True)
        self.btn_crew_stop.setEnabled(False)
        self.txt_question.setReadOnly(False)
        self._crew_run_dir = summary.get("dir", "")
        self._crew_kind = summary.get("task_kind") or getattr(
            self, "_crew_kind", "research")
        self.lbl_crew_dir.setText(f"Kết quả: {self._crew_run_dir}" if self._crew_run_dir else "")
        self._render_quota_bar()
        st = summary.get("status")
        c, t = summary.get("calls", 0), summary.get("tokens", 0)
        verdict = summary.get("verdict", "")
        rounds = summary.get("revise_rounds", 0)
        tail = f" · reviewer: {verdict}" + (f" sau {rounds} vòng revise" if rounds else "") \
            if verdict else ""
        if st == "ok":
            self.crew_timeline.setText(
                f"{self.crew_timeline.text()}<br>"
                f"<b style='color:#97C459'>Xong trong {summary.get('seconds')}s · "
                f"{c} request · {t:,} token{tail}</b>")
        else:
            self.crew_timeline.setText(
                f"{self.crew_timeline.text()}<br>"
                f"<b style='color:#F09595'>Dừng/lỗi: {html.escape(str(summary.get('error'))[:200])}"
                f" · {c} request</b>")
        self._read_crew_artifacts(self._crew_run_dir)
        self.statusBar().showMessage(
            f"Crew {st}{tail} — {c} request, {t:,} token.", 10000)

    def _read_crew_artifacts(self, run_dir: str):
        """Đọc các file kết quả và hiện vào trang (mở lại lần chạy cũ cũng dùng hàm này)."""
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
            if name.endswith(".py"):
                l = QLabel()
                l.setObjectName("code")
                l.setTextFormat(Qt.PlainText)
                l.setWordWrap(True)
                l.setTextInteractionFlags(Qt.TextSelectableByMouse)
                l.setText(text)
                a.body.addWidget(l)
            elif name.endswith(".json"):
                l = QLabel()
                l.setObjectName("code")
                l.setTextFormat(Qt.PlainText)
                l.setWordWrap(True)
                l.setText(text[:8000])
                a.body.addWidget(l)
            else:
                for b in chat.blocks_of(text):
                    a.add_block(b)
            if name == "08_report.md":
                self._crew_report = text

    def _open_crew_dir(self):
        d = self._crew_run_dir or str(config.data_dir() / "crew")
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def _export_crew_pdf(self):
        text = self._crew_report
        if not text and self._crew_run_dir:
            try:
                p = Path(self._crew_run_dir) / "08_report.md"
                text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "Xuất PDF", f"Không đọc được báo cáo: {e}")
                return
        if not text:
            QMessageBox.information(self, "Xuất PDF", "Chưa có báo cáo để xuất.")
            return
        default = str(Path.home() / f"crew-report-{time.strftime('%Y%m%d-%H%M%S')}.pdf")
        path, _ = QFileDialog.getSaveFileName(self, "Xuất báo cáo PDF", default,
                                              "PDF (*.pdf);;Tất cả (*)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            report_to_pdf(text, path)
            self.statusBar().showMessage(f"Đã xuất PDF: {path}", 6000)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Xuất lỗi", str(e))
        d = self._crew_run_dir or str(config.data_dir() / "crew")
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def _export_crew_report(self):
        text = self._crew_report
        if not text and self._crew_run_dir:
            p = Path(self._crew_run_dir) / "08_report.md"
            text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        if not text:
            QMessageBox.information(self, "Xuất báo cáo", "Chưa có báo cáo để xuất.")
            return
        default = str(Path.home() / f"crew-report-{time.strftime('%Y%m%d-%H%M%S')}.md")
        path, _ = QFileDialog.getSaveFileName(self, "Xuất báo cáo", default,
                                              "Markdown (*.md);;Tất cả (*)")
        if not path:
            return
        try:
            Path(path).write_text(text, encoding="utf-8")
            self.statusBar().showMessage(f"Đã xuất: {path}", 6000)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Xuất lỗi", str(e))

    # ---------- TRANG ĐÃ LƯU ----------
    def _build_saved_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 16, 18, 12)
        v.setSpacing(10)

        head = QHBoxLayout()
        t = QLabel("Đã lưu")
        t.setObjectName("pagehead")
        head.addWidget(t, 1)
        b = QPushButton("↻ Làm mới")
        b.setToolTip("Tải lại dữ liệu rồi hiển thị lại danh sách")
        b.clicked.connect(self.on_refresh_all)
        head.addWidget(b, 0, Qt.AlignVCenter)
        v.addLayout(head)

        hint = QLabel("Các tin bạn lưu (☆ trên card) sẽ tập hợp ở đây. "
                      "Danh sách lấy từ dữ liệu đã tải trong phiên — bấm “Làm mới” nếu thiếu.")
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
        if not items and not papers:
            self.saved_layout.addWidget(self._empty_label(
                "Chưa lưu mục nào. Bấm ☆ trên một tin hoặc paper để lưu lại."))
            return
        for n in items:
            nid = n["id"]
            card = self._card(False)
            lay = QHBoxLayout(card)
            lay.setContentsMargins(12, 10, 8, 10)
            lay.setSpacing(10)
            body = QVBoxLayout()
            body.setSpacing(2)
            t = QLabel(f"<a href='{n['url']}' style='text-decoration:none;color:#F2F4F8'>{n['title']}</a>")
            t.setObjectName("title")
            t.setWordWrap(True)
            t.setOpenExternalLinks(True)
            t.setToolTip("Mở trong trình duyệt")
            body.addWidget(t)
            mrow = QHBoxLayout()
            mrow.setSpacing(8)
            mrow.addWidget(self._badge(n["source"]))
            meta = QLabel(f"▲ {n.get('points', 0)} · {n.get('comments', 0)} bình luận · "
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
            b.setObjectName("iconbtn")
            b.setToolTip("Bỏ lưu")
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
                t = QLabel(f"<a href='{url}' style='text-decoration:none;color:#F2F4F8'>{title}</a>")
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
            b.setObjectName("iconbtn")
            b.setToolTip("Bỏ lưu")
            b.clicked.connect(lambda _=False, _id=pid: self._unmark(_id))
            lay.addWidget(b, 0, Qt.AlignTop)
            self.saved_layout.addWidget(card)

    def _unmark(self, nid: str):
        self.bookmarks = set(storage.toggle_bookmark(nid))
        self._update_count()
        self._render_saved()
        self._render_news()
        self._render_papers()

    # ================= TRANG AI: nhiều cuộc trò chuyện =================
    # Ba điểm đã sửa so với bản cũ:
    #  1. Câu trả lời hiện THEO ĐOẠN — mỗi đoạn một lần, không in từng chữ. Mạng
    #     vẫn stream (để biết AI còn sống, bấm Dừng được), nhưng phần hiển thị chỉ
    #     nhận khối đã chốt (chat.BlockStream) và chỉ thêm, không vẽ lại cái cũ.
    #  2. Markdown do md.py dựng, chỉ render dấu đã cân bằng → hết `**` lơ lửng,
    #     hết cả đoạn sau bị nuốt mất vì một dấu mở quên đóng.
    #  3. Lịch sử là NHIỀU CUỘC TRÒ CHUYỆN: tạo mới / đổi tên / xuất .md / xóa /
    #     tìm kiếm; ngữ cảnh hỏi tiếp lấy từ chính các lượt của cuộc trò chuyện đó.

    # ---------- dựng trang ----------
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
        self.lbl_conv_title.setToolTip("Cuộc trò chuyện đang mở")
        head.addWidget(self.lbl_conv_title, 1)
        b_ren = QPushButton("Đổi tên")
        b_ren.setObjectName("chipbtn")
        b_ren.clicked.connect(self._rename_current)
        head.addWidget(b_ren, 0, Qt.AlignVCenter)
        b_del = QPushButton("Xóa")
        b_del.setObjectName("chipbtn")
        b_del.setToolTip("Xóa cuộc trò chuyện đang mở")
        b_del.clicked.connect(self._delete_current)
        head.addWidget(b_del, 0, Qt.AlignVCenter)
        v.addLayout(head)

        # model + độ dài
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.cbo_model = QComboBox()
        self.cbo_model.setEditable(True)
        models = list(config.COMMON_MODELS)
        cur = storage.get_model()
        if cur and cur not in models:
            models.insert(0, cur)
        for m in models:
            self.cbo_model.addItem(m)
        self.cbo_model.setCurrentText(cur)
        self.cbo_model.setMinimumWidth(230)
        self.cbo_model.setToolTip("Model AI — chọn từ danh sách hoặc gõ ID model OpenRouter")
        self.cbo_model.activated.connect(lambda _i: self._on_model_changed(self.cbo_model.currentText()))
        le = self.cbo_model.lineEdit()
        if le:
            le.returnPressed.connect(lambda: self._on_model_changed(self.cbo_model.currentText()))
        row2.addWidget(self.cbo_model, 0)
        self.cbo_len = QComboBox()
        self.cbo_len.addItems(list(services.LENGTH_CHOICES))
        self.cbo_len.setCurrentText(storage.get_setting("ai_length", services.DEFAULT_LENGTH))
        self.cbo_len.setToolTip("Giới hạn độ dài câu trả lời (token) — model free hay kéo dài không dứt")
        self.cbo_len.setFixedWidth(96)
        self.cbo_len.currentTextChanged.connect(self._on_length_changed)
        row2.addWidget(self.cbo_len, 0)
        row2.addStretch(1)
        v.addLayout(row2)

        # hàng chip "Đã chọn" — cuộn ngang để không làm vỡ bề rộng khung chat.
        # Cao 46px = chip 26 + thanh cuộn ngang 10, để thanh không đè lên chip.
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

        # luồng chat
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setObjectName("chatscroll")
        self.chat_scroll.setWidgetResizable(True)
        # Giữ chỗ sẵn cho thanh cuộn. Nếu để nó tự ẩn/hiện thì đúng lúc nội dung vượt
        # khung, bề rộng vùng nội dung hụt đi 10px → toàn bộ lịch sử chat wrap lại →
        # nội dung cao thêm cả chục dòng trong một khung hình (giật rất mạnh khi AI
        # đang trả lời). Giữ chỗ thì bề rộng không bao giờ đổi giữa lúc streaming.
        self.chat_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.chat_body = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_body)
        self.chat_layout.setAlignment(Qt.AlignTop)
        self.chat_layout.setSpacing(10)
        self.chat_scroll.setWidget(self.chat_body)
        v.addWidget(self.chat_scroll, 1)
        # Bám đáy: nội dung cao lên (khối mới chốt) → trượt xuống đáy trong khoảng
        # chờ nhịp kế tiếp, thay vì nhảy một cú cả chục dòng.
        sb = self.chat_scroll.verticalScrollBar()
        sb.rangeChanged.connect(self._on_chat_range)
        # Người dùng tự cuộn (lăn chuột / kéo thanh / PageUp) → nhường quyền cho họ.
        sb.actionTriggered.connect(self._on_chat_user)
        sb.sliderPressed.connect(self._on_chat_user)
        self._follow_bottom = True
        # Chạy tiến độ 0→1 chứ không setStart/EndValue mỗi nhịp: setEndValue() phát ra
        # một giá trị nhảy cóc rồi start() kéo ngược về đầu → màn hình giật xuống rồi
        # bật lên trong cùng một khung hình.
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
        self.btn_sum = QPushButton("Tóm tắt đã chọn")
        self.btn_sum.setObjectName("chipbtn")
        self.btn_sum.setToolTip("AI tóm tắt chi tiết các mục đang chọn")
        self.btn_sum.clicked.connect(self.on_summarize)
        actions.addWidget(self.btn_sum)
        self.btn_ideas = QPushButton("Gợi ý ý tưởng")
        self.btn_ideas.setObjectName("chipbtn")
        self.btn_ideas.setToolTip("AI gợi ý dự án khả thi từ các mục đang chọn")
        self.btn_ideas.clicked.connect(self.on_ideas)
        actions.addWidget(self.btn_ideas)
        actions.addStretch(1)
        hint = QLabel("Enter gửi · Shift+Enter xuống dòng")
        hint.setObjectName("selhint")
        actions.addWidget(hint)
        v.addLayout(actions)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.txt_chat = ChatInput()
        self.txt_chat.setObjectName("chatinput")
        self.txt_chat.setPlaceholderText("Hỏi thêm về các mục đã chọn…")
        self.txt_chat.setMinimumHeight(34)
        self.txt_chat.setMaximumHeight(96)
        self.txt_chat.sendRequested.connect(self.on_chat)
        # QTextDocument.sizeChanged không được PySide6 expose → dùng signal của layout
        self.txt_chat.document().documentLayout().documentSizeChanged.connect(self._fit_chat_input)
        bar.addWidget(self.txt_chat, 1)
        self.b_send = QPushButton("Gửi")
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
        """Ô nhận cao theo nội dung, tối đa 96px (~5 dòng)."""
        h = self.txt_chat.document().size().height() + 14
        self.txt_chat.setFixedHeight(int(max(34, min(96, h))))

    def _build_conv_panel(self) -> QFrame:
        """Cột trái: danh sách cuộc trò chuyện + ô tìm kiếm + nút chat mới."""
        side = QFrame()
        side.setObjectName("convpanel")
        side.setFixedWidth(248)
        v = QVBoxLayout(side)
        v.setContentsMargins(10, 14, 10, 10)
        v.setSpacing(8)

        b_new = QPushButton("+  Chat mới")
        b_new.setObjectName("primary")
        b_new.setToolTip("Bắt đầu cuộc trò chuyện mới (tách biệt lịch sử)")
        b_new.clicked.connect(self._new_conversation)
        v.addWidget(b_new)

        self.txt_conv_search = QLineEdit()
        self.txt_conv_search.setPlaceholderText("Tìm trong lịch sử…")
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

    # ---------- quản lý cuộc trò chuyện ----------
    @staticmethod
    def _fold(s: str) -> str:
        """Bỏ dấu + hạ chữ thường: tìm "nghien cuu" ra được "Nghiên cứu"."""
        s = unicodedata.normalize("NFD", str(s or "").lower())
        s = "".join(c for c in s if not unicodedata.combining(c))
        return s.replace("đ", "d")

    def _load_conversation(self, cid: str):
        """Mở cuộc trò chuyện cid (rỗng = màn trống, chưa tạo gì trong store)."""
        conv = storage.get_conversation(cid) if cid else None
        self.conv_id = conv["id"] if conv else ""
        self.conv = conv or {"id": "", "title": "Cuộc trò chuyện mới", "messages": []}
        if conv:
            storage.set_current_conversation_id(conv["id"])
        self._render_conv_list()
        self._render_conversation()

    def _ensure_conversation(self) -> dict:
        """Lấy cuộc trò chuyện đang mở, tạo mới nếu chưa có (chỉ khi cần gửi tin)."""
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
        title = self.conv.get("title") or "Cuộc trò chuyện mới"
        n = len(self.conv.get("messages") or [])
        self.lbl_conv_title.setText(f"{title}  ·  {n} lượt" if n else title)
        self.lbl_conv_title.setToolTip(self.lbl_conv_title.text())

    def _new_conversation(self):
        if self._ai_busy:
            self.statusBar().showMessage("Đang có câu trả lời chạy — dừng hoặc chờ xong rồi tạo chat mới.", 5000)
            return
        self._load_conversation("")
        self.txt_chat.setFocus()
        self.statusBar().showMessage("Đã mở cuộc trò chuyện mới (chưa lưu cho tới lượt đầu).", 4000)

    def _select_conversation(self, cid: str):
        if cid == self.conv_id:
            return
        if self._ai_busy:
            self.statusBar().showMessage("AI đang trả lời — dừng hoặc chờ xong rồi chuyển chat.", 5000)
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
        if QMessageBox.question(self, "Xóa cuộc trò chuyện",
                                f"Xóa “{title}” ({n} lượt)?\nKhông thể hoàn tác.",
                                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        was_current = (cid == self.conv_id)
        storage.delete_conversation(cid)
        if was_current:                     # đang mở chat bị xóa → mở chat mới nhất
            nxt = storage.get_conversations()
            self._load_conversation(nxt[0]["id"] if nxt else "")
        else:
            self._render_conv_list()
        self.statusBar().showMessage("Đã xóa cuộc trò chuyện.", 4000)

    def _export_conversation(self, cid: str, path: str = ""):
        """Xuất ra file .md. Truyền `path` rỗng thì mở hộp thoại chọn nơi lưu."""
        conv = storage.get_conversation(cid)
        if not conv:
            return
        if not path:
            name = "".join(c for c in (conv.get("title") or "chat")
                           if c not in '\\/:*?"<>|').strip()[:60] or "chat"
            path, _ = QFileDialog.getSaveFileName(self, "Xuất cuộc trò chuyện",
                                                  str(Path.home() / f"{name}.md"),
                                                  "Markdown (*.md);;Tất cả (*)")
            if not path:
                return
        try:
            head = [f"# {conv.get('title') or 'Cuộc trò chuyện'}",
                    f"_{len(conv.get('messages') or [])} lượt · "
                    f"{dt.datetime.fromtimestamp(conv.get('created') or 0):%d/%m/%Y %H:%M}"
                    f" · model {conv.get('model') or storage.get_model()}_\n"]
            body = []
            for m in conv.get("messages") or []:
                who = "Bạn" if m.get("role") == "user" else "AI"
                body.append(f"## {who} · {dt.datetime.fromtimestamp(m.get('ts') or 0):%H:%M:%S}\n\n"
                            f"{m.get('text') or ''}\n")
            Path(path).write_text("\n".join(head + body), encoding="utf-8")
            self.statusBar().showMessage(f"Đã xuất: {path}", 6000)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Xuất lỗi", str(e))

    # ---------- danh sách cuộc trò chuyện ----------
    def _render_conv_list(self):
        if not hasattr(self, "conv_layout"):
            return
        self._clear_layout(self.conv_layout)
        q = self._fold(self.txt_conv_search.text().strip())
        items = storage.get_conversations()
        shown = 0
        for c in items:
            title = c.get("title") or "Cuộc trò chuyện"
            if q and q not in self._fold(title) and q not in self._fold(
                    " ".join(m.get("text", "")[:200] for m in c.get("messages") or [])):
                continue
            self.conv_layout.addWidget(self._conv_row(c))
            shown += 1
        self.conv_layout.addStretch(1)
        if not shown:
            self.lbl_conv_empty.setText(
                "Chưa có cuộc trò chuyện nào khớp tìm kiếm." if q and items
                else "Chưa có cuộc trò chuyện nào.\nHỏi AI hoặc bấm “Tóm tắt đã chọn” để bắt đầu.")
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
        title = c.get("title") or "Cuộc trò chuyện"
        t = QLabel(self.fontMetrics().elidedText(title, Qt.ElideRight, 150))
        t.setObjectName("convtitle_active" if active else "convtitle")
        t.setToolTip(title)
        n = len(c.get("messages") or [])
        m = QLabel(f"{n} lượt · {time_ago(c.get('updated') or c.get('created') or '')}")
        m.setObjectName("convmeta")
        left.addWidget(t)
        left.addWidget(m)
        h.addLayout(left, 1)
        menu = QPushButton("⋯")
        menu.setObjectName("chipx")
        menu.setFixedSize(20, 20)
        menu.setToolTip("Đổi tên / xuất / xóa")
        menu.clicked.connect(lambda _=False, cc=c: self._conv_menu(cc, menu))
        h.addWidget(menu, 0, Qt.AlignTop)
        for w in (f, t, m):
            w.installEventFilter(self)
        f.setProperty("cid", c["id"])
        t.setProperty("cid", c["id"])
        m.setProperty("cid", c["id"])
        return f

    def eventFilter(self, obj, event):
        """Bấm vào dòng cuộc trò chuyện (hoặc nhãn bên trong) → mở cuộc trò chuyện đó."""
        if event.type() == QEvent.MouseButtonPress:
            cid = obj.property("cid")
            if cid:
                self._select_conversation(str(cid))
                return True
        return super().eventFilter(obj, event)

    def _conv_menu(self, c: dict, btn: QPushButton):
        m = QMenu(self)
        m.addAction("Đổi tên…", lambda: self._rename_conversation(c["id"]))
        m.addAction("Xuất ra .md", lambda: self._export_conversation(c["id"]))
        m.addSeparator()
        m.addAction("Xóa cuộc trò chuyện", lambda: self._delete_conversation(c["id"]))
        m.exec(btn.mapToGlobal(QPoint(0, btn.height())))

    def _rename_conversation(self, cid: str):
        """Hộp thoại đổi tên; trả về tên mới hoặc None nếu hủy."""
        conv = storage.get_conversation(cid)
        if not conv:
            return None
        title, ok = QInputDialog.getText(self, "Đổi tên", "Tên cuộc trò chuyện:",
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

    # ---------- vẽ lại luồng chat ----------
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
        """Có tin nhắn đầu tiên → gỡ màn chào (nó nằm trong cùng chat_layout)."""
        if getattr(self, "_welcome", None) is not None:
            self._clear_layout(self.chat_layout)
            self._welcome = None

    def _build_welcome(self) -> QWidget:
        """Màn trống: giải thích + câu gợi ý bấm một cái là chạy."""
        f = QFrame()
        f.setObjectName("msg_ai")
        v = QVBoxLayout(f)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)
        t = QLabel("Hỏi AI về tin tức, repo trending và paper đang theo dõi")
        t.setObjectName("pagehead")
        t.setWordWrap(True)
        v.addWidget(t)
        d = QLabel("Tick chọn mục ở trang Tin tức / Trending / Papers để AI có ngữ cảnh, "
                   "rồi bấm một câu gợi ý bên dưới hoặc tự gõ câu hỏi. "
                   "Mỗi cuộc trò chuyện độc lập — tạo chat mới ở cột trái bất cứ lúc nào.")
        d.setObjectName("hint")
        d.setWordWrap(True)
        v.addWidget(d)
        n, r, p = self._chosen()
        has_items, has_papers = bool(n or r or p), bool(p)
        desc = self._sel_desc(n, r, p) if has_items else "các mục"
        for label, need, fn in (
            (f"Tóm tắt chi tiết {desc} đã chọn", "items", self.on_summarize),
            ("Gợi ý dự án khả thi 2–4 tuần từ các mục đã chọn", "items", self.on_ideas),
            ("So sánh các paper đã chọn: khác biệt, điểm yếu chung, hướng mở rộng", "papers",
             lambda: self._ask(
                 "So sánh các paper đã chọn: điểm chung, khác biệt về phương pháp, "
                 "điểm yếu của từng bài, và hướng nghiên cứu còn trống.")),
            ("Hôm nay có gì đáng chú ý trong tin công nghệ?", "any",
             lambda: self._ask(
                 "Dựa trên các tin tức/trending bạn đang xem, hôm nay có gì đáng chú ý "
                 "và vì sao?")),
        ):
            b = QPushButton(label)
            b.setObjectName("suggest")
            b.setCursor(Qt.PointingHandCursor)
            if (need == "items" and not has_items) or (need == "papers" and not has_papers):
                b.setEnabled(False)
                b.setToolTip("Cần tick chọn ở trang Tin tức / Trending / Papers trước")
            else:
                b.clicked.connect(lambda _=False, ff=fn: ff())
            v.addWidget(b)
        return f

    # ---------- tin nhắn ----------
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
        """Tạo khung trả lời AI mới ở đáy luồng và trả về để nhận khối."""
        self._drop_welcome()
        a = AiAnswer(self.chat_layout, model, on_crew=self._send_to_crew)
        a.user_text = user_text or ""
        self._scroll_chat_bottom()
        return a

    # ---------- cuộn luồng chat ----------
    def _on_follow_tick(self, p):
        """Nhịp trượt: nội suy giữa vị trí bắt đầu và đích của lần bám đáy hiện tại."""
        v = self._follow_from + (self._follow_to - self._follow_from) * float(p)
        self.chat_scroll.verticalScrollBar().setValue(int(v))

    def _stop_follow_anim(self):
        self._follow_anim.stop()

    def _update_chat_sb_quiet(self, _max):
        """Thanh cuộn luôn được giữ chỗ (xem _build_ai_page); khi chưa có gì để cuộn
        thì giấu tay nắm đi cho gọn (QSS: QScrollBar[quiet="yes"])."""
        sb = self.chat_scroll.verticalScrollBar()
        quiet = "yes" if _max <= 0 else "no"
        if sb.property("quiet") != quiet:
            sb.setProperty("quiet", quiet)
            sb.style().unpolish(sb)
            sb.style().polish(sb)

    def _on_chat_range(self, _min, _max):
        """Nội dung cao lên (khối mới được thêm) → trượt xuống đáy.

        AI trả nhanh thì một nhịp có thể thêm nhiều đoạn; nhảy thẳng xuống đáy
        ngay lúc đó là thấy màn hình bị 'kéo' từng cú. Trượt đều trong khoảng chờ
        nhịp kế tiếp thì mắt thấy liền mạch. Nhảy xa (mở lại luồng cũ) thì đi thẳng.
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
        """Người dùng tự cuộn: dừng trượt tự động ngay; cuộn về sát đáy thì bám lại."""
        self._stop_follow_anim()
        sb = self.chat_scroll.verticalScrollBar()
        self._follow_bottom = sb.value() >= sb.maximum() - 16

    def _scroll_chat_bottom(self, force: bool = True):
        """Đưa luồng xuống đáy ngay (vừa thêm tin nhắn mới) — không trượt lê thê."""
        def go():
            if force or self._follow_bottom:
                self._stop_follow_anim()
                sb = self.chat_scroll.verticalScrollBar()
                sb.setValue(sb.maximum())
                self._follow_bottom = True

        QTimer.singleShot(0, go)

    # ---------- nhả khối (thay cho "in từng chữ") ----------
    PUMP_MS = 70          # nhịp nhả khối (~14 lần/giây)
    PUMP_MAX = 2          # khối mỗi nhịp → khoảng 28 khối/giây
    PUMP_BURST = 4        # nếu tồn đọng nhiều thì nhả nhanh hơn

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
        """Nhịp 70ms: lấy khối mới (nếu AI im lặng đủ lâu) rồi nhả ra 1-2 khối.

        Khối chỉ được nhả khi BlockStream đã chốt (đủ dòng + không còn dấu md mở),
        nên màn hình hiện TỪNG ĐOẠN một lần, không bao giờ hiện nửa chữ.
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
            self._cur.set_thinking(f"AI đang viết{dots}" if self._cur.n_blocks else f"AI đang nghĩ{dots}")

    def _flush_pump(self, final_text: str = ""):
        """Kết thúc: nạp nốt text cuối, chốt phần còn lại, dừng nhịp.

        Phải feed `final_text` TRƯỚC rồi flush: tín hiệu chunk và tín hiệu done
        cùng đến từ worker, nếu chỉ flush thì đoạn cuối (thường là dấu chấm
        hoặc nội dung nằm trong chunk cuối) chưa kịp vào bộ chặn → mất.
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

    # ---------- ngữ cảnh ----------
    def _chosen(self):
        n = [x for x in self.news if x["id"] in self.sel_news]
        r = [x for x in self.repos if x["id"] in self.sel_repos]
        p = [x for x in self.papers if x["id"] in self.sel_papers]
        return n, r, p

    @staticmethod
    def _sel_desc(n, r, p) -> str:
        parts = []
        if n:
            parts.append(f"{len(n)} tin")
        if r:
            parts.append(f"{len(r)} repo")
        if p:
            parts.append(f"{len(p)} paper")
        return " + ".join(parts)

    def _build_ctx(self, n, r, p) -> str:
        return services.context_lines(n, r, p)

    # ----- chip đã chọn -----
    def _render_ai_selected(self):
        if not hasattr(self, "sel_row"):
            return
        while self.sel_row.count():
            it = self.sel_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        lbl = QLabel("Đã chọn:")
        lbl.setObjectName("selhint")
        self.sel_row.addWidget(lbl)
        n, r, p = self._chosen()
        if not n and not r and not p:
            hint = QLabel("chưa có mục nào — tick chọn ở trang Tin tức / Trending / Papers")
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
        c = SOURCE_COLORS.get(source, "#8B909A")
        dot = QLabel(f"<span style='color:{c}'>●</span>")
        dot.setObjectName("selhint")
        h.addWidget(dot)
        t = QLabel(html.escape(self.fontMetrics().elidedText(title, Qt.ElideRight, 210)))
        t.setObjectName("selhint")
        t.setToolTip(title)
        h.addWidget(t)
        x = QPushButton("✕")
        x.setObjectName("chipx")
        x.setFixedSize(18, 18)
        x.setToolTip("Bỏ chọn")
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

    # ---------- gửi lượt ----------
    def _creds(self):
        return storage.get_api_key(), storage.get_model()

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
            self.b_send.setText("Dừng")
            self.b_send.setToolTip("Dừng câu trả lời đang chạy")
        else:
            self.b_send.setObjectName("primary")
            self.b_send.setText("Gửi")
            self.b_send.setToolTip("")
        self.b_send.setEnabled(True)
        self.b_send.style().unpolish(self.b_send)
        self.b_send.style().polish(self.b_send)

    def _stop(self):
        if not self._ai_busy:
            return
        self._stop_flag["stop"] = True
        self.statusBar().showMessage("Đang dừng…", 3000)

    def _ask(self, question: str, label: str = ""):
        """Câu hỏi tự do (dùng cho màn chào và thử lại)."""
        self._send("chat", label or question, question)

    def on_summarize(self):
        n, r, p = self._chosen()
        if not n and not r and not p:
            QMessageBox.information(self, "AI", "Tick chọn ít nhất 1 tin, repo hoặc paper trước.")
            return
        self._send("summary", f"Tóm tắt {self._sel_desc(n, r, p)} đã chọn")

    def on_ideas(self):
        n, r, p = self._chosen()
        self._send("ideas", f"Gợi ý ý tưởng từ {self._sel_desc(n, r, p) or 'tin công nghệ'}")

    def on_chat(self):
        q = self.txt_chat.toPlainText().strip()
        if not q:
            return
        self.txt_chat.clear()
        self._fit_chat_input()
        self._send("chat", q, q)

    def _send(self, kind: str, user_text: str, question: str = ""):
        """Điểm vào duy nhất cho mọi lượt: lưu tin nhắn user, dựng prompt, chạy stream."""
        if self._ai_busy:
            self.statusBar().showMessage("AI đang trả lời — bấm Dừng hoặc chờ xong.", 4000)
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
        self._last_answer = answer          # giữ lại cho test / đổi câu hỏi
        answer.set_thinking("AI đang nghĩ…")
        self._start_pump(answer)
        length = storage.get_setting("ai_length", services.DEFAULT_LENGTH)
        max_tokens = services.LENGTH_CHOICES.get(length, 3000)
        self.statusBar().showMessage("AI đang trả lời…")
        w = self._run_stream(services.chat_stream, self._on_chat_done, self._on_chat_chunk,
                             messages, key, model, max_tokens,
                             lambda: self._stop_flag["stop"], self._stats)
        w.failed.connect(lambda e: self._on_chat_failed(answer, str(e)))

    def _on_chat_chunk(self, part: str):
        """Chunk mạng chỉ lưu vào biến — không vẽ. Việc hiện do _pump_tick lo."""
        self._cur_text = part

    def _on_chat_done(self, out: str):
        self._flush_pump(out or self._cur_text)
        text = (out or "").strip()
        answer = self._cur
        if answer is not None and text:
            answer.text = text
            if not answer.n_blocks:            # stream quá ngắn, chưa kịp nhịp nhả
                for b in chat.blocks_of(text):
                    answer.add_block(b)
        if answer is not None and not text:
            answer.add_error("AI trả về nội dung rỗng.")
            answer.add_note("Chưa có câu trả lời cho lượt này.", self._retry_last, "Thử lại")
        if text and self.conv.get("id"):
            self.conv["messages"].append({"role": "assistant", "text": text, "ts": time.time(),
                                          "kind": self._cur_kind, "model": self._cur_model})
            self._save_conv()
        if answer is not None:
            st = self._stats or {}
            if st.get("stopped"):
                answer.add_note("Bạn đã dừng giữa chừng.", self._retry_last, "Thử lại")
            elif st.get("finish") == "length":
                answer.add_note(
                    "Câu trả lời bị cắt do giới hạn độ dài — tăng độ dài ở combo phía trên "
                    "hoặc hỏi tiếp cho phần còn lại.",
                    lambda: self._prefill("Nói tiếp phần còn lại, bắt đầu từ: "), "Hỏi tiếp")
        self._cur = None
        self._cur_stream = None
        self._set_busy(False)
        self.statusBar().showMessage("Xong.", 4000)
        self.txt_chat.setFocus()

    def _on_chat_failed(self, answer: AiAnswer, err: str):
        self._flush_pump(self._cur_text)
        answer.add_error(err)
        answer.add_note("Chưa có câu trả lời cho lượt này.", self._retry_last, "Thử lại")
        self._cur = None
        self._cur_stream = None
        self._set_busy(False)
        self.statusBar().showMessage(f"Lỗi: {err}", 8000)

    def _retry_last(self):
        """Thử lại: bỏ lượt trả lời hỏng/lỗi rồi gửi lại đúng câu lệnh đó.

        Gỡ cả tin nhắn user ở đuôi: nếu để lại, nó vừa nằm trong lịch sử gửi lên
        vừa được thêm lại → model thấy cùng một câu hỏi hai lần.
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
        """Đổi model nhanh ngay trên trang AI — lưu ngay, không cần vào Cài đặt."""
        m = (text or "").strip()
        if not m or m == storage.get_model():
            return
        storage.set_setting("openrouter_model", m)
        if hasattr(self, "lbl_model"):
            self.lbl_model.setText(f"OpenRouter · {m}")
        self.statusBar().showMessage(f"Đã chuyển model: {m}", 3000)

    # ---------- TRANG CÀI ĐẶT ----------
    def _build_settings_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 16, 18, 12)
        v.setSpacing(8)
        v.setAlignment(Qt.AlignTop)

        t = QLabel("Cài đặt")
        t.setObjectName("pagehead")
        v.addWidget(t)
        v.addSpacing(6)

        h1 = QLabel("OpenRouter")
        h1.setObjectName("sectionhead")
        v.addWidget(h1)
        l1 = QLabel("API Key (chỉ lưu trên máy bạn):")
        l1.setObjectName("meta")
        v.addWidget(l1)
        self.txt_key = QLineEdit()
        self.txt_key.setEchoMode(QLineEdit.Password)
        self.txt_key.setText(storage.get_api_key())
        self.txt_key.setPlaceholderText("sk-or-v1-...")
        v.addWidget(self.txt_key)
        l2 = QLabel("Model:")
        l2.setObjectName("meta")
        v.addWidget(l2)
        self.txt_model = QLineEdit()
        self.txt_model.setText(storage.get_model())
        v.addWidget(self.txt_model)

        v.addSpacing(8)
        h2 = QLabel("GitHub")
        h2.setObjectName("sectionhead")
        v.addWidget(h2)
        l3 = QLabel("Token (không bắt buộc — chỉ khi bị rate limit):")
        l3.setObjectName("meta")
        v.addWidget(l3)
        self.txt_gh = QLineEdit()
        self.txt_gh.setEchoMode(QLineEdit.Password)
        self.txt_gh.setText(storage.get_github_token())
        self.txt_gh.setPlaceholderText("ghp_... (lấy tại github.com/settings/tokens)")
        v.addWidget(self.txt_gh)

        v.addSpacing(8)
        h3 = QLabel("Model free")
        h3.setObjectName("sectionhead")
        v.addWidget(h3)
        self.chk_model_refresh = QCheckBox("Tự quét model :free mới mỗi lần mở app")
        self.chk_model_refresh.setToolTip(
            "Bật: app gọi GET /api/v1/models lúc mở (không tốn quota suy luận), "
            "model free mới (giá 0/0) tự vào cuối hàng dự phòng từng vai trò. "
            "Danh sách chốt trong app luôn là fallback khi offline.")
        self.chk_model_refresh.setChecked(bool(storage.get_setting("models_auto_refresh", True)))
        self.chk_model_refresh.toggled.connect(
            lambda on: storage.set_setting("models_auto_refresh", bool(on)))
        v.addWidget(self.chk_model_refresh)
        mrow = QHBoxLayout()
        self.btn_model_refresh = QPushButton("Quét model mới ngay")
        self.btn_model_refresh.setObjectName("chipbtn")
        self.btn_model_refresh.setToolTip("Quét /models ngay và báo có model nào mới (không tốn quota)")
        self.btn_model_refresh.clicked.connect(self._on_model_refresh)
        mrow.addWidget(self.btn_model_refresh)
        self.lbl_models = QLabel("")
        self.lbl_models.setObjectName("meta")
        self.lbl_models.setWordWrap(True)
        mrow.addWidget(self.lbl_models, 1)
        v.addLayout(mrow)

        v.addSpacing(8)
        h4 = QLabel("Thử model nhanh")
        h4.setObjectName("sectionhead")
        v.addWidget(h4)
        prow = QHBoxLayout()
        self.txt_probe = QLineEdit()
        self.txt_probe.setText("respan/span-01-lite:free")
        self.txt_probe.setPlaceholderText("model id, vd: google/gemma-4-26b-a4b-it:free")
        self.txt_probe.setToolTip("Nhập đúng model id trên openrouter.ai rồi bấm Gọi thử")
        prow.addWidget(self.txt_probe, 1)
        self.btn_probe = QPushButton("Gọi thử (tốn 1-2 request)")
        self.btn_probe.setObjectName("chipbtn")
        self.btn_probe.setToolTip("Gọi thử request ngắn: biết model sống hay chết "
                                  "(404 = không tồn tại, 403 = key bị chặn, 429 = quá tải). "
                                  "Decisions-model tốn 2 request (chat thử + decisions).")
        self.btn_probe.clicked.connect(self._on_probe_model)
        prow.addWidget(self.btn_probe)
        v.addLayout(prow)
        self.lbl_probe = QLabel("")
        self.lbl_probe.setObjectName("meta")
        self.lbl_probe.setWordWrap(True)
        self.lbl_probe.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.lbl_probe)

        v.addSpacing(8)
        b = QPushButton("Lưu")
        b.setObjectName("primary")
        b.clicked.connect(self._save_settings)
        v.addWidget(b)
        self.lbl_saved = QLabel("")
        self.lbl_saved.setObjectName("ok")
        v.addWidget(self.lbl_saved)

        hint = QLabel("1. Lấy key miễn phí tại openrouter.ai/keys<br>"
                      "2. Dán vào ô trên → Lưu (hoặc điền vào file <b>.env</b> cạnh app.py).<br>"
                      "3. Model mặc định: <b>cohere/north-mini-code:free</b><br>"
                      "4. Giá trị đã Lưu trong app sẽ ưu tiên hơn .env.")
        hint.setTextFormat(Qt.RichText)
        hint.setOpenExternalLinks(True)
        hint.setObjectName("hint")
        v.addWidget(hint)
        v.addStretch(1)
        return w

    def _on_model_refresh(self):
        """Quét /models ngay (worker nền để không treo UI), báo model mới."""
        self.lbl_models.setText("Đang quét…")
        self.btn_model_refresh.setEnabled(False)

        def job():
            from . import budget as _B
            return _B.merge_discovered(_B.discover_free_models())

        def ok(added: list):
            if added:
                self.lbl_models.setText(f"Mới thêm {len(added)} model: " + ", ".join(
                    a.split("/")[-1] for a in added[:6]))
            else:
                from . import budget as _B
                self.lbl_models.setText(
                    f"Không có model mới ({len(_B.FREE_MODELS)} model trong pool).")

        w = Worker(job)
        w.done.connect(ok)
        w.failed.connect(lambda e: self.lbl_models.setText(f"Quét lỗi (dùng list chốt): {e}"))

        def _cleanup():
            try:
                self.btn_model_refresh.setEnabled(True)
            finally:
                if w in self._workers:
                    self._workers.remove(w)

        w.finished.connect(_cleanup)
        self._workers.append(w)
        w.start()

    def _on_probe_model(self):
        """Gọi thử model trong worker nền (khỏi treo UI), hiện OK/FAIL + ms."""
        from . import services as _S
        mid = self.txt_probe.text().strip()
        if not mid:
            self.lbl_probe.setText("Nhập model id trước.")
            return
        key = storage.get_api_key()
        if not key:
            self.lbl_probe.setText("Chưa có API key — dán key ở trên rồi Lưu trước.")
            return
        self.lbl_probe.setText(f"Đang gọi {mid}…")
        self.btn_probe.setEnabled(False)

        def job():
            r = _S.probe_model(mid, key)
            # Model ra quyết định (decisions) không chơi chat endpoint — tự thử
            # decisions endpoint luôn để khỏi bắt người dùng đoán.
            if not r.get("ok") and "decisions" in (r.get("text") or "").lower():
                d = _S.probe_decisions(mid, key)
                d["text"] = "chat: không chơi (decisions model). decisions: " + d["text"]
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
        w.failed.connect(lambda e: self.lbl_probe.setText(f"Probe lỗi: {e}"))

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
        storage.set_setting("openrouter_key", self.txt_key.text().strip())
        model = self.txt_model.text().strip() or config.DEFAULT_MODEL
        storage.set_setting("openrouter_model", model)
        storage.set_setting("github_token", self.txt_gh.text().strip())
        import os as _os
        _os.environ["GITHUB_TOKEN"] = self.txt_gh.text().strip()  # áp dụng ngay, khỏi restart
        if hasattr(self, "cbo_model"):
            self.cbo_model.setCurrentText(model)  # đồng bộ combo trên trang AI
        self.lbl_model.setText(f"OpenRouter · {model}")
        self.lbl_saved.setText("Đã lưu!")
        self.statusBar().showMessage("Đã lưu cài đặt.", 3000)
