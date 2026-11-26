"""Common config + local storage paths for a single user."""
from __future__ import annotations
import os
import sys
from pathlib import Path

APP_NAME = "AILabs"
DISTRIBUTION = "openrouter-free"
# The product was renamed from NewsReports to AI Labs on 2026-10-17. The data
# folder used to be %LOCALAPPDATA%/NewsReports, so that name is kept only to find
# and migrate the old folder; everything the user sees says "AI Labs".
LEGACY_APP_NAMES = ("NewsReports",)
DEFAULT_MODEL = "particle-ai/particle-1:free"
# Suggested model list for the AI page combo box (any other ID can be typed freely)
# Suggested model list for the AI page combo box.
# MUST stay inside the :free pool in core/budget.py — this used to list
# `meta-llama/llama-3.3-70b-instruct` (no ":free" → a PAID model) plus four
# models that are not in the catalog, so chat could silently spend real money.
# tests/test_core.py asserts COMMON_MODELS ⊆ budget.FREE_MODELS to stop drift.
COMMON_MODELS = [
    DEFAULT_MODEL,
    "baidu/ernie-5.5-flash-preview:free",
    "inclusionai/ling-3.2-flash:free",
    "cohere/north-mini-code:free",
    "liquid/lfm-3-1.7b:free",
    "recursive/flint-v1.0:free",
    "dots-studio/dots-3-note-preview:free",
    "xingchen-agi/xing4.0-29b-a4b:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "liquid/lfm-2.5-2.6b:free",
    "poolside/laguna-xs-2.1:free",
    "poolside/laguna-s-2.1:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
]
OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

HN_BASE = "https://hacker-news.firebaseio.com/v0"
DEVTO_API = "https://dev.to/api/articles"
GITHUB_SEARCH = "https://api.github.com/search/repositories"
GITHUB_TRENDING = "https://github.com/trending"

# ==== Research papers (free, no key needed) ====
ARXIV_API = "https://export.arxiv.org/api/query"
SEMANTIC_SCHOLAR_API = "https://api.semanticscholar.org/graph/v1/paper/search/bulk"
OPENALEX_API = "https://api.openalex.org/works"
HF_PAPERS_SEARCH = "https://huggingface.co/api/papers/search"
HF_DAILY_PAPERS = "https://huggingface.co/api/daily_papers"

# Suggested topics for the papers search box (label -> query string)
RESEARCH_TOPICS = {
    "AI Hot": "artificial intelligence LLM transformer",
    "ML / Machine Learning": "machine learning classification regression",
    "DL / Deep Learning": "deep learning neural network optimization",
    "CNN": "convolutional neural network CNN image classification",
    "NLP": "natural language processing NLP language model",
    "LLM / GPT": "large language model LLM reasoning",
    "AI Agent": "AI agent autonomous tool use",
    "Diffusion / Video": "diffusion text-to-video generation",
    "Vision / Multimodal": "vision language multimodal VLM",
    "Speech / Audio": "speech audio TTS",
    "Robotics": "robotics embodied manipulation",
    "RAG / Retrieval": "retrieval augmented generation RAG",
}

POPULAR_LANGUAGES = ["", "TypeScript", "JavaScript", "Python", "Rust", "Go",
                     "Java", "C++", "Swift", "Kotlin", "Dart"]

