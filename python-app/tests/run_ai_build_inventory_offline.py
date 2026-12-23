"""Build-only guarded acceptance checks; no application modules are imported.

Run: python -I -B tests/run_ai_build_inventory_offline.py
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).absolute().parent))
from run_ai_review_followup_offline import APP, FollowupBoundary


BUILD_SELECTION = "boundaries or inventory or manifest or clean_checkout or required_ci or packaging_declares or reproducible_windows_lock"
TESTS = ("test_ai_build_boundaries.py", "test_ai_build_inventory.py", "test_ai_review_followup.py", "test_arch_review_build.py")


def run(boundary, args):
    checks = boundary.self_check()
    try:
        subprocess.Popen(["offline-build-inventory-never-execute"])
    except PermissionError:
        checks += 1
    else:
        raise AssertionError("Process launch was not denied")
    boundary.counts.clear()

    class NoApplicationImports:
        def find_spec(self, fullname, path=None, target=None):
            if fullname == "core" or fullname.startswith("core."):
                boundary.deny("application_import")

    sys.meta_path.insert(0, NoApplicationImports())
    import requests

    def no_http(*args, **kwargs):
        boundary.deny("network")

    requests.get = requests.post = requests.sessions.Session.request = no_http
    prior = dict(boundary.counts)
    for probe in (lambda: requests.get("https://invalid.example"),
                  lambda: importlib.import_module("core.services")):
        try:
            probe()
        except PermissionError:
            continue
        raise AssertionError("HTTP/provider-import boundary did not deny its self-check")
    assert boundary.counts == {**prior, "network": prior.get("network", 0) + 1,
                               "application_import": prior.get("application_import", 0) + 1}
    boundary.counts = prior
    if args.self_check_only:
        result = 0
    else:
        import pytest

        ini = boundary.root / "pytest.ini"
        ini.write_text("[pytest]\n", encoding="utf-8")
        selection = f"({BUILD_SELECTION})" + (f" and ({args.keyword})" if args.keyword else "")
        result = int(pytest.main([
            "-q", "-c", str(ini), "--rootdir", str(APP / "tests"),
            "--confcutdir", str(APP / "tests"), "-p", "no:cacheprovider",
            "--basetemp", str(boundary.root / "pytest"),
            "--log-file", str(boundary.root / "pytest.log"),
            *(str(APP / "tests" / name) for name in TESTS), "-k", selection,
        ]))
    # This build-only path has no reason to discover even a real dotenv path.
    unexpected = dict(boundary.counts)
    print(json.dumps({"guard_self_checks_passed": checks, "http_provider_import_self_checks_passed": 2,
                      "application_modules_imported": sorted(name for name in sys.modules
                                                             if name == "core" or name.startswith("core.")),
                      "unexpected_boundary_attempts": unexpected, "pytest_exit_code": result}, sort_keys=True))
    return result if result else (3 if unexpected else 0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-check-only", action="store_true")
    parser.add_argument("-k", dest="keyword")
    args = parser.parse_args()
    parent = Path(os.environ["LOCALAPPDATA"]) / "Temp/opencode"
    with tempfile.TemporaryDirectory(prefix="ai-build-inventory-", dir=parent) as directory:
        boundary = FollowupBoundary(Path(directory))
        boundary.install()
        with contextlib.chdir(directory):
            return run(boundary, args)


if __name__ == "__main__":
    raise SystemExit(main())
