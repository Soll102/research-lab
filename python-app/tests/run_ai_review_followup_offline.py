"""Run only review-followup build/citation checks under the existing offline guard.

Usage: python -I -B tests/run_ai_review_followup_offline.py [--self-check-only | -k EXPR]
No real Git subprocess, package build, credential operation or provider is allowed.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


# This helper imports only stdlib. Reuse it unchanged, before any app/pytest import.
sys.path.insert(0, str(Path(__file__).absolute().parent))
from run_arch_review_chat_offline import APP, FakeCredentialStore, OfflineBoundary, _absolute


FOCUSED_TESTS = (
    "test_ai_review_followup.py", "test_arch_review_build.py", "test_arch_review_citations.py",
)
SAFE_READS = (
    "build_exe.ps1", "BUILD_WINDOWS.md", "requirements-win-build.in",
    "requirements-win-test.in", "requirements-win.lock.txt", "requirements-win-test.lock.txt",
    "tools/check_release_inputs.py", "tools/write_build_manifest.py",
)


class FollowupBoundary(OfflineBoundary):
    def __init__(self, root: Path):
        super().__init__(root)
        self.review_sources = {_absolute(APP / name) for name in SAFE_READS}
        self.review_sources.add(_absolute(APP.parent / ".github/workflows/ai-labs-windows-build.yml"))

    def opened(self, path, mode, flags):
        if isinstance(path, (str, bytes, os.PathLike)) and _absolute(path) in self.review_sources:
            self.sensitive(path)
            write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
            if (isinstance(mode, str) and any(c in mode for c in "wax+")) or flags & write_flags:
                self.deny("outside_write")
            return  # Exact nonsecret source files only; no extra directories.
        super().opened(path, mode, flags)


def _run_guarded(boundary: FollowupBoundary, args) -> int:
    checks = boundary.self_check()
    try:
        subprocess.Popen(["offline-self-check-never-execute"])
    except PermissionError:
        checks += 1
    else:
        raise AssertionError("Offline process boundary did not stop its self-check")
    boundary.counts.clear()
    resources = boundary.root / "synthetic-resources"
    venue_assets = resources / "assets/latex"
    venue_assets.mkdir(parents=True)
    (venue_assets / "venue_profiles.json").write_text(json.dumps({"generic": {
        "schema": 1, "id": "generic", "template": None, "review": True, "anonymous": True,
        "page_rule": None, "rules_status": "rules_unverified", "rules_sources": [],
        "source_record_sha256": None,
    }}), encoding="utf-8")
    # Keep the real venue resolver/contract path, with only disposable resources.
    sys._MEIPASS = str(resources)
    sys.path.insert(0, str(APP))
    from core import config, credentials

    data, output = boundary.root / "app-data", boundary.root / "output"
    data.mkdir()
    output.mkdir()
    config.data_dir = lambda: data
    config.storage_dir = lambda: output

    def out_path(name):
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    config.out_path = out_path
    config._load_dotenv = lambda: None
    store = FakeCredentialStore()
    credentials.system_store = lambda: store
    from core import storage

    storage._CREDENTIAL_BACKEND = store
    storage._db_path = lambda: data / "store.json"
    assert storage._db_path().parent == config.data_dir() == data
    assert config.storage_dir() == config.out_path("guard/probe.md").parents[1] == output
    import requests

    def no_http(*_args, **_kwargs):
        boundary.deny("network")

    requests.get = requests.post = requests.sessions.Session.request = no_http
    from core import providers, services

    providers.current_config = lambda: providers.ProviderConfig(
        "openrouter", "offline", "Synthetic offline fixture", "https://invalid.example/v1/chat/completions",
        "synthetic-offline-provider", "offline/model")

    def no_provider(*_args, **_kwargs):
        boundary.deny("provider")

    for name in ("chat_complete", "chat_stream", "_chat_complete", "_chat_stream", "_post", "_complete_post"):
        setattr(services, name, no_provider)
    providers.discover_models = no_provider
    import_attempts = dict(boundary.counts)
    for probe in (lambda: requests.get("https://invalid.example"), lambda: services.chat_complete()):
        try:
            probe()
        except PermissionError:
            continue
        raise AssertionError("Offline HTTP/provider boundary did not stop its self-check")
    assert boundary.counts == {**import_attempts,
                               "network": import_attempts.get("network", 0) + 1,
                               "provider": import_attempts.get("provider", 0) + 1}
    boundary.counts = import_attempts  # Preserve every import attempt; remove only the probes.
    if args.self_check_only:
        result = 0
    else:
        import pytest

        ini = boundary.root / "pytest.ini"
        ini.write_text("[pytest]\n", encoding="utf-8")
        result = int(pytest.main([
            "-q", "-c", str(ini), "--rootdir", str(APP / "tests"),
            "--confcutdir", str(APP / "tests"), "-p", "no:cacheprovider",
            "--basetemp", str(boundary.root / "pytest"), "--log-file", str(boundary.root / "pytest.log"),
            *(str(APP / "tests" / name) for name in FOCUSED_TESTS),
            *(["-k", args.keyword] if args.keyword else []),
        ]))
    unexpected = {key: value for key, value in boundary.counts.items() if key != "dotenv_probe"}
    print(json.dumps({"guard_self_checks_passed": checks, "http_provider_self_checks_passed": 2,
                      "dotenv_probes_intercepted_before_stat": boundary.counts.get("dotenv_probe", 0),
                      "unexpected_boundary_attempts": unexpected, "pytest_exit_code": result}, sort_keys=True))
    return result if result else (3 if unexpected else 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-check-only", action="store_true")
    parser.add_argument("-k", dest="keyword")
    args = parser.parse_args()
    parent = Path(os.environ["LOCALAPPDATA"]) / "Temp" / "opencode"
    with tempfile.TemporaryDirectory(prefix="ai-review-followup-", dir=parent) as directory:
        boundary = FollowupBoundary(Path(directory))
        boundary.install()
        with contextlib.chdir(directory):
            return _run_guarded(boundary, args)


if __name__ == "__main__":
    raise SystemExit(main())
