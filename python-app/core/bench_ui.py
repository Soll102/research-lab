"""Benchmarks and New-models pages.

Both pages are the same shape — two side-by-side panels, one per provider, each a
horizontal bar chart of the top 20 plus a readable list underneath. Keeping the
two pages in one module means the panel widget, the chart and the empty/error
states are written once.

Why two providers and not one: measured 2026-10-18, they do not overlap.

* Artificial Analysis sees models nobody sells yet (268 of 694 scored rows carry
  no pricing at all). Only AA can answer "what is about to ship".
* OpenRouter knows real traffic and real `:free` usage. Its benchmark endpoint
  returns **zero** free rows, so the app's own models are scored from AA and the
  gap is labelled rather than hidden.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import bench_data as BD
from . import budget as B

BG, FG, GRID = "#12141A", "#C8CDD6", "#2A2F3A"
C_AA, C_OR, C_MISS = "#FAC775", "#85B7EB", "#5C6270"
TOP_N = 20


class _Panel(QWidget):
    """One provider's column: header, bar chart, list, attribution."""

    def __init__(self, title: str, subtitle: str, color: str, parent=None):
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

        hint = QLabel(subtitle)
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self.chart = QLabel("No data")
        self.chart.setAlignment(Qt.AlignCenter)
        self.chart.setMinimumHeight(300)
        self.chart.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        v.addWidget(self.chart)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        body = QWidget()
        self.list_layout = QVBoxLayout(body)
        self.list_layout.setAlignment(Qt.AlignTop)
        self.list_layout.setSpacing(2)
        self.scroll.setWidget(body)
        self.scroll.setMinimumHeight(220)
        v.addWidget(self.scroll, 1)

        self.attr = QLabel("")
        self.attr.setObjectName("hint")
        self.attr.setWordWrap(True)
        v.addWidget(self.attr)

    # ---------- rendering ----------
    def show_rows(self, rows: list[dict], attribution: str = "") -> None:
        self._rows = rows or []
        self.attr.setText(attribution)
        self.lbl_count.setText(f"{len(self._rows)} models" if self._rows else "")
        self._draw_chart()
        self._draw_list()

    def _draw_chart(self) -> None:
        """Horizontal bars for the top 20, rendered once into a pixmap.

        A static pixmap rather than a live FigureCanvas: these pages paint once
        per refresh, and two live canvases per page would keep matplotlib
        figures alive for the whole session for no benefit.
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

            names = [str(r.get("name") or "?")[:34] for r in reversed(top)]
            vals = [float(r["score"]) for r in reversed(top)]
            fig = Figure(figsize=(6.4, max(2.0, 0.30 * len(vals))),
                         dpi=100, facecolor=BG)
            ax = fig.add_subplot(111)
            ax.set_facecolor(BG)
            ax.barh(names, vals, color=self.color, height=0.62)
            for y, val in enumerate(vals):
                ax.text(val, y, f" {val:.1f}", va="center", color=FG, fontsize=7.5)
            ax.set_xlim(0, (max(vals) * 1.18) if vals else 1)
            ax.tick_params(colors=FG, labelsize=7.5, length=0)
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
            l = QLabel("Nothing to show.")
            l.setObjectName("desc")
            self.list_layout.addWidget(l)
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
            sub = r.get("benchmark") or ""
            extra = []
            if r.get("first_seen"):
                extra.append(f"first seen {r['first_seen']}")
            if r.get("tok_s"):
                extra.append(f"{r['tok_s']:.0f} tok/s")
            if r.get("released"):
                extra.append(f"released {r['released']}")
            if extra:
                sub = (sub + " · " if sub else "") + " · ".join(extra)
            line.setToolTip(sub or " ")
            self.list_layout.addWidget(line)


def _two_panels(page_title: str, hint: str) -> tuple[QWidget, _Panel, _Panel, object]:
    """Page shell: title + refresh + two panels side by side."""
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(18, 16, 18, 12)
    v.setSpacing(10)

    head = QHBoxLayout()
    t = QLabel(page_title)
    t.setObjectName("pagehead")
    head.addWidget(t, 1)
    btn = QPushButton("↻ Refresh")
    head.addWidget(btn, 0, Qt.AlignVCenter)
    v.addLayout(head)

    lbl = QLabel(hint)
    lbl.setObjectName("hint")
    lbl.setWordWrap(True)
    v.addWidget(lbl)

    body = QHBoxLayout()
    body.setSpacing(12)
    left = _Panel("Artificial Analysis", "", C_AA)
    right = _Panel("OpenRouter", "", C_OR)
    for p in (left, right):
        p.setMinimumWidth(320)
        p.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        body.addWidget(p, 1)
    v.addLayout(body, 1)
    return w, left, right, btn


def build_benchmarks_page(win) -> QWidget:
    """Panel A: AA's full ranking. Panel B: OpenRouter + the app's own models."""
    w, pa, pb, btn = _two_panels(
        "Benchmarks",
        "Independent scores per model, by provider. No prices shown.")
    pb.lbl_count.setText("")

    def refresh():
        aa_rows = BD.normalize_aa(BD.fetch_aa())
        if aa_rows:
            pa.show_rows(aa_rows, BD.AA_ATTR)
        else:
            pa.show_rows([], "No data — add an Artificial Analysis key in "
                             "Settings, or the feed is unavailable.")

        or_rows = BD.normalize_or_bench(BD.fetch_or_bench())
        app_rows = BD.match_app_models(aa_rows, list(B.FREE_MODELS))
        # The app's own models lead their panel: they are what this app runs,
        # and the OR benchmark feed contains no `:free` rows to compare them on.
        pb.show_rows(app_rows + or_rows, BD.OR_ATTR)

    btn.clicked.connect(refresh)
    win._bench_refresh = refresh
    return w


def build_newmodels_page(win) -> QWidget:
    """Panel A: announced but not yet sold. Panel B: newly seen on OpenRouter."""
    w, pa, pb, btn = _two_panels(
        "New models",
        "Models that are announced or just appeared — nothing here is a review.")

    def refresh():
        aa_raw = BD.fetch_aa()
        coming = BD.aa_unreleased(aa_raw)
        if coming:
            pa.show_rows(coming, BD.AA_ATTR)
        else:
            pa.show_rows([], "No data — add an Artificial Analysis key in "
                             "Settings, or the feed is unavailable.")

        fresh = BD.rankings_newest(BD.fetch_or_rankings(), limit=60)
        # rankings carry usage but no score, so without this join the panel has
        # nothing to plot; AA supplies the number wherever it has one.
        pa2 = BD.attach_aa_scores(fresh, BD.normalize_aa(aa_raw))
        pb.show_rows(pa2, BD.OR_ATTR + " · scores from " + BD.AA_ATTR)

    btn.clicked.connect(refresh)
    win._newmodels_refresh = refresh
    return w