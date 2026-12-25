"""Measure the source Runs tab in the disposable profile of run_offline.py."""
import json
import math
import statistics
import time
from pathlib import Path

from test_labs_runs_artifacts import APP, RunsAndArtifactsTests, wait_until
from core import run_history, run_record


RUNS = 250
SAMPLES = 50
POSITIONS = (1, 101, RUNS)
TAIL = "unique-tail-marker"


def _populate(fixture):
    for index in range(1, RUNS + 1):
        name = f"run-{index:04d}"
        path = fixture.make_run(name, run_id=name, attempt_id="attempt-1",
                                question="Synthetic question " * 18 + TAIL,
                                report="Synthetic report")
        marker = path / "run.json"
        manifest = json.loads(marker.read_bytes())
        manifest.update(summary_version=run_history.SUMMARY_VERSION, dir=str(path))
        manifest["commit_id"] = run_record.commit_id_for(manifest)
        marker.write_bytes(run_history.serialize_manifest(manifest).encode("utf8"))
        header = run_history.build_header(path, manifest)
        (path / "run_header.json").write_bytes(header.encode("utf8"))
        if "manifest_bytes" not in run_history.read_run_header(path):
            raise RuntimeError("Expected a current header for every synthetic run")


def measure():
    """Report timing and search coverage separately from test pass counts."""
    fixture = RunsAndArtifactsTests()
    fixture.setUp()
    try:
        win = fixture.window()
        _populate(fixture)
        fixture.open_runs_tab(win)
        fixture.assertTrue(wait_until(lambda: not win._catalog_loading))
        timings = []
        dispatch = []
        for _ in range(SAMPLES):
            start = time.perf_counter()
            win._refresh_labs_runs()
            dispatch.append((time.perf_counter() - start) * 1000)
            fixture.assertTrue(wait_until(lambda: not win._catalog_loading))
            elapsed = time.perf_counter() - start
            fixture.assertEqual(len(win._labs_runs_all), RUNS)
            fixture.assertEqual(win.cbo_labs_runs.count(), win._LABS_RUNS_PAGE_SIZE)
            fixture.assertTrue(win.btn_labs_open_run.isEnabled())
            timings.append(elapsed * 1000)

        for position in POSITIONS:
            name = f"run-{RUNS - position + 1:04d}"
            win.txt_labs_runs_search.setText(name)
            fixture.assertEqual(win.cbo_labs_runs.count(), 1)
            fixture.assertEqual(Path(win.cbo_labs_runs.currentData()).name, name)
        win.txt_labs_runs_search.setText(TAIL)
        p95 = sorted(timings)[math.ceil(0.95 * SAMPLES) - 1]
        print(json.dumps({
            "surface": "source-qt-refresh", "runs": RUNS, "samples": SAMPLES,
            "dispatch_p95_ms": round(sorted(dispatch)[math.ceil(0.95 * SAMPLES) - 1], 1),
            "median_ms": round(statistics.median(timings), 1), "p95_ms": round(p95, 1),
            "p95_within_500_ms": p95 <= 500, "id_matches": len(POSITIONS),
            "question_tail_matches": len(win._labs_runs_filtered),
        }))
    finally:
        fixture.tearDown()
