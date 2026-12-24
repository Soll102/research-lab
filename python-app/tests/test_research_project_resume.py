import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_existing_results_pipeline import approved_crew


def test_legacy_checkpoint_has_no_inferred_imported_approval(tmp_path):
    from core.research_project import validate_project_resume
    assert validate_project_resume(tmp_path,{'schema':1,'options':{},'state':{}}) is None


@pytest.mark.parametrize('target', ['research/materials/measurements.jsonl','research/registry.json',
                                  'research/approval.json','research_approval.json','revoke','state'])
def test_changed_research_state_fails_resume_without_writes(tmp_path,target):
    from core import crew_state as CS,research_sharing as S
    crew=approved_crew(tmp_path); CS.checkpoint(crew,{},phase='layers')
    if target=='revoke':
        path=tmp_path/'research_sharing.json'; store=json.loads(path.read_text())
        path.write_text(json.dumps(S.revoke(store,store['grants'][0]['id'],revoked_at='2026-11-21T01:00:00Z')))
    elif target=='state':
        path=crew.dir/'context/checkpoint.json'; record=json.loads(path.read_text(encoding='utf8'))
        record['state']['analysis']='changed unbound analysis'; path.write_text(json.dumps(record),encoding='utf8')
    else:
        path=(tmp_path if target=='research_approval.json' else crew.dir)/target
        path.write_text('{}',encoding='utf8')
    before={p.relative_to(tmp_path).as_posix():p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    with pytest.raises((ValueError,PermissionError)): CS.resume(crew.dir,'offline')
    assert before=={p.relative_to(tmp_path).as_posix():p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


def test_imported_resume_never_restores_execution_permission(tmp_path):
    from core import crew_state as CS,crew_graph as G
    crew=approved_crew(tmp_path); G.node_imported_analysis(crew,{})
    CS.checkpoint(crew,{},phase='layers')
    resumed=CS.resume(crew.dir,'offline',allow_run=True)
    assert not resumed.allow_run and not resumed.run_experiments and not resumed.results['ran']
    assert resumed.has_approved_results and resumed.results_registry==crew.results_registry


@pytest.mark.parametrize("legacy", [False, True])
def test_resume_restores_only_checkpointed_derivations_after_interruption(tmp_path, legacy):
    from core import crew_research as CR, crew_state as CS
    crew = approved_crew(tmp_path)
    CR.register(crew, "saved discussion", "revision:request")
    CS.checkpoint(crew, {}, phase="revise", revision_pending="writer")
    path = crew.dir / "context/checkpoint.json"
    record = CS.read_json(crew.dir, "context/checkpoint.json")
    binding = record["research_project"]["artifacts"]["generated_sharing"]
    if legacy:
        binding["path"] = "research/generated_sharing.json"
        path.write_text(json.dumps(record), encoding="utf8")
    saved = crew.research_grants
    for index in range(6):
        CR.register(crew, f"unsaved response {index}", f"response-{index}")
    crew.calls = 7
    CS.save_usage(crew)
    resumed = CS.resume(crew.dir, "offline")
    assert resumed.calls == 7
    assert resumed.research_grants == saved
    assert resumed._progress["revision_pending"] == "writer"
    # Checkpointing before the next model call must not adopt later grants.
    CS.checkpoint(resumed, {}, phase="revise")
    assert CS.resume(crew.dir, "offline").research_grants == saved


@pytest.mark.parametrize("legacy", [False, True])
def test_altered_checkpointed_derivation_or_revoked_parent_still_blocks_resume(tmp_path, legacy):
    from core import crew_research as CR, crew_state as CS, research_sharing as S
    crew = approved_crew(tmp_path)
    CR.register(crew, "saved response")
    CS.checkpoint(crew, {}, phase="layers")
    record = CS.read_json(crew.dir, "context/checkpoint.json")
    binding = record["research_project"]["artifacts"]["generated_sharing"]
    if legacy:
        binding["path"] = "research/generated_sharing.json"
        (crew.dir / "context/checkpoint.json").write_text(json.dumps(record), encoding="utf8")
    CR.register(crew, "late response")
    bound = crew.dir / binding["path"]
    original = bound.read_bytes()
    modified = json.loads(original)
    modified["grants"][0]["recipient"] = "changed"
    bound.write_bytes(json.dumps(modified, ensure_ascii=False, indent=2).encode())
    with pytest.raises(ValueError, match="Changed research snapshot"):
        CS.resume(crew.dir, "offline")
    bound.write_bytes(original)
    root = tmp_path / "research_sharing.json"
    grants = json.loads(root.read_bytes())
    revoked = S.revoke(grants, grants["grants"][0]["id"], revoked_at="2026-11-21T01:00:00Z")
    root.write_text(json.dumps(revoked), encoding="utf8")
    with pytest.raises(PermissionError):
        CS.resume(crew.dir, "offline")
