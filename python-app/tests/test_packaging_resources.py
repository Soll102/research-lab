"""Missing required bundle files must fail the packaging self-test."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


@pytest.mark.parametrize("resources", [False, True])
def test_selftest_checks_required_resource_files(tmp_path, monkeypatch, resources):
    monkeypatch.setattr(app, "resource_path", lambda name: tmp_path / name)
    for name in ("_chk_window", "_chk_chart", "_chk_pdf"):
        monkeypatch.setattr(app, name, lambda: "isolated check")
    if resources:
        (tmp_path / "core").mkdir()
        (tmp_path / "core/theme.qss").write_text("QWidget {}", encoding="utf-8")
        (tmp_path / "app.ico").write_bytes(b"icon fixture")
    checks = app._run_selftest_checks()
    assert [row[1] for row in checks[:2]] == [resources, resources]
    assert all(row[1] for row in checks[2:])
