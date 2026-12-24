"""DATA-01: one writer per profile and workspace, proven across processes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
APP = Path(__file__).resolve().parents[1]
from core import budget, config, profile_lock, storage, workspace  # noqa: E402

LOCK_PROBE = r'''
import sys
sys.path.insert(0, sys.argv[1])
from core import profile_lock
try:
    profile_lock.acquire_profile_lock()
except profile_lock.ProfileLockBusy:
    print("busy", flush=True)
    raise SystemExit(0)
print("acquired", flush=True)
profile_lock.release_profile_lock()
'''

HOLD_SCRIPT = r'''
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from core import profile_lock
profile_lock.acquire_profile_lock()
print("held", flush=True)
release = Path(sys.argv[2])
deadline = time.monotonic() + 20
while not release.exists() and time.monotonic() < deadline:
    time.sleep(0.02)
profile_lock.release_profile_lock()
print("released", flush=True)
'''

ABNORMAL_EXIT = r'''
import os, sys
sys.path.insert(0, sys.argv[1])
from core import profile_lock
profile_lock.acquire_profile_lock()
print("held", flush=True)
os._exit(7)
'''

ROUNDS_SCRIPT = r'''
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
role, sync, rounds = sys.argv[2], Path(sys.argv[3]), int(sys.argv[4])
sync.mkdir(parents=True, exist_ok=True)
from core import profile_lock, storage

def wait_for(name, timeout=20.0):
    target = sync / name
    deadline = time.monotonic() + timeout
    while not target.exists():
        if time.monotonic() > deadline:
            raise RuntimeError("timeout waiting for " + name)
        time.sleep(0.01)

def touch(name):
    (sync / name).write_text("1", encoding="utf-8")

for i in range(1, rounds + 1):
    if role == "A":
        profile_lock.acquire_profile_lock()
        touch(f"a_holding_{i}")
        wait_for(f"b_tried_{i}")
        updates = storage.get_setting("updates", [])
        updates.append(f"A{i}")
        storage.set_settings({"updates": updates, "a_last": i})
        profile_lock.release_profile_lock()
        touch(f"a_done_{i}")
        wait_for(f"b_done_{i}")
    else:
        wait_for(f"a_holding_{i}")
        refused = False
        try:
            profile_lock.acquire_profile_lock()
        except profile_lock.ProfileLockBusy:
            refused = True
        if not refused:
            profile_lock.release_profile_lock()
            raise RuntimeError("second writer acquired while A held the lock")
        touch(f"b_tried_{i}")
        wait_for(f"a_done_{i}")
        deadline = time.monotonic() + 20
        while True:
            try:
                profile_lock.acquire_profile_lock()
                break
            except profile_lock.ProfileLockBusy:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.01)
        updates = storage.get_setting("updates", [])
        if f"A{i}" not in updates or storage.get_setting("a_last", 0) != i:
            raise RuntimeError(f"B did not read A's update in round {i}")
        updates.append(f"B{i}")
        storage.set_settings({"updates": updates, "b_last": i})
        profile_lock.release_profile_lock()
        touch(f"b_done_{i}")
print("rounds_ok", flush=True)
'''

QUOTA_SCRIPT = r'''
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
role, sync, rounds = sys.argv[2], Path(sys.argv[3]), int(sys.argv[4])
sync.mkdir(parents=True, exist_ok=True)
from core import budget, profile_lock

def wait_for(name, timeout=20.0):
    target = sync / name
    deadline = time.monotonic() + timeout
    while not target.exists():
        if time.monotonic() > deadline:
            raise RuntimeError("timeout waiting for " + name)
        time.sleep(0.01)

for i in range(1, rounds + 1):
    if role == "B":
        wait_for(f"a_step_{i}")
    profile_lock.acquire_profile_lock()
    try:
        instance = budget.Budget()
        instance.wait_slot("chat", "offline-model", "test")
    finally:
        profile_lock.release_profile_lock()
    if role == "A":
        (sync / f"a_step_{i}").write_text("1", encoding="utf-8")
        wait_for(f"b_step_{i}")
    else:
        (sync / f"b_step_{i}").write_text("1", encoding="utf-8")
print("quota_ok", flush=True)
'''

WORKSPACE_WRITE = r'''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from core import profile_lock, storage, workspace
target = Path(sys.argv[2])
try:
    workspace.atomic_write(target, sys.argv[3].encode("utf-8"))
    print("written", flush=True)
except profile_lock.WorkspaceLockBusy:
    print("busy", flush=True)
storage.set_setting("mode", "eco")
print("settings_ok", flush=True)
'''


def child_env(profile_dir: Path, **extra) -> dict:
    source = os.environ
    env = {key: source[key] for key in (
        "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS", "LANG", "LC_ALL", "SystemDrive") if key in source}
    profile_dir.mkdir(parents=True, exist_ok=True)
    temp = profile_dir / "Temp"
    temp.mkdir(exist_ok=True)
    env.update(LOCALAPPDATA=str(profile_dir), APPDATA=str(profile_dir),
               USERPROFILE=str(profile_dir), HOME=str(profile_dir),
               TEMP=str(temp), TMP=str(temp), QT_QPA_PLATFORM="offscreen",
               NEWSREPORTS_NO_AUTO_MODEL_REFRESH="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1")
    for key in ("OPENROUTER_API_KEY", "GITHUB_TOKEN", "AA_API_KEY", "AI_LABS_API_KEY"):
        env.pop(key, None)
    env.update(extra)
    return env


def spawn(script: str, profile_dir: Path, *args: str, env_extra: dict | None = None):
    env = child_env(Path(profile_dir))
    if env_extra:
        env.update(env_extra)
    return subprocess.Popen(
        [sys.executable, "-I", "-B", "-X", "utf8", "-c", script, str(APP), *map(str, args)],
        cwd=str(APP), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace")


def run_child(script: str, profile_dir: Path, *args: str, timeout: float = 40.0):
    process = spawn(script, profile_dir, *args)
    stdout, stderr = process.communicate(timeout=timeout)
    return process.returncode, stdout, stderr


def wait_file(path: Path, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while not path.exists():
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {path.name}")
        time.sleep(0.02)


def test_profile_lock_is_exclusive_across_processes_and_reentrant(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    monkeypatch.setenv("LOCALAPPDATA", str(profile))
    try:
        assert profile_lock.acquire_profile_lock() == config.data_dir() / config.PROFILE_LOCK_NAME
        assert profile_lock.profile_lock_held()
        # Re-entrant inside one process.
        profile_lock.acquire_profile_lock()
        profile_lock.release_profile_lock()
        assert profile_lock.profile_lock_held()
        code, out, err = run_child(LOCK_PROBE, profile)
        assert code == 0, err
        assert out.strip() == "busy"
        profile_lock.release_profile_lock()
        assert not profile_lock.profile_lock_held()
        code, out, err = run_child(LOCK_PROBE, profile)
        assert code == 0, err
        assert out.strip().startswith("acquired")
    finally:
        while profile_lock.profile_lock_held():
            profile_lock.release_profile_lock()


def test_30_rounds_two_processes_never_lose_updates(tmp_path):
    profile = tmp_path / "profile"
    sync = tmp_path / "sync"
    a = spawn(ROUNDS_SCRIPT, profile, "A", str(sync), "30")
    b = spawn(ROUNDS_SCRIPT, profile, "B", str(sync), "30")
    out_a, err_a = a.communicate(timeout=90)
    out_b, err_b = b.communicate(timeout=90)
    assert a.returncode == 0, (out_a, err_a)
    assert b.returncode == 0, (out_b, err_b)
    assert "rounds_ok" in out_a and "rounds_ok" in out_b
    store = json.loads((profile / "ResearchLab" / "store.json").read_text(encoding="utf-8"))
    expected = [f"{writer}{i}" for i in range(1, 31) for writer in ("A", "B")]
    assert store["settings"]["updates"] == expected
    assert store["settings"]["a_last"] == store["settings"]["b_last"] == 30


def test_locked_quota_increments_from_two_processes_are_all_counted(tmp_path):
    profile = tmp_path / "profile"
    sync = tmp_path / "sync"
    a = spawn(QUOTA_SCRIPT, profile, "A", str(sync), "15")
    b = spawn(QUOTA_SCRIPT, profile, "B", str(sync), "15")
    out_a, err_a = a.communicate(timeout=90)
    out_b, err_b = b.communicate(timeout=90)
    assert a.returncode == 0, (out_a, err_a)
    assert b.returncode == 0, (out_b, err_b)
    store = json.loads((profile / "ResearchLab" / "store.json").read_text(encoding="utf-8"))
    today = budget.utc_date()
    calls = ((store.get("usage") or {}).get(today) or {}).get("calls", 0)
    for days in (store.get("openrouter_usage_v2") or {}).values():
        calls += ((days or {}).get(today) or {}).get("calls", 0)
    assert calls == 30


def test_legacy_profile_lock_path_and_lock_file_alone_is_not_state(tmp_path, monkeypatch):
    local = tmp_path / "local"
    legacy = local / "AILabs"
    legacy.mkdir(parents=True)
    (legacy / "store.json").write_text("{}", encoding="utf-8")
    # An empty new profile that only contains a lock file must not shadow legacy state.
    new_profile = local / "ResearchLab"
    new_profile.mkdir()
    (new_profile / config.PROFILE_LOCK_NAME).write_text("", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    assert config.data_dir() == legacy
    assert profile_lock.profile_lock_path() == legacy / config.PROFILE_LOCK_NAME
    try:
        profile_lock.acquire_profile_lock()
        assert (legacy / config.PROFILE_LOCK_NAME).exists()
    finally:
        while profile_lock.profile_lock_held():
            profile_lock.release_profile_lock()
    assert not (legacy / config.PROFILE_LOCK_NAME).exists()
    # NewsReports is the second legacy fallback when AILabs is absent.
    other = tmp_path / "other-local"
    (other / "NewsReports").mkdir(parents=True)
    (other / "NewsReports" / "store.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(other))
    assert profile_lock.profile_lock_path() == other / "NewsReports" / config.PROFILE_LOCK_NAME


def test_independent_profiles_do_not_block_each_other(tmp_path):
    profiles = [tmp_path / "profile-a", tmp_path / "profile-b"]
    releases = [tmp_path / "release-a", tmp_path / "release-b"]
    holders = [spawn(HOLD_SCRIPT, profiles[i], str(releases[i])) for i in range(2)]
    try:
        for index, holder in enumerate(holders):
            line = holder.stdout.readline().strip()
            assert line == "held", holder.stderr.read()
        for release in releases:
            release.write_text("1", encoding="utf-8")
        for holder in holders:
            out, err = holder.communicate(timeout=20)
            assert holder.returncode == 0, (out, err)
            assert "released" in out
    finally:
        for release in releases:
            release.write_text("1", encoding="utf-8")
        for holder in holders:
            if holder.poll() is None:
                holder.kill()
                holder.wait(timeout=10)


def test_abnormal_exit_releases_stale_profile_lock(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    code, out, err = run_child(ABNORMAL_EXIT, profile)
    assert code == 7, err
    assert out.strip() == "held"
    monkeypatch.setenv("LOCALAPPDATA", str(profile))
    try:
        profile_lock.acquire_profile_lock()
        assert profile_lock.profile_lock_held()
    finally:
        while profile_lock.profile_lock_held():
            profile_lock.release_profile_lock()


def test_selftest_and_smoke_share_the_profile_lock_and_refuse_when_busy(tmp_path, monkeypatch):
    busy_profile = tmp_path / "busy-profile"
    monkeypatch.setenv("LOCALAPPDATA", str(busy_profile))
    try:
        profile_lock.acquire_profile_lock()
        env = child_env(busy_profile)
        blocked = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", str(APP / "app.py"), "--selftest"],
            cwd=str(APP), env=env, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60)
        assert blocked.returncode == 2, (blocked.stdout, blocked.stderr)
        assert "LOCKED" in (blocked.stdout + blocked.stderr)
        assert "already writing" in (blocked.stdout + blocked.stderr)
        assert not (busy_profile / "ResearchLab" / "store.json").exists()
    finally:
        while profile_lock.profile_lock_held():
            profile_lock.release_profile_lock()
    # Once released, selftest acquires, runs and releases before os._exit.
    selftest_profile = tmp_path / "selftest-profile"
    env = child_env(selftest_profile)
    passed = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", str(APP / "app.py"), "--selftest"],
        cwd=str(APP), env=env, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=90)
    assert passed.returncode == 0, (passed.stdout, passed.stderr)
    assert "SELFTEST OK" in passed.stdout
    monkeypatch.setenv("LOCALAPPDATA", str(selftest_profile))
    try:
        profile_lock.acquire_profile_lock()
    finally:
        while profile_lock.profile_lock_held():
            profile_lock.release_profile_lock()
    # The normal Qt event-loop smoke closes cleanly and releases the lock too.
    smoke_profile = tmp_path / "smoke-profile"
    env = child_env(smoke_profile)
    smoke = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", str(APP / "app.py"), "--smoke-test"],
        cwd=str(APP), env=env, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60)
    assert smoke.returncode == 0, (smoke.stdout, smoke.stderr)
    monkeypatch.setenv("LOCALAPPDATA", str(smoke_profile))
    try:
        profile_lock.acquire_profile_lock()
    finally:
        while profile_lock.profile_lock_held():
            profile_lock.release_profile_lock()


def test_workspace_lock_blocks_other_processes_but_not_settings(tmp_path, monkeypatch):
    ws = tmp_path / "workspace"
    workspace.ensure_layout(base=ws)
    target = ws / "research_project.json"
    target.write_text("original", encoding="utf-8")
    child_profile = tmp_path / "child-profile"
    lock_path = profile_lock.workspace_lock_path(ws)
    assert lock_path == ws / ".locks" / "workspace.lock"
    with profile_lock.workspace_write_lock(ws):
        assert lock_path.exists()
        code, out, err = run_child(WORKSPACE_WRITE, child_profile, str(target), "child")
        assert code == 0, err
        assert out.splitlines() == ["busy", "settings_ok"]
        assert target.read_text(encoding="utf-8") == "original"
        # A profile setting write does not wait on the workspace lock.
        monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "parent-store.json")
        storage.set_setting("mode", "eco")
    code, out, err = run_child(WORKSPACE_WRITE, child_profile, str(target), "child")
    assert code == 0, err
    assert out.splitlines() == ["written", "settings_ok"]
    assert target.read_text(encoding="utf-8") == "child"
    # Re-entrant writes in one process and independent workspace locks.
    ws2 = tmp_path / "workspace2"
    workspace.ensure_layout(base=ws2)
    with profile_lock.workspace_write_lock(ws):
        workspace.atomic_write(target, b"nested-1")
        with profile_lock.workspace_write_lock(ws), profile_lock.workspace_write_lock(ws2):
            workspace.atomic_write(target, b"nested-2")
    assert target.read_text(encoding="utf-8") == "nested-2"
    listed = {row["path"] for row in workspace.list_files("", base=ws)}
    assert "research_project.json" in listed
    assert not any(path.startswith(".locks") for path in listed)
