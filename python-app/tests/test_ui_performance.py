"""State-preserving performance and rendering contracts; offline only."""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QRawFont
from PySide6.QtWidgets import QApplication, QLabel
from core import storage
from core.ui_design import FONT_BODY, FONT_MONO, SLATE, configure_font_rendering, configure_typography, theme_stylesheet
from core.ui_icons import icon
from core.token_hud import TokenHUD

APP = QApplication.instance() or QApplication([])
configure_typography(APP)


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")


def test_settings_do_not_reparse_large_unrelated_cache(tmp_path, monkeypatch):
    path = tmp_path / "store.json"
    path.write_text(json.dumps({"settings": {"mode": "balanced"}, "cache": {"large": "x" * 1000000}}), encoding="utf-8")
    original, reads = Path.read_text, []
    def read(target, *a, **kw):
        if target == path:
            reads.append(1)
        return original(target, *a, **kw)
    monkeypatch.setattr(Path, "read_text", read)
    for _ in range(20):
        assert storage.get_setting("mode") == "balanced"
    assert len(reads) == 1


def test_cached_values_cannot_mutate_saved_state(tmp_path):
    storage.set_setting("layout", [320, 700])
    storage.set_cache("records", [{"name": "Original"}])
    storage.get_setting("layout")[0] = 1
    storage.get_cache("records", 100)[0]["name"] = "Mutated"
    assert storage.get_setting("layout") == [320, 700]
    assert storage.get_cache("records", 100)[0]["name"] == "Original"


def test_external_atomic_replacement_invalidates_cache(tmp_path):
    storage.set_setting("mode", "old")
    assert storage.get_setting("mode") == "old"
    external = tmp_path / "external.json"
    external.write_text('{"settings":{"mode":"new"}}', encoding="utf-8")
    os.replace(external, tmp_path / "store.json")
    assert storage.get_setting("mode") == "new"


def test_reapplying_settings_does_not_write_store(tmp_path):
    storage.set_settings({"width": 320, "mode": "eco"})
    before = (tmp_path / "store.json").stat().st_mtime_ns
    storage.set_settings({"width": 320, "mode": "eco"})
    assert (tmp_path / "store.json").stat().st_mtime_ns == before


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])
def test_svg_refresh_icon_renders_antialiased_at_device_scale(scale):
    pixmap = icon("refresh-cw").pixmap(QSize(20, 20), scale)
    assert not pixmap.isNull()
    assert pixmap.width() >= int(20 * scale)
    image = pixmap.toImage()
    alphas = [image.pixelColor(x, y).alpha() for y in range(image.height()) for x in range(image.width())]
    assert any(0 < alpha < 255 for alpha in alphas)


def test_bundled_fonts_cover_vietnamese_and_have_real_text_weights():
    assert configure_typography(APP) == FONT_BODY == "Inter"
    for family in (FONT_BODY, FONT_MONO):
        assert family in QFontDatabase.families()
        font = QRawFont.fromFont(QFont(family, 11))
        vietnamese = "ĐđĂăÂâÊêÔôƠơƯư" + "".join(chr(code) for code in range(0x1EA0, 0x1EFA))
        assert font.isValid() and all(font.supportsCharacter(ord(char)) for char in vietnamese)
    font = QRawFont.fromFont(QFont(FONT_BODY, 11))
    assert font.fontTable("fvar")  # Native variable weight range, no simulated bold.
    assert APP.font().weight() == QFont.Normal


