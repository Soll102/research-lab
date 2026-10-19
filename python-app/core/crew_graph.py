"""Run the crew following the DAG diagram: Manager → 3 parallel branches → Evidence → Synthesizer
→ Critic + Idea → Writer → Reviewer (Accept / Revise ≤ 2 rounds).

Principles carried over from the linear version (measured in practice, do not redo):

1. Every LLM call goes through `Crew.ask()` — that is, through `budget.wait_slot`
   (18 requests/minute, blocked at 1000 requests/UTC day), model fallback on 429,
   automatic retry when truncated, cooldown for broken models. No node may call
   OpenRouter on its own.
2. Nodes that are data-independent run truly in parallel (small thread pool). `Budget`'s write
   lock is thread-safe; `Crew` state is locked with `crew._lock`;
   each node returns a result dict, and the runner merges it into `ctx` when done — no shared
   writes into `ctx` midway.
3. Every machine-readable output (roadmap, evidence, verdict) is JSON with a **safe default when
   parsing fails**: broken roadmap → default roadmap; broken evidence → treated
   as unverified (does not block the run); broken reviewer → Accept with a
   warning (never let a single failed JSON sentence break the whole run).
4. The Revise round is hard-capped at 2: with free models, revise may never
   converge; each round costs 2 requests without adding quality.
5. `harden_report` (deterministic, 0 requests) still runs last — the Evidence Agent is
   smarter, but it too is an LLM, so it hallucinates too; the code that replaces the Results
   and References sections is the final safety net.

Layer order (deps):
  L0 manager
  L1 literature + data + experiment (needs only the roadmap) — PARALLEL
  L2 evidence (needs literature; also reads roadmap/data/code/results)
  L3 synthesizer (needs roadmap + literature + data + evidence)
  L4 critic + idea (needs synthesizer) — PARALLEL
  L5 writer (needs everything)
  L6 reviewer → revise round (writer + reviewer, max 2)
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from . import budget as B
from . import crew as C
from . import crew_tools as T
from . import crew_gap as GAP
from . import crew_verifier as VERIFIER
from . import crew_ensemble as ENS
from . import crew_inventory as INV
from . import crew_reasoning as REAS
from . import crew_search as SR
from . import crew_rerank as RR
from . import crew_analysis as AN

MAX_REVISE = 2          # max report revise rounds — free models struggle to converge on revise
REVIEWER_PASS_SCORE = 70  # reviewer score below this threshold is only advisory for revise (reference)

# List of artifacts shown on the Crew page, in the exact reading order of a report.
GRAPH_ARTIFACTS: list[tuple[str, str]] = [
    ("Research Roadmap", "roadmap.json"),
    ("Chat Context", "00_chat_context.md"),
    ("Literature Review", "02_literature.md"),
    ("Topic Clusters", "01e_clusters.json"),
    ("Claim Cross-Check", "01g_validation.json"),
    ("Taxonomy and Deep Reads", "02c_taxonomy.md"),
    ("Gap Analysis", "01d_gap_analysis.md"),
    ("Real-World Data", "02b_data.md"),
    ("Experiment Resources", "03c_resources.json"),
    ("Experiment Plan (critic-approved)", "03_proposal.md"),
    ("Experiment Code", "04_experiment.py"),
    ("Run Results", "05_results.json"),
    ("Analysis", "06_analysis.md"),
    ("Evidence Verification", "evidence.json"),
    ("Citation Verification", "evidence_verify.md"),
    ("Structured Reasoning", "synthesis_reasoning.json"),
    ("Knowledge Synthesis", "synthesis.md"),
    ("Critic", "07_review.md"),
    ("Ideas and Hypotheses", "ideas.md"),
    ("REPORT", "08_report.md"),
    ("Peer review", "peer_review.json"),
]

# forecast/survey do not run code → hide the 3 experiment artifacts to reduce clutter.
_FORECAST_HIDDEN = {"04_experiment.py", "05_results.json", "06_analysis.md"}
_NO_CODE_KINDS = ("forecast", "survey")
# pure overview survey: drop the data node entirely (irrelevant news/trending items only
# skew synthesizer/idea — seen in a live attention run: ideas all about
# coding-agent tools). forecast keeps data (forecasting needs fresh news).
_NO_DATA_KINDS = ("survey",)
_SURVEY_HIDDEN = _FORECAST_HIDDEN | {"02b_data.md"}


def artifacts_for_kind(kind: str) -> list[tuple[str, str]]:
    if kind in _NO_DATA_KINDS:
        return [(t, n) for t, n in GRAPH_ARTIFACTS if n not in _SURVEY_HIDDEN]
    if kind in _NO_CODE_KINDS:
        return [(t, n) for t, n in GRAPH_ARTIFACTS if n not in _FORECAST_HIDDEN]
    return list(GRAPH_ARTIFACTS)


def nodes_for_kind(kind: str, allow_code: bool = True) -> list["Node"]:
    """Nodes per task type. forecast/survey drop the experiment branch (no code,
    saves ~3 requests); survey additionally drops the data node (saves 1 request, avoids
    noise); research/paper keep the full 11-node DAG.

    `allow_code=False` (user turns off "Real Experiments" on the Labs page) drops
    the experiment node for EVERY type — a pure document-analysis paper needs no
    sandbox. Defaults to True so tests and existing callers keep their behavior."""
    if kind not in _NO_CODE_KINDS and allow_code:
        return list(NODES)
    no_data = kind in _NO_DATA_KINDS
    out: list[Node] = []
    for n in NODES:
        if n.name == "experiment":
            continue
        if no_data and n.name == "data":
            continue
        if n.name in ("evidence", "synthesizer"):
            deps = [d for d in n.deps
                    if d != "experiment" and not (no_data and d == "data")]
            n = Node(n.name, n.stage, n.title, deps, n.fn)
        out.append(n)
    return out

# ============================ default roadmap ============================

DEFAULT_ROADMAP = {
    "title": "",
    "subquestions": [],
    "literature_focus": "",
    "data_needs": [],
    "experiment_spec": {
        "hypothesis": "",
        "method": "",
        "metric": "",
        "baseline": "",
        "data": "",
        "success": "",
    },
    "constraints": ["CPU only", "no external data downloads", "no GPU needed"],
}


def default_roadmap(question: str) -> dict:
    r = json.loads(json.dumps(DEFAULT_ROADMAP))
    r["title"] = (question or "")[: 160]
    r["subquestions"] = [(question or "")[: 200]]
    return r


def spec_text(roadmap: dict) -> str:
    """Experiment spec as plain text for other nodes to read (code, critic, writer)."""
    sp = (roadmap or {}).get("experiment_spec") or {}
    lines = [f"Title: {(roadmap or {}).get('title', '')}"]
    for k in ("hypothesis", "method", "metric", "baseline", "data", "success"):
        v = str(sp.get(k) or "").strip()
        if v:
            lines.append(f"- {k}: {v[:600]}")
    sq = (roadmap or {}).get("subquestions") or []
    if sq:
        lines.append("Subquestion: " + " | ".join(str(x)[: 200] for x in sq[: 5]))
    return "\n".join(lines)


# ============================ nodes ============================

def _lessons_block(k: int = 5) -> str:
    """Lessons from previous runs, injected into manager/critic prompts."""
    try:
        from . import crew_lessons as LES
        return LES.prompt_block(k)
    except Exception:
        return ""


def node_manager(crew, ctx: dict) -> dict:
    """Research Manager: breaks the question down and builds a machine-readable roadmap."""
    crew._check_stop()
    raw = ""
    chat_ctx = (crew.chat_context or "").strip()
    user_content = f"Research question: {crew.question}"
    if chat_ctx:
        user_content += (
            "\n\n[CONTEXT FROM PREVIOUS CONVERSATION — only to understand what the user "
            "is interested in, NOT a citation source]:\n" + chat_ctx)
    kind = getattr(crew, "task_kind", "research")
    kind_line = {
        "paper": "Task type: SCIENTIFIC PAPER — the literature focus must be "
                 "broad enough to write a review; experiment_spec describes an experiment/case "
                 "study for the paper.\n",
        "forecast": "Task type: 5–10 YEAR FORECAST — the literature focus "
                    "is trends + current figures; data_needs prioritize the latest news/data "
                    "from the real world; experiment_spec describes LIGHT QUANTITATIVE "
                    "VERIFICATION (which public figures can be used — if there are none, "
                    "method should say 'not applicable, qualitative analysis'), NOT complex "
                    "code.\n",
        "survey": "Task type: RESEARCH SURVEY (no experiment, no code) "
                  "— the literature focus must be BROAD and STRUCTURED by topic to "
                  "write an overview; data_needs prioritize real-world news/context; "
                  "experiment_spec should record method 'not applicable — pure overview', "
                  "and must NOT require code or newly measured figures.\n",
    }.get(kind, "")
    sys_msg = (
        "You are a research manager. Read the research question and build a ROADMAP.\n"
        + kind_line +
        "Tasks: (1) split it into 2-4 subquestions that can be looked up independently, "
        "(2) state the focus for the literature review step, "
        "(3) list the real-world data that MUST BE COLLECTED (only what is obtainable from "
        "tech news, GitHub trending, or sklearn's built-in "
        "datasets — do NOT require anything that must be downloaded externally), "
        "(4) outline an experiment spec that can run on a CPU-only personal machine.\n"
        + _lessons_block(5) +
        "RETURN JSON MATCHING THE SCHEMA EXACTLY, with no text outside the JSON:\n"
        '{"title":"...","subquestions":["..."],"literature_focus":"...",'
        '"data_needs":["..."],"experiment_spec":{"hypothesis":"...",'
        '"method":"...","metric":"...","baseline":"...","data":"...",'
        '"success":"..."},"constraints":["CPU only",'
        '"no external data downloads"]}\n' + C.JSON_RULES)
    msgs = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user_content},
    ]
    try:
        # Self-consistency ensemble (Phase 2 - Idea 7): premium mode votes across 3
        # models for the roadmap — the foundation of the whole run, so it is worth +2 requests.
        from . import config as _cfg
        _mode = _cfg.CREW_BUDGET_MODES.get(
            getattr(crew, "budget_mode", "balanced"), {})
        if _mode.get("enable_ensemble"):
            try:
                raw, meta = ENS.ask_ensemble(
                    crew, "manager", "quan-ly", msgs,
                    want_tokens=2500, voters=3, vote_method="majority")
                crew._log("quan-ly", "Manager ensemble vote", ok=True,
                          note=f"voters={meta.get('voters')} winner={meta.get('winner')}"[: 200])
            except Exception as e:  # noqa: BLE001
                crew._log("quan-ly", "Ensemble failed → fallback to 1 model", ok=True,
                          note=str(e)[: 120])
                raw = crew.ask("manager", "quan-ly", msgs, want_tokens=2500)
        else:
            raw = crew.ask("manager", "quan-ly", msgs, want_tokens=2500)
        roadmap = C.extract_json(raw, {}) or {}
        if not isinstance(roadmap, dict) or not roadmap.get("experiment_spec"):
            raise ValueError("roadmap missing experiment_spec")
    except (ValueError, C.CrewError) as e:
        crew._log("quan-ly", "Default roadmap (manager parse failed)", ok=True,
                  note=str(e)[: 120])
        roadmap = default_roadmap(crew.question)
    # Save raw output to diagnose why parsing failed (seen in practice: model missing a key)
    crew._write("00b_manager_raw.md", raw)
    crew.proposal = spec_text(roadmap)   # so stage4/stage7/stage8 can read it as before
    crew._write("roadmap.json", json.dumps(roadmap, ensure_ascii=False, indent=2))
    return {"roadmap": roadmap}

def _restore_triage_pins(pref: list[dict], triaged: list[dict],
                         pin_ids: set[str]) -> list[dict]:
    """Seeds dropped by low triage scores are kept and pinned at the front so the judge sees
    them first. Seeds are the user's ideas — cheap triage must not drop them."""
    tri_ids = {str(p.get("id")) for p in (triaged or []) if isinstance(p, dict)}
    pins = set(pin_ids or ())
    return [p for p in (pref or []) if isinstance(p, dict)
            and str(p.get("id")) in pins and str(p.get("id")) not in tri_ids]


