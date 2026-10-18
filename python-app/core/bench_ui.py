"""Benchmarks page — one tab per provider, each scrolling freely.

Why two providers at all, measured 2026-10-18 — they do not overlap:

* **Artificial Analysis** sees models nobody sells yet: 268 of its 694 scored
  rows carry no pricing at all. Only AA can answer "what is about to ship".
  The AA tab holds the full ranking (~700 models) in one scrollable list.
* **OpenRouter** knows real traffic and real `:free` usage. Its `/benchmarks`
  endpoint returns **zero** free rows, so the OpenRouter tab is built from
  `rankings-daily` instead: the app's own free models first (scored by AA),
  then every other `:free` model by weekly tokens.

Each tab is a scroll area whose body is [chart, ranking]: the chart is item 0
of that body, so scrolling it away flows straight into the list — as a fixed
block above the scroll, a 20-bar pixmap (~800px at full width) left the list
a 4-row sliver.

Widgets are only ever built on the GUI thread: the Refresh button and the
first-open hook fetch in a worker (`win._run(job, paint)`) and paint here.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QTabWidget, QVBoxLayout, QWidget)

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
    """One provider's tab: header, then a scrollable body = chart + ranking.

    The chart is the FIRST item INSIDE the scroll area, not a fixed block
    above it. A 20-bar pixmap is ~800px tall at full window width; as a
    fixed label it left the model list a 4-row sliver, and the chart itself
    could not be scrolled. Inside the scroll body everything is one flow:
    scroll the chart away, then straight into the full list.
    """

    def __init__(self, title: str, color: str, parent=None):
        super().__init__(parent)
        self.color = color
        self._rows: list[dict] = []
        self._chart_width = 0
        # The first refresh runs before this tab has its final width, so the
        # chart is rendered at a default size and then redrawn once the layout
        # settles (show/resize) — debounced, because maximize fires a burst.
        self._redraw = QTimer(self)
        self._redraw.setSingleShot(True)
        self._redraw.setInterval(150)
        self._redraw.timeout.connect(self._redraw_chart_if_needed)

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

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        body = QWidget()
        self.list_layout = QVBoxLayout(body)
        self.list_layout.setAlignment(Qt.AlignTop)
        self.list_layout.setSpacing(2)
        self.chart = QLabel("")
        self.chart.setAlignment(Qt.AlignCenter)
        self.chart.setMinimumHeight(240)
        self.list_layout.addWidget(self.chart)   # item 0 — never removed
        self.scroll.setWidget(body)
        v.addWidget(self.scroll, 1)

        self.attr = QLabel("")
        self.attr.setObjectName("hint")
        self.attr.setWordWrap(True)
        v.addWidget(self.attr)

    def showEvent(self, event):
        super().showEvent(event)
        self._redraw.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._redraw.start()

    def _redraw_chart_if_needed(self) -> None:
        vw = self.scroll.viewport().width()
        if self._rows and abs(vw - self._chart_width) > 40:
            self._draw_chart()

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

        The figure width follows the visible panel (a fixed 9in figure leaves
        large side margins on a maximized 1080p window), and the label's height
        is pinned to the rendered pixmap: with only a minimum height the layout
        squeezed it to 240px and cropped the bars — only the middle strip of
        the chart was visible.
        """
        top = [r for r in self._rows if r.get("score") is not None][:TOP_N]
        if not top:
            self.chart.setPixmap(QPixmap())
            self.chart.setText("No scored models")
            self.chart.setFixedHeight(240)
            self._chart_width = 0
            return
        try:
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            from PySide6.QtGui import QImage

            names = [str(r.get("name") or "?")[:40] for r in reversed(top)]
            vals = [float(r["score"]) for r in reversed(top)]
            vw = self.scroll.viewport().width()
            # follow the visible width exactly; the 3.5in floor only guards a
            # not-yet-laid-out viewport (width 0/100), not a narrow window —
            # a wider floor would make the chart overflow and get clipped
            width_in = min(18.0, max(3.5, (vw if vw > 200 else 900) / 100.0))
            fig = Figure(figsize=(width_in, max(2.2, 0.32 * len(vals))),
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
            self.chart.setFixedHeight(img.height())
            self._chart_width = img.width()
        except Exception:
            self.chart.setPixmap(QPixmap())
            self.chart.setText("Chart unavailable (matplotlib missing)")
            self.chart.setFixedHeight(240)
            self._chart_width = 0

    def _draw_list(self) -> None:
        # Clear the rows but keep the chart: it is item 0 of this same layout
        # and scrolls with the list. Removing from the end keeps index 0 safe.
        while self.list_layout.count() > 1:
            item = self.list_layout.takeAt(self.list_layout.count() - 1)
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
