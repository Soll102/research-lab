"""Cấu hình chung + đường dẫn lưu local cho 1 người dùng."""
from __future__ import annotations
import os
import sys
from pathlib import Path

APP_NAME = "NewsReports"
DEFAULT_MODEL = "cohere/north-mini-code:free"
# Danh sách model gợi ý cho combo trên trang AI (có thể gõ ID khác tùy ý)
COMMON_MODELS = [
    DEFAULT_MODEL,
    "nex-agi/nex-n2.5-pro:free",
    "z-ai/glm-5.2:free",
    "deepseek/deepseek-chat-v3.1:free",
    "qwen/qwen3-coder:free",
    "google/gemini-2.0-flash-exp:free",
    "meta-llama/llama-3.3-70b-instruct",
]
OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

HN_BASE = "https://hacker-news.firebaseio.com/v0"
DEVTO_API = "https://dev.to/api/articles"
GITHUB_SEARCH = "https://api.github.com/search/repositories"
GITHUB_TRENDING = "https://github.com/trending"

# ==== Research papers (free, không cần key) ====
ARXIV_API = "https://export.arxiv.org/api/query"
SEMANTIC_SCHOLAR_API = "https://api.semanticscholar.org/graph/v1/paper/search/bulk"
OPENALEX_API = "https://api.openalex.org/works"
HF_PAPERS_SEARCH = "https://huggingface.co/api/papers/search"
HF_DAILY_PAPERS = "https://huggingface.co/api/daily_papers"

# Chủ đề gợi ý cho ô tìm papers (label -> chuỗi query)
RESEARCH_TOPICS = {
    "AI hot nhất": "artificial intelligence LLM transformer",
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
# 3 chế độ ngân sách: Eco (nhanh), Balanced (cân bằng), Premium (chất lượng)
CREW_BUDGET_MODES = {
    "eco": {
        "label": "Eco - Nhanh (~55 requests, 3-5 phút)",
        "max_rounds": 1,  # Không revise loop
        # Trần cứng 1 lượt chạy. ~1.8x số trong nhãn: đủ để một lượt hợp lệ có
        # retry 429 chạy trót, nhưng chặn được lượt hỏng đốt sạch 1000 req/ngày.
        "max_requests": 100,
        "deep_papers": False,
        "paper_per_source": 4,  # Giảm từ 6
        "enable_verifier": False,
        "enable_deep_reader": False,
        "enable_gap_detection": False,
        "enable_ensemble": False,
        "enable_structured_reasoning": False,
        "enable_smart_search": False,  # Eco chạy flow stage1 cũ 100%
        "power_mode": False,
    },
    "balanced": {
        "label": "Balanced - Cân bằng (~80 requests, 6-8 phút)",
        "max_rounds": 2,  # Hiện tại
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
        "label": "Premium - Chất lượng cao (~120 requests, 10-15 phút)",
        "max_rounds": 3,
        "max_requests": 220,
        "deep_papers": True,  # Triage với judge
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
    """Nạp file .env siêu nhẹ, không cần cài thêm gói nào.

    Tìm .env ở: thư mục python-app/ (cha của app/) rồi tới thư mục chạy hiện tại.
    Chỉ set biến chưa có sẵn (ưu tiên biến môi trường hệ thống).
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
            # utf-8-sig để chịu được file lưu kiểu có BOM (Notepad/PowerShell)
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
    # Ưu tiên %LOCALAPPDATA%/NewsReports, fallback về ./data cạnh source
    base = os.environ.get("LOCALAPPDATA")
    if base:
        p = Path(base) / APP_NAME
    else:
        p = Path(__file__).resolve().parent.parent / "data"
    p.mkdir(parents=True, exist_ok=True)
    return p


def storage_dir() -> Path:
    """Thư mục nhận MỌI file app tạo ra cho người dùng: PDF, báo cáo .md,
    BibTeX, RIS… (yêu cầu của người dùng, 2026-10-15).

    KHÁC `data_dir()`: đó là trạng thái nội bộ (store.json, bộ đếm quota) và
    thư mục làm việc của crew — để trong %LOCALAPPDATA% cho gọn và không lộ
    ra ngoài. Đây là OUTPUT: người dùng phải tìm thấy được, nên đặt cạnh app.

    Cố ý KHÔNG dùng `app.resource_path()`: với PyInstaller onefile, đường dẫn
    đó trỏ vào thư mục giải nén tạm (sys._MEIPASS) và **mất sạch khi app đóng**
    — file người dùng cần giữ sẽ biến mất. Khi frozen thì lấy thư mục chứa
    file .exe.
    """
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parent.parent      # core/ -> python-app/
    d = base / "storage"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        # App nằm ở thư mục không ghi được (Program Files, ổ đĩa read-only…)
        # không được làm hỏng chức năng xuất — lùi về data_dir().
        d = data_dir() / "storage"
        d.mkdir(parents=True, exist_ok=True)
    return d


def out_path(name: str) -> Path:
    """Đường dẫn đầy đủ cho 1 file đầu ra, tự tạo thư mục cha."""
    p = storage_dir() / name
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def stamp() -> str:
    """Nhãn thời gian dùng cho tên file đầu ra (không có dấu, an toàn Windows)."""
    import time
    return time.strftime("%Y%m%d-%H%M%S")