def node_literature(crew, ctx: dict) -> dict:
    """Literature Agent: searches papers + reviews them, guided by the roadmap.

    Eco (enable_smart_search=False): the old flow — stage1_papers + stage2.
    Balanced/Premium: the M1→M2→M3 pipeline (multi-strategy search, smart rerank,
    lightweight analysis). Signature and return values unchanged so the runner is unaffected.
    """
    from . import config

    mode_cfg = config.CREW_BUDGET_MODES.get(
        getattr(crew, "budget_mode", "balanced"), {})
    if not mode_cfg.get("enable_smart_search", False):
        crew.stage1_papers()
        focus = (((ctx.get("roadmap") or {}).get("literature_focus") or ""))
        subs = (ctx.get("roadmap") or {}).get("subquestions") or []
        if subs:
            focus = (focus + "\nSubquestion: "
                     + " | ".join(str(s)[:160] for s in subs[:4])).strip()
        crew.stage2_literature(focus=focus)
        return {"papers": len(crew.papers)}
    return _node_literature_smart(crew, ctx, mode_cfg)


def _node_literature_smart(crew, ctx: dict, mode_cfg: dict) -> dict:
    """Pipeline M1→M2→M3. Every layer that fails falls back to the previous layer; the run never crashes."""
    import json as _json
    import re as _re

    from collections import Counter as _Counter

    t0 = time.time()
    roadmap = ctx.get("roadmap") or {}
    errors: list[str] = []

    # ---------- M1: multi-strategy search (0 request LLM) ----------
    try:
        _pps = int(mode_cfg.get("paper_per_source", 6))
    except Exception:
        _pps = 6
    if crew.deep and getattr(crew, "budget_mode", "balanced") == "premium":
        per_source = C.DEEP_PER_SOURCE if mode_cfg.get("deep_papers", True) \
            else max(4, _pps)
    else:
        per_source = C.DEEP_PER_SOURCE if crew.deep else max(1, min(_pps, 12))
    try:
        queries = SR.build_queries(crew.question, roadmap)
    except Exception:
        queries = C.search_queries(crew.question)
    if not queries:
        queries = C.search_queries(crew.question)
    lists: list[list[dict]] = []
    seen_q: set[str] = set()
    for qq in queries:
        if qq in seen_q:
            continue
        seen_q.add(qq)
        crew._check_stop()
        try:
            ps, errs = T.tool_search_papers(qq, per_source=per_source)
        except Exception as e:  # noqa: BLE001
            lists.append([])
            errors.append(f"search '{qq[:40]}': {e}")
            continue
        lists.append(ps)
        errors += errs
    cand = T.merge_papers(lists)
    pin_ids: set[str] = set()
    if crew.seed_papers:
        pin_ids = {str(p.get("id")) for p in crew.seed_papers
                   if isinstance(p, dict)}
        cand = T.merge_papers([crew.seed_papers, cand])
    full_n = len(cand)
    expand_queries_used: list[str] = []

    def _write_pool(extra: dict | None = None):
        try:
            payload = {"queries": queries,
                       "queries_expanded": list(expand_queries_used),
                       "per_source": dict(_Counter(p.get("source", "?")
                                                   for p in cand)),
                       "prefilter_topn": crew.max_papers * C.PREFILTER_TOPN,
                       "candidates": [
                           {"source": p.get("source", "?"),
                            "title": (p.get("title") or "")[:100],
                            "year": (p.get("published") or "")[:4],
                            "citations": p.get("citations", 0)}
                           for p in cand]}
            if extra:
                payload.update(extra)
            crew._write("01b_pool.json", _json.dumps(
                payload, ensure_ascii=False, indent=2))
        except Exception:
            pass

    _write_pool()
    crew._log("tim-paper", f"M1: {len(queries)} queries → {full_n} candidates",
              ok=True, note="; ".join(queries)[:200])

    # ---------- M2: prefilter + triage + combined-role judge + stratified ----------
    kw_all = " ".join(queries)
    pre_wide = 60 if len(cand) > 40 else max(crew.max_papers * C.PREFILTER_TOPN,
                                             crew.max_papers)
    try:
        pref = RR.coverage_prefilter(cand, kw_all, top_n=pre_wide, pin_ids=pin_ids)
    except Exception:
        pref = []
    if not pref:
        pref = list(cand[:pre_wide])
    judge_pool = list(pref)
    if len(pref) > 20:
        try:
            tri = C.mercury_triage(pref, crew.question, crew.api_key,
                                   topn=C.TRIAGE_TOPN, stop=crew.should_stop)
        except (C.CrewError, B.BudgetExhausted):
            raise
        except Exception:
            tri = []
        if tri:
            # low triage scores can drop seeds — keep pins back (at the front
            # so the judge sees them first), because seeds are the user's ideas and must not fall out
            pins_back = _restore_triage_pins(pref, tri, pin_ids)
            if pins_back:
                errors.append(f"triage kept back {len(pins_back)} seeds")
            errors.append(f"triage: {len(pref)} → {len(tri)}")
            judge_pool = pins_back + list(tri)
        else:
            errors.append("triage failed → judge the prefilter results directly")

    def _judge(pool: list[dict], idx_off: int = 0) -> list[dict]:
        brief = T.brief_papers(pool, 400, max(len(pool), 1))
        if idx_off:
            for b in brief:
                try:
                    b["idx"] = int(b.get("idx", 0)) + idx_off
                except Exception:
                    pass
        try:
            return RR.judge_with_roles(brief, crew.question, crew.max_papers, crew)
        except (C.CrewError, B.BudgetExhausted):
            raise
        except Exception as e:  # noqa: BLE001
            errors.append(f"judge: {e}")
            return []

    scored_all = _judge(judge_pool)
    try:
        crew._write("01c_filter_raw.md", _json.dumps(
            scored_all, ensure_ascii=False, indent=2)[:20000])
    except Exception:
        pass

    def _select(pool: list[dict], scored: list[dict]) -> tuple[list, list]:
        try:
            clusters = RR.cluster_papers(pool, 5)
        except Exception:
            clusters = {"labels": [], "names": [], "members": {}}
        try:
            crew._write("01e_clusters.json", _json.dumps(
                {"names": clusters.get("names", []),
                 "sizes": {str(k): len(v)
                           for k, v in (clusters.get("members") or {}).items()}},
                ensure_ascii=False, indent=2))
        except Exception:
            pass
        kept0, drop0 = RR.stratified_select(scored, pool, crew.max_papers,
                                            clusters, pin_ids)
        # stratified already caps sources at the end; pins are kept only in case
        # a future caller adds another filtering step (idempotent, costs nothing)
        kept0, drop0 = RR._enforce_pins(kept0, drop0, pin_ids, crew.max_papers)
        return kept0, drop0

    kept, dropped = _select(judge_pool, scored_all)

    # ---------- M2b: expand when thin (max 1 batch, HTTP + 1 judge) ----------
    if full_n and len(kept) * 3 < full_n:
        try:
            concepts = RR.extract_concepts_v2(roadmap)
            cov = GAP.coverage_analysis(concepts, kept)
            extra_q = [q for q in GAP.gap_queries(cov.get("gaps") or [],
                                                  crew.question, 2)
                       if q not in queries]
            if not extra_q:
                extra_q = [q for q in C.expand_queries(crew.question, kw_all)
                           if q not in queries][:2]
        except Exception:
            extra_q = []
        if extra_q:
            new_lists = []
            for qq in extra_q[:2]:
                crew._check_stop()
                try:
                    ps2, errs2 = T.tool_search_papers(qq, per_source=4)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"expand: {e}")
                    continue
                new_lists.append(ps2)
                errors += [f"expand: {e}" for e in errs2]
            expand_queries_used.extend(extra_q[:2])
            judged_ids = {str(p.get("id")) for p in judge_pool}
            full2 = T.merge_papers([judge_pool, *new_lists])
            cand = T.merge_papers([cand, *new_lists])
            pool2 = [p for p in full2 if str(p.get("id")) not in judged_ids]
            try:
                cand2 = RR.coverage_prefilter(pool2, kw_all,
                                              top_n=crew.max_papers,
                                              pin_ids=pin_ids)
            except Exception:
                cand2 = []
            if cand2:
                scored_all = list(scored_all) + _judge(cand2, idx_off=len(judge_pool))
                judge_pool = list(full2)
                kept, dropped = _select(judge_pool, scored_all)
                errors.append(f"expand batch 2: scored {len(cand2)} more")
            _write_pool()

    n_low = sum(1 for p in kept if p.get("below_bar"))
    if n_low:
        errors.append(f"{n_low} below the bar, kept to meet the floor {C.MIN_KEEP}")
    if not kept:
        errors.append("filter model empty → keep by recent year + citations")
        kept = sorted(judge_pool or cand,
                      key=lambda p: (-C._as_year(p.get("published", "")),
                                     -int(p.get("citations") or 0))
                      )[:crew.max_papers]
        for p in kept:
            p["why"] = "(chosen by recent year + citation count, not yet LLM-filtered)"
            p["claim"] = ""
            p.setdefault("role", "empirical")
            p.setdefault("score", 0)
    crew.papers = list(kept)

    # full-text top papers (reuse logic stage1: abstract is only ~5% of the content)
    if kept:
        ranked = sorted(kept, key=lambda p: -int(p.get("score") or 0))
        for i, p in enumerate(ranked[:5]):
            crew._check_stop()
            aid = (p.get("arxiv_id") or "").strip()
            if not aid:
                continue
            try:
                ext = T.tool_fulltext(aid)
            except Exception:
                ext = ""
            if ext:
                p["extended"] = ext
                safe = _re.sub(r"[^a-zA-Z0-9]+", "_", aid)[:40]
                crew._write(f"01d_fulltext_{i + 1}_{safe}.txt",
                            f"# {p.get('title', '')}\n# {p.get('url', '')}\n\n{ext}")
        n_ext = sum(1 for p in kept if p.get("extended"))
        if n_ext:
            errors.append(f"read full-text {n_ext}/{len(kept)} papers")
    if cand:
        _thin = C.assess_depth(kept, crew.max_papers)
        if _thin:
            crew.warnings.append(_thin)
    crew._write("01_papers.json", _json.dumps(kept, ensure_ascii=False, indent=2))

    # ---------- M3: metadata + timeline + validation + deep read (5 req) ----------
    metadata: list[dict] = []
    timeline: dict = {}
    try:
        metadata = AN.extract_metadata_batch(kept, crew) or []
        crew._write("01h_metadata.json", _json.dumps(
            metadata, ensure_ascii=False, indent=2)[:20000])
    except (C.CrewError, B.BudgetExhausted):
        raise
    except Exception as e:  # noqa: BLE001
        errors.append(f"metadata: {e}")
        metadata = []
    try:
        timeline = AN.build_timeline(kept) or {}
        crew._write("01f_timeline.json", _json.dumps(
            timeline, ensure_ascii=False, indent=2))
    except Exception:
        timeline = {}
    try:
        validation = AN.cross_validate_claims(metadata, crew) or {}
        crew._write("01g_validation.json", _json.dumps(
            validation, ensure_ascii=False, indent=2))
    except (C.CrewError, B.BudgetExhausted):
        raise
    except Exception as e:  # noqa: BLE001
        errors.append(f"validation: {e}")
        validation = {}
    try:
        deep_reads = AN.deep_read_tops(kept, None, crew, top_n=3)
        by_id = {d.get("paper_id"): d for d in deep_reads}
        for p in kept:
            dr = by_id.get(str(p.get("id")))
            if dr and (dr.get("results") or dr.get("claims")):
                p["deep_read"] = {
                    "results": dr.get("results") or [],
                    "claims": [c.get("text", "") if isinstance(c, dict) else str(c)
                               for c in (dr.get("claims") or [])][:5],
                }
        if deep_reads:
            crew._write("01_papers.json", _json.dumps(
                kept, ensure_ascii=False, indent=2))
            errors.append(f"deep read {len(deep_reads)} core papers")
    except (C.CrewError, B.BudgetExhausted):
        raise
    except Exception as e:  # noqa: BLE001
        errors.append(f"deep read: {e}")

    note = "no reasoning request needed for the search part"
    if crew.warnings:
        note = crew.warnings[-1]
    if errors:
        note += f" · errors: {'; '.join(errors[:2])}"
    crew._log("tim-paper", f"Smart search {full_n} → kept {len(kept)} papers",
              ok=True, seconds=round(time.time() - t0, 1), note=note)

    # ---------- review with metadata + timeline ----------
    focus = ((roadmap.get("literature_focus") or ""))
    subs = roadmap.get("subquestions") or []
    if subs:
        focus = (focus + "\nSubquestion: "
                 + " | ".join(str(s)[:160] for s in subs[:4])).strip()
    crew.stage2_literature(focus=focus, metadata=metadata or None,
                           timeline=timeline or None)
    return {"papers": len(crew.papers)}