@pytest.mark.parametrize("dark", [True, False])
def test_resolved_theme_has_readable_neutral_text_and_matching_editor(dark):
    from core.ui_design import question_stylesheet
    style = theme_stylesheet(dark)
    assert "@font_" not in style and "@muted@" not in style
    assert f'font-family: "{FONT_BODY}"' in style and f'font-family: "{FONT_MONO}"' in style
    assert SLATE["surface"] in question_stylesheet()

    def luminance(value):
        color = QColor(value)
        channels = (color.redF(), color.greenF(), color.blueF())
        linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in channels]
        return sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722)))

    def contrast(foreground, background):
        a, b = sorted((luminance(SLATE[foreground]), luminance(SLATE[background])))
        return (b + .05) / (a + .05)

    ordinary = [(text, background) for text in ("ink", "strong", "muted", "error")
                for background in ("canvas", "surface", "well", "selected", "raised")]
    states = [(text, background)
              for text, backgrounds in (
                  ("accent_ink", ("primary", "primary_hover", "primary_pressed", "accent")),
                  ("ink", ("hover_fill", "selected")),
                  ("disabled", ("disabled_bg",)),
                  ("nav_ink", ("sidebar", "nav_active", "nav_hover")),
                  ("secondary", ("surface", "well")),
                  ("success", ("surface", "selected")),
                  ("warning", ("surface", "selected")),
              )
              for background in backgrounds]
    for text, background in ordinary + states:
        assert contrast(text, background) >= 4.5, (dark, text, background)
    for edge, background in (("control_rule", "surface"), ("control_rule", "canvas"),
                             ("control_rule", "raised"), ("hover_rule", "hover_fill"),
                             ("focus", "surface"), ("primary_focus", "primary"),
                             ("primary_focus", "primary_pressed")):
        assert contrast(edge, background) >= 3, (dark, edge, background)
    APP.setStyleSheet(style)
    label = QLabel("Nghiên cứu · Citation verification")
    label.ensurePolished()
    assert label.font().family() == FONT_BODY and label.font().weight() == QFont.Normal
    label.deleteLater()
    APP.setStyleSheet(theme_stylesheet(True))


def test_neutral_chart_series_remain_distinguishable_in_both_themes():
    from core.token_hud import channel_pen
    for dark in (True, False):
        theme_stylesheet(dark)
        assert channel_pen("in").style() == Qt.DashLine
        assert channel_pen("out").style() == Qt.SolidLine
        assert channel_pen("in").color() != channel_pen("out").color()
    theme_stylesheet(True)


def test_primary_icon_uses_indigo_primary_text_ink_for_both_preference_values():
    from core.ui_icons import VectorIconEngine
    from PySide6.QtGui import QIcon
    engine = VectorIconEngine("download", "accent_ink")
    theme_stylesheet(True)
    dark = engine.pixmap(QSize(20, 20), QIcon.Normal, QIcon.Off).toImage()
    theme_stylesheet(False)
    light = engine.pixmap(QSize(20, 20), QIcon.Normal, QIcon.Off).toImage()
    opaque = [(x, y) for y in range(20) for x in range(20)
              if dark.pixelColor(x, y).alpha() > 200]
    assert opaque
    # Match the light foreground of the primary button in every state.
    expected = QColor(SLATE["accent_ink"])
    for image in (dark, light):
        for x, y in opaque:
            actual = image.pixelColor(x, y)
            # Allow unpremultiplication rounding on antialiased edge pixels.
            assert max(abs(a - b) for a, b in zip(actual.getRgb()[:3], expected.getRgb()[:3])) <= 2
    theme_stylesheet(True)


