"""Offline fixed-template controller tests. No real model, network, user data, or Docker."""
import base64
from dataclasses import replace
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import experiment_batch as B, isolated_jobs as J, _sealed_experiment_inputs as Seal

CSV = b"x,y,tag\n"+b"".join(f"{i},{2*i+1},fixed\n".encode() for i in range(12))
ARGS = dict(feature="x",target="y",seeds=(7,42,91),test_percent=25,
            timeout_seconds=20,profile_key="stdlib",runtime_backend="docker")


def prepare(tmp_path, raw=CSV, **overrides):
    source = tmp_path/"selected.csv"
    source.write_bytes(raw)
    return B.prepare_csv_regression(source,tmp_path/"jobs",**(ARGS|overrides))


def run(plan, **kwargs):
    return B.run_batch(plan, approval_sha256=plan.review_sha256, **kwargs)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def loaded_recipe():
    spec = importlib.util.spec_from_file_location("fixed_recipe_for_test", B.RECIPE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def completed_runner(seen):
    def fake(root, *, approval_sha256, should_stop, _fixed_batch_inputs):
        assert not should_stop()
        raw = dict(_fixed_batch_inputs)
        assert raw["data/dataset.csv"] == CSV
        assert sha(raw["experiment.py"]) == Seal.CSV_RECIPE_SHA256
        params = json.loads(raw["data/parameters.json"])
        assert set(params)=={"feature","target","seed","test_percent"}
        metrics=loaded_recipe().fit([(i,2*i+1) for i in range(12)],params["seed"],params["test_percent"])
        blob=json.dumps(metrics).encode()
        (root/"outputs"/"metrics.json").write_bytes(blob)
        seen.append((str(root), params["seed"]))
        return {"status":"completed","cleanup_verified":True,
                "artifacts":[{"path":"metrics.json","sha256":sha(blob),"bytes":len(blob)}]}
    return fake


def test_preparation_is_memory_only_and_review_explicit(tmp_path, monkeypatch):
    monkeypatch.setattr(B.E,"run_prepared",lambda *a,**k:pytest.fail("No dispatch during prepare"))
    plan=prepare(tmp_path)
    assert not (tmp_path/"jobs").exists()
    assert plan.run_count==3
    assert B.csv_columns(plan.source_path)==("x","y","tag")
    for value in (str(plan.source_path),sha(CSV),Seal.CSV_RECIPE_SHA256,
                  plan.image_digest,plan.review_sha256,"holdout","120"):
        assert value in plan.review_text
    assert "fixed\n" not in plan.review_text  # no raw CSV records in preview
    assert plan.review_sha256!=prepare(tmp_path).review_sha256


@pytest.mark.parametrize("override",[
    {"feature":"z"},{"feature":"y"},{"test_percent":9},{"test_percent":41},
    {"timeout_seconds":31},{"timeout_seconds":True},{"seeds":(0,0)},
    {"seeds":(1,2,3,4)},{"seeds":(-1,)},{"seeds":(65536,)},{"seeds":(True,)},
    {"runtime_backend":"remote"},{"profile_key":"latest"},{"settings_revision":"unknown"}])
def test_plan_rejects_unapproved_options(tmp_path, override):
    with pytest.raises(ValueError):
        prepare(tmp_path,**override)


@pytest.mark.parametrize("raw",[
    b"x,y\n1,2\n", CSV.replace(b"0,1,fixed",b"0,NaN,fixed"),
    CSV.replace(b"x,y,tag",b"x,x,tag"), CSV + b"7\n",
    CSV.replace(b"0,1,fixed",b"0,1e1000,fixed"),CSV+b"\x00",
    CSV.replace(b"0,1,fixed",b'0,1,"unterminated'),
    b"x,y\n"+b"1,2\n"*10001, b"x,y\n"+b"1,2\n"*262144,
], ids=["too-few","nan","duplicate-header","ragged","overflow","nul","bad-quote","too-many-rows","too-many-bytes"])
def test_plan_rejects_unapproved_csv(tmp_path, raw):
    with pytest.raises(ValueError):
        prepare(tmp_path,raw)


def test_plan_forbids_replay_copy_and_wrong_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(B.E,"run_prepared",lambda *a,**k:pytest.fail("A blocked batch must not launch"))
    plan=prepare(tmp_path)
    with pytest.raises(PermissionError,match="Exact"):
        B.run_batch(plan,approval_sha256="x"*64)
    with pytest.raises(PermissionError,match="not live"):
        run(replace(plan))
    with pytest.raises(PermissionError,match="Exact"):
        run(replace(plan, seeds=(19,)))
    stopped=run(plan,should_stop=lambda:True)
    assert stopped["status"]=="cancelled" and not (tmp_path/"jobs").exists()
    with pytest.raises(PermissionError,match="consumed"):
        run(plan)


def test_changed_csv_and_recipe_require_fresh_review(tmp_path,monkeypatch):
    monkeypatch.setattr(B.E,"run_prepared",lambda *a,**k:pytest.fail("Changed input must not launch"))
    plan=prepare(tmp_path)
    plan.source_path.write_bytes(CSV.replace(b"0,1",b"0,2"))
    assert run(plan)["status"]=="blocked"
    assert not (tmp_path/"jobs").exists()
    with pytest.raises(PermissionError):
        run(plan)
    plan=prepare(tmp_path)
    new_recipe=tmp_path/"changed.py"
    new_recipe.write_text("print(42)")
    monkeypatch.setattr(B,"RECIPE_PATH",new_recipe)
    assert run(plan)["status"]=="blocked"


def test_settings_guard_stops_before_staging(tmp_path, monkeypatch):
    plan=prepare(tmp_path)
    monkeypatch.setattr(B.E,"run_prepared",lambda *a,**k:pytest.fail("Changed settings must not launch"))
    def changed():raise PermissionError("Sandbox settings changed")
    out=run(plan,ensure_current=changed)
    assert out["status"]=="blocked" and "settings changed" in out["error"]
    assert not (tmp_path/"jobs").exists()


def test_sequential_success_with_exact_snapshot(tmp_path,monkeypatch):
    plan=prepare(tmp_path)
    seen=[]; progress=[]
    monkeypatch.setattr(B.E,"run_prepared",completed_runner(seen))
    out=run(plan,on_progress=progress.append)
    assert out["status"]=="completed" and out["completed_runs"]==3
    assert [s for _,s in seen]==[7,42,91]
    assert [x["phase"] for x in progress]==["starting","completed"]*3
    assert len({root for root,_ in seen})==3
    assert all(abs(x["metrics"]["mse"])<1e-20 for x in out["runs"])
    assert all(x["metrics"]["train_rows"]==9 and x["metrics"]["test_rows"]==3 for x in out["runs"])
    assert len({x["metrics"]["seed"] for x in out["runs"]})==3
    with pytest.raises(PermissionError):run(plan)


@pytest.mark.parametrize(("job_status","cleanup","batch_status","row_status"),
                         [("failed",True,"failed","failed"),
                          ("unavailable",None,"failed","unavailable"),
                          ("completed",False,"failed","failed"),
                          ("cancelled",True,"cancelled","cancelled")])
def test_failure_cancels_remaining_and_consumes_plan(tmp_path,monkeypatch,job_status,cleanup,batch_status,row_status):
    seen=[]
    def result(root,**kwargs):
        seen.append(root)
        return {"status":job_status,"cleanup_verified":cleanup}
    monkeypatch.setattr(B.E,"run_prepared",result)
    plan=prepare(tmp_path)
    out=run(plan)
    assert out["status"]==batch_status and out["completed_runs"]==0 and len(seen)==1
    assert [r["status"] for r in out["runs"]]==[row_status,"skipped","skipped"]
    with pytest.raises(PermissionError):run(plan)


def test_edit_after_first_result_stops_second(tmp_path,monkeypatch):
    plan=prepare(tmp_path)
    seen=[]
    fake=completed_runner(seen)
    def first_then_changed(root, **kwargs):
        result=fake(root,**kwargs)
        plan.source_path.write_bytes(CSV.replace(b"0,1",b"0,2"))
        return result
    monkeypatch.setattr(B.E,"run_prepared",first_then_changed)
    out=run(plan)
    assert out["status"]=="blocked" and out["completed_runs"]==1 and len(seen)==1
    assert out["runs"][2]["status"]=="skipped"


def test_stage_is_bound_and_container_has_only_tmpfs_inputs(tmp_path,monkeypatch):
    plan=prepare(tmp_path,seeds=(42,))
    captured={}
    def dispatch(root, **kwargs):
        captured.update(root=root,**kwargs)
        return {"status":"unavailable"}
    monkeypatch.setattr(B.E,"run_prepared",dispatch)
    run(plan)
    spec=J.validate_job_spec(json.loads((captured["root"]/"spec.json").read_text()))
    inputs=captured["_fixed_batch_inputs"]
    raw=Seal.wire_bundle(inputs)
    assert len(raw)<Seal.WIRE_CAP
    assert {k:base64.b64decode(v) for k,v in json.loads(raw).items()}==dict(inputs)
    argv=J.docker_argv(spec,_fixed_batch_wire=raw)
    assert "--network=none" in argv and "--read-only" in argv and "--pull=never" in argv
    assert "--user=65534:65534" in argv and "--pids-limit=64" in argv
    assert any(arg.startswith("--tmpfs=/inputs:") for arg in argv)
    assert not any(arg.startswith("--mount=") for arg in argv)
    assert argv[-2:]==[Seal.BOOTSTRAP,sha(raw)]
    assert B.E._fingerprint(spec,{name:sha(content) for name,content in inputs})==captured["approval_sha256"]
    bad=tuple((name, b"abc" if name=="experiment.py" else content) for name,content in inputs)
    with pytest.raises(PermissionError):Seal.wire_bundle(bad)
    altered=tuple((name, CSV+b"88,177,fixed\n" if name=="data/dataset.csv" else content) for name,content in inputs)
    monkeypatch.setattr(J,"runtime_diagnostic",lambda *a,**k:pytest.fail("Nonfrozen bytes must not reach Docker"))
    with pytest.raises(PermissionError,match="differ"):
        J.run_isolated(spec,approval_sha256=captured["approval_sha256"],_fixed_batch_inputs=altered)
    stopped=J.run_isolated(spec,approval_sha256=captured["approval_sha256"],_fixed_batch_inputs=inputs,
                          should_stop=lambda:True)
    assert stopped["status"]=="cancelled"


def test_pure_numeric_fixture_including_constant_feature():
    fit=loaded_recipe().fit
    rows=[(i,2*i+1) for i in range(24)]
    first=fit(rows,42,25)
    assert first==fit(rows,42,25)
    assert first["slope"]==pytest.approx(2) and first["intercept"]==pytest.approx(1)
    assert first["mse"]<1e-20 and first["mean_baseline_mse"]>0
    report=fit([(1,2)]*24,7,25)
    assert report["constant_train_feature"] is True and report["r2"] is None
