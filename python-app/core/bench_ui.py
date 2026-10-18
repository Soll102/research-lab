"""Benchmarks and New-models pages.

**Benchmarks** is a tab bar with one tab per provider, matching the Labs page's
Progress / Report / Artifacts. Side-by-side panels squeezed 694 rows and a chart
into half a window each, so nothing was readable; one provider per tab gives each
the full width.

**New models** is a news feed, not a table. A leaderboard tells you which model
scores highest; it says nothing about *what changed*. This page shows one card
per announced-but-not-yet-served model, plus real articles asked for by model
name (Hacker News search) and any article in the app's existing news feeds that
actually mentions one of them. No chart: a bar chart answers "which model scores
highest", which the Benchmarks page already does.

Why two providers at all, measured 2026-10-18 — they do not overlap:

* Artificial Analysis sees models nobody sells yet: 268 of its 694 scored rows
  carry no pricing at all. Only AA can answer "what is about to ship".
* OpenRouter knows real traffic and real `:free` usage. Its benchmark endpoint
  returns **zero** free rows, so the app's own models are scored from AA and the
  gap is labelled rather than hidden.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QTabWidget,
                               QVBoxLayout, QWidget)

from . import bench_data as BD
from . import budget as B

BG, FG, GRID = "#12141A", "#C8CDD6", "#2A2F3A"
C_AA, C_OR, C_MISS = "#FAC775", "#85B7EB", "#5C6270"
TOP_N = 20


def _human_tokens(n) -> str:
    """1234567 -> '1.2M' — OpenRouter's weekly token counts are 8+ digits."""
    try:
        v = float(n or 0)
    except (TypeError, ValueError):
        return "0"
    for unit, div in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if v >= div:
            return f"{v / div:.1f}{unit}"
    return f"{v:.0f}"


class _Panel(QWidget):
    """One provider's tab: header, compact bar chart, scrollable ranked list.

    The list is the point of the tab: it holds every scored model (AA: ~700,
    OpenRouter: every :free model) and must scroll — so the chart stays small
    and the scroll area takes the rest of the height.
    """

    def __init__(self, title: str, color: str, parent=None):
        super().__init__(parent)
        self.color = color
        self._rows: list[dict] = []

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        head = QHBoxLayout()
        t = QLabel(title)
        t.setObjectName("pagehead")
        head.addWidget(t, 1)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("meta")
        head.addWidget(self.lbl_count, 0, Qt.AlignVCenter)
        v.addLayout(head)

        self.chart = QLabel("")
        self.chart.setAlignment(Qt.AlignCenter)
        self.chart.setMinimumHeight(240)
        self.chart.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        v.addWidget(self.chart)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        body = QWidget()
        self.list_layout = QVBoxLayout(body)
        self.list_layout.setAlignment(Qt.AlignTop)
        self.list_layout.setSpacing(2)
        self.scroll.setWidget(body)
        v.addWidget(self.scroll, 1)

        self.attr = QLabel("")
        self.attr.setObjectName("hint")
        self.attr.setWordWrap(True)
        v.addWidget(self.attr)

    def show_rows(self, rows: list[dict], attribution: str = "") -> None:
        self._rows = rows or []
        self.attr.setText(attribution)
        self.lbl_count.setText(f"{len(self._rows)} models" if self._rows else "")
        self._draw_chart()
        self._draw_list()

    def _draw_chart(self) -> None:
        """Horizontal bars for the top 20, rendered once into a pixmap.

        A static pixmap rather than a live canvas: the page repaints once per
        refresh, and keeping a FigureCanvas alive per tab costs a matplotlib
        figure for the whole session for no benefit.
        """
        top = [r for r in self._rows if r.get("score") is not None][:TOP_N]
        if not top:
            self.chart.setPixmap(QPixmap())
            self.chart.setText("No scored models")
            return
        try:
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            from PySide6.QtGui import QImage

            names = [str(r.get("name") or "?")[:40] for r in reversed(top)]
            vals = [float(r["score"]) for r in reversed(top)]
            fig = Figure(figsize=(9.0, max(2.2, 0.32 * len(vals))),
                         dpi=100, facecolor=BG)
            ax = fig.add_subplot(111)
            ax.set_facecolor(BG)
            ax.barh(names, vals, color=self.color, height=0.62)
            for y, val in enumerate(vals):
                ax.text(val, y, f" {val:.1f}", va="center", color=FG, fontsize=8)
            ax.set_xlim(0, (max(vals) * 1.18) if vals else 1)
            ax.tick_params(colors=FG, labelsize=8, length=0)
            for spine in ax.spines.values():
                spine.set_color(GRID)
            ax.grid(axis="x", color=GRID, linewidth=0.6)
            ax.set_axisbelow(True)
            fig.tight_layout()

            canvas = FigureCanvasAgg(fig)
            canvas.draw()
            w, h = canvas.get_width_height()
            img = QImage(bytes(canvas.buffer_rgba()), w, h,
                         QImage.Format_RGBA8888).copy()
            self.chart.setText("")
            self.chart.setPixmap(QPixmap.fromImage(img))
        except Exception:
            self.chart.setPixmap(QPixmap())
            self.chart.setText("Chart unavailable (matplotlib missing)")

    def _draw_list(self) -> None:
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        if not self._rows:
            self.list_layout.addWidget(self._desc("Nothing to show."))
            return
        for r in self._rows:
            score = r.get("score")
            if score is None:
                score_txt, col = "not evaluated", C_MISS
            else:
                score_txt, col = f"{score:.1f}", self.color
            line = QLabel(
                f"<span style='color:{col};font-weight:600'>{score_txt}</span>"
                f"&nbsp;&nbsp;<span style='color:{FG}'>{r.get('name') or '?'}</span>")
            line.setObjectName("meta")
            line.setWordWrap(True)
            extra = []
            if r.get("creator"):
                extra.append(str(r["creator"]))
            if r.get("tok_s"):
                extra.append(f"{r['tok_s']:.0f} tok/s")
            if r.get("tokens"):
                extra.append(f"{_human_tokens(r['tokens'])} tokens/wk")
            if r.get("released"):
                extra.append(f"released {r['released']}")
            tip = (r.get("benchmark") or "")
            if extra:
                tip = (tip + " · " if tip else "") + " · ".join(extra)
            line.setToolTip(tip or " ")
            self.list_layout.addWidget(line)

    @staticmethod
    def _desc(text: str) -> QLabel:
        l = QLabel(text)
        l.setObjectName("desc")
        l.setWordWrap(True)
        return l


