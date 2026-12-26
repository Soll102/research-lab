"""Compact 13-step ResearchFlowEngine inspired by AI-Researcher + Research Lab v1.0 gates.

Architecture highlights:
- Drives Steps S01_IDEA -> S13_EXPORT using `workflow_v1` state transitions and persists
  after every step to `WorkflowStore` (SQLite WAL).
- Two-tier LLM routing via `LLMRouter`:
  * CHEAP tier: S02 (novelty/feasibility), S03 (PRISMA screening), S04 (gap), S11 (reviewer)
  * STRONG tier: S05 (hypothesis/method), S06 (experiment design), S10 (report), S11 (reviser)
- Reverse-order paper composition in S10 (adopted from AI-Researcher's `paper_agent/writing.py`):
  Methodology -> Related Work -> Experiments/Results -> Introduction -> Conclusion -> Abstract,
  then assembled in standard reading order.
- Deterministic SciPy statistics in S09 (`stats_engine.py`) so report numbers are verified.
- Strictly pauses at Gate #1 (S07) and Gate #2 (S12) until explicit human approval.
"""
from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .llm_router import LLMRouter, ModelTier
from .content_safety import check_content
from .workflow_store import WorkflowStore
from .workflow_v1 import (
    GATE_STEPS,
    PLAN_STEPS,
    STEP_METADATA,
    STEP_ORDER,
    StepId,
    StepStatus,
    WorkflowState,
    complete_step,
    compute_manuscript_hash,
    compute_plan_hash,
    decide_gate,
    fail_step,
    request_revision_round,
    start_step,
)


# ---------------------------------------------------------------------------
# Strict Pydantic v2 step output schemas
# ---------------------------------------------------------------------------

class NoveltyAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    novelty_score: float = Field(ge=0.0, le=10.0)
    feasibility_score: float = Field(ge=0.0, le=10.0)
    strengths: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    recommendation: str = Field(min_length=1)


class PaperCandidate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = ""
    title: str = Field(min_length=1)
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str = ""
    doi: str = ""
    url: str = ""
    abstract: str = ""


class LiteratureScreening(BaseModel):
    model_config = ConfigDict(extra="forbid")

    queries_used: list[str] = Field(default_factory=list)
    total_found: int = Field(ge=0)
    included_titles: list[str] = Field(default_factory=list)
    excluded_reasons: dict[str, str] = Field(default_factory=dict)
    synthesis_notes: str = ""


class ResearchGapReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gaps: list[str] = Field(min_length=1)
    primary_gap: str = Field(min_length=1)
    justification: str = Field(min_length=1)


class HypothesisMethodPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hypotheses: list[str] = Field(min_length=1)
    methodology: str = Field(min_length=1)
    baselines: list[str] = Field(default_factory=list)
    expected_outcomes: str = ""


class ExperimentDesign(BaseModel):
    model_config = ConfigDict(extra="forbid")

    independent_vars: list[str] = Field(default_factory=list)
    dependent_vars: list[str] = Field(default_factory=list)
    control_vars: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(min_length=1)
    statistical_plan: str = Field(min_length=1)
    protocol_steps: list[str] = Field(min_length=1)


