"""Cửa sổ chính PySide6 — layout sidebar + QStackedWidget (thiết kế mới, nhánh design).

Logic tải dữ liệu / cache / AI giữ nguyên như bản cũ, chỉ đổi cấu trúc giao diện:
- Thanh điều hướng bên trái thay cho tab trên đầu
- Trang mới "Đã lưu" tập hợp các tin đã bookmark
- Card tin tức: badge nguồn màu + nút lưu dạng biểu tượng
"""
from __future__ import annotations
import datetime as dt
import html
import re
import time
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QStackedWidget, QStatusBar,
    QVBoxLayout, QWidget,
)

from . import config, storage, services
from .workers import Worker, StreamWorker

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
    ("saved", "Đã lưu"),
    ("settings", "Cài đặt"),
]


def time_ago(iso: str) -> str:
    try:
        d = dt.datetime.fromisoformat(iso.replace("Z", ""))
        mins = int((dt.datetime.now() - d).total_seconds() // 60)
        if mins < 1:
            return "vừa xong"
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


def _fmt_ai(text: str) -> str:
    """Đổi text thuần của AI thành HTML an toàn: escape + **đậm** + xuống dòng."""
    esc = html.escape(text or "")
    esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
    esc = re.sub(r"^###\s*(.+)$", r"<b>\1</b>", esc, flags=re.M)
    return esc.replace("\n", "<br>")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("NewsReports — Radar công nghệ")
        self.resize(1180, 780)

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
        self._last_ai_out = ""  # lượt trả lời gần nhất — để hỏi nối mạch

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
        self._refresh_history()
        self._restore_thread()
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
        if hasattr(self, "btn_sum"):
            self.btn_sum.setText(f"Tóm tắt ({n})" if n else "Tóm tắt đã chọn")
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
        """Gỡ mọi item khỏi layout ngay (takeAt) + hẹn giờ hủy widget.
        deleteLater đơn thuần để lại zombie item trong layout cho đến khi
        event loop xử lý xong — gây đếm/hiển thị sai khi re-render nhanh."""
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w:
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
        self.btn_sum = QPushButton("Tóm tắt đã chọn")
        self.btn_sum.setObjectName("primary")
        self.btn_sum.clicked.connect(self.on_summarize)
        bar.addWidget(self.btn_sum)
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

        hint = QLabel("Ngày: repo phổ biến có cập nhật mới. Tuần/Tháng: repo tạo gần đây nhiều sao nhất.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)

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

    def _render_trending(self):
        self._clear_layout(self.trend_layout)
        if not self.repos:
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

    # ---------- TRANG AI (chat liền mạch) ----------
    def _build_ai_page(self) -> QWidget:
        w = QWidget()
        outer = QHBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ngăn kéo lịch sử — ẩn mặc định, bấm "Lịch sử" để mở
        self.hist_drawer = QFrame()
        self.hist_drawer.setObjectName("drawer")
        self.hist_drawer.setFixedWidth(270)
        dv = QVBoxLayout(self.hist_drawer)
        dv.setContentsMargins(10, 14, 10, 12)
        dv.setSpacing(8)
        dh = QHBoxLayout()
        dh_lbl = QLabel("Lịch sử")
        dh_lbl.setObjectName("sectionhead")
        dh.addWidget(dh_lbl, 1)
        b_clear = QPushButton("Xóa")
        b_clear.setObjectName("chipbtn")
        b_clear.setToolTip("Xóa toàn bộ lịch sử AI")
        b_clear.clicked.connect(self._clear_history)
        dh.addWidget(b_clear)
        dv.addLayout(dh)
        self.hist_list = QListWidget()
        self.hist_list.itemClicked.connect(self._load_history_item)
        dv.addWidget(self.hist_list, 1)
        self.hist_drawer.setVisible(False)
        outer.addWidget(self.hist_drawer)

        col = QWidget()
        v = QVBoxLayout(col)
        v.setContentsMargins(18, 16, 18, 12)
        v.setSpacing(10)

        head = QHBoxLayout()
        t = QLabel("AI")
        t.setObjectName("pagehead")
        head.addWidget(t, 1)
        self.cbo_model = QComboBox()
        self.cbo_model.setEditable(True)
        models = list(config.COMMON_MODELS)
        cur = storage.get_model()
        if cur and cur not in models:
            models.insert(0, cur)
        for m in models:
            self.cbo_model.addItem(m)
        self.cbo_model.setCurrentText(cur)
        self.cbo_model.setMinimumWidth(240)
        self.cbo_model.setToolTip("Model AI — chọn từ danh sách hoặc gõ ID model OpenRouter")
        self.cbo_model.activated.connect(lambda _i: self._on_model_changed(self.cbo_model.currentText()))
        le = self.cbo_model.lineEdit()
        if le:
            le.returnPressed.connect(lambda: self._on_model_changed(self.cbo_model.currentText()))
        head.addWidget(self.cbo_model, 0, Qt.AlignVCenter)
        self.btn_hist = QPushButton("Lịch sử")
        self.btn_hist.setObjectName("chipbtn")
        self.btn_hist.setToolTip("Xem các lần tóm tắt / hỏi đáp cũ")
        self.btn_hist.clicked.connect(self._toggle_history)
        head.addWidget(self.btn_hist, 0, Qt.AlignVCenter)
        v.addLayout(head)

        # hàng chip "Đã chọn" — _render_ai_selected lấp đầy
        self.sel_row = QHBoxLayout()
        self.sel_row.setSpacing(6)
        v.addLayout(self.sel_row)

        # luồng chat
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_body = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_body)
        self.chat_layout.setAlignment(Qt.AlignTop)
        self.chat_layout.setSpacing(10)
        self.chat_scroll.setWidget(self.chat_body)
        v.addWidget(self.chat_scroll, 1)
        # bám đáy mượt: ghim ngay khi nội dung cao lên (rangeChanged), không để bị đẩy lên
        sb = self.chat_scroll.verticalScrollBar()
        sb.rangeChanged.connect(self._on_chat_range)
        sb.valueChanged.connect(self._on_chat_scrolled)
        self._follow_bottom = True
        self._placeholder = QLabel("Chọn tin/repo ở trang Tin tức / Trending rồi bấm “Tóm tắt” hoặc "
                                   "“Gợi ý ý tưởng” ở dưới — hoặc gõ thẳng câu hỏi. Cả luồng nằm ở đây, "
                                   "hỏi nối mạch được.")
        self._placeholder.setObjectName("selhint")
        self._placeholder.setWordWrap(True)
        self.chat_layout.addWidget(self._placeholder)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        c1 = QPushButton("Tóm tắt")
        c1.setObjectName("chipbtn")
        c1.clicked.connect(self.on_summarize)
        c2 = QPushButton("Gợi ý ý tưởng")
        c2.setObjectName("chipbtn")
        c2.clicked.connect(self.on_ideas)
        chips.addWidget(c1)
        chips.addWidget(c2)
        chips.addStretch(1)
        hint = QLabel("Enter để gửi")
        hint.setObjectName("selhint")
        chips.addWidget(hint)
        v.addLayout(chips)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.txt_chat = QLineEdit()
        self.txt_chat.setPlaceholderText("Hỏi thêm về các mục đã chọn…")
        self.txt_chat.returnPressed.connect(self.on_chat)
        bar.addWidget(self.txt_chat, 1)
        b_send = QPushButton("Gửi")
        b_send.setObjectName("primary")
        b_send.clicked.connect(self.on_chat)
        bar.addWidget(b_send)
        v.addLayout(bar)

        self._render_ai_selected()
        outer.addWidget(col, 1)
        return w

    # ----- tin nhắn trong luồng chat -----
    def _add_user_msg(self, text: str):
        if getattr(self, "_placeholder", None) is not None:
            self._placeholder.deleteLater()
            self._placeholder = None
        f = QFrame()
        f.setObjectName("msg_user")
        h = QHBoxLayout(f)
        h.setContentsMargins(10, 7, 10, 7)
        l = QLabel(html.escape(text))
        l.setObjectName("msgtext")
        l.setWordWrap(True)
        l.setTextInteractionFlags(Qt.TextSelectableByMouse)
        h.addWidget(l)
        wrap = QWidget()
        hrow = QHBoxLayout(wrap)
        hrow.setContentsMargins(0, 0, 0, 0)
        hrow.addStretch(1)
        hrow.addWidget(f)
        self.chat_layout.addWidget(wrap)
        self._scroll_chat_bottom()

    def _add_ai_msg(self, text: str) -> QLabel:
        """Thêm khối trả lời AI. Trả về label nội dung để cập nhật sau."""
        f = QFrame()
        f.setObjectName("msg_ai")
        v = QVBoxLayout(f)
        v.setContentsMargins(11, 8, 11, 9)
        v.setSpacing(4)
        head = QHBoxLayout()
        lb = QLabel("AI")
        lb.setObjectName("ailabel")
        head.addWidget(lb)
        head.addStretch(1)
        cp = QPushButton("Copy")
        cp.setObjectName("chipbtn")
        cp.setToolTip("Copy nội dung trả lời")
        cp.clicked.connect(lambda _=False, t=text: QApplication.clipboard().setText(t))
        head.addWidget(cp)
        v.addLayout(head)
        content = QLabel(_fmt_ai(text))
        content.setObjectName("msgtext")
        content.setWordWrap(True)
        content.setTextFormat(Qt.RichText)
        content.setOpenExternalLinks(True)
        content.setTextInteractionFlags(Qt.TextBrowserInteraction)
        v.addWidget(content)
        wrap = QWidget()
        hrow = QHBoxLayout(wrap)
        hrow.setContentsMargins(0, 0, 0, 0)
        hrow.addWidget(f, 5)
        hrow.addStretch(1)
        self.chat_layout.addWidget(wrap)
        self._scroll_chat_bottom()
        return content

    def _near_bottom(self) -> bool:
        """Đang ở gần đáy luồng chat? (để không giật cuộn khi user đang đọc lên trên)"""
        sb = self.chat_scroll.verticalScrollBar()
        return sb.maximum() - sb.value() <= 32

    def _on_chat_range(self, _min, _max):
        """Nội dung cao lên (AI xuống dòng) → ghim ngay xuống đáy trong cùng nhịp layout,
        tránh khung hình bị 'đẩy lên' rồi giật xuống như khi scroll sau khi layout xong."""
        if self._follow_bottom:
            self.chat_scroll.verticalScrollBar().setValue(_max)

    def _on_chat_scrolled(self, val):
        """Người dùng tự cuộn: rời đáy thì ngừng bám, cuộn về đáy thì bám lại."""
        sb = self.chat_scroll.verticalScrollBar()
        self._follow_bottom = val >= sb.maximum() - 8

    def _throttled_stream(self, label):
        """Gom chunk streaming và chỉ vẽ tối đa ~7 lần/giây — chống giật khi AI chảy từng chữ.

        Trả về (on_chunk, stop): on_chunk nhận text tích lũy; stop() dừng timer khi xong.
        """
        buf = {"text": ""}
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(150)

        def flush():
            txt = buf["text"]
            label.setText(_fmt_ai(txt) + " <span style='color:#378ADD'>▌</span>")
            # văn bản càng dài thì layout càng tốn → giãn nhịp vẽ để giữ mượt
            timer.setInterval(250 if len(txt) > 4000 else 150)
            # việc cuộn do _on_chat_range lo (ghim cùng nhịp layout) → không cuộn ở đây

        timer.timeout.connect(flush)

        def on_chunk(part):
            buf["text"] = part
            if not timer.isActive():
                timer.start()

        def stop():
            timer.stop()
            timer.deleteLater()

        return on_chunk, stop

    def _scroll_chat_bottom(self, force: bool = True):
        sb = self.chat_scroll.verticalScrollBar()

        def go():
            if force or sb.maximum() - sb.value() <= 32:
                sb.setValue(sb.maximum())

        QTimer.singleShot(0, go)

    def _chosen(self):
        n = [x for x in self.news if x["id"] in self.sel_news]
        r = [x for x in self.repos if x["id"] in self.sel_repos]
        p = [x for x in self.papers if x["id"] in self.sel_papers]
        return n, r, p

    def _sel_desc(self, n, r, p) -> str:
        parts = []
        if n:
            parts.append(f"{len(n)} tin")
        if r:
            parts.append(f"{len(r)} repo")
        if p:
            parts.append(f"{len(p)} paper")
        return " + ".join(parts)

    def _build_ctx(self, n, r, p) -> str:
        ctx = "\n".join(f"- {x['title']} ({x['url']})" for x in n)
        ctx += "\n" + "\n".join(f"- {x['full_name']}: {x['desc']}" for x in r)
        if p:
            ctx += "\n" + "\n".join(
                f"- [paper] {x['title']} — {(x.get('abstract') or '')[:250]} ({x.get('url') or ''})"
                for x in p)
        return ctx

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
            self.sel_row.addWidget(self._chip(x["id"], x["source"], x["title"][:34]))
        for x in r:
            self.sel_row.addWidget(self._chip(x["id"], "GitHub", x["full_name"][:34]))
        for x in p:
            self.sel_row.addWidget(self._chip(x["id"], x.get("source", "arXiv"), x["title"][:34]))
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
        t = QLabel(html.escape(title))
        t.setObjectName("selhint")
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

    # ----- lịch sử (ngăn kéo) -----
    def _toggle_history(self):
        vis = not self.hist_drawer.isVisible()
        self.hist_drawer.setVisible(vis)
        if vis:
            self._refresh_history()

    def _refresh_history(self):
        if not hasattr(self, "hist_list"):
            return
        self.hist_list.clear()
        self._hist_cache = storage.get_history()
        for h in self._hist_cache:
            QListWidgetItem(f"[{h.get('type')}] {h.get('input', '')[:60]}", self.hist_list)

    def _load_history_item(self, item: QListWidgetItem):
        idx = self.hist_list.row(item)
        if 0 <= idx < len(self._hist_cache):
            h = self._hist_cache[idx]
            self._add_user_msg(h.get("input", "") or "(không có đầu vào)")
            self._add_ai_msg(h.get("output", ""))

    def _clear_history(self):
        storage.clear_history()
        self._refresh_history()

    def _on_model_changed(self, text: str):
        """Đổi model nhanh ngay trên trang AI — lưu ngay, không cần vào Cài đặt."""
        m = (text or "").strip()
        if not m or m == storage.get_model():
            return
        storage.set_setting("openrouter_model", m)
        if hasattr(self, "lbl_model"):
            self.lbl_model.setText(f"OpenRouter · {m}")
        self.statusBar().showMessage(f"Đã chuyển model: {m}", 3000)

    def _creds(self):
        return storage.get_api_key(), storage.get_model()

    def on_summarize(self):
        n, r, p = self._chosen()
        if not n and not r and not p:
            QMessageBox.information(self, "AI", "Tick chọn ít nhất 1 tin, repo hoặc paper trước.")
            return
        key, model = self._creds()
        self._set_page("ai")
        self._add_user_msg(f"Tóm tắt {self._sel_desc(n, r, p)} đã chọn")
        pending = self._add_ai_msg("AI đang tóm tắt…")
        self.statusBar().showMessage("AI đang tóm tắt…")

        chunk, stop_stream = self._throttled_stream(pending)

        def done(out):
            stop_stream()
            pending.setText(_fmt_ai(out))
            self._last_ai_out = out
            storage.push_history({"type": "summary", "input": f"Tóm tắt {len(n) + len(r) + len(p)} mục",
                                  "output": out, "ts": time.time()})
            self._refresh_history()
            self.statusBar().showMessage("Xong.", 4000)

        w = self._run_stream(services.summarize_stream, done, chunk, n, r, key, model, p)
        w.failed.connect(lambda e, p2=pending: p2.setText(
            f"<span style='color:#F09595'>Lỗi: {html.escape(str(e))}</span>"))

    def on_ideas(self):
        n, r, p = self._chosen()
        key, model = self._creds()
        self._set_page("ai")
        self._add_user_msg(f"Gợi ý ý tưởng từ {self._sel_desc(n, r, p)}")
        pending = self._add_ai_msg("AI đang nghĩ ý tưởng…")
        self.statusBar().showMessage("AI đang gợi ý ý tưởng…")

        chunk, stop_stream = self._throttled_stream(pending)

        def done(out):
            stop_stream()
            pending.setText(_fmt_ai(out))
            self._last_ai_out = out
            storage.push_history({"type": "ideas", "input": f"Ý tưởng từ {len(n)} tin + {len(r)} repo + {len(p)} paper",
                                  "output": out, "ts": time.time()})
            self._refresh_history()
            self.statusBar().showMessage("Xong.", 4000)

        w = self._run_stream(services.suggest_ideas_stream, done, chunk, n, r, key, model, p)
        w.failed.connect(lambda e, p2=pending: p2.setText(
            f"<span style='color:#F09595'>Lỗi: {html.escape(str(e))}</span>"))

    def on_chat(self):
        q = self.txt_chat.text().strip()
        if not q:
            return
        n, r, p = self._chosen()
        key, model = self._creds()
        self.txt_chat.clear()
        self._set_page("ai")
        self._add_user_msg(q)
        pending = self._add_ai_msg("AI đang trả lời…")
        self.statusBar().showMessage("AI đang trả lời…")
        ctx = self._build_ctx(n, r, p) or "Tin công nghệ tổng hợp"
        if self._last_ai_out:  # hỏi nối mạch: kèm lượt trả lời gần nhất
            ctx += "\n\nTrả lời gần nhất của AI (để hỏi nối mạch):\n" + self._last_ai_out[-1500:]

        chunk, stop_stream = self._throttled_stream(pending)

        def done(out):
            stop_stream()
            pending.setText(_fmt_ai(out))
            self._last_ai_out = out
            storage.push_history({"type": "chat", "input": q, "output": out, "ts": time.time()})
            self._refresh_history()

        w = self._run_stream(services.ask_stream, done, chunk, ctx, q, key, model)
        w.failed.connect(lambda e, p=pending: p.setText(
            f"<span style='color:#F09595'>Lỗi: {html.escape(str(e))}</span>"))

    def _restore_thread(self):
        """Nạp lại vài lượt gần nhất (rút gọn) khi mở app.

        Bản tóm tắt chi tiết có thể dài hàng chục nghìn ký tự — nạp full nhiều lượt
        sẽ nặng layout và chậm khởi động, nên chỉ hiện phần đầu + ghi chú xem đầy đủ ở Lịch sử.
        """
        try:
            hist = storage.get_history()
        except Exception:
            return
        LIMIT, MAXLEN = 4, 1500
        for h in reversed(hist[:LIMIT]):  # cũ → mới để đúng thứ tự hội thoại
            if h.get("input"):
                self._add_user_msg(str(h["input"]))
            if h.get("output"):
                out = str(h["output"])
                if len(out) > MAXLEN:
                    out = (out[:MAXLEN] +
                           f"\n\n… (rút gọn khi khôi phục — bản đầy đủ {len(str(h['output'])):,} "
                           f"ký tự, xem ở nút “Lịch sử”)")
                self._add_ai_msg(out)
        if hist and hist[0].get("output"):  # mới nhất → dùng để hỏi nối mạch (giữ nguyên bản đầy đủ)
            self._last_ai_out = str(hist[0]["output"])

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
        b = QPushButton("Lưu")
        b.setObjectName("primary")
        b.clicked.connect(self._save_settings)
        v.addWidget(b)
        self.lbl_saved = QLabel("")
        self.lbl_saved.setObjectName("ok")
        v.addWidget(self.lbl_saved)

        hint = QLabel("1. Lấy key miễn phí tại openrouter.ai/keys<br>"
                      "2. Dán vào ô trên → Lưu (hoặc điền vào file <b>.env</b> cạnh app.py).<br>"
                      "3. Model mặc định: <b>nex-agi/nex-n2.5-pro:free</b><br>"
                      "4. Giá trị đã Lưu trong app sẽ ưu tiên hơn .env.")
        hint.setTextFormat(Qt.RichText)
        hint.setOpenExternalLinks(True)
        hint.setObjectName("hint")
        v.addWidget(hint)
        v.addStretch(1)
        return w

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
