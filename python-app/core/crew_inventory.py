"""Evidence-Based Experiment (Idea 3) - Phase 3.

Before writing code: scan fulltext/abstract for datasets, APIs, benchmarks
that are mentioned (pure code, 0 requests). The proposal + code may ONLY use resources
from the inventory — otherwise label them SYNTHETIC. After running: label the results
is_real true/false so harden_report attaches the correct banner (real vs simulated).

By default inventory + labeling ALWAYS run (0 requests) in every mode — only the
prompt sentence constraining "only use these resources" is mode-dependent (premium is stricter).
"""
from __future__ import annotations

import re
from typing import Any


DATASET_PATTERNS = [
    r"\b(MS MARCO|MSMARCO)\b", r"\b(SQuAD|Squad2?)\b", r"\b(GLUE|SuperGLUE)\b",
    r"\b(ImageNet|CIFAR-?10|CIFAR-?100|MNIST|Fashion-MNIST)\b",
    r"\b(Common Crawl|C4|The Pile|RedPajama|FineWeb)\b",
    r"\b(Wikipedia|Wikidata|DBpedia)\b", r"\b(GitHub|Stack Overflow|BigCode)\b",
    r"\b(HumanEval|MBPP|GSM8K|MMLU|HellaSwag|ARC-?[CE]|TruthfulQA)\b",
    r"\b(BEIR|TREC|NQ\b|Natural Questions|TriviaQA)\b",
    r"\b(LibriSpeech|Common Voice|AudioSet)\b", r"\b(COCO|Flickr30k|LAION)\b",
]

API_PATTERNS = [
    (r"github\.com/api|api\.github\.com", "GitHub API"),
    (r"export\.arxiv\.org", "arXiv API"),
    (r"huggingface\.co/api", "HuggingFace API"),
    (r"api\.semanticscholar\.org", "Semantic Scholar API"),
    (r"api\.openalex\.org", "OpenAlex API"),
]

METRIC_PATTERNS = [
    r"\bnDCG@\d+\b", r"\bMRR@\d+\b", r"\bRecall@\d+\b", r"\bBLEU\b",
    r"\bROUGE-?L?\b", r"\bF1\b", r"\baccuracy\b", r"\bp-value\b",
]


def scan_resources(papers: list[dict]) -> dict[str, Any]:
    """Scan datasets/APIs/benchmarks from title+abstract+extended. Pure code."""
    datasets: dict[str, list] = {}
    apis: dict[str, list] = {}
    benchmarks: list[dict] = []
    for idx, p in enumerate(papers or []):
        text = " ".join([str(p.get("title", "")), str(p.get("abstract", "")),
                         str(p.get("extended", ""))])
        pid = str(p.get("id") or f"paper-{idx + 1}")
        for pat in DATASET_PATTERNS:
            for m in re.finditer(pat, text, re.IGNORECASE):
                name = m.group(0)
                datasets.setdefault(name, [])
                if pid not in datasets[name]:
                    datasets[name].append(pid)
        for pat, label in API_PATTERNS:
            if re.search(pat, text, re.IGNORECASE):
                apis.setdefault(label, [])
                if pid not in apis[label]:
                    apis[label].append(pid)
        for pat in METRIC_PATTERNS:
            for m in re.finditer(pat, text):
                benchmarks.append({"metric": m.group(0), "paper_id": pid,
                                   "title": (p.get("title") or "")[: 100]})
                break  # 1 metric/paper is enough to know a baseline exists
    return {
        "datasets": [{"name": k, "mentioned_in": v} for k, v in datasets.items()],
        "apis": [{"service": k, "mentioned_in": v} for k, v in apis.items()],
        "benchmarks": benchmarks[: 12],
        "has_real_data": bool(datasets or apis),
    }


def inventory_constraint_text(inventory: dict, strict: bool = False) -> str:
    """The constraint sentence injected into the proposal/code prompt."""
    ds = (inventory or {}).get("datasets") or []
    apis = (inventory or {}).get("apis") or []
    if not ds and not apis:
        return ("NO public dataset/API mentioned in the papers was found. "
                "The experiment MUST use synthetic data and the code MUST comment "
                "'# SYNTHETIC DATA' at the start of the data-generation part.")
    names = ", ".join(d.get("name", "") for d in ds[: 6]) or "none"
    svcs = ", ".join(a.get("service", "") for a in apis[: 4]) or "none"
    base = (f"Datasets mentioned in the papers: {names}. APIs: {svcs}. ")
    if strict:
        return (base + "You may ONLY use resources from this list. "
                "If they cannot be used (need network/external download), you MUST use synthetic "
                "data and comment '# SYNTHETIC DATA'. Declaring synthetic numbers as real "
                "measurements is forbidden.")
    return base + ("Prefer these resources; if infeasible, use "
                   "synthetic data and comment '# SYNTHETIC DATA'.")


def label_results(code: str, results: dict) -> dict:
    """Label is_real on the results after running. Pure code, 0 requests."""
    code_txt = code or ""
    synthetic_markers = ("SYNTHETIC DATA", "np.random.randn", "np.random.rand",
                         "random.seed", "faker", "synthetic")
    is_synthetic = any(m in code_txt for m in synthetic_markers)
    out = dict(results or {})
    out["is_real"] = (not is_synthetic) and bool(out.get("ran"))
    out["data_kind"] = "synthetic" if is_synthetic else (
        "real" if out.get("ran") else "none")
    return out


def result_banner(results: dict) -> str:
    """Banner inserted at the top of the Results section in reports (harden_report calls
    it indirectly via the writer prompt — returns text for node_experiment to log)."""
    if not (results or {}).get("ran"):
        return "The experiment has not run, so there are no numbers yet."
    if (results or {}).get("is_real"):
        return "Experiment on real data."
    return "⚠️ Illustrative simulation (synthetic data — not real measurements)."