def node_data(crew, ctx: dict) -> dict:
    """Data Agent: gathers real-world data from free tools, then synthesizes once."""
    crew._check_stop()
    roadmap = ctx.get("roadmap") or {}
    needs: list[str] = list((roadmap.get("data_needs") or [])[: 4]) or [crew.question[: 120]]
    parts: list[str] = []
    for need in needs:
        for n in T.tool_news(need, 4):
            parts.append(f"[tin] {n.get('title', '')} ({n.get('source', '')} "
                         f"{(n.get('published') or '')[: 10]})")
    for r in T.tool_trending("weekly", 8):
        parts.append(f"[repo] {r.get('full_name', '')}: {(r.get('desc') or '')[: 120]} "
                     f"⭐{r.get('stars', 0)}")
    data_raw = "\n".join(parts[: 40]) or "(no data collected)"
    out = crew.ask("data", "du-lieu", [
        {"role": "system", "content":
            "You synthesize real-world data for research. The input is a pre-collected list of news "
            "and trending repositories. Tasks:\n"
            "- Use only the facts in the list; do NOT add any figures, dates, "
            "or benchmarks that are not in it. If something is missing, state 'no data yet' clearly.\n"
            "- Return Markdown: ## Facts Collected / ## Data Limitations "
            "(state clearly what CANNOT be measured with this data) / "
            "## Verification Suggestions (what additional data is needed, where to get it).\n"
            "Do not use Markdown tables."},
        {"role": "user", "content":
            f"Question: {crew.question}\n\nCollected data:\n{data_raw}"},
    ], want_tokens=2500)
    crew.data_text = out
    crew._write("02b_data.md", out)
    return {"data_text": out}


