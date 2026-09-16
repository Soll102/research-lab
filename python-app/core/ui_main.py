"""Cửa sổ chính PySide6 — nhẹ, đẹp, 1 người dùng."""
from __future__ import annotations
import datetime as dt
import time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QTabWidget,
    QLabel, QPushButton, QLineEdit, QComboBox, QCheckBox,
    QScrollArea, QFrame, QTextBrowser, QListWidget, QListWidgetItem,
    QSplitter, QMessageBox, QStatusBar, QApplication,
)
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl

from . import config, storage, services
from .workers import Worker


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


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("NewsReports — Radar công nghệ")
        self.resize(1150, 760)

        self.news: list[dict] = []
        self.repos: list[dict] = []
        self.sel_news: set = set()
        self.sel_repos: set = set()
        self.bookmarks: set = set(storage.get_bookmarks())
        self._workers: list = []
        self.hn_kind = "top"

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 10, 14, 10)

        # header
        head = QHBoxLayout()
        title = QLabel("<b>NewsReports</b>")
        title.setTextFormat(Qt.RichText)
        head.addWidget(title, 1)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("meta")
        head.addWidget(self.lbl_count)
        btn_refresh = QPushButton("Làm mới")
        btn_refresh.clicked.connect(lambda: (self.load_news(True), self.load_trending(True)))
        head.addWidget(btn_refresh)
        layout.addLayout(head)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_news_tab(), "Tin tức")
        self.tabs.addTab(self._build_trend_tab(), "Trending")
        self.tabs.addTab(self._build_ai_tab(), "AI")
        self.tabs.addTab(self._build_settings_tab(), "Cài đặt")

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Sẵn sàng.")

        self.load_news(False)
        self.load_trending(False)
        self._refresh_history()

    # ---------- helpers ----------
    def _run(self, fn, ok, *args, **kw):
        w = Worker(fn, *args, **kw)
        w.done.connect(ok)
        w.failed.connect(lambda e: self.statusBar().showMessage(f"Lỗi: {e}", 6000))
        w.failed.connect(lambda e: QMessageBox.warning(self, "Lỗi", e))
        self._workers.append(w)
        w.finished.connect(lambda: self._workers.remove(w) if w in self._workers else None)
        w.start()
        return w

    def _update_count(self):
        self.lbl_count.setText(f"Đã chọn {len(self.sel_news) + len(self.sel_repos)} · {len(self.bookmarks)} đã lưu")
        self._render_ai_selected()

    def _card(self, selected: bool) -> QFrame:
        f = QFrame()
        f.setObjectName("card_selected" if selected else "card")
        f.setFrameShape(QFrame.StyledPanel)
        return f

    # ---------- TAB TIN TỨC ----------
    def _build_news_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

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
        btn_sum = QPushButton("Tóm tắt đã chọn")
        btn_sum.setObjectName("primary")
        btn_sum.clicked.connect(self.on_summarize)
        bar.addWidget(btn_sum)
        lay.addLayout(bar)

        self.news_scroll = QScrollArea()
        self.news_scroll.setWidgetResizable(True)
        self.news_body = QWidget()
        self.news_layout = QVBoxLayout(self.news_body)
        self.news_layout.setAlignment(Qt.AlignTop)
        self.news_scroll.setWidget(self.news_body)
        lay.addWidget(self.news_scroll, 1)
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

        kind = self.hn_kind  # chốt kind để tránh race khi bấm tab liên tục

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
        for i in reversed(range(self.news_layout.count())):
            self.news_layout.itemAt(i).widget().deleteLater()
        items = self._filtered_news()
        if not items:
            self.news_layout.addWidget(QLabel("Chưa có tin. Bấm “Làm mới”."))
            return
        for n in items[:80]:
            nid = n["id"]
            card = self._card(nid in self.sel_news)
            lay = QHBoxLayout(card)
            chk = QCheckBox()
            chk.setChecked(nid in self.sel_news)
            chk.setToolTip("Chọn để AI tóm tắt")
            chk.stateChanged.connect(lambda _=0, _id=nid: self._toggle_news(_id))
            lay.addWidget(chk, 0, Qt.AlignTop)
            body = QVBoxLayout()
            t = QLabel(f"<a href='{n['url']}' style='text-decoration:none;color:#ffffff'>{n['title']}</a>")
            t.setObjectName("title")
            t.setWordWrap(True)
            t.setOpenExternalLinks(True)
            body.addWidget(t)
            meta = QLabel(f"{n['source']} · ▲ {n.get('points',0)} · 💬 {n.get('comments',0)} · {n.get('author','')} · {time_ago(n.get('published',''))}")
            meta.setObjectName("meta")
            body.addWidget(meta)
            if n.get("desc"):
                d = QLabel(n["desc"][:200])
                d.setObjectName("desc")
                d.setWordWrap(True)
                body.addWidget(d)
            row = QHBoxLayout()
            b_mark = QPushButton("★ Đã lưu" if nid in self.bookmarks else "☆ Lưu")
            b_mark.clicked.connect(lambda _=False, _id=nid, _b=b_mark: self._toggle_mark(_id, _b))
            b_open = QPushButton("Mở link ↗")
            b_open.clicked.connect(lambda _=False, _u=n["url"]: QDesktopServices.openUrl(QUrl(_u)))
            row.addWidget(b_mark)
            row.addWidget(b_open)
            row.addStretch(1)
            body.addLayout(row)
            lay.addLayout(body, 1)
            self.news_layout.addWidget(card)

    def _toggle_news(self, nid: str):
        self.sel_news.discard(nid) if nid in self.sel_news else self.sel_news.add(nid)
        self._update_count()
        self._render_news()

    def _toggle_mark(self, nid: str, btn: QPushButton):
        self.bookmarks = set(storage.toggle_bookmark(nid))
        btn.setText("★ Đã lưu" if nid in self.bookmarks else "☆ Lưu")
        self._update_count()

    # ---------- TAB TRENDING ----------
    def _build_trend_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        bar = QHBoxLayout()
        self.seg_range: dict[str, QPushButton] = {}
        for key, label in [("daily", "📅 Ngày"), ("weekly", "📊 Tuần"), ("monthly", "📈 Tháng")]:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setObjectName("seg_active" if key == "daily" else "seg")
            b.clicked.connect(lambda _=False, k=key: self._set_range(k))
            self.seg_range[key] = b
            bar.addWidget(b)
        self.trange = "daily"
        self.cbo_lang = QComboBox()
        self.cbo_lang.addItems(["Mọi ngôn ngữ"] + [x for x in config.POPULAR_LANGUAGES if x])
        self.cbo_lang.currentIndexChanged.connect(lambda _: self.load_trending(True))
        bar.addWidget(self.cbo_lang)
        btn = QPushButton("💡 Gợi ý ý tưởng")
        btn.setObjectName("primary")
        btn.clicked.connect(self.on_ideas)
        bar.addWidget(btn)
        lay.addLayout(bar)
        hint = QLabel("Ngày: repo phổ biến có cập nhật mới. Tuần/Tháng: repo tạo gần đây nhiều sao nhất.")
        hint.setObjectName("meta")
        lay.addWidget(hint)
        self.trend_scroll = QScrollArea()
        self.trend_scroll.setWidgetResizable(True)
        self.trend_body = QWidget()
        self.trend_layout = QVBoxLayout(self.trend_body)
        self.trend_layout.setAlignment(Qt.AlignTop)
        self.trend_scroll.setWidget(self.trend_body)
        lay.addWidget(self.trend_scroll, 1)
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
        key = f"trend_v2_{self.trange}_{lang or 'all'}"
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
        for i in reversed(range(self.trend_layout.count())):
            self.trend_layout.itemAt(i).widget().deleteLater()
        if not self.repos:
            self.trend_layout.addWidget(QLabel("Chưa có repo. Bấm “Làm mới”."))
            return
        for idx, r in enumerate(self.repos, 1):
            rid = r["id"]
            card = self._card(rid in self.sel_repos)
            lay = QHBoxLayout(card)
            chk = QCheckBox()
            chk.setChecked(rid in self.sel_repos)
            chk.stateChanged.connect(lambda _=0, _id=rid: self._toggle_repo(_id))
            lay.addWidget(chk, 0, Qt.AlignTop)
            body = QVBoxLayout()
            t = QLabel(f"<a href='{r['url']}' style='text-decoration:none;color:#ffffff'>#{idx} {r['full_name']}</a>")
            t.setObjectName("title")
            t.setOpenExternalLinks(True)
            t.setWordWrap(True)
            body.addWidget(t)
            if r.get("desc"):
                d = QLabel(r["desc"][:220])
                d.setObjectName("desc")
                d.setWordWrap(True)
                body.addWidget(d)
            meta = QLabel(f"⭐ {r.get('stars',0):,} · ⑂ {r.get('forks',0):,} · {r.get('lang','?')}")
            meta.setObjectName("meta")
            body.addWidget(meta)
            b_open = QPushButton("Mở GitHub ↗")
            b_open.clicked.connect(lambda _=False, _u=r["url"]: QDesktopServices.openUrl(QUrl(_u)))
            row = QHBoxLayout()
            row.addWidget(b_open)
            row.addStretch(1)
            body.addLayout(row)
            lay.addLayout(body, 1)
            self.trend_layout.addWidget(card)

    def _toggle_repo(self, rid):
        self.sel_repos.discard(rid) if rid in self.sel_repos else self.sel_repos.add(rid)
        self._update_count()
        self._render_trending()

    # ---------- TAB AI ----------
    def _build_ai_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        split = QSplitter(Qt.Horizontal)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(QLabel("<b>📌 Đã chọn</b>"))
        self.ai_list = QListWidget()
        ll.addWidget(self.ai_list, 1)
        row = QHBoxLayout()
        b1 = QPushButton("✨ Tóm tắt")
        b1.setObjectName("primary")
        b1.clicked.connect(self.on_summarize)
        b2 = QPushButton("💡 Ý tưởng")
        b2.clicked.connect(self.on_ideas)
        row.addWidget(b1)
        row.addWidget(b2)
        ll.addLayout(row)
        self.txt_chat = QLineEdit()
        self.txt_chat.setPlaceholderText("Hỏi thêm… (Enter để gửi)")
        self.txt_chat.returnPressed.connect(self.on_chat)
        ll.addWidget(self.txt_chat)
        ll.addWidget(QLabel("<b>🕘 Lịch sử</b>"))
        self.hist_list = QListWidget()
        self.hist_list.itemClicked.connect(self._load_history_item)
        ll.addWidget(self.hist_list, 1)
        b_clear = QPushButton("Xóa lịch sử")
        b_clear.clicked.connect(lambda: (storage.clear_history(), self._refresh_history()))
        ll.addWidget(b_clear)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.addWidget(QLabel("<b>🤖 Kết quả AI</b>"))
        self.txt_out = QTextBrowser()
        self.txt_out.setObjectName("output")
        self.txt_out.setOpenExternalLinks(True)
        rl.addWidget(self.txt_out, 1)
        row2 = QHBoxLayout()
        b_copy = QPushButton("📋 Copy")
        b_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.txt_out.toPlainText()))
        row2.addWidget(b_copy)
        row2.addStretch(1)
        rl.addLayout(row2)
        split.addWidget(right)
        split.setSizes([380, 700])
        lay.addWidget(split)
        return w

    def _chosen(self):
        n = [x for x in self.news if x["id"] in self.sel_news]
        r = [x for x in self.repos if x["id"] in self.sel_repos]
        return n, r

    def _render_ai_selected(self):
        if not hasattr(self, "ai_list"):
            return
        self.ai_list.clear()
        for n in self.news:
            if n["id"] in self.sel_news:
                QListWidgetItem(f"🗞 {n['title'][:90]}", self.ai_list)
        for r in self.repos:
            if r["id"] in self.sel_repos:
                QListWidgetItem(f"🚀 {r['full_name']}", self.ai_list)

    def _refresh_history(self):
        self.hist_list.clear()
        self._hist_cache = storage.get_history()
        for h in self._hist_cache:
            QListWidgetItem(f"[{h.get('type')}] {h.get('input','')[:80]}", self.hist_list)

    def _load_history_item(self, item: QListWidgetItem):
        idx = self.hist_list.row(item)
        if 0 <= idx < len(self._hist_cache):
            self.txt_out.setPlainText(self._hist_cache[idx].get("output", ""))

    def _creds(self):
        return storage.get_api_key(), storage.get_model()

    def on_summarize(self):
        n, r = self._chosen()
        if not n and not r:
            QMessageBox.information(self, "AI", "Tick chọn ít nhất 1 tin hoặc 1 repo trước.")
            return
        key, model = self._creds()
        self.tabs.setCurrentIndex(2)
        self.txt_out.setPlainText("AI đang tóm tắt…")
        self.statusBar().showMessage("AI đang tóm tắt…")

        def ok(out):
            self.txt_out.setPlainText(out)
            storage.push_history({"type": "summary", "input": f"Tóm tắt {len(n)+len(r)} mục",
                                  "output": out, "ts": time.time()})
            self._refresh_history()
            self.statusBar().showMessage("Xong.", 4000)

        self._run(services.summarize, ok, n, r, key, model)

    def on_ideas(self):
        n, r = self._chosen()
        key, model = self._creds()
        self.tabs.setCurrentIndex(2)
        self.txt_out.setPlainText("AI đang nghĩ ý tưởng…")
        self.statusBar().showMessage("AI đang gợi ý ý tưởng…")

        def ok(out):
            self.txt_out.setPlainText(out)
            storage.push_history({"type": "ideas", "input": f"Ý tưởng từ {len(n)} tin + {len(r)} repo",
                                  "output": out, "ts": time.time()})
            self._refresh_history()
            self.statusBar().showMessage("Xong.", 4000)

        self._run(services.suggest_ideas, ok, n, r, key, model)

    def on_chat(self):
        q = self.txt_chat.text().strip()
        if not q:
            return
        n, r = self._chosen()
        ctx = "\n".join(f"- {x['title']} ({x['url']})" for x in n)
        ctx += "\n" + "\n".join(f"- {x['full_name']}: {x['desc']}" for x in r)
        key, model = self._creds()
        self.txt_chat.clear()
        self.txt_out.setPlainText("AI đang trả lời…")

        def ok(out):
            self.txt_out.setPlainText(out)
            storage.push_history({"type": "chat", "input": q, "output": out, "ts": time.time()})
            self._refresh_history()

        self._run(services.ask, ok, ctx or "Tin công nghệ tổng hợp", q, key, model)

    # ---------- TAB CÀI ĐẶT ----------
    def _build_settings_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setAlignment(Qt.AlignTop)
        lay.addWidget(QLabel("<b>⚙ Cài đặt OpenRouter</b>"))
        lay.addWidget(QLabel("API Key (chỉ lưu trên máy bạn):"))
        self.txt_key = QLineEdit()
        self.txt_key.setEchoMode(QLineEdit.Password)
        self.txt_key.setText(storage.get_api_key())
        self.txt_key.setPlaceholderText("sk-or-v1-...")
        lay.addWidget(self.txt_key)
        lay.addWidget(QLabel("Model:"))
        self.txt_model = QLineEdit()
        self.txt_model.setText(storage.get_model())
        lay.addWidget(self.txt_model)
        lay.addWidget(QLabel("GitHub Token (không bắt buộc — chỉ khi bị rate limit):"))
        self.txt_gh = QLineEdit()
        self.txt_gh.setEchoMode(QLineEdit.Password)
        self.txt_gh.setText(storage.get_github_token())
        self.txt_gh.setPlaceholderText("ghp_... (lấy tại github.com/settings/tokens)")
        lay.addWidget(self.txt_gh)
        b = QPushButton("💾 Lưu")
        b.setObjectName("primary")
        b.clicked.connect(self._save_settings)
        lay.addWidget(b)
        self.lbl_saved = QLabel("")
        lay.addWidget(self.lbl_saved)
        hint = QLabel("1. Lấy key miễn phí tại openrouter.ai/keys<br>2. Dán vào ô trên → Lưu (hoặc điền vào file <b>.env</b> cạnh app.py).<br>3. Model mặc định: <b>nex-agi/nex-n2.5-pro:free</b><br>4. Giá trị đã Lưu trong app sẽ ưu tiên hơn .env.")
        hint.setTextFormat(Qt.RichText)
        hint.setOpenExternalLinks(True)
        hint.setObjectName("meta")
        lay.addWidget(hint)
        lay.addStretch(1)
        return w

    def _save_settings(self):
        storage.set_setting("openrouter_key", self.txt_key.text().strip())
        storage.set_setting("openrouter_model", self.txt_model.text().strip() or config.DEFAULT_MODEL)
        storage.set_setting("github_token", self.txt_gh.text().strip())
        import os as _os
        _os.environ["GITHUB_TOKEN"] = self.txt_gh.text().strip()  # áp dụng ngay, khỏi restart
        self.lbl_saved.setText("Đã lưu! ✅")
        self.statusBar().showMessage("Đã lưu cài đặt.", 3000)
