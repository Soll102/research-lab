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
CHUNK = 40   # bars per chart image — ~1280px tall, cheap to render


class _Panel(QWidget):
    """One provider's tab: header + one scrolling column of bar-chart chunks.

    The chart covers **every** model, not a top-N slice, and it loads in
    chunks: one pixmap per CHUNK bars, appended as the user scrolls near the
    bottom. A single figure with ~700 bars would be a ~22,000px pixmap —
    slow to render, heavy to hold, and Qt clips it anyway; chunking keeps
    each render small and makes the tab an endless chart.

    Models Artificial Analysis never scored cannot become bars, so they are
    listed as compact text rows after the last chunk (honest "not evaluated",
    never a fake 0).
    """

    def __init__(self, title: str, color: str, parent=None):
        super().__init__(parent)
        self.color = color
        self._rows: list[dict] = []
        self._scored: list[dict] = []
        self._chunks = 0            # chunks already in the body
        self._xmax = 1.0            # shared x-range so bars compare across chunks
        self._chart_width = 0
        self._drawing = False
        self._resetting = False
        self._unscored_drawn = False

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
        self.scroll.setWidget(body)
        # endless chart: append the next chunk when the bottom is near
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scroll)
        v.addWidget(self.scroll, 1)

        self.attr = QLabel("")
        self.attr.setObjectName("hint")
        self.attr.setWordWrap(True)
        v.addWidget(self.attr)

    # ---------- public ----------
    def show_rows(self, rows: list[dict], attribution: str = "") -> None:
        self._rows = list(rows or [])
        self._scored = [r for r in self._rows if r.get("score") is not None]
        self._xmax = ((max(float(r["score"]) for r in self._scored) * 1.18)
                      if self._scored else 1.0)
        self.attr.setText(attribution)
        self.lbl_count.setText(f"{len(self._rows)} models" if self._rows else "")
        self._reset_body()
        if not self._rows:
            self.list_layout.addWidget(self._desc("Nothing to show."))
            return
        self._draw_next_chunk()

    def showEvent(self, event):
        super().showEvent(event)
        self._redraw.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._redraw.start()

    # ---------- internals ----------
    def _reset_body(self) -> None:
        self._resetting = True
        try:
            while self.list_layout.count():
                item = self.list_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)
        finally:
            self._resetting = False
        self._chunks = 0
        self._unscored_drawn = False
        self.scroll.verticalScrollBar().setValue(0)

    def _redraw_chart_if_needed(self) -> None:
        vw = self.scroll.viewport().width()
        if self._rows and abs(vw - self._chart_width) > 40:
            n = max(1, self._chunks)
            self._reset_body()
            for _ in range(n):
                self._draw_next_chunk()

    def _on_scroll(self, _value: int) -> None:
        if self._resetting:
            return
        bar = self.scroll.verticalScrollBar()
        if bar.maximum() - bar.value() < 500:
            self._draw_next_chunk()

    def _draw_next_chunk(self) -> None:
        """Append the next CHUNK bars (or the unscored tail) to the body."""
        if self._drawing or self._resetting:
            return
        start = self._chunks * CHUNK
        chunk = self._scored[start:start + CHUNK]
        if not chunk:
            self._append_unscored()
            return
        self._drawing = True
        try:
            self.list_layout.addWidget(self._chunk_label(chunk))
            self._chunks += 1
            if len(chunk) < CHUNK:
                # last chunk: the unscored tail can follow right away
                self._append_unscored()
            else:
                # a list shorter than the viewport never fires a scroll event —
                # keep filling until the scrollbar exists
                bar = self.scroll.verticalScrollBar()
                if bar.maximum() <= 0:
                    QTimer.singleShot(0, self._draw_next_chunk)
        finally:
            self._drawing = False

    def _chunk_label(self, chunk: list[dict]) -> QLabel:
        """Render <= CHUNK bars into a fixed-height pixmap label."""
        try:
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            from PySide6.QtGui import QImage

            names = [str(r.get("name") or "?")[:48] for r in reversed(chunk)]
            vals = [float(r["score"]) for r in reversed(chunk)]
            vw = self.scroll.viewport().width()
            # follow the visible width exactly; the 3.5in floor only guards a
            # not-yet-laid-out viewport (width 0/100), not a narrow window —
            # a wider floor would make the chart overflow and get clipped
            width_in = min(18.0, max(3.5, (vw if vw > 200 else 900) / 100.0))
            fig = Figure(figsize=(width_in, max(1.2, 0.32 * len(vals))),
                         dpi=100, facecolor=BG)
            ax = fig.add_subplot(111)
            ax.set_facecolor(BG)
            ax.barh(names, vals, color=self.color, height=0.62)
            for y, val in enumerate(vals):
                ax.text(val, y, f" {val:.1f}", va="center", color=FG, fontsize=8)
            ax.set_xlim(0, self._xmax)   # same scale in every chunk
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
            lbl = QLabel("")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setPixmap(QPixmap.fromImage(img))
            # height pinned to the pixmap: with only a minimum the layout
            # squeezed it to 240px and cropped the bars
            lbl.setFixedHeight(img.height())
            self._chart_width = img.width()
            return lbl
        except Exception:
            lbl = QLabel("Chart unavailable (matplotlib missing)")
            lbl.setObjectName("desc")
            lbl.setFixedHeight(240)
            self._chart_width = 0
            return lbl

    def _append_unscored(self) -> None:
        """Models with no score cannot be bars — list them after the chart."""
        if self._unscored_drawn:
            return
        self._unscored_drawn = True
        rest = [r for r in self._rows if r.get("score") is None]
        if not rest:
            return
        head = QLabel("Not evaluated by Artificial Analysis")
        head.setObjectName("sectionhead")
        self.list_layout.addWidget(head)
        for r in rest:
            line = QLabel(
                f"<span style='color:{C_MISS};font-weight:600'>—</span>"
                f"&nbsp;&nbsp;<span style='color:{FG}'>{r.get('name') or '?'}</span>")
            line.setObjectName("meta")
            line.setWordWrap(True)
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