def node_experiment(crew, ctx: dict) -> dict:
    """Experiment Agent: writes code from the roadmap spec, runs it, analyzes.

    Evidence-Based (Phase 3 - Idea 3): the pure-code inventory (0 requests) always
    runs — scans datasets/APIs in the papers, inserts constraints into the spec; after
    running, labels results is_real/data_kind so writer + harden know which figures are
    real and which are simulated.
    """
    from . import config as _cfg2
    _mode2 = _cfg2.CREW_BUDGET_MODES.get(
        getattr(crew, "budget_mode", "balanced"), {})
    strict = bool(_mode2.get("enable_deep_reader"))  # premium is stricter
    try:
        inventory = INV.scan_resources(crew.papers or [])
        crew._write("03c_resources.json", json.dumps(
            inventory, ensure_ascii=False, indent=2))
        constraint = INV.inventory_constraint_text(inventory, strict=strict)
    except Exception as e:  # noqa: BLE001
        inventory, constraint = {"datasets": [], "apis": [],
                                 "benchmarks": [], "has_real_data": False}, ""
        crew._log("code", "Inventory skipped (error)", ok=True, note=str(e)[: 120])
    spec = spec_text(ctx.get("roadmap") or {})
    if constraint:
        spec = spec + "\n[DATA CONSTRAINT]\n" + constraint
    crew.stage4_code(plan_text=spec)
    crew.stage5_run()
    try:
        crew.results = INV.label_results(crew.code or "", crew.results or {})
        crew._write("05_results.json", json.dumps(
            crew.results, ensure_ascii=False, indent=2))
        crew._log("code", "Label results", ok=True,
                  note=INV.result_banner(crew.results)[: 150])
    except Exception:
        pass
    crew.stage6_analyse()
    return {"ran": bool((crew.results or {}).get("ran"))}


def node_evidence(crew, ctx: dict) -> dict:
    """Evidence Agent: every verifiable claim must be accompanied by a verbatim quote.

    This is not "gut-feel scoring": the output is JSON of claim↔quote pairs, and the runner
    checks with code whether the quote actually appears in the abstract that was retrieved
    (`quote_found`). No quote found → `uncertain`, and the writer must be cautious.
    """
    crew._check_stop()
    # Finalize inventory (Phase 3 - Idea 3): node_experiment runs PARALLEL
    # with node_literature at layer 1, so the papers list was still empty when scanning → the inventory
    # was always empty (a real bug in a premium quantization run). Rescan here — at
    # this point the experiment is done (dep) and the papers exist — then relabel results.
    # Pure code, 0 requests, overwrites 2 old artifacts.
    try:
        _inv = INV.scan_resources(crew.papers or [])
        crew._write("03c_resources.json", json.dumps(
            _inv, ensure_ascii=False, indent=2))
        if (crew.code or "").strip() or (crew.results or {}):
            crew.results = INV.label_results(crew.code or "", crew.results or {})
            crew._write("05_results.json", json.dumps(
                crew.results, ensure_ascii=False, indent=2))
        crew._log("chung-cu", "Finalize inventory (papers now sufficient)", ok=True,
                  note=f"datasets={len(_inv.get('datasets', []))} "
                       f"apis={len(_inv.get('apis', []))} "
                       f"data_kind={(crew.results or {}).get('data_kind', '?')}")
    except Exception as e:  # noqa: BLE001
        crew._log("chung-cu", "Finalize inventory skipped", ok=True,
                  note=str(e)[: 120])
    digest = T.brief_papers(crew.papers, 700, 12)
    digest_text = json.dumps(digest, ensure_ascii=False)
    lit = (crew.literature or "")[: 12000]
    try:
        out = crew.ask("evidence", "chung-cu", [
            {"role": "system", "content":
                "You verify evidence. Read the review document and the paper list, and "
                "list AT MOST 12 verifiable claims.\n"
                "Each claim needs: the verbatim sentence from the document (≤200 chars), the "
                "paper number [n] it relies on, and a VERBATIM EXTRACT ≤300 chars copied "
                "word for word from that paper's abstract.\n"
                "RETURN JSON: {\"checks\":[{\"claim\":\"...\",\"paper_idx\":n,"
                "\"quote\":\"...\",\"verdict\":\"supported|uncertain\"}]}\n"
                "If no matching extract can be found then verdict=uncertain; you must NOT "
                "fabricate quotes. " + C.JSON_RULES},
            {"role": "user", "content":
                f"Literature Review:\n{lit}\n\nPaper list (quotes must come from here):\n"
                f"{digest_text}"},
        ], want_tokens=3000)
        data = C.extract_json(out, {}) or {}
        checks = C.norm_keep(data.get("checks") or []) if isinstance(data, dict) else []
    except C.CrewError as e:
        crew._log("chung-cu", "Evidence skipped (model error)", ok=True, note=str(e)[: 120])
        checks = []
    for c in checks:
        q = str(c.get("quote") or "")
        c["quote_found"] = bool(q) and q in digest_text
        if not c.get("verdict") in ("supported", "uncertain", "contradicted"):
            c["verdict"] = "uncertain"
    sup = sum(1 for c in checks if c.get("verdict") == "supported" and c.get("quote_found"))
    unc = len(checks) - sup
    payload = {"checks": checks, "supported": sup, "uncertain": unc}
    crew._write("evidence.json", json.dumps(payload, ensure_ascii=False, indent=2))
    crew.evidence = (f"Verified {len(checks)} claims: {sup} have matching "
                     f"verbatim quotes in abstracts, {unc} uncertain.")
    return {"evidence": payload}