class ReviewCritique(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: float = Field(ge=0.0, le=10.0)
    approved: bool = False
    major_issues: list[str] = Field(default_factory=list)
    minor_issues: list[str] = Field(default_factory=list)
    actionable_fixes: list[str] = Field(default_factory=list)


def screened_payload(screening, papers, queries):
    """Only retrieved records can enter the included set or bibliography."""
    key = lambda title: " ".join(title.casefold().split())
    included = {key(title) for title in screening.included_titles}
    excluded = {key(title): reason for title, reason in screening.excluded_reasons.items()}
    titles = [p["title"] for p in papers]
    kept = [title for title in titles if key(title) in included]
    reasons = {t: excluded.get(key(t), "Not selected") for t in titles if t not in kept}
    return dict(screening.model_dump(), papers=papers, queries_used=queries,
                total_found=len(papers), included_titles=kept, excluded_reasons=reasons)


def included_papers(lit):
    return [p for p in lit.get("papers", []) if p["title"] in lit.get("included_titles", [])]


SearchFn = Callable[[str, int], list[dict[str, Any]]]
ExperimentRunnerFn = Callable[[dict[str, Any]], dict[str, Any]]
ProgressFn = Callable[[StepId, str], None]


def _default_bibtex(papers: list[dict[str, Any]]) -> str:
    entries: list[str] = []
    for idx, p in enumerate(papers, start=1):
        title = str(p.get("title", f"Reference {idx}")).replace("{", "").replace("}", "")
        authors = p.get("authors") or ["Unknown"]
        if isinstance(authors, list):
            author_str = " and ".join(str(a) for a in authors[:5])
        else:
            author_str = str(authors)
        year = str(p.get("year") or p.get("published") or "2026")[:4]
        key = f"ref{idx}_{year}"
        doi_line = f"  doi = {{{p['doi']}}},\n" if p.get("doi") else ""
        entries.append(
            f"@article{{{key},\n"
            f"  title = {{{title}}},\n"
            f"  author = {{{author_str}}},\n"
            f"  year = {{{year}}},\n"
            f"{doi_line}"
            "}"
        )
    return "\n\n".join(entries)


def _default_latex(title: str, sections: dict[str, str], has_bib: bool) -> str:
    def _esc(text: str) -> str:
        return (
            text.replace("\\", "\\textbackslash{}")
            .replace("&", "\\&")
            .replace("%", "\\%")
            .replace("$", "\\$")
            .replace("#", "\\#")
            .replace("_", "\\_")
        )

    bib_block = "\\bibliographystyle{plainnat}\n\\bibliography{references}\n" if has_bib else ""
    return (
        "\\documentclass{article}\n"
        "\\usepackage[utf8]{inputenc}\n"
        "\\usepackage{amsmath,amssymb,booktabs,hyperref,natbib}\n"
        f"\\title{{{_esc(title)}}}\n"
        "\\date{\\today}\n"
        "\\begin{document}\n"
        "\\maketitle\n"
        "\\begin{abstract}\n"
        f"{_esc(sections.get('abstract', ''))}\n"
        "\\end{abstract}\n\n"
        "\\section{Introduction}\n"
        f"{_esc(sections.get('introduction', ''))}\n\n"
        "\\section{Related Work}\n"
        f"{_esc(sections.get('related_work', ''))}\n\n"
        "\\section{Methodology}\n"
        f"{_esc(sections.get('methodology', ''))}\n\n"
        "\\section{Experiments and Statistical Results}\n"
        f"{_esc(sections.get('experiments', ''))}\n\n"
        "\\section{Conclusion}\n"
        f"{_esc(sections.get('conclusion', ''))}\n\n"
        f"{bib_block}"
        "\\end{document}\n"
    )


class ResearchFlowEngine:
    """Executes the 13-step Research Lab v1.0 workflow cleanly and deterministically."""

    def __init__(
        self,
        *,
        router: LLMRouter,
        store: WorkflowStore | None = None,
        run_dir: str | Path | None = None,
        search_fn: SearchFn | None = None,
        experiment_runner: ExperimentRunnerFn | None = None,
        on_progress: ProgressFn | None = None,
    ) -> None:
        self.router = router
        self.store = store
        self.run_dir = Path(run_dir) if run_dir else None
        self._search_fn = search_fn
        self._experiment_runner = experiment_runner
        self._on_progress = on_progress or (lambda _step, _msg: None)
        self.active_state = None

    def _persist(self, state: WorkflowState, event_kind: str, step: StepId, summary: str = "") -> WorkflowState:
        state.budget = self.router.budget.model_copy(deep=True)
        if self.store is not None:
            self.store.save_state(state, event_kind=event_kind, event_detail=step.value)
        return state

    def _emit(self, step: StepId, msg: str) -> None:
        self._on_progress(step, msg)

    def submit_idea(
        self,
        state: WorkflowState,
        *,
        idea_text: str,
        domain: str = "",
        constraints: str = "",
    ) -> WorkflowState:
        """Complete S01_IDEA with the user's research idea."""
        clean = idea_text.strip()
        if not clean:
            raise ValueError("Research idea cannot be empty.")
        check_content([state.title, clean, domain, constraints])
        state = start_step(state, StepId.S01_IDEA)
        payload = {"idea": clean, "domain": domain.strip(), "constraints": constraints.strip(), "title": state.title}
        state = complete_step(state, StepId.S01_IDEA, payload=payload, summary=clean[:160])
        return self._persist(state, "step_completed", StepId.S01_IDEA, "Idea submitted")

    def edit_plan(self, state, step, payload):
        """Validate manual edits using generation schemas. Preserve search provenance."""
        record = state.steps[step]
        if step not in PLAN_STEPS[1:] or record.status not in (StepStatus.COMPLETED, StepStatus.STALE):
            raise ValueError("Select a completed plan step.")
        check_content(payload)
        schema = {
            StepId.S02_NOVELTY_FEASIBILITY: NoveltyAssessment,
            StepId.S03_LITERATURE: LiteratureScreening,
            StepId.S04_RESEARCH_GAP: ResearchGapReport,
            StepId.S05_HYPOTHESIS_METHOD: HypothesisMethodPlan,
            StepId.S06_EXPERIMENT_DESIGN: ExperimentDesign,
        }[step]
        validated = schema.model_validate(payload)
        data = validated.model_dump()
        if step == StepId.S03_LITERATURE:
            data = screened_payload(validated, record.payload["papers"], record.payload["queries_used"])
            if set(data["included_titles"]) != set(validated.included_titles):
                raise ValueError("Only retrieved titles may be included.")
        if record.status == StepStatus.COMPLETED and data == record.payload:
            return state
        updated = complete_step(state, step, payload=data, summary="Edited locally")
        return self._persist(updated, "step_edited", step)

    def submit_results(
        self,
        state: WorkflowState,
        *,
        rows: list[dict[str, Any]] | None = None,
        csv_path: str | Path | None = None,
        metric_col: str,
        group_col: str = "",
        x_col: str = "",
        notes: str = "",
    ) -> WorkflowState:
        """Complete S08_EXECUTION using imported CSV or structured tabular observations."""
        state = start_step(state, StepId.S08_EXECUTION)
        artifact = str(Path(csv_path)) if csv_path else ""
        payload: dict[str, Any] = {
            "mode": "csv_import" if csv_path else "inline_rows",
            "csv_path": artifact,
            "rows": rows or [],
            "metric_col": metric_col.strip(),
            "group_col": group_col.strip(),
            "x_col": x_col.strip(),
            "notes": notes.strip(),
        }
        count = len(rows) if rows is not None else -1
        summary = f"Collected results ({artifact or f'{count} rows'}) for metric '{metric_col}'."
        state = complete_step(state, StepId.S08_EXECUTION, payload=payload, artifact_path=artifact, summary=summary)
        return self._persist(state, "step_completed", StepId.S08_EXECUTION, summary)

    def approve_gate(
        self,
        state: WorkflowState,
        gate_step: StepId,
        *,
        approved: bool,
        note: str = "",
        scope_summary: str = "",
    ) -> WorkflowState:
        check_content([note, scope_summary])
        state = decide_gate(state, gate_step, approved=approved, note=note, scope_summary=scope_summary)
        return self._persist(state, "gate_decided", gate_step, "approved" if approved else "rejected")

    def run_step(self, state: WorkflowState, step_id: StepId) -> WorkflowState:
        """Execute a single automated step and persist state."""
        if step_id in GATE_STEPS:
            return state
        if step_id == StepId.S01_IDEA:
            if state.steps[StepId.S01_IDEA].status != StepStatus.COMPLETED:
                raise ValueError("Call submit_idea() first for S01_IDEA.")
            return state

        state = start_step(state, step_id)
        self.active_state = state
        self._persist(state, "step_started", step_id, STEP_METADATA[step_id].title_en)
        self._emit(step_id, f"Running {STEP_METADATA[step_id].title_en}...")

        try:
            handler = {
                StepId.S02_NOVELTY_FEASIBILITY: self._run_s02_novelty,
                StepId.S03_LITERATURE: self._run_s03_literature,
                StepId.S04_RESEARCH_GAP: self._run_s04_gap,
                StepId.S05_HYPOTHESIS_METHOD: self._run_s05_hypothesis,
                StepId.S06_EXPERIMENT_DESIGN: self._run_s06_design,
                StepId.S08_EXECUTION: self._run_s08_execution,
                StepId.S09_STATISTICS: self._run_s09_statistics,
                StepId.S10_REPORT_WRITING: self._run_s10_writing,
                StepId.S11_REVIEW_REVISION: self._run_s11_review,
                StepId.S13_EXPORT: self._run_s13_export,
            }[step_id]
            state = handler(state)
            return self._persist(state, "step_completed", step_id, state.steps[step_id].summary)
        except Exception as exc:
            # Do not persist provider exceptions, validation inputs or request headers.
            state = fail_step(state, step_id, type(exc).__name__)
            self._persist(state, "step_failed", step_id)
            raise

    def run_until_pause(self, state: WorkflowState) -> WorkflowState:
        """Advance automatically through pending/stale steps until a human gate or completion."""
        while not state.is_finished():
            step = state.current_step
            rec = state.steps[step]
            if step in GATE_STEPS:
                if rec.status != StepStatus.APPROVED:
                    return state
                idx = STEP_ORDER.index(step)
                if idx + 1 >= len(STEP_ORDER):
                    return state
                state.current_step = STEP_ORDER[idx + 1]
                continue
            if step == StepId.S08_EXECUTION and self._experiment_runner is None and rec.status != StepStatus.COMPLETED:
                # Wait for user to import CSV/observations via submit_results()
                return state
            state = self.run_step(state, step)
        return state

    # -----------------------------------------------------------------------
    # Individual step implementations
    # -----------------------------------------------------------------------

    def _run_s02_novelty(self, state: WorkflowState) -> WorkflowState:
        idea = state.steps[StepId.S01_IDEA].payload
        assessment, _ = self.router.complete_structured(
            system="You are a rigorous scientific novelty and feasibility evaluator.",
            user=f"Evaluate this research idea:\n{json.dumps(idea, ensure_ascii=False)}",
            schema_cls=NoveltyAssessment,
            tier=ModelTier.CHEAP,
        )
        summary = (
            f"Novelty {assessment.novelty_score:.1f}/10, "
            f"Feasibility {assessment.feasibility_score:.1f}/10 — {assessment.recommendation}"
        )
        return complete_step(state, StepId.S02_NOVELTY_FEASIBILITY, payload=assessment.model_dump(), summary=summary)

    def _run_s03_literature(self, state: WorkflowState) -> WorkflowState:
        idea_text = str(state.steps[StepId.S01_IDEA].payload.get("idea", state.title))
        papers: list[dict[str, Any]] = []
        if self._search_fn is not None:
            papers = list(self._search_fn(idea_text, 10))
        if not papers:
            raise ValueError("No candidate papers found. Refine the idea or retry the search.")
        screening, _ = self.router.complete_structured(
            system="You are a PRISMA systematic review screener. Screen candidate papers for relevance.",
            user=(
                f"Research idea: {idea_text}\n\n"
                f"Candidate papers ({len(papers)}):\n{json.dumps(papers[:15], ensure_ascii=False)}"
            ),
            schema_cls=LiteratureScreening,
            tier=ModelTier.CHEAP,
        )
        payload = screened_payload(screening, papers, list(getattr(self._search_fn, "queries", (idea_text,))))
        summary = f"Found {len(papers)} candidate(s), included {len(payload['included_titles'])} paper(s)."
        return complete_step(state, StepId.S03_LITERATURE, payload=payload, summary=summary)

    def _run_s04_gap(self, state: WorkflowState) -> WorkflowState:
        lit = state.steps[StepId.S03_LITERATURE].payload
        lit = dict(lit, papers=included_papers(lit))
        idea = state.steps[StepId.S01_IDEA].payload
        gap, _ = self.router.complete_structured(
            system="Identify concrete, verifiable research gaps grounded in the screened literature.",
            user=(
                f"Idea: {json.dumps(idea, ensure_ascii=False)}\n"
                f"Screened literature: {json.dumps(lit, ensure_ascii=False)}"
            ),
            schema_cls=ResearchGapReport,
            tier=ModelTier.CHEAP,
        )
        return complete_step(state, StepId.S04_RESEARCH_GAP, payload=gap.model_dump(), summary=gap.primary_gap[:180])

    def _run_s05_hypothesis(self, state: WorkflowState) -> WorkflowState:
        gap = state.steps[StepId.S04_RESEARCH_GAP].payload
        decision = state.approvals.get(StepId.S07_USER_APPROVAL)
        feedback = decision.reviewer_note if decision and decision.decision == "rejected" else ""
        novelty = state.steps[StepId.S02_NOVELTY_FEASIBILITY].payload
        plan, _ = self.router.complete_structured(
            system="Formulate testable scientific hypotheses and a reproducible methodology.",
            user=(
                f"Research gap: {json.dumps(gap, ensure_ascii=False)}\n"
                f"Feasibility context: {json.dumps(novelty, ensure_ascii=False)}\n"
                f"Plan revision request: {feedback}"
            ),
            schema_cls=HypothesisMethodPlan,
            tier=ModelTier.STRONG,
        )
        summary = f"{len(plan.hypotheses)} hypothesis(es); baselines: {', '.join(plan.baselines[:3]) or 'none'}."
        return complete_step(state, StepId.S05_HYPOTHESIS_METHOD, payload=plan.model_dump(), summary=summary)

    def _run_s06_design(self, state: WorkflowState) -> WorkflowState:
        hyp = state.steps[StepId.S05_HYPOTHESIS_METHOD].payload
        design, _ = self.router.complete_structured(
            system="Design a rigorous, frozen experimental protocol with variables, metrics, and statistical plan.",
            user=f"Hypothesis & method:\n{json.dumps(hyp, ensure_ascii=False)}",
            schema_cls=ExperimentDesign,
            tier=ModelTier.STRONG,
        )
        summary = f"Metrics: {', '.join(design.metrics[:4])}; {len(design.protocol_steps)} protocol steps."
        return complete_step(state, StepId.S06_EXPERIMENT_DESIGN, payload=design.model_dump(), summary=summary)

    def _run_s08_execution(self, state: WorkflowState) -> WorkflowState:
        if self._experiment_runner is None:
            raise ValueError("No experiment_runner configured. Import results via submit_results().")
        design = state.steps[StepId.S06_EXPERIMENT_DESIGN].payload
        result = self._experiment_runner(design)
        return complete_step(
            state,
            StepId.S08_EXECUTION,
            payload=result,
            artifact_path=str(result.get("csv_path", "")),
            summary=str(result.get("summary", "Experiment execution completed.")),
        )

    def _run_s09_statistics(self, state: WorkflowState) -> WorkflowState:
        from .stats_engine import StatisticsReport, analyze_csv, analyze_observations
        exec_data = state.steps[StepId.S08_EXECUTION].payload
        metric_col = str(exec_data.get("metric_col", "")).strip()
        group_col = str(exec_data.get("group_col", "")).strip()
        x_col = str(exec_data.get("x_col", "")).strip()
        if not metric_col:
            raise ValueError("S08_EXECUTION payload must specify 'metric_col'.")

        csv_path = str(exec_data.get("csv_path", "")).strip()
        rows = exec_data.get("rows")
        report: StatisticsReport
        if csv_path:
            report = analyze_csv(csv_path, metric_col=metric_col, group_col=group_col, x_col=x_col)
        elif isinstance(rows, list) and rows:
            report = analyze_observations(rows, metric_col=metric_col, group_col=group_col, x_col=x_col)
        else:
            raise ValueError("S08_EXECUTION payload has neither 'csv_path' nor non-empty 'rows'.")

        return complete_step(state, StepId.S09_STATISTICS, payload=report.model_dump(), summary=report.summary)

    def _run_s10_writing(self, state: WorkflowState) -> WorkflowState:
        """Compose manuscript in reverse dependency order (inspired by AI-Researcher)."""
        context = {
            "title": state.title,
            "idea": state.steps[StepId.S01_IDEA].payload,
            "literature": included_papers(state.steps[StepId.S03_LITERATURE].payload),
            "gap": state.steps[StepId.S04_RESEARCH_GAP].payload,
            "hypothesis_method": state.steps[StepId.S05_HYPOTHESIS_METHOD].payload,
            "design": state.steps[StepId.S06_EXPERIMENT_DESIGN].payload,
            "statistics": state.steps[StepId.S09_STATISTICS].payload,
        }
        tables_md = str(context["statistics"].get("tables_markdown", ""))

        # Reverse order: Methodology -> Related Work -> Experiments -> Intro -> Conclusion -> Abstract
        sections: dict[str, str] = {}
        order = [
            ("methodology", "Write the Methodology section grounded in the hypothesis, method, and frozen design."),
            ("related_work", "Write the Related Work section grounded ONLY in the screened literature and gap."),
            ("experiments", "Write the Experiments & Statistical Results section. Preserve all verified numbers verbatim."),
            ("introduction", "Write the Introduction motivating the problem, gap, and contributions."),
            ("conclusion", "Write the Conclusion & Limitations section consistent with the statistical evidence."),
            ("abstract", "Write a concise 150-220 word Abstract summarizing problem, method, and verified results."),
        ]
        for key, instruction in order:
            self._emit(StepId.S10_REPORT_WRITING, f"Composing section: {key}")
            prompt = (
                f"{instruction}\n\n"
                f"Context JSON:\n{json.dumps(context, ensure_ascii=False)}\n\n"
                f"Verified Statistical Tables:\n{tables_md}\n\n"
                f"Already drafted sections:\n{json.dumps(sections, ensure_ascii=False)}"
            )
            res = self.router.complete_text(
                system="You are an academic paper writer. Never invent numbers or citations not in the context.",
                user=prompt,
                tier=ModelTier.STRONG,
            )
            sections[key] = res.content.strip()

        markdown = (
            f"# {state.title}\n\n"
            f"## Abstract\n\n{sections['abstract']}\n\n"
            f"## 1. Introduction\n\n{sections['introduction']}\n\n"
            f"## 2. Related Work\n\n{sections['related_work']}\n\n"
            f"## 3. Methodology\n\n{sections['methodology']}\n\n"
            f"## 4. Experiments and Statistical Results\n\n{sections['experiments']}\n\n"
            f"{tables_md}\n\n"
            f"## 5. Conclusion\n\n{sections['conclusion']}\n"
        )
        artifact_path = ""
        if self.run_dir is not None:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            draft_file = self.run_dir / "10_report_draft.md"
            draft_file.write_text(markdown, encoding="utf-8")
            artifact_path = str(draft_file)

        payload = {"sections": sections, "markdown": markdown, "word_count": len(markdown.split())}
        return complete_step(
            state,
            StepId.S10_REPORT_WRITING,
            payload=payload,
            artifact_path=artifact_path,
            summary=f"Drafted {payload['word_count']} words across 6 sections.",
        )

    def _run_s11_review(self, state: WorkflowState) -> WorkflowState:
        """Bounded reviewer <-> reviser loop (inspired by AI-Researcher judge/refine loop)."""
        draft_payload = state.steps[StepId.S10_REPORT_WRITING].payload
        current_md = str(draft_payload.get("markdown", ""))
        stats_md = str(state.steps[StepId.S09_STATISTICS].payload.get("tables_markdown", ""))
        reviews: list[dict[str, Any]] = []

        decision = state.approvals.get(StepId.S12_FINAL_APPROVAL)
        if decision and decision.decision == "rejected":
            prior = state.steps[StepId.S11_REVIEW_REVISION].payload
            state = request_revision_round(state, note="User requested revision")
            revised = self.router.complete_text(
                system="Revise the draft as requested while preserving verified numbers and citations.",
                user=f"Request: {decision.reviewer_note}\nVerified tables: {stats_md}\nDraft: {prior['markdown']}",
                tier=ModelTier.STRONG,
            )
            current_md = revised.content.strip()
            reviews.extend(prior["reviews"])

        for _ in range(state.max_revision_rounds):
            critique, _ = self.router.complete_structured(
                system="You are a strict peer reviewer. Check statistical consistency, logic, and clarity.",
                user=f"Verified tables:\n{stats_md}\n\nManuscript:\n{current_md}",
                schema_cls=ReviewCritique,
                tier=ModelTier.CHEAP,
            )
            reviews.append(critique.model_dump())
            if (critique.approved or critique.score >= 8.0 or not critique.actionable_fixes
                    or state.revision_round >= state.max_revision_rounds):
                break

            state = request_revision_round(state, note=f"Auto revision after score {critique.score:.1f}")
            state = start_step(state, StepId.S11_REVIEW_REVISION)
            revised = self.router.complete_text(
                system="Revise the manuscript to address every reviewer issue without altering verified statistics.",
                user=(
                    f"Reviewer feedback:\n{json.dumps(critique.model_dump(), ensure_ascii=False)}\n\n"
                    f"Verified tables:\n{stats_md}\n\n"
                    f"Current manuscript:\n{current_md}"
                ),
                tier=ModelTier.STRONG,
            )
            if revised.content.strip():
                current_md = revised.content.strip()

        artifact_path = ""
        if self.run_dir is not None:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            rev_file = self.run_dir / "11_report_revised.md"
            rev_file.write_text(current_md, encoding="utf-8")
            artifact_path = str(rev_file)

        last_score = reviews[-1]["score"] if reviews else 0.0
        payload = {
            "markdown": current_md,
            "reviews": reviews,
            "final_score": last_score,
            "rounds_completed": state.revision_round,
            "word_count": len(current_md.split()),
        }
        return complete_step(
            state,
            StepId.S11_REVIEW_REVISION,
            payload=payload,
            artifact_path=artifact_path,
            summary=f"Peer review score {last_score:.1f}/10 after {state.revision_round} revision round(s).",
        )

    def _run_s13_export(self, state: WorkflowState) -> WorkflowState:
        out_dir = (self.run_dir / "export") if self.run_dir is not None else Path.cwd() / "export"
        out_dir.mkdir(parents=True, exist_ok=True)

        manuscript_md = str(
            state.steps[StepId.S11_REVIEW_REVISION].payload.get("markdown")
            or state.steps[StepId.S10_REPORT_WRITING].payload.get("markdown", "")
        )
        sections = state.steps[StepId.S10_REPORT_WRITING].payload.get("sections", {})
        papers = included_papers(state.steps[StepId.S03_LITERATURE].payload)
        stats_payload = state.steps[StepId.S09_STATISTICS].payload

        md_path = out_dir / "report.md"
        md_path.write_text(manuscript_md, encoding="utf-8")

        bib_text = _default_bibtex(papers if isinstance(papers, list) else [])
        bib_path = out_dir / "references.bib"
        bib_path.write_text(bib_text, encoding="utf-8")

        tex_path = out_dir / "manuscript.tex"
        tex_path.write_text(_default_latex(state.title, sections, bool(bib_text.strip())), encoding="utf-8")

        stats_path = out_dir / "statistics.json"
        stats_path.write_text(json.dumps(stats_payload, indent=2, ensure_ascii=False), encoding="utf-8")

        export_sha = hashlib.sha256(manuscript_md.encode("utf-8")).hexdigest()
        receipt = {
            "run_id": state.run_id,
            "workspace_id": state.workspace_id,
            "title": state.title,
            "plan_sha256": compute_plan_hash(state),
            "manuscript_sha256": compute_manuscript_hash(state),
            "export_sha256": export_sha,
            "files": [md_path.name, bib_path.name, tex_path.name, stats_path.name],
            "budget": self.router.budget.model_dump(),
        }
        receipt_path = out_dir / "workflow_receipt.json"
        receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False), encoding="utf-8")

        return complete_step(
            state,
            StepId.S13_EXPORT,
            payload=receipt,
            artifact_path=str(out_dir),
            summary=f"Exported 5 files to {out_dir}",
        )
