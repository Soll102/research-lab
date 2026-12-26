"""End-to-end offline tests for LLMRouter, stats_engine, ResearchFlowEngine, and WorkflowV1Widget."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.llm_router import (  # noqa: E402
    LLMRouter,
    ModelTier,
    RouterBudgetExceeded,
    RouterCancelled,
    RouterConfig,
    RouterStructuredOutputError,
)
from core.stats_engine import analyze_csv, analyze_observations  # noqa: E402
from core.workflow_engine import (  # noqa: E402
    NoveltyAssessment,
    ResearchFlowEngine,
)
from core.workflow_store import WorkflowStore  # noqa: E402
from core.workflow_v1 import BudgetSnapshot, StepId, StepStatus, new_workflow  # noqa: E402


# ---------------------------------------------------------------------------
# 1. LLMRouter tests (AI-Researcher patterns: 2-tier routing, repair, budget)
# ---------------------------------------------------------------------------

def test_llm_router_routes_tiers_and_repairs_json():
    seen_models: list[str] = []
    calls = {"n": 0}

    def fake_transport(model, messages, **kwargs):
        seen_models.append(model)
        calls["n"] += 1
        if calls["n"] == 1:
            # First attempt returns broken JSON to trigger 1-shot repair
            return {"content": "```json\n{\"novelty_score\": 99}\n```", "prompt_tokens": 50, "completion_tokens": 10}
        return {
            "content": "```json\n"
            + json.dumps({
                "novelty_score": 8.2,
                "feasibility_score": 7.5,
                "strengths": ["Clear metric"],
                "risks": ["Small sample"],
                "recommendation": "Proceed",
            })
            + "\n```",
            "prompt_tokens": 60,
            "completion_tokens": 40,
        }

    cfg = RouterConfig(cheap_model="cheap-m", strong_model="strong-m", max_repair_attempts=1)
    router = LLMRouter(cfg, transport=fake_transport)
    parsed, res = router.complete_structured(
        system="Eval",
        user="Idea",
        schema_cls=NoveltyAssessment,
        tier=ModelTier.CHEAP,
    )
    assert parsed.novelty_score == 8.2
    assert seen_models == ["cheap-m", "cheap-m"]
    assert router.budget.confirmed_http_attempts == 2
    assert router.budget.actual_tokens == 160
    assert res.usage_complete is True


def test_llm_router_enforces_budget_and_cancellation():
    def noop_transport(model, messages, **kwargs):
        return {"content": "ok", "total_tokens": 100}

    router = LLMRouter(
        RouterConfig(cheap_model="c", strong_model="s"),
        budget=BudgetSnapshot(max_requests=1, max_tokens=5000),
        transport=noop_transport,
    )
    router.complete_text(system="s", user="u", tier=ModelTier.STRONG)
    with pytest.raises(RouterBudgetExceeded):
        router.complete_text(system="s", user="u", tier=ModelTier.STRONG)

    cancelled_router = LLMRouter(transport=noop_transport, should_stop=lambda: True)
    with pytest.raises(RouterCancelled):
        cancelled_router.complete_text(system="s", user="u")


def test_llm_router_truncates_oversized_user_context():
    captured: list[str] = []

    def capture_transport(model, messages, **kwargs):
        captured.append(messages[1]["content"])
        return {"content": "ok", "total_tokens": 10}

    router = LLMRouter(RouterConfig(max_input_chars=2_000), transport=capture_transport)
    router.complete_text(system="sys", user="A" * 10_000)
    assert len(captured[0]) <= 2_000
    assert "truncated for context window" in captured[0]


def test_llm_router_raises_after_exhausting_repair():
    def bad_transport(model, messages, **kwargs):
        return {"content": "not json at all", "total_tokens": 10}

    router = LLMRouter(RouterConfig(max_repair_attempts=1), transport=bad_transport)
    with pytest.raises(RouterStructuredOutputError):
        router.complete_structured(system="s", user="u", schema_cls=NoveltyAssessment)


# ---------------------------------------------------------------------------
# 2. SciPy stats_engine tests (Step 09)
# ---------------------------------------------------------------------------

def test_stats_engine_two_groups_and_csv(tmp_path: Path):
    csv_file = tmp_path / "results.csv"
    rows = [
        {"method": "baseline", "accuracy": 70.1, "epochs": 1},
        {"method": "baseline", "accuracy": 71.0, "epochs": 2},
        {"method": "baseline", "accuracy": 69.8, "epochs": 3},
        {"method": "baseline", "accuracy": 70.5, "epochs": 4},
        {"method": "proposed", "accuracy": 85.2, "epochs": 1},
        {"method": "proposed", "accuracy": 86.1, "epochs": 2},
        {"method": "proposed", "accuracy": 84.9, "epochs": 3},
        {"method": "proposed", "accuracy": 85.8, "epochs": 4},
    ]
    with csv_file.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["method", "accuracy", "epochs"])
        writer.writeheader()
        writer.writerows(rows)

    report = analyze_csv(csv_file, metric_col="accuracy", group_col="method", x_col="epochs")
    assert report.total_rows == 8
    assert len(report.groups) == 2
    test_names = {t.test_name for t in report.tests}
    assert {"Welch t-test", "Mann-Whitney U", "Pearson r", "Spearman rho"} <= test_names
    welch = next(t for t in report.tests if t.test_name == "Welch t-test")
    assert welch.significant_at_0_05 is True
    assert welch.effect_size is not None and abs(welch.effect_size) > 5.0
    assert "| Group | n | Mean |" in report.tables_markdown


def test_stats_engine_three_groups_anova():
    rows = [
        {"arm": "A", "score": 10}, {"arm": "A", "score": 11}, {"arm": "A", "score": 12},
        {"arm": "B", "score": 20}, {"arm": "B", "score": 21}, {"arm": "B", "score": 19},
        {"arm": "C", "score": 30}, {"arm": "C", "score": 31}, {"arm": "C", "score": 29},
    ]
    report = analyze_observations(rows, metric_col="score", group_col="arm")
    names = {t.test_name for t in report.tests}
    assert {"One-way ANOVA", "Kruskal-Wallis H"} == names
    assert all(t.significant_at_0_05 for t in report.tests)


# ---------------------------------------------------------------------------
# 3. Full 13-step ResearchFlowEngine end-to-end test + SQLite WAL resume
# ---------------------------------------------------------------------------

def _make_full_mock_transport():
    calls: list[tuple[str, str]] = []
    review_count = {"n": 0}

    def transport(model, messages, **kwargs):
        sys_text = messages[0]["content"]
        user_text = messages[1]["content"]
        calls.append((model, sys_text[:40]))

        if "NoveltyAssessment" in sys_text:
            content = json.dumps({
                "novelty_score": 8.5,
                "feasibility_score": 8.0,
                "strengths": ["Clear protocol"],
                "risks": ["Dataset bias"],
                "recommendation": "Proceed to literature screening",
            })
        elif "LiteratureScreening" in sys_text:
            content = json.dumps({
                "queries_used": ["sparse attention long context"],
                "total_found": 2,
                "included_titles": ["Sparse Attention Benchmark 2025"],
                "excluded_reasons": {"Unrelated Survey": "Out of scope"},
                "synthesis_notes": "Sparse attention reduces memory quadratically.",
            })
        elif "ResearchGapReport" in sys_text:
            content = json.dumps({
                "gaps": ["Lack of latency-normalized accuracy comparison on CPU"],
                "primary_gap": "No controlled accuracy-vs-latency benchmark under fixed memory.",
                "justification": "Prior work reports accuracy without matched latency budgets.",
            })
        elif "HypothesisMethodPlan" in sys_text:
            content = json.dumps({
                "hypotheses": ["H1: Block-sparse attention improves accuracy at matched latency."],
                "methodology": "Controlled two-group benchmark with fixed seed and dataset.",
                "baselines": ["DenseAttention"],
                "expected_outcomes": "+10% accuracy at equal memory.",
            })
        elif "ExperimentDesign" in sys_text:
            content = json.dumps({
                "independent_vars": ["attention_type"],
                "dependent_vars": ["accuracy"],
                "control_vars": ["seed", "sequence_length"],
                "metrics": ["accuracy"],
                "statistical_plan": "Welch t-test and Mann-Whitney U with FDR correction.",
                "protocol_steps": ["Prepare dataset", "Run baseline", "Run proposed", "Analyze"],
            })
        elif "ReviewCritique" in sys_text:
            review_count["n"] += 1
            if review_count["n"] == 1:
                content = json.dumps({
                    "score": 6.8,
                    "approved": False,
                    "major_issues": ["Clarify sample size in Abstract"],
                    "minor_issues": [],
                    "actionable_fixes": ["Add n=8 per experiment to Abstract"],
                })
            else:
                content = json.dumps({
                    "score": 8.7,
                    "approved": True,
                    "major_issues": [],
                    "minor_issues": [],
                    "actionable_fixes": [],
                })
        elif "academic paper writer" in sys_text:
            section_line = user_text.splitlines()[0]
            content = f"Drafted content for: {section_line}. Verified metric accuracy reported."
        else:
            content = "# Revised Manuscript\n\nIncludes n=8 sample size and verified Welch t-test results."

        return {"content": content, "prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}

    return transport, calls


def test_full_13_step_workflow_end_to_end_with_gates_and_sqlite_resume(tmp_path: Path):
    db_path = tmp_path / "workflows.db"
    store = WorkflowStore(db_path)
    transport, calls = _make_full_mock_transport()

    def fake_search(query: str, limit: int):
        return [
            {
                "id": "p1",
                "title": "Sparse Attention Benchmark 2025",
                "authors": ["A. Nguyen", "B. Tran"],
                "year": 2025,
                "doi": "10.1000/sparse2025",
                "abstract": "Evaluates sparse attention.",
            },
            {
                "id": "p2",
                "title": "Unrelated Survey",
                "authors": ["C. Lee"],
                "year": 2024,
                "abstract": "Not relevant.",
            },
        ]

    router = LLMRouter(
        RouterConfig(cheap_model="cheap-model", strong_model="strong-model"),
        transport=transport,
    )
    engine = ResearchFlowEngine(
        router=router,
        store=store,
        run_dir=tmp_path / "run_001",
        search_fn=fake_search,
    )

    state = new_workflow(
        run_id="run_001",
        workspace_id="ws_1",
        title="Block-Sparse Attention Benchmark",
        max_revision_rounds=2,
    )
    state = engine.submit_idea(state, idea_text="Evaluate block-sparse attention under fixed latency.")

    # Phase 1: auto-advance S02 -> S06 and MUST pause at Gate #1 (S07)
    state = engine.run_until_pause(state)
    assert state.current_step == StepId.S07_USER_APPROVAL
    assert state.steps[StepId.S07_USER_APPROVAL].status == StepStatus.WAITING_APPROVAL
    # Verify two-tier routing happened (cheap for S02-S04, strong for S05-S06)
    models_used = [m for m, _ in calls]
    assert models_used[:3] == ["cheap-model", "cheap-model", "cheap-model"]
    assert models_used[3:5] == ["strong-model", "strong-model"]

    # Simulate app restart: reload from SQLite WAL
    reopened_store = WorkflowStore(db_path)
    reloaded = reopened_store.load_state("run_001")
    assert reloaded is not None
    assert reloaded.current_step == StepId.S07_USER_APPROVAL

    # Approve Gate #1 and import S08 results
    router2 = LLMRouter(
        RouterConfig(cheap_model="cheap-model", strong_model="strong-model"),
        budget=reloaded.budget,
        transport=transport,
    )
    engine2 = ResearchFlowEngine(
        router=router2,
        store=reopened_store,
        run_dir=tmp_path / "run_001",
        search_fn=fake_search,
    )
    state = engine2.approve_gate(reloaded, StepId.S07_USER_APPROVAL, approved=True, note="Plan approved")
    state = engine2.submit_results(
        state,
        rows=[
            {"method": "dense", "accuracy": 71.2},
            {"method": "dense", "accuracy": 70.8},
            {"method": "dense", "accuracy": 71.5},
            {"method": "dense", "accuracy": 71.0},
            {"method": "sparse", "accuracy": 84.5},
            {"method": "sparse", "accuracy": 85.1},
            {"method": "sparse", "accuracy": 84.8},
            {"method": "sparse", "accuracy": 85.0},
        ],
        metric_col="accuracy",
        group_col="method",
    )

    # Phase 2 & 3: auto-advance S09 (SciPy) -> S10 (6 reverse sections) -> S11 (review+revise) -> pause Gate #2 (S12)
    state = engine2.run_until_pause(state)
    assert state.current_step == StepId.S12_FINAL_APPROVAL
    assert state.steps[StepId.S09_STATISTICS].status == StepStatus.COMPLETED
    assert state.steps[StepId.S10_REPORT_WRITING].status == StepStatus.COMPLETED
    assert state.steps[StepId.S11_REVIEW_REVISION].status == StepStatus.COMPLETED
    assert state.revision_round == 1  # Round 1 revised, Round 2 approved -> stopped cleanly
    assert state.steps[StepId.S12_FINAL_APPROVAL].status == StepStatus.WAITING_APPROVAL

    # Approve Gate #2 and finish S13 Export
    state = engine2.approve_gate(state, StepId.S12_FINAL_APPROVAL, approved=True, note="Final sign-off")
    state = engine2.run_until_pause(state)
    assert state.is_finished() is True
    export_dir = tmp_path / "run_001" / "export"
    for fname in ("report.md", "references.bib", "manuscript.tex", "statistics.json", "workflow_receipt.json"):
        assert (export_dir / fname).exists()

    receipt = json.loads((export_dir / "workflow_receipt.json").read_text(encoding="utf-8"))
    assert len(receipt["plan_sha256"]) == 64
    assert len(receipt["manuscript_sha256"]) == 64


# ---------------------------------------------------------------------------
# 4. PySide6 WorkflowV1Widget offscreen UI smoke test
# ---------------------------------------------------------------------------

def test_workflow_v1_widget_offscreen_smoke(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.workflow_v1_ui import WorkflowV1Widget

    app = QApplication.instance() or QApplication([])
    store = WorkflowStore(tmp_path / "ui.db")
    transport, _ = _make_full_mock_transport()
    widget = WorkflowV1Widget(
        store=store,
        run_root=tmp_path / "runs",
        router_config=RouterConfig(cheap_model="c", strong_model="s"),
        transport=transport,
    )
    assert widget._step_list.count() == 13
    widget._idea_edit.setPlainText("Test idea from Qt UI")
    widget._on_save_idea()
    assert widget.state().steps[StepId.S01_IDEA].status == StepStatus.COMPLETED
    assert widget.state().current_step == StepId.S02_NOVELTY_FEASIBILITY
    widget.close()
    from PySide6.QtCore import QEvent
    widget.deleteLater()
    app.sendPostedEvents(widget, QEvent.DeferredDelete)
    assert app is not None