def node_verify(crew, ctx: dict) -> dict:
    """Citation Verifier (Phase 2 - Idea 1): checks whether claims [n] in the
    literature are truly supported by paper [n].

    Runs in EVERY mode (the enable_verifier gate was removed — a live attention run showed
    the writer swapping citation numbers [2]↔[3], which the coverage gate missed because it only checks range;
    only a verifier cross-checking claim↔abstract catches it; costs ~2-3 extra req, and there is still
    buffer). Results are saved to evidence_verify.md + verification.json; synthesizer/
    writer read the warnings to be cautious with CONTRADICTS/NOT_MENTIONED claims.
    All errors → ignored, never blocks the pipeline.
    """
    if not (crew.literature or "").strip() or not crew.papers:
        return {"verify": None}
    try:
        crew._check_stop()
        result = VERIFIER.verify_all_claims(
            crew.literature, crew.papers, crew, batch_size=5)
        crew._write("verification.json", json.dumps(
            {k: (v if k in ("total_claims", "verification_rate") else v[: 20])
             for k, v in result.items()}, ensure_ascii=False, indent=2))
        report = VERIFIER.format_verification_report(result)
        crew._write("evidence_verify.md", report)
        bad_n = len(result.get("contradicted", [])) + len(result.get("not_mentioned", []))
        crew._log("chung-cu", "Citation verifier done", ok=True,
                  note=f"{len(result.get('verified', []))}/{result.get('total_claims', 0)} "
                       f"verified, {bad_n} suspect")
        if bad_n:
            crew.warnings.append(
                f"Citation verification: {bad_n} claims not supported by the "
                "paper — read evidence_verify.md before citing.")
        return {"verify": {"total": result.get("total_claims", 0),
                           "verified": len(result.get("verified", [])),
                           "suspect": bad_n}}
    except Exception as e:  # noqa: BLE001
        crew._log("chung-cu", "Verifier skipped (error)", ok=True, note=str(e)[: 150])
        return {"verify": None}


def node_synthesizer(crew, ctx: dict) -> dict:
    """Knowledge Synthesizer: merges roadmap + review + data + evidence into
    structured knowledge: patterns, gaps, ranked open questions."""
    crew._check_stop()
    ev = ctx.get("evidence") or {}
    # Structured reasoning (Phase 3 - Idea 5): premium runs JSON reasoning
    # + reflection first, then inserts the validated context into the prose prompt.
    _reason_ctx = ""
    try:
        from . import config as _cfgr
        if _cfgr.CREW_BUDGET_MODES.get(
                getattr(crew, "budget_mode", "balanced"), {}).get(
                "enable_structured_reasoning"):
            _r = REAS.build_structured_reasoning(
                crew.literature or "", crew.data_text or "",
                ctx.get("roadmap") or {}, crew)
            crew._write("synthesis_reasoning.json", json.dumps(
                _r, ensure_ascii=False, indent=2)[: 20000])
            _ref = REAS.reflect_reasoning(_r, len(crew.papers or []), crew)
            crew._write("synthesis_reflection.json", json.dumps(
                {k: (v[: 10] if isinstance(v, list) else v)
                 for k, v in _ref.items()}, ensure_ascii=False, indent=2))
            _reason_ctx = REAS.reasoning_context_text(
                _ref.get("validated") or {}, _ref.get("flags") or [])
            if _reason_ctx:
                crew._log("tong-hop-cao", "Structured reasoning done", ok=True,
                          note=f"{len(_r.get('connections', []))} connections, "
                               f"{len(_ref.get('flags', []))} flags")
    except Exception as e:  # noqa: BLE001
        crew._log("tong-hop-cao", "Reasoning skipped (straight to prose)", ok=True,
                  note=str(e)[: 120])
    _verify_warn = ""
    _v = ctx.get("verify") or {}
    if isinstance(_v, dict) and _v.get("suspect"):
        _verify_warn = (f"\nVERIFIER WARNING: {_v['suspect']} claims in the review "
                        "are NOT supported by the paper — when synthesizing you must write "
                        "'not yet verified' alongside them; do not propagate those figures.")
    out = crew.ask("synthesizer", "tong-hop-cao", [
        {"role": "system", "content":
            "You synthesize research knowledge from multiple sources into ONE document.\n"
            "Mandatory structure: ## 1. Big Picture / ## 2. Recurring Patterns "
            "(any idea appearing in ≥2 sources) / ## 3. Contradictions / ## 4. Research "
            "Gaps (ranked by importance) / ## 5. Proposed Open Questions.\n"
            "Rules: any claim marked 'uncertain' by the evidence must be "
            "written with 'uncertain' alongside it. Cite every paper by [n] matching the number in the "
            "list. Do not use Markdown tables."},
        {"role": "user", "content":
            f"Question: {crew.question}\n\n"
            f"[ROADMAP]\n{json.dumps(ctx.get('roadmap') or {}, ensure_ascii=False)[:3000]}\n\n"
            f"[REVIEW]\n{(crew.literature or '')[:12000]}\n\n"
            + ((f"[DATA]\n{(crew.data_text or '')[:4000]}\n\n")
               if (crew.data_text or "").strip() else "")
            + f"[VERIFICATION] {json.dumps({k: ev.get(k) for k in ('supported', 'uncertain')}, ensure_ascii=False)}"
            f"{_verify_warn}\n\n"
            + (f"[VALIDATED REASONING]\n{_reason_ctx}\n\n" if _reason_ctx else "")},
    ], want_tokens=5000)
    crew._write("synthesis.md", out)
    return {"synthesis": out[: 2000]}


def node_critic(crew, ctx: dict) -> dict:
    """Critic Agent: scores the spec with JSON points (reusing the measured schema), revises 1 round
    if REVISE; then critiques the whole report like a peer reviewer."""
    crew._check_stop()
    spec = spec_text(ctx.get("roadmap") or {})
    kind = getattr(crew, "task_kind", "research")
    kind_line = {
        "forecast": ("The task is a FUTURE FORECAST (no experiment run): replace library/GPU checks "
                     "with checks of (a) whether the light quantitative verification plan is "
                     "feasible, (b) whether the scenario axes are clear. Ignore must_fix items about "
                     "code libraries.\n"),
        "survey": ("The task is a RESEARCH SURVEY (no experiment, no code): "
                   "SKIP all library/GPU/code checks. Instead check "
                   "(a) whether the survey scope covers the main approaches, "
                   "(b) whether the open questions can be verified from the literature. Ignore "
                   "must_fix items about code libraries.\n"),
    }.get(kind, "")
    rev = crew.ask("critic", "critic", [
        {"role": "system", "content":
            "You are a strict critic. " + kind_line + _lessons_block(3) +
            "Score the RESEARCH PLAN on 4 criteria "
            "(each 0-5): (1) specificity — can it be run right away, "
            "(2) hypothesis falsifiability — is the metric truly measurable, "
            "(3) waste risk — will it burn many hours/requests in vain, "
            "(4) novelty relative to the reviewed literature.\n"
            "HARD CHECK (failing it is a serious error, record it in must_fix): the "
            "plan may only use Python standard library + numpy/scipy/sklearn/pandas/"
            "matplotlib; anything else (torch, gymnasium, transformers, datasets...) "
            "will NOT run because the sandbox has no network — any plan requiring them is "
            "infeasible. Similarly: a plan requiring a GPU is infeasible when the constraint "
            "says CPU-only.\n"
            "HARD CHECK (failing it is a serious error, record it in must_fix): the "
            "plan may only use Python standard library + numpy/scipy/sklearn/pandas/"
            "matplotlib; anything else (torch, gymnasium, transformers, datasets...) "
            "will NOT run because the sandbox has no network — any plan requiring them is "
            "infeasible.\n"
            "NEVER fill in the 'correct version' yourself when an identifier is suspect: if you see a suspicious arXiv ID/DOI/year/author, "
            "the must_fix entry may only say 're-check identifier [n] against the "
            "paper list retrieved', and you must ABSOLUTELY NOT offer a replacement code/year/name "
            "from memory — model memory of paper identifiers is unreliable (seen in practice: "
            "the critic insisted Linformer was not arXiv:2006.04768 when in fact it is).\n"
            "Return JSON: {\"scores\":{\"specific\":n,\"falsifiable\":n,"
            "\"cost\":n,\"novel\":n},\"total\":n,\"verdict\":\"OK|REVISE|REJECT\","
            "\"must_fix\":[\"...\"],\"note\":\"1-2 sentences\"}\n" + C.JSON_RULES},
        {"role": "user", "content":
            f"Question: {crew.question}\n\nPlan:\n{spec}\n\n"
            f"Knowledge abstract:\n{(ctx.get('synthesis') or '')[:4000]}"},
    ], want_tokens=3200)
    data = C.extract_json(rev, {}) or {}
    if not isinstance(data, dict):
        # Free models often return the wrong type (list instead of object) — never let a
        # failed JSON sentence break the whole run: note it and continue, stage7 still runs.
        crew._log("critic", "Critic skipped (JSON wrong type)", ok=True,
                  note=f"returned {type(data).__name__} instead of object")
        crew._write("03b_critic_plan.json", json.dumps(
            {"parse_error": True, "raw_type": type(data).__name__},
            ensure_ascii=False, indent=2))
        data = {}
    else:
        crew._write("03b_critic_plan.json", json.dumps(data, ensure_ascii=False, indent=2))
    total = data.get("total")
    if isinstance(total, (int, float)) and total < 12 and str(data.get("verdict") or "") != "OK":
        fixed = crew.ask("planner", "de-xuat", [
            {"role": "system", "content":
                "Revise the research plan per the critic's feedback. Keep the JSON "
                "experiment_spec structure as before, prioritizing immediate runnability and clearly measurable metrics. "
                "Return exactly the JSON experiment_spec (no text outside the JSON)."},
            {"role": "user", "content":
                f"Old plan:\n{spec}\n\nCritic feedback:\n{rev}"},
        ], want_tokens=3000)
        upd = C.extract_json(fixed, {}) or {}
        if isinstance(upd, dict) and upd:
            roadmap = dict(ctx.get("roadmap") or {})
            roadmap["experiment_spec"] = upd
            crew.proposal = spec_text(roadmap)
            crew._write("roadmap.json", json.dumps(roadmap, ensure_ascii=False, indent=2))
    crew.proposal = crew.proposal or spec
    crew._write("03_proposal.md", crew.proposal)
    # critique the whole report like a peer reviewer (reusing the measured stage7)
    crew.stage7_critic()
    return {"plan_total": total, "plan_verdict": str(data.get("verdict") or "?")}


