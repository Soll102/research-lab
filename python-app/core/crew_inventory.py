"""Evidence-Based Experiment (Ý tưởng 3) - Phase 3.

Trước khi viết code: quét fulltext/abstract tìm datasets, APIs, benchmarks
được nhắc (pure code, 0 requests). Proposal + code CHỈ được dùng resources
trong inventory — không thì gắn nhãn SYNTHETIC. Sau khi chạy: label results
is_real true/false để harden_report gắn banner đúng (thật vs mô phỏng).

Mặc định inventory + labeling LUÔN chạy (0 requests) ở mọi mode — chỉ có câu
prompt ràng buộc "chỉ dùng resources" là phụ thuộc mode (premium strict hơn).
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
    """Quét datasets/APIs/benchmarks từ title+abstract+extended. Pure code."""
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
                break  # 1 metric/paper đủ để biết baseline tồn tại
    return {
        "datasets": [{"name": k, "mentioned_in": v} for k, v in datasets.items()],
        "apis": [{"service": k, "mentioned_in": v} for k, v in apis.items()],
        "benchmarks": benchmarks[: 12],
        "has_real_data": bool(datasets or apis),
    }


def inventory_constraint_text(inventory: dict, strict: bool = False) -> str:
    """Câu ràng buộc chèn vào prompt proposal/code."""
    ds = (inventory or {}).get("datasets") or []
    apis = (inventory or {}).get("apis") or []
    if not ds and not apis:
        return ("KHÔNG tìm thấy dataset/API công khai nào được nhắc trong papers. "
                "Thí nghiệm PHẢI dùng synthetic data và code PHẢI comment "
                "'# SYNTHETIC DATA' ở đầu phần sinh dữ liệu.")
    names = ", ".join(d.get("name", "") for d in ds[: 6]) or "không có"
    svcs = ", ".join(a.get("service", "") for a in apis[: 4]) or "không có"
    base = (f"Datasets được nhắc trong papers: {names}. APIs: {svcs}. ")
    if strict:
        return (base + "CHỈ được dùng resources trong danh sách này. "
                "Nếu không dùng được (cần mạng/tải ngoài), PHẢI dùng synthetic "
                "và comment '# SYNTHETIC DATA'. Cấm tuyên bố số liệu synthetic "
                "là số đo thật.")
    return base + ("Ưu tiên dùng resources này; nếu không khả thi thì dùng "
                   "synthetic data và comment '# SYNTHETIC DATA'.")


def label_results(code: str, results: dict) -> dict:
    """Gắn nhãn is_real cho results sau khi chạy. Pure code, 0 requests."""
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
    """Banner chèn đầu mục Kết quả khi report (được harden_report gọi gián tiếp
    qua writer prompt — trả text để node_experiment log)."""
    if not (results or {}).get("ran"):
        return "Chưa chạy thí nghiệm nên chưa có số liệu."
    if (results or {}).get("is_real"):
        return "Thí nghiệm trên dữ liệu thật."
    return "⚠️ Mô phỏng minh họa (synthetic data — không phải số đo thật)."