def build_benchmarks_page(win) -> QWidget:
    """One tab per provider — AA's full ranking, and OpenRouter's free models.

    The OpenRouter tab lists only `:free` models: the ones this app runs
    first (scored by Artificial Analysis — OpenRouter publishes no `:free`
    benchmark rows), then every other free model in the daily rankings by
    real traffic. The paid `/benchmarks` leaderboard is not shown: this app
    only ever runs free models, so paid rows were noise.

    Widgets may only be built on the GUI thread: when a worker thread calls
    show_rows() directly, the labels are created off-thread, the body's
    layout never activates (every row collapses onto the first and the
    scrollbar stays at 0), and the user cannot scroll the list at all. So
    the network happens in the background and the painting happens here.
    """
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(18, 16, 18, 12)
    v.setSpacing(10)

    head = QHBoxLayout()
    t = QLabel("Benchmarks")
    t.setObjectName("pagehead")
    head.addWidget(t, 1)
    btn = QPushButton("↻ Refresh")
    head.addWidget(btn, 0, Qt.AlignVCenter)
    v.addLayout(head)

    tabs = QTabWidget()
    tabs.setDocumentMode(True)   # same flat tab style as the Labs page
    pa = _Panel("Artificial Analysis", C_AA)
    pb = _Panel("OpenRouter", C_OR)
    tabs.addTab(pa, "Artificial Analysis")
    tabs.addTab(pb, "OpenRouter")
    v.addWidget(tabs, 1)

    def paint(res):
        aa_rows, or_rows = res
        if aa_rows:
            pa.show_rows(aa_rows, BD.AA_ATTR)
        else:
            pa.show_rows([], "No data — add an Artificial Analysis key in "
                             "Settings, or the feed is unavailable.")
        pb.show_rows(or_rows, BD.OR_ATTR)

    def load():
        def job():
            aa_rows = BD.normalize_aa(BD.fetch_aa())
            or_rows = BD.or_free_models(aa_rows, BD.fetch_or_rankings(),
                                        list(B.FREE_MODELS))
            return aa_rows, or_rows
        win._run(job, paint, modal=False)

    btn.clicked.connect(load)
    win._bench_refresh = load
    return w