def node_idea(crew, ctx: dict) -> dict:
    """Idea Agent: from synthesis + critic, generates hypotheses and new research directions."""
    crew._check_stop()
    kind_line = {
        "forecast": ("The task is a FUTURE FORECAST: focus on emerging signals and "
                     "inflection points that could change the scenario, rather than experiment hypotheses.\n"),
        "survey": ("The task is a RESEARCH SURVEY: focus on gaps "
                   "in the literature and open questions worth further research, rather than experiment "
                   "hypotheses.\n"),
    }.get(getattr(crew, "task_kind", "research"), "")
    out = crew.ask("idea", "y-tuong", [
        {"role": "system", "content":
            "You propose new research directions. " + kind_line +
            "Based on the gaps found and the "
            "weaknesses the critic pointed out, give 3-5 hypotheses, each consisting of: a "
            "statement, why it is new (how it differs from existing literature), and the cheapest way "
            "to verify it (CPU-only, available or self-generated data). Discard ideas that cannot be "
            "verified. Markdown, no tables."},
        {"role": "user", "content":
            f"Question: {crew.question}\n\n"
            f"[SYNTHESIS]\n{(ctx.get('synthesis') or '')[:6000]}\n\n"
            f"[CRITIC NOTES]\n{(crew.review or '')[:3000]}"},
    ], want_tokens=3500)
    crew.ideas = out
    crew._write("ideas.md", out)
    return {"ideas": out[: 1500]}


def node_writer(crew, ctx: dict) -> dict:
    """Writer Agent: writes the report (reusing stage8 + harden anti-fabrication)."""
    crew.stage8_report()
    return {"report_len": len(crew.report or "")}


def _coverage_note(crew, rep: str) -> str:
    """Code-based citation check (0 requests): a citation [n] beyond the list
    is fabricated — the reviewer must catch it; papers never cited must be asked about explicitly (keep or
    drop). Results are also logged so readers can see the coverage."""
    papers = list(getattr(crew, "papers", []) or [])
    if not papers:
        return ""
    cov = C.coverage_gaps(rep or "", papers)
    note = ""
    if cov["bad"]:
        note += (f"\n\n[AUTOMATED CHECK — CANNOT BE IGNORED] Citations {cov['bad']} "
                 f"exceed the list ({len(papers)} papers) — these are FABRICATED citations, "
                 "must_fix must require them to be fixed.")
    if cov["uncited"]:
        note += (f"\n\n[AUTOMATED CHECK] {len(cov['uncited'])}/{len(papers)} papers "
                 "have never been cited"
                 + (": " + "; ".join(cov["uncited"][:4]) if cov["uncited"] else "")
                 + " — cite any that are relevant; if one is kept without being cited, "
                 "state why in must_fix or note.")
    if note:
        crew._log("phan-bien", "Citation coverage check (code-based)", ok=True,
                  note=f"cited {len(cov['cited'])}/{len(papers)} papers"
                       + (f", fabricated: {cov['bad']}" if cov["bad"] else ""))
    return note


