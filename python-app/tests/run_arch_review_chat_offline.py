"""Run only chat/storage regressions with guards installed before app/Qt/pytest.

Usage (from python-app):
    python -I -B tests/run_arch_review_chat_offline.py
    python -I -B tests/run_arch_review_chat_offline.py --self-check-only
    python -I -B tests/run_arch_review_chat_offline.py -k legacy

This is a cooperative offline test boundary, not an OS sandbox for untrusted
native code. All app data, exports, pytest files, and credentials are disposable.
"""
from __future__ import annotations

import contextlib
import ctypes
import errno
import io
import json
import os
from pathlib import Path
import socket
import sys
import sysconfig
import tempfile


APP = Path(__file__).absolute().parents[1]
FOCUSED_TESTS = (
    "test_arch_review_retry.py",
    "test_arch_review_stream.py",
    "test_arch_review_credentials.py",
    "test_storage_integrity.py",
)


def _absolute(path) -> str:
    return os.path.normcase(os.path.abspath(os.fsdecode(path)))


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root + os.sep)


class OfflineBoundary:
    def __init__(self, root: Path):
        self.root = root
        self.normalized_root = _absolute(root)
        self.counts: dict[str, int] = {}
        self.protected = [_absolute(APP / name) for name in ("data", "storage")]
        for name in ("LOCALAPPDATA", "APPDATA"):
            base = os.environ.get(name)
            if base:
                self.protected.extend(_absolute(Path(base) / app)
                                      for app in ("ResearchLab", "AILabs", "NewsReports"))
        # sys.prefix is the user's home in this environment: allow its library
        # directories, never the whole prefix/home directory.
        self.libraries = [_absolute(Path(sys.base_prefix) / name)
                          for name in ("Lib", "DLLs")]
        self.libraries.append(_absolute(Path(sys.base_prefix) / "python311.zip"))
        if sys.prefix != sys.base_prefix:
            # A locked venv keeps dependencies outside the base interpreter.
            # Only add its package directories, never the entire environment.
            self.libraries.extend({_absolute(sysconfig.get_path(name))
                                   for name in ("purelib", "platlib")})
        self.sources = [_absolute(APP / name) for name in ("core", "tests")]

    def deny(self, category: str, *, missing: bool = False):
        self.counts[category] = self.counts.get(category, 0) + 1
        message = "Offline chat guard blocked " + category
        if missing:
            raise FileNotFoundError(errno.ENOENT, message)
        raise PermissionError(message)

    def sensitive(self, path, *, metadata: bool = False):
        if not isinstance(path, (str, bytes, os.PathLike)):
            return
        absolute = _absolute(path)
        if _inside(absolute, self.normalized_root):
            return
        name = os.path.basename(absolute).lower()
        if name == ".env" or name.startswith(".env."):
            # Make dotenv discovery stop before even stat() reaches the real FS.
            self.deny("dotenv_probe" if metadata else "dotenv_read", missing=metadata)
        if name == "store.json" or any(_inside(absolute, p) for p in self.protected):
            self.deny("user_data")

    def opened(self, path, mode, flags):
        if not isinstance(path, (str, bytes, os.PathLike)):
            return  # An existing file descriptor, not a new path lookup.
        if _absolute(path) == _absolute(os.devnull):
            return  # pytest uses the null device when capturing stdin on Windows.
        self.sensitive(path)
        absolute = _absolute(path)
        if _inside(absolute, self.normalized_root):
            return
        write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (flags & write_flags):
            self.deny("outside_write")
        if any(_inside(absolute, p) for p in self.libraries):
            return
        if (any(_inside(absolute, p) for p in self.sources)
                and Path(absolute).suffix.lower() in {".py", ".pyc", ".pyd", ".qss"}):
            return
        self.deny("outside_read")

    def changed(self, path):
        if isinstance(path, (str, bytes, os.PathLike)):
            self.sensitive(path)
            if not _inside(_absolute(path), self.normalized_root):
                self.deny("outside_write")

    def audit(self, event, args):
        if event == "open":
            self.opened(args[0], args[1], args[2])
        elif event in {"os.listdir", "os.scandir"}:
            self.sensitive(args[0])
        elif event in {"os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.truncate",
                       "os.utime"}:
            self.changed(args[0])
        elif event in {"os.rename", "os.link", "os.symlink"}:
            self.changed(args[0])
            self.changed(args[1])
        elif event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                       "socket.gethostbyaddr", "socket.sendto", "socket.sendmsg"}:
            self.deny("network")
        elif event in {"subprocess.Popen", "os.system", "os.posix_spawn", "os.startfile"}:
            self.deny("process")
        elif event == "ctypes.dlopen" and args[0]:
            name = os.path.basename(str(args[0])).lower().removesuffix(".dll")
            if name in {"advapi32", "credui", "keychain", "security"}:
                self.deny("native_credentials")

    def install(self):
        sys.dont_write_bytecode = True
        for name in tuple(os.environ):
            if (name.startswith(("OPENROUTER_", "OPENAI_", "AI_LABS_", "ANTHROPIC_"))
                    or name in {"GITHUB_TOKEN", "GH_TOKEN", "AA_API_KEY"}):
                os.environ.pop(name, None)
        for name in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "XDG_DATA_HOME",
                     "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "TEMP", "TMP"):
            os.environ[name] = str(self.root)
        os.environ.update({
            "QT_QPA_PLATFORM": "offscreen", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "OPENROUTER_API_KEY": "synthetic-offline-key",
            "AI_LABS_API_KEY": "synthetic-offline-custom-key",
            "AI_LABS_API_BASE_URL": "https://invalid.example/v1",
            "AI_LABS_MODEL": "offline/model", "GITHUB_TOKEN": "synthetic-offline-github",
            "AA_API_KEY": "synthetic-offline-aa",
        })
        tempfile.tempdir = str(self.root)
        sys.addaudithook(self.audit)
        # CPython does not emit an audit event for stat/lstat/access.
        for name in ("stat", "lstat", "access"):
            original = getattr(os, name)

            def metadata(path, *args, _original=original, **kwargs):
                self.sensitive(path, metadata=True)
                return _original(path, *args, **kwargs)

            setattr(os, name, metadata)

        def no_network(*_args, **_kwargs):
            self.deny("network")

        socket.create_connection = no_network
        socket.getaddrinfo = no_network
        socket.gethostbyname = no_network
        socket.gethostbyname_ex = no_network
        socket.socket.connect = no_network
        socket.socket.connect_ex = no_network
        socket.socket.sendto = no_network

    def self_check(self):
        # These unique nonexistent paths are rejected before filesystem calls;
        # no probe opens a user's real config, store, or output directory.
        outside = self.root.parent / (self.root.name + "-forbidden")
        self.protected.append(_absolute(outside / "data"))
        probes = (
            lambda: os.stat(outside / ".env"),
            lambda: (outside / ".env").read_text(),
            lambda: io.open(outside / "store.json", "rb"),
            lambda: os.open(outside / "store.json", os.O_RDONLY),
            lambda: os.scandir(outside / "data"),
            lambda: (outside / "write.txt").write_text("synthetic"),
            lambda: socket.create_connection(("invalid.example", 443)),
            lambda: socket.getaddrinfo("invalid.example", 443),
            lambda: ctypes.WinDLL("Advapi32.dll"),
        )
        for probe in probes:
            try:
                probe()
            except (PermissionError, FileNotFoundError):
                continue
            raise AssertionError("An offline boundary self-check unexpectedly reached its target")
        self.counts.clear()
        return len(probes)