def test_font_renderer_preserves_explicit_platform(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    configure_font_rendering()
    assert os.environ["QT_QPA_PLATFORM"] == "offscreen"


def test_windows_selects_outline_font_renderer_before_app_creation(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    configure_font_rendering()
    assert os.environ["QT_QPA_PLATFORM"] == "windows:fontengine=freetype"


def test_hidden_usage_panel_does_not_poll_or_start_timer(monkeypatch):
    from core import budget
    monkeypatch.setattr(budget.BUDGET, "snapshot", lambda: pytest.fail("Hidden panel polled"))
    hud = TokenHUD()
    hud.set_active(True)
    assert not hud._timer.isActive()
    assert hud.refresh() == 0
    hud.deleteLater()


def test_usage_panel_shows_total_quota_and_explains_labs_reserve(monkeypatch):
    from core import budget
    monkeypatch.setattr(budget.BUDGET, "snapshot", lambda: {
        "calls": 0, "cap": 1000, "day_remaining": 1000,
        "crew_remaining": 940, "chat_reserve": 60})
    hud = TokenHUD()
    hud.show()
    APP.processEvents()
    hud.refresh()
    assert hud.lbl_left.text() == "1000 left"
    assert "940 requests" in hud.lbl_left.toolTip()
    assert "60 reserved" in hud.lbl_left.toolTip()
    hud.close()
    hud.deleteLater()


def test_usage_text_uses_shared_readable_theme_ink():
    hud = TokenHUD()
    values = (hud.lbl_summary, hud.lbl_tokens, hud.lbl_cost, hud.lbl_left)
    assert hud.lbl_summary.objectName() == "usageSummary"
    assert all(value.objectName() == "usageValue" for value in values[1:])
    assert all(not value.styleSheet() for value in values)

    import re
    for retired_preference in (True, False):
        resolved = theme_stylesheet(retired_preference)
        block = re.search(r"QLabel#usageValue\s*\{([^}]*)\}", resolved)
        assert block and f"color: {SLATE['ink']};" in block.group(1)
    theme_stylesheet(True)
    hud.deleteLater()


def test_buttons_keep_keyboard_focus_edge_without_inner_dots():
    from PySide6.QtWidgets import QWidget, QVBoxLayout, QPushButton, QToolButton, QLineEdit

    APP.setStyleSheet(theme_stylesheet(True))
    host = QWidget()
    layout = QVBoxLayout(host)
    compare = QPushButton("Compare")
    primary = QPushButton("Start research")
    primary.setObjectName("primary")
    toolbar = QToolButton()
    toolbar.setText("Tools")
    toolbar.setFocusPolicy(Qt.StrongFocus)
    other = QLineEdit()
    for widget in (compare, primary, toolbar, other):
        widget.setMinimumSize(140, 42)
        layout.addWidget(widget)
    host.resize(1024, 576)
    host.show()
    host.activateWindow()
    APP.processEvents()
    try:
        for button, focus_color in ((compare, "focus"), (primary, "primary_focus"), (toolbar, "focus")):
            other.setFocus(Qt.TabFocusReason)
            APP.processEvents()
            before = button.grab().toImage()
            button.setFocus(Qt.TabFocusReason)
            APP.processEvents()
            assert button.hasFocus()
            assert button.focusPolicy() != Qt.NoFocus
            after = button.grab().toImage()
            assert not before.isNull() and before.size() == after.size()
            # A focused control still has a visibly different outer edge.
            assert after.pixelColor(1 if button is primary else 0, after.height() // 2) == QColor(SLATE[focus_color])
            assert before.pixelColor(0, before.height() // 2) != after.pixelColor(0, after.height() // 2)
            # Ignore the rounded corners but inspect both inner edges, where
            # the native dotted focus frame used to be drawn. For the primary
            # focus state, the inverse padding keeps the label position stable.
            width, height = after.width(), after.height()
            samples = [(x, y) for y in range(3, height - 3) for x in range(9, width - 9)
                       if y < 10 or y >= height - 10]
            samples += [(x, y) for x in range(3, width - 3) for y in range(9, height - 9)
                        if x < 10 or x >= width - 10]
            assert samples
            assert all(before.pixel(x, y) == after.pixel(x, y) for x, y in samples), focus_color
    finally:
        host.close()
        host.deleteLater()


def test_observation_chart_fits_end_ticks_on_1024x576_widget_render():
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import QWidget, QHBoxLayout
    from core.study_ui import GreenLineGraph

    APP.setStyleSheet(theme_stylesheet(True))
    host = QWidget()
    layout = QHBoxLayout(host)
    sidebar = QWidget()
    sidebar.setFixedWidth(275)
    graph = GreenLineGraph()
    layout.addWidget(sidebar)
    layout.addWidget(graph, 1)
    host.resize(1024, 576)
    graph.set_series([(f"Trial {i+1}", n) for i, n in enumerate(
        [.842, .855, .849, .871, .859, .879])], title="Cohen kappa (score) - dataset / split", unit="score")
    host.show()
    APP.processEvents()
    try:
        assert host.width() == 1024 and host.height() == 576
        assert graph.width() < 760
        image = graph.grab().toImage()
        assert not image.isNull()
        fm = QFontMetrics(graph._axis_font())
        assert graph._axis_font().pixelSize() >= 13
        y_ticks = ["0.884", "0.868", "0.853", "0.837"]
        left, top, right, bottom, ticks = graph._axis_layout(y_ticks)
        assert len(ticks) == 6
        assert ticks[0][1] == "Trial 1"
        assert ticks[5][1] == "Trial 6"
        for box, text in ticks.values():
            assert graph.rect().contains(box)
            assert fm.horizontalAdvance(text) <= box.width()
            # Real Qt rendering must place readable pixels in every tick box.
            assert any(image.pixelColor(x, y).lightness() < 165
                       for x in range(box.left(), box.right() + 1)
                       for y in range(box.top(), box.bottom() + 1))
        assert left > 0 and right < image.width()
        assert top >= 2 * fm.height() and bottom < image.height()
    finally:
        host.close()
        host.deleteLater()