def node_reviewer(crew, ctx: dict) -> dict:
    """Peer Reviewer: scores like a peer reviewer, producing a machine-readable verdict."""
    crew._check_stop()
    # The reviewer must see the WHOLE draft: with a 20k-char window every
    # report (30-36k chars) was cut inside "Methodology", so the reviewer never
    # saw the References section and always demanded "provide the complete
    # reference list" — a false defect that also skewed citation-coverage
    # checks. 120k covers a deep report (~9k words); the marker keeps
    # truncation explicit for anything longer.
    _REVIEW_CHARS = 120000
    rep = (crew.report or "")
    if len(rep) > _REVIEW_CHARS:
        rep = rep[:_REVIEW_CHARS] + "\n\n[... draft truncated for review ...]"
    else:
        rep = rep
    kind = getattr(crew, "task_kind", "research")
    cjk_line = ""
    if getattr(crew, "cjk_found", False):
        # harden already replaced Chinese characters with [font-error] — the reviewer must catch them for rewrite,
        # and must not Accept while any marker remains (if they remain after 2 revise rounds, the report
        # keeps a red banner rather than staying silent).
        cjk_line = ("MANDATORY: the draft still contains sentences marked [font-error] (Chinese characters from a model "
                    "glitch) → the verdict must be Revise, and must_fix must say 'rewrite the font-error "
                    "sentences in the correct language of the article'.\n")
    if kind == "forecast":
        rubric = ("You are a forecast-analysis reviewer, harsh but fair. Read the "
                  "analysis and score 4 criteria (0-25 each): scenario logic "
                  "(are condition → consequence chains sound), honesty about uncertainty (every figure is "
                  "an estimate + with its conditions), reasonable timelines, citations "
                  "matching sources.\n"
                  "RETURN JSON: {\"scores\":{\"novelty\":n,\"method\":n,\"clarity\":n,"
                  "\"honesty\":n},\"total\":n,\"verdict\":\"Accept|Revise\","
                  "\"must_fix\":[\"specific fix requests, at most 5\"],"
                  "\"note\":\"2-3 sentence comments\"}\n"
                  "Score strictly: definite claims about the future ('will happen') means "
                  "honesty ≤ 10; figures not marked as estimates means honesty ≤ 10. " + C.JSON_RULES)
    elif kind == "survey":
        rubric = ("You are a survey reviewer, harsh but fair. This is a "
                  "LITERATURE SURVEY — there is NO experiment, so you must NOT demand newly "
                  "measured figures, and must NOT deduct points for the lack of an experiment. Read the survey and "
                  "score 4 criteria (0-25 each): coverage (are the main approaches "
                  "included), comparative analysis (does it point out consensus/contradictions "
                  "between papers or only sequential summaries), presentation/citations "
                  "(do [n] match real papers), honesty (every figure must have a "
                  "source [n]; if missing, state 'the literature does not mention it').\n"
                  "RETURN JSON: {\"scores\":{\"novelty\":n,\"method\":n,\"clarity\":n,"
                  "\"honesty\":n},\"total\":n,\"verdict\":\"Accept|Revise\","
                  "\"must_fix\":[\"specific fix requests, at most 5\"],"
                  "\"note\":\"2-3 sentence comments\"}\n"
                  "Score strictly: citations that do not match papers means clarity ≤ 12; figures without "
                  "sources means honesty ≤ 10. NEVER write must_fix items like 'run real "
                  "experiments' — this task type has no experiments. " + C.JSON_RULES)
    else:
        rubric = ("You are a scientific peer reviewer, harsh but fair. Read the draft and "
                  "score 4 criteria (0-25 each): novelty, methodology & argumentation, "
                  "presentation/citations [n], academic honesty (every claim and figure must have a source "
                  "from the referenced papers [n], never fabricated).\n"
                  "RETURN JSON: {\"scores\":{\"novelty\":n,\"method\":n,\"clarity\":n,"
                  "\"honesty\":n},\"total\":n,\"verdict\":\"Accept|Revise\","
                  "\"must_fix\":[\"specific fix requests, at most 5\"],"
                  "\"note\":\"2-3 sentence comments\"}\n"
                  "Score strictly: citations that do not match papers means clarity ≤ 12; figures without source [n] "
                  "means honesty ≤ 10. NEVER write must_fix demanding 'run real code "
                  "experiments' — this is "
                  "synthesis research and theoretical analysis. " + C.JSON_RULES)
    try:
        _msgs = [
            {"role": "system", "content": cjk_line + rubric
             # citation-hygiene skill: the reviewer is where citation defects are
             # caught, so it gets that skill and not the writing-style ones.
             + C._skills_prompt_block(only=("citation-hygiene",))},
            {"role": "user", "content":
                f"Question: {crew.question}\n\nDRAFT:\n{rep}"
                + _coverage_note(crew, rep)},
        ]
        # Reviewer ensemble (Phase 2): premium votes across 3 models for the verdict.
        from . import config as _cfgew
        if _cfgew.CREW_BUDGET_MODES.get(
                getattr(crew, "budget_mode", "balanced"), {}).get("enable_ensemble"):
            try:
                out, meta = ENS.ask_ensemble(
                    crew, "reviewer", "phan-bien", _msgs,
                    want_tokens=2000, voters=3, vote_method="majority")
                crew._log("phan-bien", "Reviewer ensemble vote", ok=True,
                          note=f"winner={meta.get('winner')}"[: 150])
            except Exception as e:  # noqa: BLE001
                crew._log("phan-bien", "Reviewer ensemble failed → 1 model", ok=True,
                          note=str(e)[: 120])
                out = crew.ask("reviewer", "phan-bien", _msgs, want_tokens=2000)
        else:
            out = crew.ask("reviewer", "phan-bien", _msgs, want_tokens=2000)
        data = C.extract_json(out, {}) or {}
        if not isinstance(data, dict) or str(data.get("verdict") or "") not in ("Accept", "Revise"):
            raise ValueError("invalid verdict")
    except (ValueError, C.CrewError) as e:
        # A broken reviewer must not block the whole run: treat it as Accept with a warning
        # (the report already passed anti-fabrication hardening, so it is still safe to publish).
        crew._log("phan-bien", "Reviewer skipped (parse failed)", ok=True,
                  note=str(e)[: 120])
        data = {"scores": {}, "total": 0, "verdict": "Accept",
                "must_fix": [], "note": "reviewer parse failed → default Accept"}
    crew._write("peer_review.json", json.dumps(data, ensure_ascii=False, indent=2))
    return {"verdict": data.get("verdict"), "review": data}


# ============================ runner ============================

@dataclass
class Node:
    name: str
    stage: str
    title: str
    deps: list[str]
    fn: Callable


NODES: list[Node] = [
    Node("manager", "quan-ly", "Research Manager", [], node_manager),
    Node("literature", "tim-paper", "Literature Agent", ["manager"], node_literature),
    Node("data", "du-lieu", "Data Agent", ["manager"], node_data),
    Node("experiment", "code", "Experiment Agent", ["manager"], node_experiment),
    Node("evidence", "chung-cu", "Evidence Agent", ["literature", "data", "experiment"],
         node_evidence),
    # Citation Verifier (Phase 2): after evidence, before synthesizer.
    # The node always exists but skips itself in eco/balanced (returns verify=None), so the old DAG
    # keeps its behavior when not in premium.
    Node("verify", "kiem-chung", "Citation Verifier",
         ["literature", "evidence"], node_verify),
    Node("synthesizer", "tong-hop-cao", "Knowledge Synthesizer",
         ["manager", "literature", "data", "evidence", "verify"], node_synthesizer),
    Node("critic", "critic", "Critic Agent", ["synthesizer"], node_critic),
    Node("idea", "y-tuong", "Idea Agent", ["synthesizer"], node_idea),
    Node("writer", "bao-cao", "Research Writer", ["critic", "idea"], node_writer),
    Node("reviewer", "phan-bien", "Peer Reviewer", ["writer"], node_reviewer),
]


def _layers(nodes: list[Node]) -> list[list[Node]]:
    """Layers nodes by deps (Kahn). Nodes in the same layer are independent of each other."""
    done: set[str] = set()
    rest = list(nodes)
    out: list[list[Node]] = []
    while rest:
        layer = [n for n in rest if all(d in done for d in n.deps)]
        if not layer:
            raise ValueError(f"dependency cycle: {[n.name for n in rest]}")
        out.append(layer)
        done.update(n.name for n in layer)
        rest = [n for n in rest if n.name not in done]
    return out


def _cooldown_glitch_model(crew) -> bool:
    """If the model that just wrote the report emitted strange characters, put it on a long cooldown so the next revise round
    switches to a different model (Chinese-character glitches usually follow the model, not the prompt —
    seen in a live attention run: dots still leaked CJK after 2 rewrite rounds).
    Returns True if the model has been locked."""
    if not getattr(crew, "cjk_found", False):
        return False
    last = ""
    for s in reversed(getattr(crew, "steps", []) or []):
        if s.stage == "bao-cao" and (getattr(s, "model", "") or "").strip():
            last = s.model.strip()
            break
    if not last:
        return False
    try:
        B.BUDGET.note_model_failure(last, 3600.0)
    except Exception:
        return False
    try:
        crew._log("bao-cao", "Switching models to rewrite (previous draft had strange characters)",
                  ok=True, note=f"give {last} a 1 hour rest")
    except Exception:
        pass
    return True


def _gate_payload(crew, stage: str, ctx: dict) -> dict:
    """Serializable summary shown at a HITL gate (no model calls)."""
    if stage == "literature":
        papers = [p for p in (getattr(crew, "papers", []) or []) if isinstance(p, dict)]
        return {
            "title": "Literature screening",
            "summary": f"{len(papers)} papers kept — review before the evidence and writing stages.",
            "items": [f"[{i}] {(p.get('title') or '')[:90]} · {p.get('source') or '?'} "
                      f"· {str(p.get('published') or '')[:4]}"
                      for i, p in enumerate(papers[:12], 1)],
            "warnings": list(getattr(crew, "warnings", []) or [])[:3],
            "cost_so_far": {"calls": getattr(crew, "calls", 0),
                            "tokens": getattr(crew, "tokens", 0)},
        }
    if stage == "plan":
        roadmap = ctx.get("roadmap") or {}
        review = ctx.get("review") or {}
        verdict = ctx.get("plan_verdict") or review.get("verdict") or "?"
        total = ctx.get("plan_total")
        if total is None:
            total = review.get("total") or 0
        items = [f"critic: {verdict} ({total}/100)"]
        items += [f"sub-question: {q}" for q in (roadmap.get("subquestions") or [])[:4]]
        items += [f"must_fix: {m}" for m in (review.get("must_fix") or [])[:4]]
        return {
            "title": "Plan & synthesis",
            "summary": f"Roadmap: {roadmap.get('title') or '(untitled)'} — "
                       f"synthesis {len(ctx.get('synthesis') or '')} chars.",
            "items": items,
            "warnings": list(getattr(crew, "warnings", []) or [])[:3],
            "cost_so_far": {"calls": getattr(crew, "calls", 0),
                            "tokens": getattr(crew, "tokens", 0)},
        }
    return {
        "title": "Quality gate",
        "summary": f"Reviewer verdict: {ctx.get('verdict') or '?'} "
                   f"({ctx.get('review_score') or 0}/100).",
        "items": [f"warnings: {w}" for w in (getattr(crew, "warnings", []) or [])[:5]],
        "warnings": list(getattr(crew, "warnings", []) or [])[:3],
        "cost_so_far": {"calls": getattr(crew, "calls", 0),
                        "tokens": getattr(crew, "tokens", 0)},
    }