class FakeCredentialStore:
    def __init__(self):
        self.values = {}

    def get(self, name):
        return self.values.get(name, "")

    def set(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


def _run_guarded(boundary: OfflineBoundary) -> int:
    checks = boundary.self_check()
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
    fake_store = FakeCredentialStore()
    credentials.system_store = lambda: fake_store
    from core import storage

    storage._CREDENTIAL_BACKEND = fake_store
    storage._db_path = lambda: data / "store.json"
    assert storage._db_path().parent == config.data_dir() == data
    assert config.storage_dir() == config.out_path("guard/probe.md").parents[1] == output
    # Block the HTTP transport before services or pytest/Qt can import it.
    import requests

    def no_http(*_args, **_kwargs):
        boundary.deny("network")

    requests.sessions.Session.request = no_http
    if sys.argv[1:] == ["--self-check-only"]:
        result = 0
    else:
        import pytest

        ini = boundary.root / "pytest.ini"
        ini.write_text("[pytest]\n", encoding="utf-8")
        result = int(pytest.main([
            "-q", "-c", str(ini), "--rootdir", str(APP / "tests"),
            "--confcutdir", str(APP / "tests"), "-p", "no:cacheprovider",
            "--basetemp", str(boundary.root / "pytest"), "--log-file", str(boundary.root / "pytest.log"),
            *(str(APP / "tests" / name) for name in FOCUSED_TESTS), *sys.argv[1:],
        ]))
    unexpected = {key: value for key, value in boundary.counts.items() if key != "dotenv_probe"}
    print(json.dumps({"guard_self_checks_passed": checks,
                      "dotenv_probes_intercepted_before_stat": boundary.counts.get("dotenv_probe", 0),
                      "unexpected_boundary_attempts": unexpected, "pytest_exit_code": result},
                     sort_keys=True))
    return result if result else (3 if unexpected else 0)


def main() -> int:
    # Creating this one fresh temp directory is the only pre-guard write.
    parent = Path(os.environ["LOCALAPPDATA"]) / "Temp" / "opencode"
    with tempfile.TemporaryDirectory(prefix="ai-chat-recovery-", dir=parent) as directory:
        boundary = OfflineBoundary(Path(directory))
        boundary.install()
        with contextlib.chdir(directory):
            return _run_guarded(boundary)


if __name__ == "__main__":
    raise SystemExit(main())
