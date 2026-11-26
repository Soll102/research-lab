"""Multi-strategy search (M1) — generate 5-6 complementary queries from 1 question.

Pure code, 0 LLM requests: built-in synonym dictionary + domain rules +
2 temporal queries. Every query is a pure keyword string so the 8 sources
(`tool_search_papers`) handle it well; sources picky about non-ASCII filter at the caller layer.
"""
from __future__ import annotations

import re

# Technical synonym dictionary (lowercase keys, substring match). No LLM
# for expansion: 1000 quota/day does not allow burning requests on this.
SYNONYMS: dict[str, list[str]] = {
    # ---- AI / CS ----
    "llm": ["large language model", "transformer", "foundation model"],
    "transformer": ["attention mechanism", "self-attention", "sequence model"],
    "bert": ["masked language model", "encoder transformer", "roberta"],
    "gpt": ["autoregressive language model", "decoder transformer", "chatgpt"],
    "diffusion": ["denoising diffusion", "score-based model", "text-to-image"],
    "rag": ["retrieval augmented generation", "dense retrieval", "knowledge grounding"],
    "retrieval": ["dense passage retrieval", "sparse retrieval", "hybrid search"],
    "reranker": ["rerank", "re-ranking", "cross-encoder"],
    "rerank": ["reranking", "cross-encoder", "learning to rank"],
    "embedding": ["vector representation", "sentence embedding", "contrastive learning"],
    "agent": ["autonomous agent", "tool use", "multi-agent system"],
    "quantization": ["model compression", "int8 inference", "low-bit weights"],
    "pruning": ["model compression", "sparse neural network", "lottery ticket"],
    "distillation": ["knowledge distillation", "teacher student model", "model compression"],
    "finetune": ["fine-tuning", "parameter efficient", "lora adapter"],
    "fine-tuning": ["parameter efficient tuning", "lora", "adapter"],
    "alignment": ["rlhf", "human preference", "instruction tuning"],
    "rlhf": ["human feedback", "preference optimization", "dpo"],
    "dpo": ["direct preference optimization", "rlhf alternative", "preference tuning"],
    "prompt": ["prompt engineering", "in-context learning", "few-shot"],
    "reasoning": ["chain of thought", "cot", "test-time compute"],
    "hallucination": ["faithfulness", "factuality", "grounded generation"],
    "moe": ["mixture of experts", "sparse activation", "switch transformer"],
    "attention": ["self-attention", "flash attention", "linear attention"],
    "cnn": ["convolutional neural network", "image classification", "resnet"],
    "gan": ["generative adversarial network", "image synthesis", "stylegan"],
    "reinforcement": ["reinforcement learning", "policy gradient", "ppo"],
    "federated": ["federated learning", "privacy preserving", "distributed training"],
    "gnn": ["graph neural network", "message passing", "node classification"],
    "recommender": ["recommendation system", "collaborative filtering", "ranking"],
    "object detection": ["yolo", "faster r-cnn", "detr"],
    "segmentation": ["semantic segmentation", "unet", "mask r-cnn"],
    "tts": ["text to speech", "speech synthesis", "vocoder"],
    "asr": ["speech recognition", "whisper", "acoustic model"],
    # ---- Healthcare ----
    "cancer": ["tumor", "neoplasm", "oncology"],
    "tumor": ["neoplasm", "oncology", "cancer"],
    "diabetes": ["glycemic control", "insulin", "hba1c"],
    "alzheimer": ["dementia", "neurodegeneration", "amyloid"],
    "parkinson": ["neurodegeneration", "dopamine", "movement disorder"],
    "vaccine": ["immunization", "mrna vaccine", "efficacy trial"],
    "immunotherapy": ["checkpoint inhibitor", "car-t", "immune response"],
    "crispr": ["gene editing", "cas9", "genome engineering"],
    "mri": ["magnetic resonance imaging", "neuroimaging", "radiology"],
    "diagnosis": ["differential diagnosis", "clinical decision", "biomarker"],
    "biomarker": ["prognostic marker", "liquid biopsy", "genomics"],
    "genomics": ["genome sequencing", "variant calling", "precision medicine"],
    "clinical": ["clinical trial", "randomized controlled", "cohort study"],
    "drug": ["pharmacology", "drug discovery", "clinical efficacy"],
    # ---- Economics ----
    "inflation": ["cpi", "price level", "monetary policy"],
    "gdp": ["economic growth", "national accounts", "productivity"],
    "unemployment": ["labor market", "job search", "wage rigidity"],
    "fiscal": ["fiscal policy", "government spending", "taxation"],
    "monetary": ["monetary policy", "interest rate", "central bank"],
    "trade": ["international trade", "tariff", "comparative advantage"],
    "exchange rate": ["currency", "purchasing power parity", "capital flow"],
    "stock": ["equity market", "asset pricing", "volatility"],
    "recession": ["business cycle", "economic downturn", "recovery"],
    "inequality": ["income distribution", "gini", "welfare economics"],
    "growth": ["economic growth", "convergence", "endogenous growth"],
}