def _run_gate(crew, stage: str, ctx: dict) -> None:
    """Ask the human to approve or reject. No callback -> auto-approve."""
    fn = getattr(crew, "gate", None)
    if fn is None:
        return
    payload = _gate_payload(crew, stage, ctx)
    crew._log("gate", f"Gate: {payload['title']}", ok=True,
              note=payload.get("summary", "")[:120])
    if not fn(stage, payload):
        raise C.CrewRejected(f"rejected at gate '{stage}'")


def run_graph(crew, max_revise: int | None = None) -> dict:
    """Runs the whole DAG. Returns ctx (including verdict + number of revise rounds).

    max_revise defaults to the value from budget_mode (eco=1, balanced=2, premium=3) —
    old callers that pass nothing still run correctly; old tests (balanced default) = 2.
    """
    from . import config as _cfgrun
    _mode_run = _cfgrun.CREW_BUDGET_MODES.get(
        getattr(crew, "budget_mode", "balanced"), {})
    if max_revise is None:
        max_revise = int(_mode_run.get("max_rounds", MAX_REVISE))
    t0 = time.time()
    nodes = nodes_for_kind(getattr(crew, "task_kind", "research"),
                           allow_code=bool(getattr(crew, "run_experiments", True)))
    layers = _layers(nodes)
    ctx: dict = {"question": crew.question}
    crew._write("00_question.md", f"# {crew.question}\n\n_(run {crew.ts})_\n")
    if (crew.chat_context or "").strip():
        crew._write("00_chat_context.md",
                    "# Context from the AI chat page\n\n"
                    "(conversation + selected section at the time of clicking the Crew button; only to understand "
                    "the user, not a citation source)\n\n" + crew.chat_context.strip())
        ctx["has_chat_context"] = True
    for li, layer in enumerate(layers):
        crew._check_stop()
        crew._log("tang", f"Layer {li + 1}/{len(layers)}: "
                          f"{', '.join(n.title for n in layer)}", ok=True,
                  note=f"{len(layer)} parallel nodes" if len(layer) > 1 else "")
        if len(layer) == 1:
            out = layer[0].fn(crew, ctx)
            ctx.update(out or {})
        else:
            with ThreadPoolExecutor(max_workers=len(layer),
                                    thread_name_prefix="crew") as ex:
                futs = {ex.submit(n.fn, crew, ctx): n for n in layer}
                for fut, node in futs.items():
                    try:
                        ctx.update(fut.result() or {})
                    except (C.CrewStopped, B.BudgetExhausted):
                        # stop/quota-exhausted states must propagate to run() intact —
                        # wrapping them in CrewError would lose them
                        raise
                    except Exception as e:  # noqa: BLE001
                        raise C.CrewError(f"node {node.name}: {e}") from e
        names = {n.name for n in layer}
        if "literature" in names:
            _run_gate(crew, "literature", ctx)
        if "critic" in names:
            _run_gate(crew, "plan", ctx)
    # revise round: max 2, only edits the report text (does not rerun the experiment).
    # Additionally: if the reviewer repeats the exact same request, stop immediately — seen in practice when
    # the reviewer demands "run real experiments" on both rounds while in read-only
    # mode (such requests can never be satisfied; running further only burns
    # requests). Compares the signature of must_fix, not the whole review object.
    rounds = 0
    verdict = (ctx.get("verdict") or "Accept")
    prev_sig: str | None = None
    while verdict == "Revise" and rounds < max_revise:
        must = ((ctx.get("review") or {}).get("must_fix") or [])[: 5]
        sig = json.dumps([str(m) for m in must], ensure_ascii=False, sort_keys=True)
        if prev_sig is not None and sig == prev_sig:
            crew._log("phan-bien", "Stop revise: reviewer repeated the old request", ok=True,
                      note="no progress after 1 round → keep the current draft")
            break
        prev_sig = sig
        rounds += 1
        crew._check_stop()
        crew.reviewer_feedback = (
            "Reviewer requests revisions (round %d):\n%s" % (rounds, "\n".join(
                f"- {m}" for m in must) or "- re-review the known weak points yourself"))
        crew._log("phan-bien", f"Revise round {rounds}/{max_revise}", ok=True,
                  note="; ".join(str(m)[: 60] for m in must) or "no specific requests")
        # if the previous draft had strange characters, switch models to rewrite (glitch follows the model)
        _cooldown_glitch_model(crew)
        ctx.update(node_writer(crew, ctx))
        ctx.update(node_reviewer(crew, ctx))
        verdict = ctx.get("verdict") or "Accept"
    ctx["revise_rounds"] = rounds
    ctx["verdict"] = verdict
    ctx["graph_seconds"] = round(time.time() - t0, 1)
    if getattr(crew, "cjk_found", False) and "[font-error]" in (crew.report or ""):
        # Revise rounds exhausted but Chinese characters remain → not staying silent: prepend a red banner to the report.
        crew.report = ("> 🈲 **REPORT STILL CONTAINS FONT-ERROR SENTENCES** ([font-error] — the model inserted Chinese "
                       "characters; revised but not yet clean). Do not cite these sentences.\n\n"
                       + (crew.report or "")).strip() + "\n"
        crew._write("08_report.md", crew.report)
        crew._log("phan-bien", "Font-error sentences remain after revise — red banner prepended",
                  ok=False, note="the [font-error] sentences need manual rewriting")
    # Revise rounds exhausted but out-of-range citations [n] remain (the writer re-fabricates after each
    # round — seen in a real survey demo: 3 papers but the body cites up to [8]).
    # Deleting would distort the sentence, so a banner is prepended identifying the fabricated numbers rather than staying silent.
    try:
        _cov = C.coverage_gaps(crew.report or "",
                               list(getattr(crew, "papers", []) or []))
        _bad = [int(x) for x in (_cov.get("bad") or [])]
    except Exception:
        _bad = []
    if _bad:
        crew.report = ((f"> ⚠ **CITATION OUT OF RANGE** (fabricated citations): the numbers "
                        f"{_bad} in the body have NO corresponding paper "
                        f"(the list contains only {len(list(getattr(crew, 'papers', []) or []))} "
                        "papers). Do not trust sentences citing these numbers.\n\n")
                       + (crew.report or "")).strip() + "\n"
        crew._write("08_report.md", crew.report)
        crew.warnings.append(f"Fabricated citations remain after revise: {_bad}")
        crew._log("phan-bien", "Fabricated citations remain after revise — red banner prepended",
                  ok=False, note=f"fabricated: {_bad}")
    try:
        _score = int(((ctx.get("review") or {}).get("total")) or 0)
    except Exception:
        _score = 0
    ctx["review_score"] = _score
    _run_gate(crew, "quality", ctx)
    apply_quality_gate(crew, _score)
    return ctx


def apply_quality_gate(crew, score: int) -> bool:
    """Low reviewer score: LOG it, never stamp it into the report.

    2026-10-18 (user request): this used to prepend
    `> ⚠ REPORT BELOW PUBLICATION STANDARD (reviewer score N/100, ...)` to
    08_report.md, so the banner was baked into the artifact AND flowed into the
    exported PDF — the user got a report that opened with a warning about
    itself. Removed.

    The score is still recorded (``crew._log`` → the Labs timeline and the run
    summary), so the quality signal survives without polluting the document.

    Returns True if the low score was reported.
    """
    if not score or score >= REVIEWER_PASS_SCORE:
        return False
    crew._log("phan-bien", "Report below publication threshold", ok=True,
              note=f"reviewer {score}/100 < {REVIEWER_PASS_SCORE} — not stamped "
                   f"into the report (see UI)")
    return True
