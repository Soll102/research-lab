"""State-preserving performance and rendering contracts; offline only."""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication
from core import storage
from core.ui_design import configure_font_rendering, configure_typography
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


def test_lato_is_loaded_locally():
    assert configure_typography(APP) == "Lato"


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
