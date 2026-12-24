"""Manage OpenRouter (free tier) request quota for the app + crew.

Why this layer is needed: the quota for `:free` models is **20 requests/min** and
**1000 requests/UTC day** (the 1000 tier only opens after buying ≥ $10 credit —
the user is already on this tier, verified via `GET /api/v1/key`). One long crew
run can exceed 1000 without any warning; exceeding it costs the whole day, and the
quota **resets at 00:00 UTC (7 AM Vietnam time)**. What this layer does:

1. **Count locally, save to store.json** per UTC day → restarting the app does
   not recount from 0.
2. **Cross-check the real number** from `GET /api/v1/key` (`free_model_daily_requests`)
   and take the **larger** of the two sources — because the key may already be used
   elsewhere (Postman, script, another app) that this app cannot see.
3. **Split the quota**: the crew only gets its reserved share, the rest is kept
   for regular chat, so the user is never caught "out of quota mid-question".
4. **Auto-wait** when exceeding the per-minute limit (instead of hitting 429 and
   losing a request), and **stop entirely** when the day quota is gone.
5. **Stats by model / stage / job type** to see which request costs the most.

Not counted against quota: the paper lookup APIs (arXiv, Semantic Scholar,
OpenAlex, HF Daily) — they are not reasoning requests. This is why the "find
papers" stage is almost free.
"""
from __future__ import annotations

import datetime as dt
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Callable

from . import config, storage

# --- OpenRouter limits (see https://openrouter.ai/docs/api-reference/limits) ---
FREE_RPM = 20              # requests/min for :free models
FREE_RPD = 1000            # requests/UTC day for :free models
# Reserve 2 requests/min and 60 requests/day for regular chat + unusual work.
RPM_MARGIN = 2
DEFAULT_CHAT_RESERVE = 60
QUOTA_ENDPOINT = "https://openrouter.ai/api/v1/key"


# ============================ catalog model ============================

@dataclass(frozen=True)
class ModelInfo:
    """Specs of one model. Very important: maximum context/output vary widely
    (8192 tokens for lfm-2.5 vs 460800 for dots-3-note) — sending more, the
    provider truncates or errors, and that request still costs quota."""
    id: str
    name: str
    context: int
    max_out: int
    vision: bool = False
    note: str = ""
    intelligence_score: float | None = None
    intelligence_index_version: int | None = None
    verified_on: str = ""
    chat_eligible: bool = True
    reasoning_required: bool = False
    reasoning_efforts: tuple[str, ...] = ()
    canonical_id: str = ""


# Catalog of :free models — specs taken from GET /api/v1/models and ACTUALLY TESTED.
#
# Excluded, recorded here so they are not added by mistake:
# - `thinkingmachines/inkling:free` (and inkling-small): exists, nice specs
#   (ctx 1M, accepts audio) but OpenRouter returns 403 for every ordinary call —
#   "only available on agentic harnesses… plug it into a coding agent or
#   productivity app". Only usable if the app is on their harness list.
# - The `nvidia/nemotron-3-*:free` line: excluded per user request — old training
#   data, weaker code and reasoning than the remaining choices.
# - `z-ai/glm-5.2:free`: DIED on 2026-10-07 (no longer in /models, only the paid
#   version remains) — already replaced with gemma/apodex in every role.
# Live refresh 2026-11-15. Intelligence scores below use AA Index v5;
# historical scores in older entries/comments used the retired index version.
# New unscored models are fallbacks, not assumed stronger because of context size.
FREE_MODELS: dict[str, ModelInfo] = {m.id: m for m in [
    ModelInfo("inclusionai/ling-3.2-flash:free", "Ling 3.2 Flash",
              1_048_576, 262_144, vision=True, verified_on="2026-11-15",
              note="AA v5 unscored; live OK, cost 0; switchable reasoning; "
                   "1M-context general/vision fallback"),
    ModelInfo("liquid/lfm-3-1.7b:free", "LFM3-1.7B",
              262_144, 8_192, verified_on="2026-11-15",
              note="AA v5 unscored; live OK, cost 0; mandatory reasoning; "
                   "8k output, short-work fallback only"),
    # ---- slot 1: user decision 2026-10-23 ----
    # Replaced minimax-m3.1-flash (removed from the pool the same day, user
    # request). Brand-new coding-agent MoE (40B total, ~2.5B active); not scored
    # by Artificial Analysis yet. Specs live from GET /api/v1/models 2026-10-23:
    # 262k ctx / 235k out, pricing 0/0.
    # IMPORTANT: reasoning is MANDATORY on this endpoint (reasoning.mandatory =
    # true) — effort="none" gets a 400. services.py pre-seeds it into
    # _NO_DISABLE_REASONING so every call goes out with effort="low" at once
    # instead of burning one request on the 400 → retry dance.
    ModelInfo("recursive/flint-v1.0:free", "Recursive Flint v1.0",
              262_144, 235_929,
              note="no AA score yet (added 2026-10-23, user decision); 40B-A2.5B "
                   "coding-agent MoE, mandatory reasoning, 235k output — slot 1 "
                   "everywhere, replaces minimax-m3.1-flash"),
    # 26.5 — best measured :free model in the pool. Live specs from
    # GET /api/v1/models (the old 262k/32k figures were stale): 1M ctx / 131k out.
    ModelInfo("nvidia/nemotron-3.5-super-vl:free", "Nemotron 3.5 Super VL",
              1_000_000, 131_072, vision=True,
               intelligence_score=14, intelligence_index_version=5,
               verified_on="2026-12-04",
               note="AA v5 14, 412 tok/s (2026-12-04); strongest scored callable model in this pool; "
                   "vision handles figures; writer/reporter primary"),
    # 22.9 — 550B-A55B MoE, 1M ctx: reads a whole long report without truncating.
    ModelInfo("nvidia/nemotron-3-ultra-550b-a55b:free", "Nemotron 3 Ultra 550B",
              1_000_000, 65_536,
               intelligence_score=12, intelligence_index_version=5,
               verified_on="2026-12-04",
               note="AA v5 12, 258 tok/s (2026-12-04); 1M context; keep behind dots by prior user decision"),
    # 12.9 — 1M ctx, 65k out: the fast/cheap choice for short work.
    ModelInfo("nvidia/nemotron-3.5-lightning:free", "Nemotron 3.5 Lightning",
              1_000_000, 65_536,
               intelligence_score=6, intelligence_index_version=5,
               verified_on="2026-12-04",
               note="AA v5 6, 343 tok/s (2026-12-04) — 1M ctx; live probe 2026-10-18: ALIVE but 25.7s cold "
                   "(super-vl 1.4s), so it is a fallback for short work, not the fast path"),
    # 9.9 — code specialist: AA's headline index is general, so a code-tuned
    # model stays first for code roles (measured 4/4 code turns in the app).
    ModelInfo("cohere/north-mini-code:free", "North Mini Code", 256_000, 64_000,
              intelligence_score=3.4, intelligence_index_version=5,
              verified_on="2026-11-15",
              note="AA v5 3.4 general; code-specialized and 4/4 in historical runs; "
                   "code fallback"),
    # 8.4 — only 8k output: extraction/short answers only.
    ModelInfo("liquid/lfm-2.5-2.6b:free", "LFM2.5-2.6B", 65_536, 8_192,
              note="AA 8.4, ONLY returns 8k tokens — cannot write long pieces; "
                   "last resort"),
    # ---- not scored by AA: ranked after every measured model ----
    # BENCHMARK RECORD for dots-3-note (looked up 2026-10-18, before the pool
    # was re-ranked — it is the model the old pool led with):
    #   * No independent score: AA's feed has 704 rows and ZERO contain "dots";
    #     OpenRouter's /benchmarks (100 rows) has no dots row either.
    #   * Vendor (Dots Studio / Xiaohongshu): IMO 2026 42/42 gold — but scored by
    #     an INTERNAL branch + a custom harness, not by this open checkpoint.
    #     ARC-AGI-3: TEMPO +31.5% vs baseline, +20.6% vs GRPO. They also publish
    #     two benchmarks of their own: VibeSearchBench (Claude Opus 5 only ~31)
    #     and VibeLifeBench (all 7 top models fail).
    #   * Community tests: coding "fails broadly" (browser OS/calculator/terminal/
    #     3D demo), infinite output loops under strict formatting, API unstable
    #     ("thinks, then returns nothing"); basic logic (24-point, lock) passes.
    #   => No independent score, so it does not lead any role. User decision
    #      2026-10-18: it still ranks ABOVE nemotron-3-ultra (slot 2 in every
    #      chain ultra appears in) — 460k output + 7/7 stability in this app.
    ModelInfo("dots-studio/dots-3-note-preview:free", "Dots3-Note Preview", 512_000, 460_800,
              vision=True, note="no AA score (verified 2026-10-18); 7/7 stable in real "
                                "runs and the largest output (460k) — slot 2, above "
                                "nemotron-3-ultra by user decision"),
    ModelInfo("xingchen-agi/xing4.0-29b-a4b:free", "Xing 4.0 29B-A4B", 262_144, 235_929,
              note="not scored by AA; 235k output fits long-writing fallback"),
    ModelInfo("poolside/laguna-s-2.1:free", "Laguna S 2.1 (Poolside)", 262_144, 32_768,
              note="not scored by AA; code backup"),
    ModelInfo("poolside/laguna-xs-2.1:free", "Laguna XS 2.1 (Poolside)", 262_144, 32_768,
              note="not scored by AA; newest coding agent 33B-A3B — code backup")]}
