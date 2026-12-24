"""PRIV-01: versioned CAS sharing store and pre-send payload preview."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research_fixtures import project_fixture
from test_existing_results_pipeline import offline_transport  # noqa: F401


def _setup(base: Path, *, canary_a="GRANTED_CANARY_111", canary_b="SECRET_CANARY_222"):
    from core import crew_research as CR, research_project as P, research_results as R
    from core import research_sharing as S, sharing_store as SS, workspace as WS
    project = project_fixture(base)
    (base / "idea.md").write_text(canary_a, encoding="utf8")
    (base / "second.md").write_text(canary_b, encoding="utf8")
    project["materials"].append({"id": "second", "role": "reference", "path": "second.md"})
    WS.atomic_write(base / "research_project.json", P.canonical(project))
    project = P.load_project(base, "research_project.json")
    inventory, registry = CR.prepare_bundle(project, base, base / "preview")
    approval = R.approve_registry(registry, ["latency-1"], reviewer="Researcher",
                                  approved_at="2026-11-21T00:00:00Z",
                                  inventory_sha256=inventory["sha256"])
    WS.atomic_write(base / "research_approval.json", P.canonical(approval))
    store, stamp = SS.read_store(base)
    idea_sha = next(m["sha256"] for m in inventory["materials"] if m["id"] == "idea")
    def mutate(current):
        current = S.grant(current, S.artifact("project", "project", project), "provider", "openrouter",
                          reviewer="Researcher", granted_at="2026-11-21T00:00:00Z")
        current = S.grant(current, {"id": "idea", "kind": "raw", "sha256": idea_sha}, "provider", "openrouter",
                          reviewer="Researcher", granted_at="2026-11-21T00:00:00Z")
        for row in R.selected_rows(registry, approval["selected_ids"]):
            current = S.grant(current, S.artifact("observation", row["id"], row), "provider", "openrouter",
                              reviewer="Researcher", granted_at="2026-11-21T00:00:00Z")
        for i, ctx in enumerate(approval["trial_context"]):
            current = S.grant(current, S.artifact("trial_context", f"trial-{i+1}", ctx),
                              "provider", "openrouter", reviewer="Researcher",
                              granted_at="2026-11-21T00:00:00Z")
        return current
    store, stamp = SS.update_store(base, mutate, expected=stamp)
    return project, inventory, registry, approval, store, stamp


def _crew(base: Path, *, recipient="openrouter"):
    from core.crew import Crew
    crew = Crew("Compare latency observations", "offline", workspace_base=base,
                out_dir=base / "run", project_file="research_project.json",
                research_mode="paper_from_existing_results",
                run_experiments=False, allow_run=False, task_kind="research",
                long_run=True)
    crew.provider_recipient = recipient
    crew._prepare_research_project()
    return crew


def test_sharing_store_is_versioned_and_cas_serialize_two_panels(tmp_path):
    from core import research_sharing as S, sharing_store as SS
    base = tmp_path
    store, stamp = SS.read_store(base)
    assert stamp == (0, None) and SS.store_stamp(base) == (0, None)
    a = S.artifact("project", "project", {"id": 1})
    b = S.artifact("material", "m", {"id": 2})
    first, first_stamp = SS.update_store(
        base, lambda s: S.grant(s, a, "provider", "openrouter", reviewer="A",
                                granted_at="2026-11-21T00:00:00Z"), expected=stamp)
    assert first["rev"] == 1 and first_stamp[0] == 1
    with pytest.raises(SS.SharingConflict):
        SS.update_store(base, lambda s: S.grant(s, b, "provider", "openrouter", reviewer="B",
                                                granted_at="2026-11-21T00:00:00Z"), expected=stamp)
    second, second_stamp = SS.update_store(
        base, lambda s: S.grant(s, b, "provider", "openrouter", reviewer="B",
                                granted_at="2026-11-21T00:00:00Z"), expected=first_stamp)
    assert second["rev"] == 2 and len(second["grants"]) == 2
    assert SS.require_stamp(base, second_stamp) == second
    with pytest.raises(SS.SharingConflict):
        SS.require_stamp(base, first_stamp)
    # Legacy file without rev parses and upgrades cleanly.
    legacy = {"schema": 1, "grants": [second["grants"][0]], "revocations": []}
    (base / "research_sharing.json").write_text(json.dumps(legacy), encoding="utf8")
    legacy_stamp = SS.store_stamp(base)
    assert legacy_stamp[0] == 0 and legacy_stamp[1] is not None
    upgraded, stamp = SS.update_store(base, lambda s: s, expected=legacy_stamp)
    assert upgraded["rev"] == 1


def test_preview_matches_exact_sender_payload_and_omits_unshared_canary(tmp_path, offline_transport):
    from core import research_project as P, send_preview as SP
    project, inventory, registry, approval, _store, stamp = _setup(tmp_path)
    summary = SP.build_send_preview(
        project=project, inventory=inventory, registry=registry, approval=approval,
        base=tmp_path, recipient="openrouter", call_cap=40, external_search=False,
        storage="runs/", task_kind="research", sharing_stamp=stamp)
    text = SP.describe_preview(summary)
    assert summary["recipient"] == "openrouter"
    assert summary["scope"] == "provider"
    assert summary["call_cap"] == 40
    assert len(summary["selected_files"]) == 1
    assert "GRANTED_CANARY_111" not in text and "GRANTED_CANARY_111" not in json.dumps(summary)
    assert "SECRET_CANARY_222" not in text and "SECRET_CANARY_222" not in json.dumps(summary)
    assert "Payload fingerprint" in text and "Request cap: 40" in text

    crew = _crew(tmp_path)
    crew.expected_payload_sha256 = summary["payload_sha256"]
    crew.role_models["writer"] = ["nvidia/nemotron-3.5-super-vl:free"]
    crew.ask("writer", "test", [{"role": "user", "content": "Write analysis"}])
    assert offline_transport.call_count == 1
    sent = json.dumps(offline_transport.call_args.kwargs["json"])
    assert "GRANTED_CANARY_111" in sent
    assert "SECRET_CANARY_222" not in sent
    assert P.sha(crew.provider_view) == summary["payload_sha256"]


def test_changed_file_revocation_or_recipient_blocks_the_next_send(tmp_path, offline_transport):
    from core import research_sharing as S, send_preview as SP, sharing_store as SS
    project, inventory, registry, approval, _store, stamp = _setup(tmp_path)
    summary = SP.build_send_preview(project=project, inventory=inventory, registry=registry,
                                    approval=approval, base=tmp_path, recipient="openrouter",
                                    sharing_stamp=stamp)
    crew = _crew(tmp_path)
    crew.role_models["writer"] = ["nvidia/nemotron-3.5-super-vl:free"]
    crew.expected_payload_sha256 = summary["payload_sha256"]
    crew.ask("writer", "test", [{"role": "user", "content": "Write analysis"}])
    assert offline_transport.call_count == 1

    # Adding a grant to a second file between two sends changes the payload preview.
    second_sha = next(m["sha256"] for m in inventory["materials"] if m["id"] == "second")
    store, stamp = SS.read_store(tmp_path)
    SS.update_store(tmp_path, lambda s: S.grant(
        s, {"id": "second", "kind": "raw", "sha256": second_sha}, "provider", "openrouter",
        reviewer="Researcher", granted_at="2026-11-21T00:30:00Z"), expected=stamp)
    with pytest.raises(PermissionError, match="reviewed preview"):
        crew.ask("writer", "test", [{"role": "user", "content": "Write analysis"}])
    assert offline_transport.call_count == 1

    # Revocation between two sends blocks the next dispatch.
    store, stamp = SS.read_store(tmp_path)
    SS.update_store(tmp_path, lambda s: S.revoke(
        s, s["grants"][0]["id"], revoked_at="2026-11-21T01:00:00Z"), expected=stamp)
    with pytest.raises(PermissionError):
        crew.ask("writer", "test", [{"role": "user", "content": "Write analysis"}])
    assert offline_transport.call_count == 1


def test_preview_stamp_rejects_a_stale_panel_and_preserves_new_grants(tmp_path):
    from core import research_project as P, research_sharing as S, send_preview as SP, sharing_store as SS
    project, inventory, registry, approval, store, stamp = _setup(tmp_path)
    summary = SP.build_send_preview(project=project, inventory=inventory, registry=registry,
                                    approval=approval, base=tmp_path, recipient="openrouter",
                                    sharing_stamp=stamp)
    second = S.artifact("material", "second", {"id": 2})
    SS.update_store(tmp_path, lambda s: S.grant(s, second, "provider", "openrouter",
                                                reviewer="B", granted_at="2026-11-21T00:00:00Z"),
                    expected=stamp)
    with pytest.raises(SS.SharingConflict):
        SP.build_send_preview(project=project, inventory=inventory, registry=registry,
                              approval=approval, base=tmp_path, recipient="openrouter",
                              sharing_stamp=tuple(summary["sharing_stamp"]))
    saved, _ = SS.read_store(tmp_path)
    assert len(saved["grants"]) == len(store["grants"]) + 1
    assert saved["grants"][-1]["artifact"]["id"] == "second"


def test_send_preview_requires_exact_provider_scope_and_recipient(tmp_path):
    from core import send_preview as SP
    project, inventory, registry, approval, _store, stamp = _setup(tmp_path)
    with pytest.raises(PermissionError):
        SP.build_send_preview(project=project, inventory=inventory, registry=registry,
                              approval=approval, base=tmp_path, recipient="other-provider",
                              sharing_stamp=stamp)
    with pytest.raises(ValueError):
        SP.build_send_preview(project=project, inventory=inventory, registry=registry,
                              approval=approval, base=tmp_path, recipient="openrouter",
                              sharing_stamp=(999, None))
