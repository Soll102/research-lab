"""Keep legacy coverage without contaminating pytest with its module-level mocks."""
import os
from pathlib import Path
import subprocess
import sys


def test_legacy_regression_script_in_isolated_process(tmp_path):
    app = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env.pop("RUN_LIVE", None)
    env.update(QT_QPA_PLATFORM="offscreen", NEWSREPORTS_NO_AUTO_MODEL_REFRESH="1",
               LOCALAPPDATA=str(tmp_path / "local"), OPENROUTER_API_KEY="",
               GITHUB_TOKEN="", AA_API_KEY="")
    result = subprocess.run([sys.executable, "-I", str(app / "tests/test_core.py")],
                            cwd=app, env=env, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=240)
    assert result.returncode == 0, (result.stdout + "\n" + result.stderr)[-10000:]
    assert "216 tests PASS" in result.stdout
