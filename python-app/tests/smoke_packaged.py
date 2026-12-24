"""Exercise both the bundled resource checks and the regular Qt event loop."""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile


def _seed_runs(folder: Path) -> Path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core import config, run_history, run_record

    profile = folder / config.APP_NAME
    workspace = profile / "smoke-workspace"
    workspace.mkdir(parents=True)
    (profile / "store.json").write_text(json.dumps({"settings": {"workspace_root": str(workspace)}}),
                                        encoding="utf8")
    for index in range(250):
        path = workspace / "runs" / f"run-{index:04d}"
        path.mkdir(parents=True)
        record = dict(id=path.name, run_id=path.name, attempt_id="attempt-1", commit_sequence=1,
                      summary_version=run_history.SUMMARY_VERSION, dir=str(path),
                      status="needs_review", execution_status="complete", task_kind="survey",
                      question="Synthetic question " * 18 + "unique-tail-marker",
                      steps=[{"output": "x" * 1450}] * 95)
        record["commit_id"] = run_record.commit_id_for(record)
        (path / "run.json").write_bytes(run_history.serialize_manifest(record).encode("utf8"))
        (path / "run_header.json").write_bytes(run_history.build_header(path, record).encode("utf8"))
    return profile / "runs-smoke.json"


def _check_runs(path):
    result = json.loads(path.read_bytes())
    times = result["elapsed_ms"]
    if (result["runs"] != 250 or result["tail_matches"] != 250 or len(times) != 50
            or not all(math.isfinite(x) and x > 0 for x in times)):
        raise RuntimeError("Incomplete Saved runs measurement or missing long question matches")
    p95 = sorted(times)[math.ceil(0.95 * len(times)) - 1]
    print(json.dumps({"runs": result["runs"], "tail_matches": result["tail_matches"],
                      "samples": len(times), "median_ms": round(statistics.median(times), 1),
                      "p95_ms": round(p95, 1), "p95_within_500_ms": p95 <= 500}), flush=True)


def smoke(executable: Path, *args: str, saved_runs=False) -> None:
    modes = [("--smoke-test", "--saved-runs")] if saved_runs else [("--selftest",), ("--smoke-test",)]
    for mode in modes:
        with tempfile.TemporaryDirectory(prefix='rl-smoke-') as folder:
            env = {name: os.environ[name] for name in (
                'WINDIR', 'SYSTEMROOT', 'COMSPEC', 'PATHEXT', 'SystemDrive', 'PROCESSOR_ARCHITECTURE',
            ) if name in os.environ}
            env.update({name: folder for name in (
                'LOCALAPPDATA', 'APPDATA', 'HOME', 'USERPROFILE', 'TEMP', 'TMP', 'TMPDIR',
            )})
            env['PATH'] = str(Path(env.get('SYSTEMROOT', '/')) / 'System32') if os.name == 'nt' else os.defpath
            env.update(QT_QPA_PLATFORM='offscreen', NEWSREPORTS_NO_AUTO_MODEL_REFRESH='1')
            if saved_runs:
                receipt = _seed_runs(Path(folder))
            subprocess.run([str(executable), *args, *mode], env=env, cwd=folder,
                           check=True, timeout=120)
            if saved_runs:
                _check_runs(receipt)
            print(f'{executable.name} {" ".join(mode)}: passed', flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('source', 'onedir', 'onefile'))
    cli.add_argument('--saved-runs', action='store_true')
    args = cli.parse_args()
    root = Path(__file__).resolve().parents[1] / 'dist' / 'reproducible'
    if args.mode == 'onedir':
        root /= 'Research Lab'
    if args.mode == 'source':
        smoke(Path(sys.executable), "-I", "-B", str(Path(__file__).resolve().parents[1] / "app.py"),
              saved_runs=args.saved_runs)
    else:
        smoke(root / 'Research Lab.exe', saved_runs=args.saved_runs)