def build_newmodels_page(win) -> QWidget:
    """News about upcoming models — cards, not charts, not tables.

    Three sources, ranked by how well they answer "what is coming":

    1. **Artificial Analysis** — every model it scores that no provider
       sells yet (score without pricing). This is the only feed that knows
       a model *before* it ships.
    2. **Hacker News search** — real articles, asked for by model name,
       because the top/new lists rarely carry announcements.
    3. **The app's own news feeds** — articles already loaded that happen
       to mention one of those models.

    No chart: a bar chart answers "which model scores highest", which the
    Benchmarks page already does. Here the question is "what changed".
    """
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(18, 16, 18, 12)
    v.setSpacing(10)

    head = QHBoxLayout()
    t = QLabel("New models")
    t.setObjectName("pagehead")
    head.addWidget(t, 1)
    btn = QPushButton("↻ Refresh")
    head.addWidget(btn, 0, Qt.AlignVCenter)
    v.addLayout(head)

    scroll, lay = win._scroll_with_layout()
    v.addWidget(scroll, 1)

    def paint(res):
        cards, articles = res
        while lay.count():
            item = lay.takeAt(0)
            wd = item.widget()
            if wd is not None:
                wd.setParent(None)

        if not cards:
            lay.addWidget(win._empty_label(
                "No data — add an Artificial Analysis key in Settings."))
            lay.addWidget(win._empty_label(BD.AA_ATTR))
            return

        sec = QLabel(f"Upcoming — announced, not yet served ({len(cards)})")
        sec.setObjectName("sectionhead")
        lay.addWidget(sec)
        for c in cards[:80]:
            lay.addWidget(_news_card(c))

        if articles:
            sec2 = QLabel(f"News & articles ({len(articles)})")
            sec2.setObjectName("sectionhead")
            lay.addWidget(sec2)
            for n in articles[:40]:
                lay.addWidget(_news_card(n, from_news=True))

        lay.addWidget(win._empty_label(
            f"{BD.AA_ATTR} · Articles: Hacker News search · "
            f"{BD.OR_ATTR}"))

    def load():
        def job():
            aa_raw = BD.fetch_aa()
            cards = BD.model_news_cards(aa_raw)
            articles = BD.model_articles(aa_raw)
            seen = BD.seen_hit_ids(articles)
            for n in BD.related_coverage(cards, getattr(win, "news", []) or []):
                nid = str(n.get("id") or n.get("url") or "")
                if nid and nid not in seen:
                    seen.add(nid)
                    articles.append(n)
            return cards, articles
        win._run(job, paint, modal=False)

    btn.clicked.connect(load)
    win._newmodels_refresh = load
    return w


def _news_card(item: dict, from_news: bool = False) -> QWidget:
    """One news/model card, matching the News page's visual language."""
    card = QFrame()
    card.setObjectName("card")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(12, 10, 12, 10)
    lay.setSpacing(3)

    url = str(item.get("url") or "")
    title = str(item.get("title") or "?")
    if url:
        t = QLabel(f"<a href='{url}' style='text-decoration:none;color:#F2F4F8'>{title}</a>")
        t.setOpenExternalLinks(True)
        t.setToolTip("Open in browser")
    else:
        t = QLabel(f"<span style='color:#F2F4F8'>{title}</span>")
    t.setObjectName("title")
    t.setWordWrap(True)
    lay.addWidget(t)

    meta_bits = []
    if item.get("source"):
        meta_bits.append(str(item["source"]))
    if item.get("when"):
        meta_bits.append(str(item["when"]))
    if item.get("score") is not None:
        meta_bits.append(f"intelligence {float(item['score']):.1f}")
    if from_news:
        if item.get("matched"):
            meta_bits.append(f"about {item['matched']}")
        if item.get("author"):
            meta_bits.append(str(item["author"]))
        if item.get("points"):
            meta_bits.append(f"▲ {item['points']}")
    meta = QLabel(" · ".join(meta_bits))
    meta.setObjectName("meta")
    meta.setWordWrap(True)
    lay.addWidget(meta)

    if item.get("desc"):
        d = QLabel(str(item["desc"])[:260])
        d.setObjectName("desc")
        d.setWordWrap(True)
        lay.addWidget(d)
    return card