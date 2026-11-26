"""Offline sandbox I/O integration. WSL/Docker are simulated; no services launched."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import sandbox as SB, sandbox_files as SF, workspace as WS


def test_collect_multiple_artifacts_without_executing_them(tmp_path):
    src, dst = tmp_path / "source", tmp_path / "collected"
    src.mkdir()
    dst.mkdir()
    (src / "result.csv").write_text("a,b\n1,2")
    (src / "figure.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (src / "experiment.py").write_text("raise RuntimeError('must not execute')")
    (src / "inputs").mkdir()
    (src / "inputs" / "source.csv").write_text("private input")
    (src / "unsafe.exe").write_bytes(b"not an executable")
    (src / "nested").mkdir()
    (src / "nested" / "summary.json").write_text('{"answer":2}')
    manifest = SF.collect_local(src, dst)
    assert {x["path"] for x in manifest["files"]} == {"result.csv", "figure.png", "nested/summary.json"}
    assert any("unsafe.exe" in x for x in manifest["skipped"])
    assert not (dst / "inputs").exists()


def test_collector_caps_large_files_and_ignores_links(tmp_path):
    src, dst = tmp_path / "source", tmp_path / "collected"
    src.mkdir()
    dst.mkdir()
    with (src / "large.csv").open("wb") as f:
        f.truncate(16 * 1024 * 1024 + 1)
    (src / "original.csv").write_text("small")
    # Hardlinks do not require Windows symlink privileges.
    os.link(src / "original.csv", src / "linked.csv")
    manifest = SF.collect_local(src, dst)
    assert not manifest["files"]
    assert len(manifest["skipped"]) == 3


def test_publish_preserves_existing_input_and_blocks_traversal(tmp_path):
    src, dst = tmp_path / "collected", tmp_path / "work"
    src.mkdir()
    dst.mkdir()
    (src / "result.csv").write_text("generated")
    (dst / "result.csv").write_text("original")
    result = SF.persist(src, dst, {"files": [{"path": "result.csv", "bytes": 9},
                                             {"path": "../escape.csv", "bytes": 9}]})
    assert not result["files"] and len(result["skipped"]) == 2
    assert (dst / "result.csv").read_text() == "original"
    assert not (tmp_path / "escape.csv").exists()


def test_subprocess_reads_frozen_input_and_persists_results(tmp_path):
    WS.write_text("inputs/data.csv", "v\n3\n4", base=tmp_path)
    code = ("import csv, json\n"
            "with open('inputs/data.csv') as f:\n"
            "    values = [int(r['v']) for r in csv.DictReader(f)]\n"
            "with open('result.json', 'w') as f:\n"
            "    json.dump({'sum': sum(values)}, f)\n"
            "print('SUM:', sum(values))\n")
    result = SB.run(code, tmp_path, timeout_s=10, backend="subprocess",
                    run=lambda *a: (1, "not available", False))
    assert result.ok and result.backend == "subprocess"
    assert json.loads((tmp_path / "result.json").read_text()) == {"sum": 7}
    assert "SUM: 7" in result.stdout


def test_docker_inputs_and_outputs_use_workspace_paths(tmp_path):
    WS.write_text("inputs/data.csv", "x\n5", base=tmp_path)
    seen = []
    def docker(cmd, timeout):
        seen.append(cmd)
        assert (tmp_path / "out/inputs/data.csv").read_text() == "x\n5"
        (tmp_path / "out/result.csv").write_text("sum\n5")
        (tmp_path / "out/figure.png").write_bytes(b"\x89PNG")
        return 0, "SUM: 5", False
    result = SB._run_docker("print(5)", tmp_path, 10, docker, time.time())
    assert result.ok
    assert (tmp_path / "result.csv").read_text() == "sum\n5"
    assert (tmp_path / "figure.png").exists()
    assert "--network" in seen[0] and "none" in seen[0] and "--read-only" in seen[0]
    assert not list(tmp_path.glob(".collect-*"))


def test_wsl_transfers_snapshots_and_collects_all_outputs(tmp_path, monkeypatch):
    work, jail = tmp_path / "work", tmp_path / "jail"
    work.mkdir()
    jail.mkdir()
    WS.write_text("inputs/data.csv", "x\n5", base=work)
    (jail / "result.csv").write_text("sum\n5")
    (jail / "figure.png").write_bytes(b"\x89PNG")
    monkeypatch.setattr(SB, "_wsl_uid", lambda _: (1234, 1234))
    monkeypatch.setattr(SB, "win_to_wsl", lambda p: p)
    seen = []
    def wsl(cmd, timeout):
        seen.append(cmd)
        if "python3" in cmd and "-I" in cmd:
            destination = Path(cmd[-1])
            return 0, json.dumps(SF.collect_local(jail, destination)), False
        if "cat" in cmd:
            return 0, "SUM: 5", False
        return 0, "", False
    result = SB._run_wsl("print(5)", work, 10, wsl, time.time())
    assert result.ok and "artifacts saved" in result.note
    assert (work / "result.csv").read_text() == "sum\n5"
    assert (work / "figure.png").exists()
    assert any("cp" in cmd and "-r" in cmd and cmd[-1].endswith("/inputs") for cmd in seen)
    assert any("rm" in cmd for cmd in seen)
    assert not list(work.glob(".collect-*"))


def test_wsl_transfer_error_keeps_original_jail(tmp_path, monkeypatch):
    monkeypatch.setattr(SB, "_wsl_uid", lambda _: (1234, 1234))
    monkeypatch.setattr(SB, "win_to_wsl", lambda p: p)
    seen = []
    def wsl(cmd, timeout):
        seen.append(cmd)
        return (1, "collection failed", False) if "python3" in cmd else (0, "", False)
    result = SB._run_wsl("print(5)", tmp_path, 10, wsl, time.time())
    assert "jail retained" in result.note
    assert not any("rm" in cmd for cmd in seen)


def test_repair_does_not_reuse_failed_outputs(tmp_path, monkeypatch):
    from core import crew_repair as RP
    class FakeCrew:
        run_id = "run-repair"
        workspace_base = tmp_path
        question = "q"
        def _check_stop(self):
            pass
        def _write(self, *a):
            pass
        def _log(self, *a, **kw):
            pass
        def ask(self, *a, **kw):
            return "```python\nprint('fixed')\n```"
    first = WS.new_experiment_dir(FakeCrew.run_id, base=tmp_path)
    WS.write_text("inputs/data.csv", "x\n5", base=first)
    seen = []
    def experiment(code, workdir, **kw):
        workdir = Path(workdir)
        seen.append(workdir)
        assert (workdir / "inputs/data.csv").read_text() == "x\n5"
        if len(seen) == 1:
            (workdir / "figure.png").write_bytes(b"\x89PNG")
            return SB.SandboxResult(ok=False, exit=1, stdout="NameError: x", backend="subprocess")
        assert not (workdir / "figure.png").exists()
        return SB.SandboxResult(ok=True, exit=0, stdout="SUM: 5", backend="subprocess")
    monkeypatch.setattr(SB, "run", experiment)
    code, result, history = RP.run_with_repair(FakeCrew(), "print(x)", first, 10)
    assert len(history) == 2 and result["ok"]
    assert Path(result["workdir"]) == seen[1] != first
    assert (first / "figure.png").exists()  # previous evidence preserved, not reused


def test_execution_attempts_are_unique(tmp_path):
    first = WS.new_experiment_dir("run-test", base=tmp_path)
    second = WS.new_experiment_dir("run-test", base=tmp_path)
    assert first != second and first.parent == second.parent == tmp_path / "experiments/run-test"
    assert first.name == "attempt-001" and second.name == "attempt-002"