# Excluded on purpose, recorded so they are not re-added:
# - `thinkingmachines/inkling:free` / `inkling-small` (AA 25.7 — the 2nd highest
#   free score!) — OpenRouter returns 403 for every ordinary call: "only
#   available on agentic harnesses". Unusable here, however good the score.
# - `nvidia/nemotron-3.5-content-safety` (classifier, not a chat model),
#   `nvidia/nemotron-3-nano-omni` (unmeasured, weaker line).
# - `z-ai/glm-5.2:free` died 2026-10-07; gemma-4 removed 2026-10-17 (repeated 429).

# Priority order per role — REDESIGNED 2026-10-18 around the benchmark score.
#
# Rule: slot 1 = the highest Artificial Analysis intelligence index among the
# :free models, slot 2 = dots-3-note (user decision 2026-10-18: it outranks
# nemotron-3-ultra everywhere — 460k output + 7/7 stability beat ultra's 22.9
# in this app's real runs), then the remaining measured models. Measured that
# day through the app's own AA feed (Benchmarks page → Artificial Analysis tab):
#
#   42.4  minimax/minimax-m3.1-flash      1M ctx / 512k out, reasoning_effort
#   26.5  nvidia/nemotron-3.5-super-vl     1M ctx / 131k out, vision
#   25.7  thinkingmachines/inkling-small   EXCLUDED — 403 on ordinary calls
#   22.9  nvidia/nemotron-3-ultra-550b     1M ctx / 65k out
#   12.9  nvidia/nemotron-3.5-lightning    1M ctx / 65k out
#   12.8  nvidia/nemotron-3-super-120b     262k / 235k (not pooled: dots/xing cover long output)
#    9.9  cohere/north-mini-code          code-specialized, 4/4 in real runs
#    8.4  liquid/lfm-2.5-2.6b             only 8k output → short work only
#    n/a  dots-3-note (7/7 stable), xing4.0, laguna-s/xs — not scored by AA
#
# dots-3-note led every reasoning role before this change. Its benchmarks were
# looked up on 2026-10-18 before re-ranking (full record in its catalog entry):
# AA has no row for it (704 rows, 0 matches), OpenRouter's benchmark feed has
# none either, its IMO 42/42 came from an internal branch + custom harness (not
# this checkpoint), and community tests report broken coding and infinite output
# loops. It therefore does not lead any role. The user then decided it must still
# rank ABOVE nemotron-3-ultra (slot 2 everywhere ultra appears): 460k output and
# 7/7 stability in this app outweigh ultra's 22.9 benchmark score.
#
# Every role still needs ≥2 choices: free models 429 under load, and the whole
# pool shares one 1,000-request/day quota, so a fallback chain is the safety net.
ROLE_MODELS: dict[str, list[str]] = {
    # lookup: runs often, short output — the strongest model is also the
    # fastest in the live probe (1.4s vs 25.7s for "lightning")
    "search": ["recursive/flint-v1.0:free",
               "nvidia/nemotron-3.5-super-vl:free",
               "nvidia/nemotron-3.5-lightning:free",
               "liquid/lfm-2.5-2.6b:free"],
    # Extraction: the QUALITY GATE of the whole run — a weak model here keeps
    # off-topic papers and the report follows (seen: 14 candidates → kept 2, one
    # about healthcare). Highest-scored model, never lfm.
    "extract": ["recursive/flint-v1.0:free",
                "nvidia/nemotron-3.5-super-vl:free",
                "dots-studio/dots-3-note-preview:free",
                "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # method synthesis: read many abstracts + write long
    "synthesize": ["recursive/flint-v1.0:free",
                   "nvidia/nemotron-3.5-super-vl:free",
                   "dots-studio/dots-3-note-preview:free",
                   "nvidia/nemotron-3-ultra-550b-a55b:free",
                   "xingchen-agi/xing4.0-29b-a4b:free"],
    # planning + critic: structured JSON / markdown.
    # Measured 2026-09-26 with the exact planner prompt: the reasoning parameter
    # decides success or failure — effort=low → 27s, 6,290 chars (success);
    # no parameter → 33s, reasoning 12,665 chars → empty (broken). Always send
    # an explicit effort (see _reasoning_field + FALLBACK_EFFORT in services.py).
    "planner": ["recursive/flint-v1.0:free",
                "nvidia/nemotron-3.5-super-vl:free",
                "dots-studio/dots-3-note-preview:free",
                "nvidia/nemotron-3-ultra-550b-a55b:free"],
    "critic": ["recursive/flint-v1.0:free",
               "nvidia/nemotron-3.5-super-vl:free",
               "dots-studio/dots-3-note-preview:free",
               "nvidia/nemotron-3-ultra-550b-a55b:free"],
    "analyst": ["recursive/flint-v1.0:free",
                "nvidia/nemotron-3.5-super-vl:free",
                "dots-studio/dots-3-note-preview:free",
                "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # code: the score rule wins now — M3.1 Flash is 32 points above the code
    # specialist (42.4 vs 9.9); north-mini-code stays as the code-tuned fallback,
    # then laguna. The sandbox's repair loop covers code defects.
    "coder": ["recursive/flint-v1.0:free",
              "cohere/north-mini-code:free",
              "nvidia/nemotron-3.5-super-vl:free",
              "poolside/laguna-s-2.1:free",
              "poolside/laguna-xs-2.1:free"],
    "runner": ["recursive/flint-v1.0:free",
               "cohere/north-mini-code:free",
               "nvidia/nemotron-3.5-super-vl:free",
               "poolside/laguna-s-2.1:free",
               "poolside/laguna-xs-2.1:free"],
    # reporting: super-vl writes 131k, dots 460k, ultra 65k as the tail
    # Live MT-Bench article audit: mandatory-reasoning flint repeatedly
    # exhausted its output allowance or hit 150s deadlines on long drafts.
    # super-vl completed the same writer stage in 7-37s without reasoning
    # consuming the answer budget. Keep flint available as a fallback.
    "reporter": ["nvidia/nemotron-3.5-super-vl:free",
                 "recursive/flint-v1.0:free",
                 "dots-studio/dots-3-note-preview:free",
                 "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # ---- DAG diagram (crew_graph.py) ----
    # manager: roadmap JSON + large context → strongest model, 1M ctx
    "manager": ["recursive/flint-v1.0:free",
                "nvidia/nemotron-3.5-super-vl:free",
                "dots-studio/dots-3-note-preview:free",
                "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # data: synthesize from tools, short output — same reason as search:
    # super-vl measured faster AND stronger than lightning on 2026-10-18
    "data": ["recursive/flint-v1.0:free",
             "nvidia/nemotron-3.5-super-vl:free",
             "nvidia/nemotron-3.5-lightning:free",
             "liquid/lfm-2.5-2.6b:free"],
    # evidence: anti-hallucination gate — faithful reading, sentence↔quote JSON
    "evidence": ["recursive/flint-v1.0:free",
                 "nvidia/nemotron-3.5-super-vl:free",
                 "dots-studio/dots-3-note-preview:free",
                 "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # idea: long text, finds patterns and gaps
    "idea": ["recursive/flint-v1.0:free",
             "nvidia/nemotron-3.5-super-vl:free",
             "dots-studio/dots-3-note-preview:free",
             "nvidia/nemotron-3-ultra-550b-a55b:free",
             "xingchen-agi/xing4.0-29b-a4b:free"],
    # writer/reviewer: 1M context reads the whole report + figures without truncating
    "writer": ["nvidia/nemotron-3.5-super-vl:free",
               "recursive/flint-v1.0:free",
               "dots-studio/dots-3-note-preview:free",
               "nvidia/nemotron-3-ultra-550b-a55b:free",
               "xingchen-agi/xing4.0-29b-a4b:free"],
    "reviewer": ["recursive/flint-v1.0:free",
                 "nvidia/nemotron-3.5-super-vl:free",
                 "dots-studio/dots-3-note-preview:free",
                 "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # synthesizer: reads many abstracts + contracts + evidence; 1M ctx helps
    "synthesizer": ["recursive/flint-v1.0:free",
                    "nvidia/nemotron-3.5-super-vl:free",
                    "dots-studio/dots-3-note-preview:free",
                    "nvidia/nemotron-3-ultra-550b-a55b:free",
                    "xingchen-agi/xing4.0-29b-a4b:free"],
    # ---- Tiered model selection (Idea 6) ----
    "taxonomy": ["recursive/flint-v1.0:free",
                 "nvidia/nemotron-3.5-super-vl:free",
                 "cohere/north-mini-code:free"],
    "deep_reader": ["recursive/flint-v1.0:free",
                    "nvidia/nemotron-3.5-super-vl:free",
                    "dots-studio/dots-3-note-preview:free",
                    "nvidia/nemotron-3-ultra-550b-a55b:free"],
    "verifier": ["recursive/flint-v1.0:free",
                 "nvidia/nemotron-3.5-super-vl:free",
                 "dots-studio/dots-3-note-preview:free",
                 "nvidia/nemotron-3-ultra-550b-a55b:free"],
    "reflection": ["recursive/flint-v1.0:free",
                   "nvidia/nemotron-3.5-super-vl:free",
                   "dots-studio/dots-3-note-preview:free",
                   "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # inventory is pure code (0 requests) so it is NOT in ROLE_MODELS —
    # tests require every role to have ≥2 models; [] would fail the collection.
    "judge": ["recursive/flint-v1.0:free",
              "nvidia/nemotron-3.5-super-vl:free",
              "dots-studio/dots-3-note-preview:free",
              "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # analyzer (M3): batch metadata extraction + claims cross-checking — JSON
    "analyzer": ["recursive/flint-v1.0:free",
                 "nvidia/nemotron-3.5-super-vl:free",
                 "dots-studio/dots-3-note-preview:free",
                 "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # QC & polish (2026-10-17): same ranking rule
    "polish": ["recursive/flint-v1.0:free",
               "nvidia/nemotron-3.5-super-vl:free",
               "dots-studio/dots-3-note-preview:free",
               "nvidia/nemotron-3-ultra-550b-a55b:free"],
    "polish_reviewer": ["recursive/flint-v1.0:free",
                        "nvidia/nemotron-3.5-super-vl:free",
                        "dots-studio/dots-3-note-preview:free",
                        "nvidia/nemotron-3-ultra-550b-a55b:free"],
}

# 2026-11-15: preserve proven primaries (Flint; Super VL for writing) and
# historical dots-before-ultra preference. New models have no AA v5 score:
# rank their fallback positions by role fit, not an invented intelligence score.
for _role, _chain in ROLE_MODELS.items():
    _chain[2:2] = ["inclusionai/ling-3.2-flash:free"]
    if _role in {"search", "data", "taxonomy", "analyzer"}:
        _chain.append("liquid/lfm-3-1.7b:free")

# User decision 2026-12-04: remove Particle; Super VL leads the remaining scored
# free models in both AA v5 intelligence and published output speed.
for _role, _chain in ROLE_MODELS.items():
    _preferred = [config.DEFAULT_MODEL]
    ROLE_MODELS[_role] = _preferred + [mid for mid in _chain if mid not in _preferred]

_BUNDLED_FREE_MODELS = dict(FREE_MODELS)
_DEFAULT_ROLE_MODELS = {role: list(models) for role, models in ROLE_MODELS.items()}

# Same benchmark version only. None means not evaluated, never score zero.
# This informational ranking does not override role-specific operational order.
def intelligence_ranking() -> list[ModelInfo]:
    return sorted(FREE_MODELS.values(), key=lambda m: (
        m.intelligence_score is None,
        -(m.intelligence_score if m.intelligence_score is not None else 0),
        m.id,
    ))


ROLE_LABEL = {
    "search": "Literature Search", "extract": "Extractor", "synthesize": "Method Synthesizer",
    "planner": "Planner", "critic": "Critic", "analyst": "Results Analysis",
    "coder": "Coder", "runner": "Runner", "reporter": "Reporter",
    "manager": "Research Manager", "data": "Data Collection",
    "evidence": "Evidence Verification", "synthesizer": "Knowledge Synthesizer",
    "idea": "Hypothesis Ideas", "writer": "Reporter", "reviewer": "Critic",
    # New roles (Phase 2-3) — inventory is pure code so it has no role label
    "taxonomy": "Paper Taxonomy", "deep_reader": "Deep Reader",
    "verifier": "Citation Verifier", "reflection": "Reflection",
    "judge": "Judge", "analyzer": "Metadata Extractor",
    "polish": "Report Fixer", "polish_reviewer": "Quality Reviewer",
}

# Thinking level per role. Reasoning tokens count toward max_tokens, and are also
# paid/quota-consuming tokens — so only enable "low" for exactly the 3 jobs that truly need
# thinking (experiment design, scoring, results analysis); everything else is fully off.
ROLE_EFFORT = {
    "search": "none", "extract": "none", "synthesize": "none",
    "planner": "low", "critic": "low", "analyst": "low",
    "coder": "none", "runner": "none", "reporter": "none",
    "manager": "none", "data": "none", "evidence": "none", "synthesizer": "none",
    "idea": "none", "writer": "none", "reviewer": "low",
    # New roles
    "taxonomy": "none", "deep_reader": "none", "verifier": "low",
    "reflection": "low", "judge": "low", "analyzer": "none",
    "polish": "none", "polish_reviewer": "low",
}

# ============================ free model auto-discovery ============================

MODELS_ENDPOINT = "https://openrouter.ai/api/v1/models"
# Exact exclusions apply even to bundled entries and old persisted catalogs.
BLOCKED_MODEL_IDS = {
    "particle-ai/particle-1:free":
        "Removed by user 2026-12-04 after reproduced upstream shared-pool rate limiting.",
    "baidu/ernie-5.5-flash-preview:free":
        "Removed 2026-12-04: 29 busy responses plus empty, timeout and truncated "
        "outputs across the retained matched-writing studies v2-v5.",
}
# Prefixes never auto-added (even if the API still lists them):
# - inkling: 403 for ordinary calls; - nemotron-3*: excluded per user request.
BLOCKED_MODEL_PREFIXES = ("minimax/", "particle-ai/", "thinkingmachines/inkling", "nvidia/nemotron-3-",
                          # gemma-4 26B/31B: removed 2026-10-17 after repeated 429s.
                          # Blocked here too so a manual rediscovery cannot bring
                          # back the exact models the user deleted.
                          "google/gemma-4")


def model_is_blocked(model: str) -> bool:
    # Explicitly curated Ultra remains permitted despite the broader family block.
    return (model in BLOCKED_MODEL_IDS or model.startswith("minimax/") or
            (model not in _BUNDLED_FREE_MODELS
             and any(model.startswith(prefix) for prefix in BLOCKED_MODEL_PREFIXES)))


def _price_is_free(pricing: dict) -> bool:
    """Only 0/0 pricing counts as free. A missing key or None does NOT count as free — a
    paid model that the API omits pricing for, if it slips into the pool, the crew burns money/403."""
    if not isinstance(pricing, dict):
        return False
    if "prompt" not in pricing or "completion" not in pricing:
        return False
    # Optional price fields are provider-version-dependent. If a price is
    # advertised at all, it must be an explicit finite zero, not missing data,
    # a negative number or an unfamiliar fee quietly ignored by this edition.
    for key, value in pricing.items():
        if not isinstance(key, str) or not key or key != key.strip():
            return False
        if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
            return False
        try:
            price = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return False
        if not price.is_finite() or price != 0 or price.is_signed():
            return False
    return True


class OpenRouterOperationStopped(RuntimeError):
    """The caller stopped waiting for a provider metadata request."""


_METADATA_HTTP_SLOTS = threading.BoundedSemaphore(2)


def _bounded_openrouter_metadata(get_payload, *, deadline, should_stop=None):
    """Bound caller time even if a metadata connection or DNS remains blocked."""
    def remaining():
        if should_stop is not None and should_stop():
            raise OpenRouterOperationStopped("Stopped before the OpenRouter metadata request completed.")
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("OpenRouter metadata request exceeded its time limit.")
        return left

    while not _METADATA_HTTP_SLOTS.acquire(timeout=min(0.05, remaining())):
        pass
    done = threading.Event()
    result = {}

    def fetch():
        try:
            remaining()
            result["value"] = get_payload()
        except Exception as exc:
            result["error"] = exc
        finally:
            _METADATA_HTTP_SLOTS.release()
            done.set()

    try:
        threading.Thread(target=fetch, daemon=True, name="ailabs-openrouter-metadata").start()
    except BaseException:
        _METADATA_HTTP_SLOTS.release()
        raise
    while not done.wait(min(0.05, remaining())):
        pass
    remaining()
    if "error" in result:
        raise result["error"]
    return result["value"]


def discover_free_models(fetcher=None, *, include_existing: bool = False,
                         deadline: float | None = None, should_stop=None,
                         require_valid_listing: bool = False) -> dict[str, ModelInfo]:
    """Read the complete live free-model catalog from GET /api/v1/models.

    Only accepts `:free` ids + prompt/completion pricing both 0 + context > 0, and skips
    `BLOCKED_MODEL_PREFIXES`. `fetcher` lets tests inject fake data without touching the network.
    Pass ``include_existing=True`` for a full synchronization snapshot. The default
    preserves the legacy discovery API, which returns only newly listed models.
    A malformed/error response raises instead of looking like a successful empty catalog.
    """
    import requests
    if fetcher:
        raw = fetcher()
    else:
        def fetch():
            response = requests.get(MODELS_ENDPOINT, timeout=(5, 10), allow_redirects=False)
            try:
                response.raise_for_status()
                if isinstance(response.status_code, int) and 300 <= response.status_code < 400:
                    raise ValueError("OpenRouter model catalog unexpectedly redirected.")
                return response.json()
            except requests.RequestException:
                raise requests.HTTPError("OpenRouter catalog metadata request failed.") from None
            finally:
                response.close()

        raw = _bounded_openrouter_metadata(fetch, deadline=deadline or time.monotonic() + 15,
                                           should_stop=should_stop)
    if isinstance(raw, dict):
        items = raw.get("data")
        if not isinstance(items, list):
            raise ValueError("OpenRouter returned an invalid model catalog.")
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError("OpenRouter returned an invalid model catalog.")
    if require_valid_listing and not any(
            isinstance(item, dict) and isinstance(item.get("id"), str)
            and bool(item["id"].strip()) and isinstance(item.get("pricing"), dict)
            and {"prompt", "completion"}.issubset(item["pricing"])
            for item in items):
        raise ValueError("OpenRouter returned no valid catalog rows; the prior snapshot was kept.")
    found: dict[str, ModelInfo] = {}
    seen = set()
    for m in items:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str):
            continue
        mid = m["id"]
        if mid in seen:
            # Conflicting rows for one exact ID are not evidence of a free route.
            found.pop(mid, None)
            continue
        seen.add(mid)
        if not mid.endswith(":free"):
            continue
        if not include_existing and mid in FREE_MODELS:
            continue
        if (mid != mid.strip() or len(mid) > 256 or any(c.isspace() or ord(c) < 32 for c in mid)
                or model_is_blocked(mid)):
            continue
        if not _price_is_free(m.get("pricing") or {}):
            continue
        try:
            ctx = int(m.get("context_length") or 0)
        except (TypeError, ValueError):
            ctx = 0
        if ctx <= 0:
            continue
        top_provider = m.get("top_provider") or {}
        if not isinstance(top_provider, dict):
            raise ValueError("OpenRouter returned invalid provider limits.")
        if "pricing" in top_provider and not _price_is_free(top_provider["pricing"]):
            continue
        try:
            mx = int(top_provider.get("max_completion_tokens") or 0)
        except (TypeError, ValueError):
            mx = 0
        if mx <= 0:
            mx = min(ctx, max(ctx // 8, 8192), 32768)
        known = FREE_MODELS.get(mid) or _BUNDLED_FREE_MODELS.get(mid)
        ranking = _BUNDLED_FREE_MODELS.get(mid) or known
        supported = m.get("supported_parameters")
        chat_eligible = (not m.get("alias_target") and not mid.startswith("~") and
                        (not isinstance(supported, list) or not supported
                         or bool({p for p in supported if isinstance(p, str)}
                                 & {"max_tokens", "max_completion_tokens", "temperature",
                                    "response_format", "top_p"})))
        architecture = m.get("architecture") or {}
        if not isinstance(architecture, dict):
            raise ValueError("OpenRouter returned invalid model architecture.")
        modalities = architecture.get("input_modalities")
        output_modalities = architecture.get("output_modalities")
        if output_modalities is not None and (not isinstance(output_modalities, list)
                or any(not isinstance(value, str) for value in output_modalities)
                or "text" not in output_modalities):
            chat_eligible = False
        if isinstance(modalities, list) and "text" not in modalities:
            chat_eligible = False
        reasoning = m.get("reasoning") or {}
        if not isinstance(reasoning, dict):
            raise ValueError("OpenRouter returned invalid reasoning capabilities.")
        efforts = reasoning.get("supported_efforts") or []
        if not isinstance(efforts, list) or any(not isinstance(value, str) for value in efforts):
            raise ValueError("OpenRouter returned invalid reasoning efforts.")
        canonical = m.get("canonical_slug") or ""
        if (not isinstance(canonical, str) or len(canonical) > 256
                or any(c.isspace() or ord(c) < 32 for c in canonical)):
            continue
        name = m.get("name")
        label = name if isinstance(name, str) and name.strip() else mid
        found[mid] = ModelInfo(mid, " ".join(label.split())[:256], ctx, mx,
                               vision=("image" in modalities if isinstance(modalities, list)
                                       else bool(known and known.vision)),
                               note=(ranking.note if ranking else
                                      "auto-discovered from /models — not separately measured"),
                               intelligence_score=ranking.intelligence_score if ranking else None,
                               intelligence_index_version=(ranking.intelligence_index_version
                                                            if ranking else None),
                               verified_on=ranking.verified_on if ranking else "",
                               chat_eligible=chat_eligible,
                               reasoning_required=reasoning.get("mandatory") is True,
                               reasoning_efforts=tuple(efforts), canonical_id=canonical)
    return found


_MERGE_LOCK = threading.Lock()


def merge_discovered(found: dict[str, ModelInfo]) -> list[str]:
    """Add new models to the catalog + the end of every backup row. Returns the newly added ids.

    Unknown models only stand at the end of the row so they never contest measured slots; the
    403/404/400 skip mechanism of `Crew.ask` prunes models that cannot be called (costs at
    most 1 request to find out).
    """
    with _MERGE_LOCK:
        added = [mid for mid in (found or {}) if mid not in FREE_MODELS
                 and not model_is_blocked(mid)]
        for mid in added:
            FREE_MODELS[mid] = found[mid]
        for lst in ROLE_MODELS.values():
            for mid in added:
                if mid not in lst and FREE_MODELS[mid].chat_eligible:
                    lst.append(mid)
        return added


def reconcile_free_models(found: dict[str, ModelInfo]) -> dict[str, list[str]]:
    """Replace the live catalog with a successfully fetched snapshot.

    In contrast to ``merge_discovered``, this also removes models no longer returned
    by OpenRouter and prunes them from role fallbacks. Callers must only pass a
    validated, successful catalog response; an API error must never prune the cache.
    """
    global FREE_MODELS
    if not isinstance(found, dict):
        raise ValueError("A complete model catalog is required.")
    if any(not isinstance(mid, str) or not isinstance(info, ModelInfo)
           or info.id != mid or not mid.endswith(":free")
           or model_is_blocked(mid) or info.context <= 0 or info.max_out <= 0
           for mid, info in found.items()):
        raise ValueError("The model catalog contains an invalid or blocked model.")
    with _MERGE_LOCK:
        previous = set(FREE_MODELS)
        current = set(found)
        removed = sorted(previous - current)
        added = sorted(current - previous)
        # Publish a fresh dictionary so readers holding the old snapshot can finish.
        FREE_MODELS = dict(found)
        for role in ROLE_MODELS:
            models = _DEFAULT_ROLE_MODELS.get(role, ROLE_MODELS[role])
            ROLE_MODELS[role] = [mid for mid in models
                                 if mid in found and found[mid].chat_eligible]
            if not ROLE_MODELS[role]:
                ROLE_MODELS[role] = [mid for mid, info in found.items() if info.chat_eligible]
        return {"added": added, "removed": removed}


def auto_refresh_models() -> list[str]:
    """Scan once at app startup. No network / disabled in Settings / running tests →
    silently skipped, the app continues with the hardcoded list in this file.

    A successful response reconciles additions and removals. Network/API failures
    leave the last usable catalog untouched. New models are selectable in Labs but
    are not silently assigned to every role.
    """
    if os.environ.get("NEWSREPORTS_NO_AUTO_MODEL_REFRESH"):
        return []
    try:
        if storage.get_api_provider() != "openrouter" or not storage.get_setting("models_auto_refresh", True):
            return []
    except Exception:
        return []
    try:
        from . import model_catalog
        changes = model_catalog.sync_catalog(automatic=True)
        return changes["added"]
    except Exception:
        return []


def refresh_models_async() -> None:
    """Called at startup: scan in the background, do not block the UI."""
    threading.Thread(target=auto_refresh_models, daemon=True).start()


def utc_date(now: float | None = None) -> str:
    return dt.datetime.utcfromtimestamp(now if now is not None else time.time()).date().isoformat()


def next_reset_dt(now: float | None = None) -> dt.datetime:
    """When the quota resets (00:00 UTC) — to tell the user how long until it is back."""
    now = now if now is not None else time.time()
    d = dt.datetime.utcfromtimestamp(now)
    return dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc) + dt.timedelta(days=1)


def reset_countdown(now: float | None = None) -> str:
    """'07:00 UTC (6h12 left)' — shared by the out-of-quota message and the Crew page."""
    nxt = next_reset_dt(now)
    now_utc = (dt.datetime.utcfromtimestamp(now) if now is not None
               else dt.datetime.now(dt.timezone.utc)).replace(tzinfo=dt.timezone.utc)
    h, m = divmod(max(0, int((nxt - now_utc).total_seconds())), 3600)
    return f"{nxt:%H:%M} UTC ({h}h{m // 60:02d} left)"


class BudgetExhausted(RuntimeError):
    """Out of daily quota — stop the whole run, not an error worth retrying."""


class Budget:
    """Request throttle. Shared by the AI page and the crew (hence the lock)."""

    def __init__(self, clock: Callable[[], float] | None = None,
                 sleep: Callable[[float], None] | None = None):
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._lock = threading.Lock()
        self._recent: deque[float] = deque()      # timestamps of recent requests
        self._day: str = utc_date()
        self._scope: str | None = None
        self._quota_serial = 0
        self._quota_applied = 0
        self._local = _new_usage()                # local count for today
        self._server_used: int | None = None      # real number from /api/v1/key
        self._server_limit: int | None = None
        self._server_local_calls = 0              # local count at the last server sync
        self._server_floor = 0                    # lower bound from the same scope/day
        self._chat_reserve = int(storage.get_setting("crew_chat_reserve", DEFAULT_CHAT_RESERVE))
        self._day_cap = int(storage.get_setting("crew_day_cap", FREE_RPD))
        self._waited = 0.0                        # total number of seconds spent waiting
        self._cooldown: dict[str, float] = {}     # model → unlock time (sandbox clock)
        self._save_failed = False                 # whether writing store.json failed
        self._save_err = ""
        self._load_day()

    # ---------- save/load ----------
    def _load_day(self):
        self._day = utc_date()
        self._scope = storage.openrouter_quota_scope()
        self._local = (storage.get_usage(self._day, scope=self._scope) if self._scope else {}) or _new_usage()

    def _save_day(self):
        """Save stats. Do NOT swallow errors silently: losing the count means the app
        thinks 1000 requests remain when they are actually gone → the user must be told."""
        try:
            if self._scope is not None:
                storage.save_usage(self._day, self._local, scope=self._scope)
            self._save_failed = False
            self._save_err = ""
        except Exception as e:  # noqa: BLE001
            self._save_failed = True
            self._save_err = f"{type(e).__name__}: {e}"[:200]

    def _roll_day(self):
        """New UTC day → recount from 0 and clear the per-minute window.

        Using the UTC day off the machine clock is safe enough: if it is off, `refresh_quota()`
        refetches the real server number (and we always take the max of both sources).
        """
        today = utc_date()
        scope = storage.openrouter_quota_scope()
        if (today, scope) != (self._day, self._scope):
            self._day, self._scope = today, scope
            self._local = (storage.get_usage(today, scope=scope) if scope else {}) or _new_usage()
            self._server_used = self._server_limit = None
            self._server_local_calls = 0
            self._server_floor = 0
            self._recent.clear()
            self._cooldown.clear()
            self._waited = 0.0
            self._save_failed = False
            self._save_err = ""

    # ---------- queries ----------
    @property
    def day_used(self) -> int:
        with self._lock:
            self._roll_day()
            return self._effective_used()

    def _effective_used(self) -> int:
        """Caller holds the lock; add requests made since the server reading."""
        local = int(self._local.get("calls", 0))
        if self._server_used is None:
            return local
        return max(local, self._server_floor + max(0, local - self._server_local_calls))

    @property
    def day_cap(self) -> int:
        if self._server_limit:
            return min(self._day_cap, int(self._server_limit))
        return self._day_cap

    @property
    def crew_cap(self) -> int:
        """The crew's own cap = day limit minus the share reserved for chat."""
        return max(0, self.day_cap - self._chat_reserve)

    def remaining(self, kind: str = "crew") -> int:
        with self._lock:
            self._roll_day()
            cap = self.crew_cap if kind == "crew" else self.day_cap
            return max(0, cap - self._effective_used())

    def snapshot(self) -> dict:
        with self._lock:
            self._roll_day()
            u = dict(self._local)
            recent = len(self._recent)
            used = self._effective_used()
            cap = self.day_cap
            crew_cap = self.crew_cap
            day = self._day
            provider_active = self._scope is not None
            server_used, server_limit = self._server_used, self._server_limit
        calls = int(u.get("calls", 0))
        by_model = dict(u.get("by_model") or {})
        by_stage = dict(u.get("by_stage") or {})
        by_role = dict(u.get("by_role") or {})
        return {
            "date_utc": day,
            "openrouter_active": provider_active,
            "quota_source": "unavailable" if not provider_active else "server+local" if server_used is not None else "local-only",
            "calls": calls,
            "day_used": used,
            "day_remaining": max(0, cap - used),
            "cap": cap,
            "used_pct": round(100 * used / max(1, cap)),
            "server_used": server_used,
            "server_remaining": (None if server_used is None or not server_limit
                                 else max(0, int(server_limit) - server_used)),
            "chat_reserve": self._chat_reserve,
            "crew_cap": crew_cap,
            "crew_remaining": max(0, crew_cap - used),
            "rpm_used": recent,
            "rpm_limit": FREE_RPM,
            "waited_s": round(self._waited, 1),
            "by_model": by_model,
            "by_stage": by_stage,
            "by_role": by_role,
            "tokens_in": int(u.get("tokens_in", 0)),
            "tokens_out": int(u.get("tokens_out", 0)),
            "fails": int(u.get("fails", 0)),
            "cooldown": dict(self._cooldown),
            "save_failed": self._save_failed,
            "save_error": self._save_err,
            "reset_at_utc": next_reset_dt().strftime("%Y-%m-%d %H:%M UTC"),
        }

    # ---------- sync with real numbers ----------
    def refresh_quota(self) -> dict:
        """Refresh only the active OpenRouter revision; a Custom key is never accepted."""
        import requests

        with self._lock:
            credential = storage.openrouter_quota_credential()
            self._roll_day()
            if self._scope != credential.scope:
                raise RuntimeError("OpenRouter credential changed before quota refresh.")
            request_day = self._day
            local_at_sync = int(self._local.get("calls", 0))
            usage_floor_at_sync = self._effective_used()
            self._quota_serial += 1
            serial = self._quota_serial

        def stale_scope():
            return storage.openrouter_quota_scope() != credential.scope

        def fetch():
            try:
                r = requests.get(QUOTA_ENDPOINT, headers={"Authorization": f"Bearer {credential.key}"},
                                 timeout=(5, 10), allow_redirects=False)
                try:
                    r.raise_for_status()
                    if isinstance(r.status_code, int) and 300 <= r.status_code < 400:
                        raise ValueError("OpenRouter quota unexpectedly redirected.")
                    return r.json()
                finally:
                    r.close()
            except requests.RequestException as exc:
                code = getattr(getattr(exc, "response", None), "status_code", None)
                suffix = f" (HTTP {code})" if type(code) is int else ""
                raise RuntimeError(f"Could not reach the OpenRouter quota endpoint{suffix}.") from None

        try:
            payload = _bounded_openrouter_metadata(fetch, deadline=time.monotonic() + 15, should_stop=stale_scope)
        except OpenRouterOperationStopped:
            raise RuntimeError("OpenRouter credential changed during quota refresh.") from None
        details = payload.get("data") if isinstance(payload, dict) else None
        fr = details.get("free_model_daily_requests") if isinstance(details, dict) else None
        if (not isinstance(fr, dict) or type(fr.get("used")) is not int
                or type(fr.get("limit")) is not int
                or fr["used"] < 0 or fr["limit"] <= 0):
            raise ValueError("OpenRouter did not return a valid daily request count.")
        with self._lock:
            self._roll_day()
            if self._scope != credential.scope:
                raise RuntimeError("OpenRouter credential changed during quota refresh.")
            if self._day != request_day:
                raise RuntimeError("Daily quota reset during refresh; refresh again.")
            if serial < self._quota_applied:
                raise RuntimeError("A newer OpenRouter quota reading is already applied.")
            self._quota_applied = serial
            subsequent_calls = max(0, int(self._local.get("calls", 0)) - local_at_sync)
            self._server_floor = max(fr["used"], usage_floor_at_sync,
                                     self._effective_used() - subsequent_calls)
            self._server_used = fr["used"]
            self._server_limit = fr["limit"]
            self._server_local_calls = local_at_sync
        return self.snapshot()

    # ---------- throttle ----------
    def _cooldown_left(self, model: str) -> float:
        until = self._cooldown.get(model, 0.0)
        return max(0.0, until - self._clock())

    def note_model_failure(self, model: str, seconds: float = 60.0):
        """Model just errored/429 → temporarily lock it to try another model, avoid burning requests."""
        with self._lock:
            self._cooldown[model] = self._clock() + seconds

    def _usable_models(self, role: str, skip: set[str], models: list[str] | None = None) -> list[str]:
        out = []
        catalog = FREE_MODELS
        from .model_catalog import pool_authorizes
        for m in (models if models is not None else ROLE_MODELS.get(role, list(catalog))):
            if m in skip or m not in catalog or not catalog[m].chat_eligible or not pool_authorizes(catalog[m]):
                continue
            if self._cooldown_left(m) > 0:
                continue
            out.append(m)
        return out

    def wait_slot(self, kind: str, model: str, stage: str, role: str = "",
                  should_stop=None, *, scope: str | None = None) -> None:
        """Wait (if needed) before being allowed to send 1 request. The wait loop is
        structured around `should_stop` so the user can press Stop without waiting out the whole sleep."""
        while True:
            if should_stop is not None and should_stop():
                from .crew import CrewStopped
                raise CrewStopped("User pressed Stop while waiting for quota.")
            with self._lock:
                self._roll_day()
                if scope is not None and scope != self._scope:
                    raise OpenRouterOperationStopped("OpenRouter credential changed before request admission.")
                # 1) day limit
                cap = self.crew_cap if kind == "crew" else self.day_cap
                used = self._effective_used()
                if used >= cap:
                    raise BudgetExhausted(
                        f"Out of daily quota ({used}/{cap} requests). "
                        f"Quota resets at {reset_countdown()}.")
                # 2) per-minute limit
                now = self._clock()
                while self._recent and now - self._recent[0] >= 60:
                    self._recent.popleft()
                room = FREE_RPM - RPM_MARGIN - len(self._recent)
                if room > 0:
                    self._recent.append(now)
                    self._local["calls"] = int(self._local.get("calls", 0)) + 1
                    self._local.setdefault("by_model", {})
                    self._local["by_model"][model] = \
                        int(self._local["by_model"].get(model, 0)) + 1
                    self._local.setdefault("by_stage", {})
                    self._local["by_stage"][stage] = \
                        int(self._local["by_stage"].get(stage, 0)) + 1
                    if role:
                        self._local.setdefault("by_role", {})
                        self._local["by_role"][role] = \
                            int(self._local["by_role"].get(role, 0)) + 1
                    self._save_day()
                    return
                nap = max(0.2, 60 - (now - self._recent[0]))
            nap = min(nap, 0.25 if should_stop else 5.0)
            self._waited += nap
            self._sleep(nap)

    # ---------- record results ----------
    def record(self, model: str, ok: bool, tokens_in: int = 0, tokens_out: int = 0,
               stage: str = "", err: str = "", *, scope: str | None = None):
        with self._lock:
            self._roll_day()
            if scope is not None and scope != self._scope:
                return
            u = self._local
            if tokens_in:
                u["tokens_in"] = int(u.get("tokens_in", 0)) + int(tokens_in)
            if tokens_out:
                u["tokens_out"] = int(u.get("tokens_out", 0)) + int(tokens_out)
            if not ok:
                u["fails"] = int(u.get("fails", 0)) + 1
                m = u.setdefault("errors", {})
                m[err[:80]] = int(m.get(err[:80], 0)) + 1
            self._save_day()


def _new_usage() -> dict:
    return {"calls": 0, "by_model": {}, "by_stage": {}, "by_role": {},
            "tokens_in": 0, "tokens_out": 0, "fails": 0, "errors": {}}


class _LazyBudget:
    """Create the shared Budget on first use so import never reads the profile."""

    def __init__(self, factory):
        object.__setattr__(self, "_factory", factory)
        object.__setattr__(self, "_instance", None)
        object.__setattr__(self, "_load_lock", threading.Lock())

    def _get(self):
        instance = object.__getattribute__(self, "_instance")
        if instance is None:
            with object.__getattribute__(self, "_load_lock"):
                instance = object.__getattribute__(self, "_instance")
                if instance is None:
                    instance = object.__getattribute__(self, "_factory")()
                    object.__setattr__(self, "_instance", instance)
        return instance

    def __getattr__(self, name):
        return getattr(self._get(), name)

    def __setattr__(self, name, value):
        setattr(self._get(), name, value)

    def __delattr__(self, name):
        instance = self._get()
        if name in instance.__dict__:
            delattr(instance, name)

    def __repr__(self):
        instance = object.__getattribute__(self, "_instance")
        return "<LazyBudget unloaded>" if instance is None else repr(instance)


# One shared instance for the whole app (AI page + crew), loaded after the
# profile writer lock is acquired by the entry point.
BUDGET = _LazyBudget(Budget)


def fit_context(messages: list[dict], model: str, reserve: int = 4000, *, info=None) -> list[dict]:
    """Trim history to fit the model's context (lfm-2.5 is only 65k!).

    Both kinds: drop old turns from the start, and — when a single turn is longer than
    the whole window — trim that turn's own content. Without the second branch, a giant
    prompt would go through whole and the provider would cut it mid-way.
    """
    if info is None:
        if storage.get_api_provider() == "custom":
            from .providers import current_config
            info = current_config().require_model(model)
        else:
            info = FREE_MODELS.get(model)
    if not info:
        return messages
    limit = info.context - max(0, reserve)
    pinned = [(i, m) for i, m in enumerate(messages) if m.get("role") in ("system", "developer")]
    remaining = limit - estimate_prompt_tokens([m for _, m in pinned])
    if remaining < 32:
        raise ValueError("System instructions and output reservation exceed model context.")
    selected = list(pinned)
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if m.get("role") in ("system", "developer"):
            continue
        cost = estimate_prompt_tokens([m])
        if cost <= remaining:
            selected.append((i, m))
            remaining -= cost
            continue
        if any(x.get("role") not in ("system", "developer") for _, x in selected):
            break
        # Conservative character budget for the last turn; pin instructions even
        # when the user turn alone is larger than the entire context window.
        marker = "\n\n[... middle cut to fit the model's context ...]\n\n"
        room = max(0, remaining - 32 - len(marker))
        if room < 2:
            raise ValueError("No room for the user prompt after system instructions.")
        content = str(m.get("content", ""))
        head = room * 3 // 5
        tail = room - head
        selected.append((i, {**m, "content": content[:head] + marker + content[-tail:]}))
        break
    return [m for _, m in sorted(selected, key=lambda item: item[0])]


def fit_output(model: str, want: int, headroom: int = 512, *, info=None) -> int:
    """Cap max_tokens by the model's real ceiling (lfm-2.5 is only 8192)."""
    if info is None:
        if storage.get_api_provider() == "custom":
            from .providers import current_config
            info = current_config().require_model(model)
        else:
            info = FREE_MODELS.get(model)
    cap = (info.max_out if info else 8_000)
    return max(min(512, cap), min(int(want), cap - headroom))


def estimate_prompt_tokens(messages: list[dict]) -> int:
    """Estimate the prompt's token count. English averages about 4 characters/token;
    we use ~3.5 to stay conservative. Only needs to be close enough to set a sane answer
    budget — absolute accuracy is not required."""
    n = sum(len(str(m.get("content", ""))) for m in messages or [])
    return int(n / 3.5) + 16 * len(messages or [])


class TokenMemory:
    """Remember how many tokens each (model, role) actually needs, so the next turn
    does not get cut off.

    Observed problem: the same role "critic" has a final-critic prompt ~3x larger
    than the first-critic prompt. A fixed budget cuts here and overshoots there.
    Here we store the real token usage of the most recent turn plus a 15% safety
    margin — so the next turn does not waste a request + half a minute just retrying.
    """

    KEY = "crew_token_memory"
    HEADROOM = 1.15

    def __init__(self) -> None:
        import threading as _th
        self._lock = _th.RLock()
        raw = storage.get_setting(self.KEY, {}) or {}
        self.data = {str(k): int(v) for k, v in raw.items()
                     if isinstance(v, (int, float)) and v > 0}

    @staticmethod
    def _k(model: str, role: str) -> str:
        return f"{model}|{role}"

    def hint(self, model: str, role: str) -> int:
        with self._lock:
            return int(self.data.get(self._k(model, role), 0) * self.HEADROOM)

    def remember(self, model: str, role: str, used_tokens: int) -> None:
        if used_tokens <= 0:
            return
        k = self._k(model, role)
        with self._lock:
            # keep the largest value ever seen until the user clears settings
            if int(used_tokens) <= int(self.data.get(k, 0)):
                return
            self.data[k] = int(used_tokens)
            try:
                storage.set_setting(self.KEY, self.data)
            except Exception:
                pass

    def all(self) -> dict:
        return dict(self.data)
