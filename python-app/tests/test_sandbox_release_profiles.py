"""Sandbox release data and profile checks only. No container/network execution."""
from importlib import machinery
import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace
import pytest

from test_ai_review_followup import _source_fixture
from core import experiment_profiles as P, sandbox_experiments as E


@pytest.mark.parametrize(("image","source","bad"),[
    (P.STDLIB_IMAGE,"import numpy\n","numpy"),
    (P.STDLIB_IMAGE,"import matplotlib.pyplot\n","matplotlib"),
    (P.ML_CPU_IMAGE,"from matplotlib import pyplot\n","matplotlib"),
    (P.ML_CPU_IMAGE,"import torch\n","torch"),
    ('sha256:'+'9'*64,"import pandas\n","pandas"),
])
def test_profile_rejects_missing_imports_before_staging(tmp_path,image,source,bad):
    with pytest.raises(ValueError, match="Source review blocked"):
        E.prepare_experiment(source,{},tmp_path/"jobs",image_digest=image)
    assert not (tmp_path/"jobs").exists()


def test_cpu_ml_preflight_accepts_verified_import_roots(tmp_path):
    source = "\n".join(["import numpy","import pandas","from scipy import stats",
                        "from sklearn.linear_model import LinearRegression","import dateutil",
                        "import tzdata","import joblib","import threadpoolctl","import six","import pytz"])
    req=E.prepare_experiment(source,{},tmp_path/"jobs",image_digest=P.ML_CPU_IMAGE)
    assert req["status"]=="awaiting_user_approval"
    assert not (Path(req["job_root"])/"job_result.json").exists()


def test_availability_hint_never_claims_runtime_ready(monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess,"run",lambda *_a,**_k:pytest.fail("Badge must not open runtime"))
    monkeypatch.setattr(P.shutil,"which",lambda _name:"docker.exe")
    assert P.availability_hint("ml-cpu","docker")["status"]=="not_checked"
    assert P.availability_hint("ml-cpu","docker")["verified"] is False
    monkeypatch.setattr(P.shutil,"which",lambda _name:None)
    assert P.availability_hint("stdlib","docker")["status"]=="cli_missing"


def test_exact_bundle_never_reads_example_cache_or_benchmark_data(tmp_path,monkeypatch):
    tool,root,_,_,_=_source_fixture(tmp_path,monkeypatch)
    excluded=[]
    for name in ("assets/experiments/__pycache__/recipe.pyc",
                 "tools/experiment_worker/examples/smoke.py",
                 "tools/experiment_worker/ml_cpu/__pycache__/cached.pyc",
                 "tools/orchestra_worker/__pycache__/cached.pyc",
                 "benchmarks/data/raw.csv"):
        path=root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b"inert QA fixture")
        excluded.append(path)
    file_read=Path.read_bytes
    def read(path):
        assert path not in excluded
        return file_read(path)
    monkeypatch.setattr(Path,"read_bytes",read)
    source=tool._source_state(root)
    assert set(tool.CONTRACT.EXACT_EXPERIMENT_DATA).issubset(source["bundle_data"])
    assert all("examples/" not in path and "__pycache__" not in path
               and not path.startswith("benchmarks/") for path in source["bundle_data"])
    assert len(set(source["bundle_data"]))==len(source["bundle_data"])


def test_unknown_worker_data_is_blocked_before_read(tmp_path,monkeypatch):
    tool,root,_,_,_=_source_fixture(tmp_path,monkeypatch)
    extra=root/"tools/experiment_worker/private.csv";extra.write_text("inert\n")
    file_read=Path.read_bytes
    def read(path):
        assert path!=extra
        return file_read(path)
    monkeypatch.setattr(Path,"read_bytes",read)
    with pytest.raises(RuntimeError,match="Unexpected experiment release input"):
        tool._source_state(root)


@pytest.mark.parametrize("mode,kind,tamper", [
    (mode, kind, tamper)
    for mode, kind in (("onedir", None), ("onefile", "x"), ("onefile", "b"))
    for tamper in (None, "missing data", "wrong data", "extra data", "missing module")
] + [("onefile", "b", "duplicate"), ("onefile", "m", "module instead of data")])
def test_sandbox_package_receipt_matches_exact_data_inputs(tmp_path, monkeypatch, mode, kind, tamper):
    tool,root,_,artifact,_=_source_fixture(tmp_path,monkeypatch)
    source=tool._source_state(root)
    included=[dict(row,path="_internal/"+row["path"].removeprefix("python-app/"))
              for row in source["files"] if row["path"].removeprefix("python-app/") in source["bundle_data"]]
    recipe="_internal/assets/experiments/csv_regression_v1.py"
    if tamper=="missing data":included=[row for row in included if row["path"]!=recipe]
    if tamper=="wrong data":next(row for row in included if row["path"]==recipe)["sha256"]="1"*64
    if tamper=="extra data":included.append({"path":"_internal/assets/experiments/unapproved.txt",
                                              "bytes":1,"sha256":"1"*64})
    entries={f"core.{item}":(0,0,0) for item in ("experiment_settings","experiment_ui","experiment_batch_ui",
            "experiment_batch","sandbox_experiments","experiment_profiles","_reviewed_experiment_inputs",
            "_sealed_experiment_inputs","fixed_regression_handoff")}
    if tamper=="missing module":del entries["core.experiment_ui"]
    executable = artifact / "Research Lab.exe"
    class FakeArchive:
        def __init__(self, path):
            assert Path(path) == executable
            self.toc = {"PYZ.pyz": (1, 2, 3, 4, "z")}
            for row in included:
                key = row["path"].removeprefix("_internal/").replace("/", "\\")
                self.toc[key] = (0, 0, row["bytes"], 1, kind)
                if tamper == "duplicate":
                    self.toc[key.replace("\\", "/")] = self.toc[key]

        def open_embedded_archive(self, name):
            return SimpleNamespace(toc=entries)

        def extract(self, key):
            assert kind in ("x", "b")
            path = key.replace("\\", "/")
            assert path in source["bundle_data"]
            data = (root / path).read_bytes()
            if tamper == "wrong data" and path == recipe.removeprefix("_internal/"):
                return b"!" * len(data)
            return data
    monkeypatch.setitem(sys.modules,"PyInstaller",SimpleNamespace(__version__="6.22.3"))
    monkeypatch.setitem(sys.modules,"PyInstaller.archive.readers",
                         SimpleNamespace(CArchiveReader=FakeArchive, PKG_ITEM_DATA="x",
                                         PKG_ITEM_BINARY="b", PKG_ITEM_PYZ="z"))
    monkeypatch.setitem(sys.modules,"PyInstaller.loader.pyimod01_archive",SimpleNamespace(PYZ_ITEM_MODULE=0))
    manifest={"source":source,"artifact":{"files":included}}
    target = artifact if mode == "onedir" else executable
    if tamper:
        with pytest.raises(RuntimeError,match="Packaged|Unexpected"):
            tool.verify_packaged_sandbox(target, mode, manifest)
    else:
        tool.verify_packaged_sandbox(target, mode, manifest)
        assert manifest["sandbox_bundle_verified"]["files"]==len(source["bundle_data"])