# ======================== Crew Budget Modes ========================
# 3 budget modes: Eco (fast), Balanced, Premium (high quality)
CREW_BUDGET_MODES = {
    "eco": {
        "label": "Eco - Fast (~55 requests, 3-5 min)",
        "max_rounds": 1,  # No revise loop
        # Hard cap per run. ~1.8x the number in the label: enough for one healthy run to
        # survive a 429 retry, but stops a broken run from burning all 1000 req/day.
        "max_requests": 100,
        "deep_papers": False,
        "paper_per_source": 4,  # Reduced from 6
        "enable_verifier": False,
        "enable_deep_reader": False,
        "enable_gap_detection": False,
        "enable_ensemble": False,
        "enable_structured_reasoning": False,
        "enable_smart_search": False,  # Eco runs the old stage1 flow 100%
        "power_mode": False,
    },
    "balanced": {
        "label": "Balanced (~80 requests, 6-8 min)",
        "max_rounds": 2,  # Current value
        "max_requests": 150,
        "deep_papers": False,
        "paper_per_source": 6,
        "enable_verifier": False,
        "enable_deep_reader": False,
        "enable_gap_detection": True,  # Phase 1
        "enable_ensemble": False,
        "enable_structured_reasoning": False,
        "enable_smart_search": True,  # M1→M2→M3 (multi-strategy + rerank + analysis)
        "power_mode": False,
    },
    "premium": {
        "label": "Premium - High quality (~120 requests, 10-15 min)",
        "max_rounds": 3,
        "max_requests": 220,
        "deep_papers": True,  # Triage with judge
        "paper_per_source": 8,
        "enable_verifier": True,  # Phase 2
        "enable_deep_reader": True,  # Phase 3
        "enable_gap_detection": True,  # Phase 1
        "enable_ensemble": True,  # Phase 2
        "enable_structured_reasoning": True,  # Phase 3
        "enable_smart_search": True,
        "power_mode": True,  # effort=high
    },
}

DEFAULT_CREW_MODE = "balanced"


def _load_dotenv() -> None:
    """Ultra-lightweight .env loader, no extra package needed.

    Looks for .env in: the python-app/ directory (parent of core/) then the
    current working directory. Only sets variables that are not already present
    (system environment variables take priority).
    """
    candidates = [
        Path(__file__).resolve().parent.parent / ".env",
        Path.cwd() / ".env",
    ]
    seen: set[str] = set()
    for p in candidates:
        if str(p) in seen or not p.is_file():
            continue
        seen.add(str(p))
        try:
            # utf-8-sig to tolerate files saved with a BOM (Notepad/PowerShell)
            for raw in p.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
        except Exception:
            continue


_load_dotenv()


def data_dir() -> Path:
    # Prefer %LOCALAPPDATA%/AILabs, fallback to ./data next to the source
    base = os.environ.get("LOCALAPPDATA")
    if base:
        p = Path(base) / APP_NAME
        if not p.exists():
            # First launch after the rename: adopt the old folder instead of
            # starting from an empty quota counter and an empty chat history.
            for old in LEGACY_APP_NAMES:
                legacy = Path(base) / old
                if legacy.is_dir() and any(legacy.iterdir()):
                    try:
                        legacy.rename(p)
                        break
                    except OSError:
                        # rename() fails if something still holds the folder;
                        # fall through and create a fresh one rather than crash.
                        pass
    else:
        p = Path(__file__).resolve().parent.parent / "data"
    p.mkdir(parents=True, exist_ok=True)
    return p


def storage_dir() -> Path:
    """Directory holding EVERY file the app creates for the user: PDFs, .md
    reports, BibTeX, RIS… (user requirement, 2026-10-15).

    DIFFERENT from `data_dir()`: that one is internal state (store.json, the
    quota counter) and the crew's working directory — kept inside
    %LOCALAPPDATA% for tidiness and not exposed to the user. This one is
    OUTPUT: the user must be able to find it, so it lives next to the app.

    Deliberately NOT using `app.resource_path()`: with PyInstaller onefile,
    that path points into the temp extraction folder (sys._MEIPASS) and
    **disappears when the app closes** — files the user needs to keep would
    vanish. When frozen, use the directory containing the .exe.
    """
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parent.parent      # core/ -> python-app/
    d = base / "storage"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        # App lives in a non-writable directory (Program Files, read-only drive…)
        # we must not break the export feature — fall back to data_dir().
        d = data_dir() / "storage"
        d.mkdir(parents=True, exist_ok=True)
    return d


def out_path(name: str) -> Path:
    """Full path for one output file, creating the parent directory."""
    p = storage_dir() / name
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def stamp() -> str:
    """Timestamp label for output file names (no diacritics, Windows-safe)."""
    import time
    return time.strftime("%Y%m%d-%H%M%S")