_MEDICAL_RE = re.compile(
    r"patient|clinical|disease|drug|cancer|tumor|diabete|vaccine|therapy|"
    r"diagnos|treatment|surgery|hospital|pharma|gene|protein|cell\b|medical|"
    r"health|doctor|nurse|symptom|thuoc|benh|ung thu|tieu duong|lam sang")
_ECON_RE = re.compile(
    r"\bgdp\b|inflation|fiscal|monetary|unemployment|trade|tariff|stock\b|"
    r"recession|inequality|exchange|currency|bank\b|market\b|growth\b|"
    r"kinh te|lam phat|that nghiep|thue|ngan hang|thi truong")


def detect_domain(text: str) -> str:
    """'medical' | 'econ' | 'cs'. Healthcare takes priority (the word 'cell/market' is
    ambiguous so medical is checked first, econ second, everything else defaults to cs
    to stay uncontaminated)."""
    t = (text or "").lower()
    if _MEDICAL_RE.search(t):
        return "medical"
    if _ECON_RE.search(t):
        return "econ"
    return "cs"


class SearchStrategy:
    """Base: each strategy generates ≥0 queries from the question (+ roadmap in the future)."""

    def generate_queries(self, question: str, roadmap: dict) -> list[str]:
        raise NotImplementedError


class KeywordStrategy(SearchStrategy):
    """Original query: pure keywords + survey variant. Keeps the old behavior exactly."""

    def generate_queries(self, question: str, roadmap: dict) -> list[str]:
        from . import crew as _C
        return _C.search_queries(question)


class SemanticExpandStrategy(SearchStrategy):
    """Expand via the synonym dictionary (at most 2 queries).

    Priority order = position of appearance in the question (the opening term is
    usually the main topic). Skip keys contained in an already-chosen key ("rerank"
    when "reranker" is already picked) so the 2 slots do not overlap."""

    def generate_queries(self, question: str, roadmap: dict) -> list[str]:
        text = (question or "").lower()
        hits: list[tuple[int, str]] = []
        for key in SYNONYMS:
            pos = text.find(key)
            if pos < 0:
                continue
            if any(key in chosen or chosen in key for _, chosen in hits):
                continue
            hits.append((pos, key))
        hits.sort()
        out: list[str] = []
        for _, key in hits[:2]:
            q = " ".join(SYNONYMS[key][:3]).strip()
            if q and q not in out:
                out.append(q)
        return out


class DomainStrategy(SearchStrategy):
    """Domain suffix (at most 1 query). cs → [] to stay uncontaminated."""

    def generate_queries(self, question: str, roadmap: dict) -> list[str]:
        from . import crew as _C
        dom = detect_domain(question)
        if dom == "cs":
            return []
        kw = _C.keyword_query(question) or (question or "").strip()[:200]
        if not kw:
            return []
        suffix = "clinical trial" if dom == "medical" else "empirical evidence"
        return [f"{kw} {suffix}".strip()]


class TemporalStrategy(SearchStrategy):
    """2 temporal queries: recent work + foundational papers (a survey without
    foundational papers does not deserve the name)."""

    def generate_queries(self, question: str, roadmap: dict) -> list[str]:
        from . import crew as _C
        kw = _C.keyword_query(question) or (question or "").strip()[:200]
        if not kw:
            return []
        from datetime import date
        year = date.today().year
        return [f"{kw} recent advances {year - 1} {year}",
                f"{kw} foundational systematic review"]


_STRATEGIES: tuple[SearchStrategy, ...] = (
    KeywordStrategy(), SemanticExpandStrategy(), DomainStrategy(),
    TemporalStrategy(),
)


def build_queries(question: str, roadmap: dict | None = None,
                  max_queries: int = 6) -> list[str]:
    """Merge 4 strategies by priority order, dedupe, cap at the maximum.
    Empty → fall back to the old `search_queries()` (never returns empty when the
    question has text). `roadmap` keeps the interface stable (used in a later phase)."""
    roadmap = roadmap or {}
    from . import crew as _C
    out: list[str] = []
    for st in _STRATEGIES:
        try:
            qs = st.generate_queries(question, roadmap) or []
        except Exception:
            continue
        for q in qs:
            q = (q or "").strip()
            # Drop queries with no search intent ("You research") — they waste a
            # request and add noise to the candidate pool.
            if q and q not in out and not _C.is_degenerate_query(q):
                out.append(q)
            if len(out) >= max(1, int(max_queries)):
                return out
    if not out:
        out = [q for q in _C.search_queries(question) if (q or "").strip()]
    return out[: max(1, int(max_queries))]
