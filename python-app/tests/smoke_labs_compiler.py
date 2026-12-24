"""Opt-in local, isolated Qt compilation and export smoke test with synthetic data."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
import zipfile


def exercise(profile, image, backend):
    from test_labs_ui import LabsUiTests, APP, Qt
    from test_labs_runs_artifacts import wait_until
    from core import research_authoring_ui as ui, research_sharing, sharing_store, workspace

    case = LabsUiTests()
    case.setUp()
    try:
        root = case.base / "workspace"
        run = case.saved_run("run-compiler", {"schema": 1, "status": "needs_review", "workspace_root": str(root)})
        (run / "08_report.md").write_bytes(b"# Synthetic draft\n\n## Results\n\nA finding [1].")
        (run / "01_papers.json").write_bytes(b'[{"title":"Synthetic study","authors":["A. Author"],"year":2023}]')
        (run / "private.txt").write_bytes(b"excluded")
        win = case.window()
        assert workspace.active_base() == root
        win._refresh_labs_runs()
        win.btn_labs_open_run.click()
        assert wait_until(lambda: win._crew_report.startswith("# Synthetic"))
        win.labs_more_actions["authoring"].trigger()
        APP.processEvents()
        panel = win.authoring_panel
        panel.venue.setCurrentText(profile)
        panel.runtime_backend.setCurrentIndex(panel.runtime_backend.findData(backend))
        panel.image.setText(image)
        assert panel.export_btn.isEnabled() and not panel.public_btn.isEnabled()
        panel.export_btn.click()
        assert panel.record["status"] == "sources_exported", panel.record["status"]
        panel.compile_btn.click()
        assert panel.cancel_btn.isEnabled() and not panel.runtime_backend.isEnabled()
        assert wait_until(lambda: win._authoring.worker is None, timeout=240)
        assert panel.record["status"] == "compiled", panel.record["status"]
        assert panel.public_btn.isEnabled() and not panel.cancel_btn.isEnabled()
        assert not panel.record["publication_ready"]
        count = panel.assets.topLevelItemCount()
        assert count >= 6
        print(profile, "compiled", panel.record["pages"], "pages", count, "assets", flush=True)

        def export(name):
            target = case.base / name
            with patch.object(ui.QFileDialog, "getSaveFileName", return_value=(str(target), "")) as choose:
                panel.public_btn.click()
                choose.assert_called_once()
            return target

        assert not export("denied.zip").exists()
        assert panel.record["status"] == "needs_attention"
        panel.reviewer.setText("Synthetic reviewer")
        for i in range(count):
            panel.assets.topLevelItem(i).setCheckState(0, Qt.Checked)
        panel.grant_btn.click()
        grants = sharing_store.read_store(root)[0]
        assert len(grants["grants"]) == count
        target = export("allowed.zip")
        with zipfile.ZipFile(target) as archive:
            assert archive.testzip() is None
            manifest = json.loads(archive.read("publication_manifest.json"))
            assert len(manifest["files"]) == count and not manifest["publication_ready"]
            expected = {"main.tex", "main.pdf", "references.bib", "STYLE_NOTICE.md", "publication_manifest.json"}
            if profile.startswith("cvpr"):
                expected.update({"cvpr.sty", "ieeenat_fullname.bst"})
            else:
                expected.update({"iclr2026_conference.sty", "iclr2026_conference.bst"})
            assert set(archive.namelist()) == expected
            for item in manifest["files"]:
                assert hashlib.sha256(archive.read(item["path"])).hexdigest() == item["sha256"]
        sharing_store.update_store(root, lambda store: research_sharing.revoke(
            store, grants["grants"][0]["id"], revoked_at=datetime.now(timezone.utc).isoformat()))
        assert not export("revoked.zip").exists()
        assert panel.record["status"] == "needs_attention"
        assert not panel.approval
        print(profile, "denied, granted, verified, revoked", flush=True)
    finally:
        for window in case.windows:
            if window._authoring.worker is not None:
                window._authoring.cancel()
                wait_until(lambda: window._authoring.worker is None, timeout=30)
        case.tearDown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--backend", choices=("docker", "wsl-docker"), default="docker")
    args = parser.parse_args()
    if not __debug__:
        parser.error("This smoke test needs Python assertions enabled.")
    app = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(app / "tests"))
    import run_offline
    sys.addaudithook(run_offline.restrict_network)
    with tempfile.TemporaryDirectory(prefix="compiler-test-") as temp:
        for key in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME"):
            os.environ[key] = temp
        for venue in ("iclr-2026-review", "cvpr-2027-review"):
            exercise(venue, args.image, args.backend)
