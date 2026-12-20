"""One-use, user-reviewed fixed CSV recipe. Never registered as an AI tool."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field, replace
import hashlib
import hmac
import io
import json
import math
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from uuid import uuid4
from weakref import WeakSet

from . import sandbox_experiments as E
from . import _sealed_experiment_inputs as Seal
from .experiment_profiles import EXPERIMENT_PROFILES
from .research_project import unlinked

RECIPE = "csv-linear-regression-v1"
RECIPE_PATH = Path(__file__).resolve().parents[1] / "assets" / "experiments" / "csv_regression_v1.py"
POLICY = "fixed-csv-regression-sealed-v1"
MAX_RUNS = 3
MAX_ROWS = 10000
MAX_COLS = 24
MIN_ROWS = 8
MAX_TIMEOUT = 30
BATCH_WALL_LIMIT = 120
PROFILE_IMAGES = tuple((p.key,p.image_digest) for p in EXPERIMENT_PROFILES)
NUMERIC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_ready = WeakSet()
_lock = Lock()


@dataclass(frozen=True, eq=False)
class BatchPlan:
    """Not serializable as an approval; object identity is scoped to this process."""
    review_sha256: str
    review_text: str
    profile_key: str
    runtime_backend: str
    settings_revision: str
    image_digest: str
    seeds: tuple[int, ...]
    feature: str
    target: str
    test_percent: int
    timeout_seconds: int
    row_count: int
    source_path: Path
    jobs_root: Path
    _nonce: str = field(repr=False)
    _csv: bytes = field(repr=False)
    _recipe: bytes = field(repr=False)

    @property
    def run_count(self) -> int:
        return len(self.seeds)


def _read_csv(path):
    p = Path(path).absolute()
    if p.suffix.lower() != ".csv":
        raise ValueError("Choose an ordinary local .csv file.")
    if str(p).startswith(("\\\\", "//")):
        raise ValueError("Choose a local file, not a network path.")
    if any(c in str(p) for c in "\r\n\x00"):
        raise ValueError("CSV path contains unsupported control characters.")
    data = E._bytes(p, Seal.DATA_CAP)
    if not data or b"\x00" in data:
        raise ValueError("CSV must be nonempty UTF-8 text with no NUL bytes.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV must be UTF-8 (BOM is allowed).") from exc
    return p, data, text


def _csv_reader(text):
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        cols = tuple(next(reader, ()))
    except csv.Error as exc:
        raise ValueError("Invalid CSV header.") from exc
    if (not 2 <= len(cols) <= MAX_COLS or len(cols) != len(set(cols))
            or any(not (1 <= len(c) <= 64 and c.strip() == c and c.isprintable()) for c in cols)):
        raise ValueError("CSV needs 2–24 unique nonempty headers (1–64 printable characters).")
    return cols, reader


def csv_columns(path) -> tuple[str, ...]:
    """Read only an explicitly selected bounded CSV; never infer or scan directories."""
    _, _, text = _read_csv(path)
    return _csv_reader(text)[0]


def _row_count(text, feature, target):
    cols, reader = _csv_reader(text)
    if (type(feature) is not str or type(target) is not str or feature == target
            or feature not in cols or target not in cols):
        raise ValueError("Choose different feature and target columns from the CSV headers.")
    positions = cols.index(feature), cols.index(target)
    count = 0
    try:
        for row in reader:
            count += 1
            if count > MAX_ROWS or len(row) != len(cols) or any(len(c) > 4096 for c in row):
                raise ValueError("CSV must be rectangular, ≤10,000 data rows and ≤4,096 characters per cell.")
            for index in positions:
                value = row[index].strip()
                if (len(value) > 64 or NUMERIC.fullmatch(value) is None
                        or not math.isfinite(float(value)) or abs(float(value)) > 1e12):
                    raise ValueError("Feature and target cells must be finite numbers with magnitude ≤1e12.")
    except csv.Error as exc:
        raise ValueError("CSV has invalid quoting or oversized fields.") from exc
    if count < MIN_ROWS:
        raise ValueError("CSV needs at least eight data rows.")
    return count


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf8")


def _parameters(feature, target, seed, test_percent):
    return _canonical({"feature": feature, "target": target, "seed": seed, "test_percent": test_percent})


def _review(plan):
    return {
        "schema": 1, "policy": POLICY, "one_use_plan_id": plan._nonce,
        "recipe": RECIPE, "recipe_sha256": _sha(plan._recipe),
        "transport_sha256": Seal.transport_sha256(),
        "input_csv": str(plan.source_path), "input_bytes": len(plan._csv), "input_sha256": _sha(plan._csv),
        "rows": plan.row_count, "feature": plan.feature, "target": plan.target,
        "run_count": plan.run_count, "seeds_in_order": plan.seeds, "test_percent": plan.test_percent,
        "run_parameter_sha256": [_sha(_parameters(plan.feature,plan.target,s,plan.test_percent))
                                 for s in plan.seeds],
        "runtime": plan.runtime_backend, "profile": plan.profile_key, "image_digest": plan.image_digest,
        "settings_revision": plan.settings_revision, "jobs_root": str(plan.jobs_root),
        "limits": {"cpus": 1, "memory_mb": 512, "pids": 64, "tmpfs_mb": 64,
                   "timeout_seconds_per_run": plan.timeout_seconds,
                   "batch_watchdog_seconds": BATCH_WALL_LIMIT, "max_output_bytes_per_run": 8*1024*1024,
                   "max_log_bytes_per_run": 512*1024},
        "network": "none", "host_mounts": [], "execution": "sequential, stop on first failure or cancel",
        "evaluation": "Each seed yields an independent random holdout report; no seed selected or ranked.",
    }


def prepare_csv_regression(csv_path, jobs_root, *, feature, target, seeds=(42,), test_percent=25,
                           profile_key="stdlib", runtime_backend="wsl-docker", timeout_seconds=30,
                           settings_revision="") -> BatchPlan:
    """Only prepare review in memory. No runtime check, staging writes or job launch."""
    if (type(seeds) not in (tuple,list) or not 1 <= len(seeds) <= MAX_RUNS
            or any(type(s) is not int or not 0 <= s <= 65535 for s in seeds)
            or len(set(seeds)) != len(seeds)):
        raise ValueError("Choose 1–3 distinct integer seeds from 0 to 65535.")
    if type(test_percent) is not int or not 10 <= test_percent <= 40:
        raise ValueError("Holdout percentage must be 10–40.")
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= MAX_TIMEOUT:
        raise ValueError("Fixed batch timeout is 1–30 seconds per run.")
    if type(runtime_backend) is not str or runtime_backend not in E.J.RUNTIMES:
        raise ValueError("Choose a supported local container runtime.")
    images = dict(PROFILE_IMAGES)
    if type(profile_key) is not str or profile_key not in images:
        raise ValueError("Choose a reviewed immutable dependency profile.")
    if type(settings_revision) is not str or re.fullmatch(r"(?:[a-f0-9]{32})?", settings_revision) is None:
        raise ValueError("Sandbox Settings revision is invalid.")
    root = Path(jobs_root).absolute()
    if str(root).startswith(("\\\\","//")) or any(c in str(root) for c in ",\r\n\x00"):
        raise ValueError("Use an explicit local Labs output directory.")
    unlinked(root, "review-path-check")
    source, data, text = _read_csv(csv_path)
    count = _row_count(text, feature, target)
    recipe = E._bytes(RECIPE_PATH, Seal.SIZES["experiment.py"])
    if _sha(recipe) != Seal.CSV_RECIPE_SHA256:
        raise PermissionError("The fixed recipe differs from the supported version. Do not run it.")
    plan = BatchPlan("", "", profile_key, runtime_backend, settings_revision, images[profile_key],
                     tuple(seeds), feature, target, test_percent, timeout_seconds, count,
                     source, root, uuid4().hex, data, recipe)
    review = _review(plan)
    fingerprint = _sha(_canonical(review))
    display = ("ONE BOUNDED BATCH ONLY. Not reusable after run, cancel, failure or app restart.\n"
               "The same frozen CSV is used for every seed. No AI-authored code. Check privacy rights and\n"
               "data suitability. Random holdout can overestimate quality on grouped or time-ordered data.\n\n"
               + "CSV path: " + str(source) + "\n\n"
               + json.dumps(review, ensure_ascii=False, indent=2) + "\n\nREVIEW SHA256: " + fingerprint
               + "\n\nEXACT FIXED PYTHON RECIPE\n\n" + recipe.decode("utf8"))
    plan = replace(plan, review_sha256=fingerprint, review_text=display)
    with _lock:
        _ready.add(plan)
    return plan


def _validate_current(plan, ensure_current):
    if ensure_current is not None:
        ensure_current()
    if dict(PROFILE_IMAGES).get(plan.profile_key) != plan.image_digest:
        raise PermissionError("Dependency profile changed after review.")
    if E._bytes(RECIPE_PATH, Seal.SIZES["experiment.py"]) != plan._recipe:
        raise PermissionError("Fixed recipe changed after review; prepare a fresh batch.")
    if E._bytes(plan.source_path, Seal.DATA_CAP) != plan._csv:
        raise PermissionError("Selected CSV changed after review; prepare a fresh batch.")


def _read_metrics(root, result, seed, plan):
    path = unlinked(root, "outputs/metrics.json")
    data = E._bytes(path, 16384)
    matches = [r for r in result.get("artifacts", ()) if r.get("path")=="metrics.json"]
    if len(matches)!=1 or matches[0].get("sha256") != _sha(data) or matches[0].get("bytes") != len(data):
        raise ValueError("Fixed recipe metrics failed artifact identity check.")
    metrics = json.loads(data, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite metrics")))
    if (metrics.get("schema") != 1 or metrics.get("recipe") != RECIPE or metrics.get("seed") != seed
            or metrics.get("test_percent") != plan.test_percent
            or metrics.get("test_rows") != max(2, plan.row_count*plan.test_percent//100)
            or metrics.get("train_rows") != plan.row_count-metrics["test_rows"]):
        raise ValueError("Fixed recipe metrics do not correspond to this approved run.")
    return metrics


def run_batch(plan: BatchPlan, *, approval_sha256: str, should_stop=None,
              ensure_current=None, on_progress=None) -> dict:
    """Consume one exact trusted review and execute its finite frozen plan once."""
    if (type(plan) is not BatchPlan or type(approval_sha256) is not str
            or not hmac.compare_digest(approval_sha256, plan.review_sha256)
            or not hmac.compare_digest(plan.review_sha256, _sha(_canonical(_review(plan))))):
        raise PermissionError("Exact fixed batch review approval is required.")
    with _lock:
        if plan not in _ready:
            raise PermissionError("Batch approval is not live or was already consumed.")
        _ready.remove(plan)
    deadline = monotonic() + BATCH_WALL_LIMIT
    runs = [{"seed": seed, "status": "not_started"} for seed in plan.seeds]
    summary = {"schema": 1, "recipe": RECIPE, "review_sha256": plan.review_sha256,
               "expected_runs": plan.run_count, "completed_runs": 0, "runs": runs,
               "network": "none", "host_fallback": False, "status": "completed"}

    def stopping():
        return (should_stop is not None and should_stop()) or monotonic() >= deadline

    def skip_remaining():
        for row in runs:
            if row["status"] == "not_started":
                row["status"] = "skipped"

    for index, seed in enumerate(plan.seeds):
        row = runs[index]
        if stopping():
            summary["status"] = "cancelled"
            break
        try:
            _validate_current(plan, ensure_current)
            if on_progress is not None:
                on_progress({"phase": "starting", "index": index+1, "total": plan.run_count, "seed": seed})
            if stopping():
                summary["status"] = "cancelled"
                break
            snapshot = []
            source = plan._recipe.decode("utf8")
            from .sandbox import scan_code
            findings = scan_code(source, third_party=frozenset())
            if findings:
                raise ValueError("Fixed recipe preflight blocked.")
            prepared = E._stage_experiment(
                source, {"data/dataset.csv":plan._csv,
                         "data/parameters.json":_parameters(plan.feature,plan.target,seed,plan.test_percent)},
                plan.jobs_root, image_digest=plan.image_digest, runtime_backend=plan.runtime_backend,
                timeout_seconds=plan.timeout_seconds,memory_mb=512,cpus=1,_capture=snapshot)
            root = Path(prepared["job_root"])
            row["job_root"] = str(root)
            _validate_current(plan, ensure_current)
            if stopping():
                summary["status"] = "cancelled"
                break
            result = E.run_prepared(root, approval_sha256=prepared["approval_sha256"],
                                    should_stop=stopping, _fixed_batch_inputs=tuple(snapshot))
            row.update(status=result["status"],cleanup_verified=result.get("cleanup_verified"))
            if result["status"] == "cancelled":
                summary["status"] = "cancelled"
                if result.get("dispatched") is False:
                    row["message"] = "Cancelled before the container was dispatched."
                elif result.get("cleanup_verified") is True:
                    row["message"] = "Cancelled; owned-container cleanup confirmed."
                else:
                    row["error"] = result.get("error") or "Cancelled; owned-container cleanup could not be verified."
                    summary["error"] = row["error"]
                break
            if result["status"] != "completed" or result.get("cleanup_verified") is not True:
                row["error"] = (result.get("error") or (result.get("runtime") or {}).get("error")
                                or "Run did not complete with confirmed cleanup.")
                if row["status"] == "completed":
                    row["status"] = "failed"
                summary["status"] = "failed"
                summary["error"] = row["error"]
                break
            row["metrics"] = _read_metrics(root,result,seed,plan)
            summary["completed_runs"] += 1
            if on_progress is not None:
                on_progress({"phase": "completed", "index": index+1, "total": plan.run_count, "seed": seed})
        except (OSError, ValueError, KeyError, RuntimeError, TypeError) as exc:
            row.update(status="blocked",error=str(exc))
            summary.update(status="blocked",error=str(exc))
            break
    skip_remaining()
    return summary
