"""Candidate-resource discovery and conservative execution provenance.

Dataset mentions inform the approved plan. Successful execution never proves
external dataset origin; absent independent provenance, results remain unknown.
Synthetic declarations are retained separately from observed measurements.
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
        "has_real_data": False,
        "has_candidate_resources": bool(datasets or apis),
        "scope": "Mentions are candidate resources; availability and actual usage are unverified.",
    }


def inventory_constraint_text(inventory: dict, strict: bool = False) -> str:
    """Resource mentions inform discovery; the approved design controls data use."""
    ds = (inventory or {}).get("datasets") or []
    apis = (inventory or {}).get("apis") or []
    names = ", ".join(d.get("name", "") for d in ds[:6]) or "none found in supplied excerpts"
    svcs = ", ".join(a.get("service", "") for a in apis[:4]) or "none found in supplied excerpts"
    return (f"Candidate dataset mentions: {names}. Candidate API mentions: {svcs}. "
            "Mentions do not establish availability, validity or actual usage. Follow the APPROVED "
            "design's data and evaluation controls using frozen local inputs or installed sklearn built-ins. "
            "Do not silently replace an unavailable planned dataset with a toy or synthetic dataset. "
            "Report unavailable data as a failed experiment. Generated data are allowed only when the "
            "approved design specifies simulation; declare them with '# SYNTHETIC DATA'. "
            "External downloads and network access are unavailable.")


def label_results(code: str, results: dict) -> dict:
    """Label is_real on the results after running. Pure code, 0 requests."""
    code_txt = code or ""
    synthetic_markers = ("SYNTHETIC DATA", "synthetic data", "make_classification(",
                         "make_regression(", "make_blobs(")
    is_synthetic = any(m in code_txt for m in synthetic_markers)
    out = dict(results or {})
    # Neither a successful process nor absence of synthetic markers establishes
    # external data origin. A seed is equally normal on observational data.
    out["is_real"] = False
    out["data_kind"] = "synthetic" if is_synthetic else (
        "unknown" if out.get("ran") else "none")
    out["provenance_status"] = "declared_synthetic" if is_synthetic else "unverified"
    return out


def result_banner(results: dict) -> str:
    """Banner inserted at the top of the Results section in reports (harden_report calls
    it indirectly via the writer prompt — returns text for node_experiment to log)."""
    if not (results or {}).get("ran"):
        return "The experiment has not run, so there are no numbers yet."
    if (results or {}).get("is_real"):
        return "Experiment on real data."
    if results.get("data_kind") == "synthetic":
        return "Illustrative simulation on declared synthetic data."
    return "Experiment executed; original data-collection conditions are not independently established."
