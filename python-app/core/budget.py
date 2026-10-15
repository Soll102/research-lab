"""Quản lý hạn mức request của OpenRouter (free tier) cho app + crew.

Vì sao cần lớp này: quota model `:free` là **20 request/phút** và **1000
request/ngày UTC** (tier 1000 chỉ mở khi đã mua ≥ $10 credit — người dùng đã ở
tier này, xác minh qua `GET /api/v1/key`). Một lần chạy crew dài có thể vượt
1000 mà không có cảm giác gì; vượt là mất trọn ngày, và quota **reset 0h UTC
(7h sáng giờ Việt Nam)**. Các việc lớp này làm:

1. **Đếm cục bộ, lưu xuống store.json** theo ngày UTC → mở lại app không bị
   đếm lại từ 0.
2. **Đối chiếu số thật** từ `GET /api/v1/key` (`free_model_daily_requests`) và
   lấy giá trị **lớn hơn** trong hai nguồn — vì key có thể đã dùng ở chỗ khác
   (Postman, script, app khác) mà app này không thấy.
3. **Chia quota**: crew chỉ được dùng phần dành riêng, phần còn lại giữ lại cho
   chat thường, để người dùng không bị "hết quota giữa lúc đang hỏi bài".
4. **Tự chờ** khi vượt giới hạn/phút (thay vì đâm 429 rồi mất request), và **dừng
   hẳn** khi hết quota ngày.
5. **Thống kê theo model / chặng / loại việc** để biết request nào đắt nhất.

Không tính vào quota: các API tra paper (arXiv, Semantic Scholar, OpenAlex, HF
Daily) — chúng không phải request suy luận. Đây là lý do chặng "tìm paper"
gần như miễn phí.
"""
from __future__ import annotations

import datetime as dt
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from . import config, storage

# --- giới hạn của OpenRouter (xem https://openrouter.ai/docs/api-reference/limits) ---
FREE_RPM = 20              # request/phút cho model :free
FREE_RPD = 1000            # request/ngày UTC cho model :free
# Chừa 2 request/phút và 60 request/ngày cho chat thường + việc bất thường.
RPM_MARGIN = 2
DEFAULT_CHAT_RESERVE = 60
QUOTA_ENDPOINT = "https://openrouter.ai/api/v1/key"


# ============================ catalog model ============================

@dataclass(frozen=True)
class ModelInfo:
    """Thông số của 1 model. Rất quan trọng: context/output tối đa khác nhau rất
    xa (8192 token với lfm-2.5 so với 460800 với dots-3-note) — gửi quá thì
    provider cắt hoặc báo lỗi, mà request đó vẫn bị trừ quota."""
    id: str
    name: str
    context: int
    max_out: int
    vision: bool = False
    note: str = ""


# Catalog model :free — thông số lấy từ GET /api/v1/models và ĐÃ THỬ GỌI THẬT.
#
# Bị loại, ghi lại để không thêm nhầm:
# - `thinkingmachines/inkling:free` (và inkling-small): tồn tại, thông số đẹp
#   (ctx 1M, nhận audio) nhưng OpenRouter trả 403 cho mọi lời gọi thường —
#   "only available on agentic harnesses… plug it into a coding agent or
#   productivity app". Chỉ dùng được nếu app nằm trong danh sách harness của họ.
# - Dòng `nvidia/nemotron-3-*:free`: bị loại theo yêu cầu của người dùng — dữ liệu
#   huấn luyện cũ, code và suy luận yếu hơn các lựa chọn còn lại.
# - `z-ai/glm-5.2:free`: CHẾT ngày 2026-10-07 (không còn trong /models, chỉ còn
#   bản trả phí) — đã thay bằng gemma/apodex ở mọi vai trò.
FREE_MODELS: dict[str, ModelInfo] = {m.id: m for m in [
    ModelInfo("dots-studio/dots-3-note-preview:free", "Dots3-Note Preview", 512_000, 460_800,
              vision=True, note="ổn định nhất khi đo thật: tổng hợp, kế hoạch, critic, báo cáo"),
    ModelInfo("inclusionai/ling-3.1-flash", "Ling 3.1 Flash", 262_144, 32_768,
              note="SỐNG LẠI 2026-10-07 (probe OK sau khi key limit lên $0.5). Bài học: "
                   "id thiếu :free đi cổng trả phí — key limit=0 là 403 mọi lần gọi. "
                   "Không có bản :free; trần output 32k."),
    ModelInfo("cohere/north-mini-code:free", "North Mini Code", 256_000, 64_000,
              note="chuyên viết/sửa code"),
    ModelInfo("poolside/laguna-s-2.1:free", "Laguna S 2.1 (Poolside)", 262_144, 32_768,
              note="dự phòng cho vai trò code"),
    ModelInfo("poolside/laguna-xs-2.1:free", "Laguna XS 2.1 (Poolside)", 262_144, 32_768,
              note="coding agent 33B-A3B mới (2026-10) — dự phòng code, chưa đo riêng"),
    ModelInfo("liquid/lfm-2.5-2.6b:free", "LFM2.5-2.6B", 65_536, 8_192,
              note="rẻ nhất nhưng CHỈ trả 8k token — không viết report dài"),
    ModelInfo("inclusionai/ling-3.0-flash-sante:free", "Ling 3.0 Flash", 262_144, 32_768,
              note="dự phòng đa năng"),
    ModelInfo("apodex/apodex-1.1-mini:free", "Apodex 1.1 Mini", 262_144, 235_929,
              note="reasoning-first, chuyên research/dự báo (2026-10); output tới "
                   "235k — hợp vai trò viết dài, chưa đo riêng"),
    ModelInfo("google/gemma-4-26b-a4b-it:free", "Gemma 4 26B MoE", 262_144, 32_768,
              note="Google MoE đa năng (2026-10), chưa đo riêng"),
    ModelInfo("google/gemma-4-31b-it:free", "Gemma 4 31B", 262_144, 32_768,
              vision=True, note="Google dense đa năng + multimodal (2026-10), chưa đo riêng"),
    # 2026-10-15 — NGUỒI DÙNG yêu cầu thêm NGUYÊN văn, đảo lại quyết định cũ ở
    # dòng 67-68 (trước đây loại cả dòng nemotron-3 với lý do "dữ liệu cũ").
    # Chỉ thêm đúng bản ULTRA, KHÔNG mở lại cả dòng: nano/super vẫn để ngoài.
    # ctx/out đọc thật từ GET /api/v1/models (top_provider.max_completion_tokens)
    # — suy ra bằng `ctx // 8` sẽ ra 32768 và cắt cụt bài dài.
    ModelInfo("nvidia/nemotron-3-ultra-550b-a55b:free", "Nemotron 3 Ultra 550B",
              1_000_000, 65_536,
              note="550B-A55B MoE, ctx 1.000.000 — LỚN NHẤT catalog, đọc được báo "
                   "cáo dài không cắt. MoE thì chậm hơn model đặc. Chưa đo riêng "
                   "trong app: xếp sau model đã đo thật."),
]}

# Thứ tự ưu tiên theo vai trò. Xếp dựa trên ĐO THẬT, không phải trực giác:
#   dots-3-note: 7/7 lượt thành công (tổng hợp 2, kế hoạch 1, critic 1, báo cáo 3)
#     + lượt live forecast 2026-10-07 (manager/extract/evidence/critic/writer/reviewer)
#   north-mini-code: 4/4 lượt code thành công
#   apodex-1.1-mini: 3/3 lượt live forecast (tổng hợp, tri thức, ý tưởng) — lên slot 2
#   laguna-xs-2.1: probe gọi thật OK (dự phòng code)
#   glm-5.2:free CHẾT 2026-10-07 → thay bằng gemma/apodex (slot dự phòng cuối)
#   ling-3.1-flash: SỐNG LẠI 2026-10-07 — 403 trước đó là do key limit=0 (id
#     thiếu :free nên đi cổng trả phí); người dùng nâng limit key lên $0.5 thì probe
#     OK 2352ms. Về lại slot đầu các vai trò reasoning (vị trí đo cũ), apodex/dots
#     đã chứng minh live thì giữ slot 2-3.
#   gemma-4 26B/31B: 429 provider 2 lần liên tiếp (probe) — chưa rõ nhất thời hay
#     triền miên, chỉ đứng slot 3 (cơ chế thử lại 429 của Crew.ask tự xử lý).
# Mọi vai trò cần ≥2 lựa chọn, vì model free có lúc quá tải.
ROLE_MODELS: dict[str, list[str]] = {
    # tra cứu + trích xuất: việc rẻ, chạy nhiều, không cần model mạnh
    "search": ["liquid/lfm-2.5-2.6b:free", "inclusionai/ling-3.0-flash-sante:free",
               "google/gemma-4-26b-a4b-it:free"],
    # Trích xuất: đây là CỔNG CHẤN LƯỢNG của cả lượt chạy — model yếu ở đây thì
    # giữ nhầm bài lạc đề và cả báo cáo đi theo (đã gặp: 14 ứng viên → giữ 2, một
    # bài về y tế). dots-3-note quyết định tốt hơn lfm-2.5 rõ rệt.
    "extract": ["dots-studio/dots-3-note-preview:free", "liquid/lfm-2.5-2.6b:free",
                "google/gemma-4-31b-it:free"],
    # tổng hợp phương pháp: đọc nhiều abstract + viết dài
    "synthesize": ["inclusionai/ling-3.1-flash", "apodex/apodex-1.1-mini:free",
                   "dots-studio/dots-3-note-preview:free", "google/gemma-4-26b-a4b-it:free"],
    # kế hoạch + critic: JSON / markdown có cấu trúc.
    # Đo thật 2026-09-26 với đúng prompt planner (literature ~5k token) trên model
    # cũ cho thấy tham số reasoning quyết định thành bại:
    #   effort=low  → 27s, 6.290 ký tự (thành công)
    #   không tham số → 33s, reasoning 12.665 ký tự → rỗng (hỏng)
    # Bài học giữ lại cho mọi model reasoning: luôn gửi effort rõ ràng, không để
    # trống (xem _reasoning_field + FALLBACK_EFFORT trong services.py).
    "planner": ["inclusionai/ling-3.1-flash", "dots-studio/dots-3-note-preview:free",
                "apodex/apodex-1.1-mini:free", "google/gemma-4-26b-a4b-it:free"],
    "critic": ["inclusionai/ling-3.1-flash", "dots-studio/dots-3-note-preview:free",
               "apodex/apodex-1.1-mini:free", "google/gemma-4-31b-it:free"],
    "analyst": ["inclusionai/ling-3.1-flash", "dots-studio/dots-3-note-preview:free",
                "apodex/apodex-1.1-mini:free", "google/gemma-4-26b-a4b-it:free"],
    # code
    "coder": ["cohere/north-mini-code:free", "poolside/laguna-s-2.1:free",
              "poolside/laguna-xs-2.1:free"],
    "runner": ["cohere/north-mini-code:free", "poolside/laguna-s-2.1:free",
               "poolside/laguna-xs-2.1:free"],
    # báo cáo: dots-3-note đo được 3/3 lần, lần đầu chỉ 22s cho 4.6k token
    "reporter": ["dots-studio/dots-3-note-preview:free", "inclusionai/ling-3.1-flash",
                 "apodex/apodex-1.1-mini:free"],
    # ---- sơ đồ DAG (crew_graph.py) ----
    # Mọi vai trò mới đều xếp theo số đo các vai trò cũ tương đương, và vẫn giữ
    # ≥2 lựa chọn vì model free có lúc quá tải đồng loạt.
    # manager: ra JSON roadmap + chạm vào ngữ cảnh lớn → dots-3-note (ổn định JSON)
    "manager": ["dots-studio/dots-3-note-preview:free", "inclusionai/ling-3.1-flash",
                "apodex/apodex-1.1-mini:free", "google/gemma-4-31b-it:free"],
    # data: tổng hợp từ tool, đầu ra ngắn → rẻ trước
    "data": ["liquid/lfm-2.5-2.6b:free", "dots-studio/dots-3-note-preview:free",
             "google/gemma-4-26b-a4b-it:free"],
    # evidence: cổng chống ảo giác — cần model đọc trung thực, ra JSON câu↔quote
    "evidence": ["dots-studio/dots-3-note-preview:free", "liquid/lfm-2.5-2.6b:free",
                 "google/gemma-4-26b-a4b-it:free"],
    # idea: văn dài, tìm pattern và gap. (Khoá "synthesizer" ở đây ĐÃ BỎ — nó
    # trùng với bản trong khối sơ đồ DAG bên dưới, mà dict Python ghi đè
    # khoá trùng nên bản này chết lặng lẽ; ai sửa nó sẽ thấy không có tác dụng.)
    "idea": ["inclusionai/ling-3.1-flash", "apodex/apodex-1.1-mini:free",
             "dots-studio/dots-3-note-preview:free", "google/gemma-4-31b-it:free"],
    # writer/reviewer: apodex hợp viết dài (output 235k); reviewer giữ dots đầu.
    # nemotron-3-ultra ctx 1M: đọc được cả báo cáo dài + số liệu + review mà
    # không phải cắt. CHƯA đo trong app nên xếp SAU model đã đo thật, không
    # giành slot 1 — nếu 429 nhiều thì dots/ling phải còn đứng trước.
    "writer": ["dots-studio/dots-3-note-preview:free", "inclusionai/ling-3.1-flash",
               "apodex/apodex-1.1-mini:free", "nvidia/nemotron-3-ultra-550b-a55b:free"],
    "reviewer": ["dots-studio/dots-3-note-preview:free", "inclusionai/ling-3.1-flash",
                 "apodex/apodex-1.1-mini:free", "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # synthesizer: đọc nhiều abstract + hợp đồng + evidence, context rất lớn thì lợi
    "synthesizer": ["inclusionai/ling-3.1-flash", "apodex/apodex-1.1-mini:free",
                    "dots-studio/dots-3-note-preview:free",
                    "nvidia/nemotron-3-ultra-550b-a55b:free"],
    # ---- Tiered model selection (Ý tưởng 6) ----
    # Vai trò mới cho taxonomy, deep reader, verifier, reflection
    "taxonomy": ["cohere/north-mini-code:free", "dots-studio/dots-3-note-preview:free"],
    "deep_reader": ["dots-studio/dots-3-note-preview:free", "inclusionai/ling-3.1-flash"],
    "verifier": ["inclusionai/ling-3.1-flash", "dots-studio/dots-3-note-preview:free"],
    "reflection": ["apodex/apodex-1.1-mini:free", "inclusionai/ling-3.1-flash"],
    # inventory là pure code (0 requests) nên KHÔNG có trong ROLE_MODELS —
    # test bắt mọi role ≥2 model, để [] sẽ rớt collection.
    "judge": ["inclusionai/ling-3.1-flash", "dots-studio/dots-3-note-preview:free"],
    # analyzer (M3): trích metadata batch + đối chiếu claims — việc đọc trung
    # thực, ra JSON; dots đầu vì ổn định JSON, ling dự phòng
    "analyzer": ["dots-studio/dots-3-note-preview:free", "inclusionai/ling-3.1-flash"],
}

ROLE_LABEL = {
    "search": "Tìm paper", "extract": "Trích xuất", "synthesize": "Tổng hợp phương pháp",
    "planner": "Lập kế hoạch", "critic": "Critic", "analyst": "Phân tích kết quả",
    "coder": "Viết code", "runner": "Chạy thử", "reporter": "Viết báo cáo",
    "manager": "Quản lý nghiên cứu", "data": "Thu thập dữ liệu",
    "evidence": "Kiểm chứng dẫn chứng", "synthesizer": "Tổng hợp tri thức",
    "idea": "Gợi ý giả thuyết", "writer": "Viết báo cáo", "reviewer": "Phản biện",
    # Vai trò mới (Phase 2-3) — inventory là pure code nên không có label role
    "taxonomy": "Phân loại paper", "deep_reader": "Đọc sâu",
    "verifier": "Kiểm chứng trích dẫn", "reflection": "Phản tư",
    "judge": "Đánh giá", "analyzer": "Trích xuất metadata",
}

# Mức suy nghĩ cho từng vai trò. Token reasoning tính vào max_tokens, và cũng là
# token trả phí/tốn quota — nên chỉ bật "low" cho đúng 3 việc thật sự cần suy nghĩ
# (thiết kế thí nghiệm, chấm điểm, phân tích kết quả); phần còn lại tắt hẳn.
ROLE_EFFORT = {
    "search": "none", "extract": "none", "synthesize": "none",
    "planner": "low", "critic": "low", "analyst": "low",
    "coder": "none", "runner": "none", "reporter": "none",
    "manager": "none", "data": "none", "evidence": "none", "synthesizer": "none",
    "idea": "none", "writer": "none", "reviewer": "low",
    # Vai trò mới
    "taxonomy": "none", "deep_reader": "none", "verifier": "low",
    "reflection": "low", "judge": "low", "analyzer": "none",
}

# ============================ tự phát hiện model free ============================

MODELS_ENDPOINT = "https://openrouter.ai/api/v1/models"
# Tiền tố không bao giờ tự thêm (dù API còn liệt kê):
# - inkling: 403 với lời gọi thường; - nemotron-3*: loại theo yêu cầu người dùng.
BLOCKED_MODEL_PREFIXES = ("thinkingmachines/inkling", "nvidia/nemotron-3")


def _price_is_free(pricing: dict) -> bool:
    """Giá 0/0 mới là free. Thiếu key hoặc None KHÔNG tính là free — model trả
    phí mà API lược pricing mà lọt vào pool thì crew đốt tiền/403."""
    if not isinstance(pricing, dict):
        return False
    if "prompt" not in pricing or "completion" not in pricing:
        return False
    try:
        return float(pricing.get("prompt") or 0) == 0 and \
            float(pricing.get("completion") or 0) == 0
    except (TypeError, ValueError):
        return False


def discover_free_models(fetcher=None) -> dict[str, ModelInfo]:
    """Quét GET /api/v1/models (không tốn quota suy luận), trả model free thật.

    Chỉ nhận id `:free` + giá prompt/completion đều 0 + context > 0, và bỏ qua
    `BLOCKED_MODEL_PREFIXES`. `fetcher` để test chọc dữ liệu giả, không chạm mạng.
    """
    import requests
    raw = fetcher() if fetcher else requests.get(MODELS_ENDPOINT, timeout=15).json()
    items = (raw.get("data") if isinstance(raw, dict) else raw) or []
    found: dict[str, ModelInfo] = {}
    for m in items:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "")
        if not mid.endswith(":free") or mid in FREE_MODELS:
            continue
        if any(mid.startswith(p) for p in BLOCKED_MODEL_PREFIXES):
            continue
        if not _price_is_free(m.get("pricing") or {}):
            continue
        try:
            ctx = int(m.get("context_length") or 0)
        except (TypeError, ValueError):
            ctx = 0
        if ctx <= 0:
            continue
        try:
            mx = int((m.get("top_provider") or {}).get("max_completion_tokens") or 0)
        except (TypeError, ValueError):
            mx = 0
        if mx <= 0:
            mx = min(max(ctx // 8, 8192), 32768)
        found[mid] = ModelInfo(mid, str(m.get("name") or mid), ctx, mx,
                               note="tự phát hiện từ /models — dự phòng cuối, chưa đo riêng")
    return found


_MERGE_LOCK = threading.Lock()


def merge_discovered(found: dict[str, ModelInfo]) -> list[str]:
    """Thêm model mới vào catalog + cuối mọi hàng dự phòng. Trả về id mới thêm.

    Model lạ chỉ đứng cuối hàng nên không bao giờ tranh slot đã đo; cơ chế skip
    403/404/400 của `Crew.ask` tự loại model không gọi được (tốn tối đa 1 request
    để biết).
    """
    with _MERGE_LOCK:
        added = [mid for mid in (found or {}) if mid not in FREE_MODELS]
        for mid in added:
            FREE_MODELS[mid] = found[mid]
        for lst in ROLE_MODELS.values():
            for mid in added:
                if mid not in lst:
                    lst.append(mid)
        return added


def auto_refresh_models() -> list[str]:
    """Quét một lần lúc mở app. Không mạng / tắt trong Cài đặt / đang test →
    im lặng bỏ qua, app chạy tiếp bằng list chốt trong file."""
    if os.environ.get("NEWSREPORTS_NO_AUTO_MODEL_REFRESH"):
        return []
    try:
        if not storage.get_setting("models_auto_refresh", True):
            return []
    except Exception:
        return []
    try:
        return merge_discovered(discover_free_models())
    except Exception:
        return []


def refresh_models_async() -> None:
    """Gọi ở khởi động: quét nền, không chặn UI."""
    threading.Thread(target=auto_refresh_models, daemon=True).start()


def utc_date(now: float | None = None) -> str:
    return dt.datetime.utcfromtimestamp(now if now is not None else time.time()).date().isoformat()


def next_reset_dt(now: float | None = None) -> dt.datetime:
    """Thời điểm quota reset (0h UTC) — để báo người dùng còn bao lâu nữa mới có."""
    now = now if now is not None else time.time()
    d = dt.datetime.utcfromtimestamp(now)
    return dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc) + dt.timedelta(days=1)


def reset_countdown(now: float | None = None) -> str:
    """'07:00 UTC (còn 6h12)' — dùng chung cho thông báo hết quota và trang Crew."""
    nxt = next_reset_dt(now)
    now_utc = (dt.datetime.utcfromtimestamp(now) if now is not None
               else dt.datetime.now(dt.timezone.utc)).replace(tzinfo=dt.timezone.utc)
    h, m = divmod(max(0, int((nxt - now_utc).total_seconds())), 3600)
    return f"{nxt:%H:%M} UTC (còn {h}h{m // 60:02d})"


class BudgetExhausted(RuntimeError):
    """Hết quota ngày — dừng cả run, không phải lỗi cần thử lại."""


class Budget:
    """Nút chặn request. Dùng chung cho cả trang AI lẫn crew (nên có khoá)."""

    def __init__(self, clock: Callable[[], float] | None = None,
                 sleep: Callable[[float], None] | None = None):
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._lock = threading.Lock()
        self._recent: deque[float] = deque()      # mốc thời gian request gần đây
        self._day: str = utc_date()
        self._local = _new_usage()                # đếm cục bộ hôm nay
        self._server_used: int | None = None      # số thật từ /api/v1/key
        self._server_limit: int | None = None
        self._chat_reserve = int(storage.get_setting("crew_chat_reserve", DEFAULT_CHAT_RESERVE))
        self._day_cap = int(storage.get_setting("crew_day_cap", FREE_RPD))
        self._waited = 0.0                        # tổng số giây phải chờ
        self._cooldown: dict[str, float] = {}     # model → mốc hết khoá (sandbox clock)
        self._save_failed = False                 # ghi store.json có thất bại không
        self._save_err = ""
        self._load_day()

    # ---------- lưu/đọc ----------
    def _load_day(self):
        self._day = utc_date()
        self._local = storage.get_usage(self._day) or _new_usage()

    def _save_day(self):
        """Ghi số liệu. KHÔNG nuốt lỗi im lặng: mất số đếm nghĩa là app tưởng còn
        1000 request trong khi thật ra đã hết → phải hiện ra cho người dùng biết."""
        try:
            storage.save_usage(self._day, self._local)
            self._save_failed = False
            self._save_err = ""
        except Exception as e:  # noqa: BLE001
            self._save_failed = True
            self._save_err = f"{type(e).__name__}: {e}"[:200]

    def _roll_day(self):
        """Sang ngày UTC mới → đếm lại từ 0 và xoá cửa sổ phút.

        Dùng ngày UTC theo đồng hồ máy là đủ an toàn: nếu lệch, `refresh_quota()`
        sẽ lấy lại số thật của server (và ta luôn lấy max trong hai nguồn).
        """
        today = utc_date()
        if today != self._day:
            self._day = today
            self._local = _new_usage()
            self._recent.clear()

    # ---------- truy vấn ----------
    @property
    def day_used(self) -> int:
        with self._lock:
            self._roll_day()
            local = int(self._local.get("calls", 0))
        if self._server_used is None:
            return local
        return max(local, self._server_used)

    @property
    def day_cap(self) -> int:
        if self._server_limit:
            return min(self._day_cap, int(self._server_limit))
        return self._day_cap

    @property
    def crew_cap(self) -> int:
        """Trần riêng của crew = hạn mức ngày trừ phần dành cho chat."""
        return max(0, self.day_cap - self._chat_reserve)

    def remaining(self, kind: str = "crew") -> int:
        cap = self.crew_cap if kind == "crew" else self.day_cap
        return max(0, cap - self.day_used)

    def snapshot(self) -> dict:
        with self._lock:
            self._roll_day()
            u = dict(self._local)
            recent = len(self._recent)
        calls = int(u.get("calls", 0))
        by_model = dict(u.get("by_model") or {})
        by_stage = dict(u.get("by_stage") or {})
        by_role = dict(u.get("by_role") or {})
        return {
            "date_utc": self._day,
            "calls": calls,
            "cap": self.day_cap,
            "used_pct": round(100 * calls / max(1, self.day_cap)),
            "server_used": self._server_used,
            "server_remaining": (None if self._server_used is None or not self._server_limit
                                 else max(0, int(self._server_limit) - self._server_used)),
            "chat_reserve": self._chat_reserve,
            "crew_cap": self.crew_cap,
            "crew_remaining": self.remaining("crew"),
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

    # ---------- đồng bộ số liệu thật ----------
    def refresh_quota(self, api_key: str) -> dict:
        """Gọi GET /api/v1/key (không tốn request suy luận) để lấy số thật."""
        import requests
        r = requests.get(QUOTA_ENDPOINT,
                         headers={"Authorization": f"Bearer {api_key}"}, timeout=20)
        r.raise_for_status()
        fr = (r.json().get("data") or {}).get("free_model_daily_requests") or {}
        with self._lock:
            self._server_used = fr.get("used")
            self._server_limit = fr.get("limit")
        return self.snapshot()

    # ---------- chặn ----------
    def _cooldown_left(self, model: str) -> float:
        until = self._cooldown.get(model, 0.0)
        return max(0.0, until - self._clock())

    def note_model_failure(self, model: str, seconds: float = 60.0):
        """Model vừa lỗi/429 → tạm khoá nó để thử model khác, tránh đốt request."""
        with self._lock:
            self._cooldown[model] = self._clock() + seconds

    def _usable_models(self, role: str, skip: set[str]) -> list[str]:
        out = []
        for m in ROLE_MODELS.get(role, list(FREE_MODELS)):
            if m in skip or m not in FREE_MODELS:
                continue
            if self._cooldown_left(m) > 0:
                continue
            out.append(m)
        return out

    def wait_slot(self, kind: str, model: str, stage: str, role: str = "") -> None:
        """Chờ (nếu cần) rồi mới được gửi 1 request. Bố cục trong `should_stop`
        để người dùng bấm Dừng không phải đợi hết thời gian chờ."""
        while True:
            with self._lock:
                self._roll_day()
                # 1) hạn mức ngày
                cap = self.crew_cap if kind == "crew" else self.day_cap
                used = max(int(self._local.get("calls", 0)),
                           self._server_used or 0)
                if used >= cap:
                    raise BudgetExhausted(
                        f"Hết hạn mức ngày ({used}/{cap} request). "
                        f"Quota reset lúc {reset_countdown()}.")
                # 2) hạn mứn phút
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
            self._waited += nap
            self._sleep(min(nap, 5.0))

    # ---------- ghi kết quả ----------
    def record(self, model: str, ok: bool, tokens_in: int = 0, tokens_out: int = 0,
               stage: str = "", err: str = ""):
        with self._lock:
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


# Một instance dùng chung cho cả app (trang AI + crew).
BUDGET = Budget()


def fit_context(messages: list[dict], model: str, reserve: int = 4000) -> list[dict]:
    """Cắt bớt lịch sử cho vừa context của model (lfm-2.5 chỉ 65k!).

    Cả hai kiểu: bỏ lượt cũ khỏi đầu, và — khi *một* lượt đơn lẻ đã dài hơn cả
    cửa sổ — cắt bớt chính nội dung lượt đó. Không có nhánh thứ hai thì một
    prompt khổng lồ sẽ đi trọn và provider cắt ngang giữa chừng.
    """
    info = FREE_MODELS.get(model)
    if not info:
        return messages
    limit = max(4096, info.context - reserve)
    out: list[dict] = []
    total = 0
    for m in reversed(messages):
        content = str(m.get("content", ""))
        # ước lượng ~3,5 ký tự/token (tiếng Việt nhiều ký tự nhiều byte → hơn)
        cost = int(len(content) / 3.5) + 8
        if total + cost > limit:
            if out:
                break
            room = max(1000, limit - total)
            content = (content[:room]
                       + "\n\n[... phần cuối đã bị cắt để vừa context của model ...]")
        total += cost
        out.append({**m, "content": content})
    out.reverse()
    return out


def fit_output(model: str, want: int, headroom: int = 512) -> int:
    """Giới hạn max_tokens theo trần thật của model (lfm-2.5 chỉ 8192)."""
    info = FREE_MODELS.get(model)
    cap = (info.max_out if info else 8_000)
    return max(512, min(int(want), cap - headroom))


def estimate_prompt_tokens(messages: list[dict]) -> int:
    """Ước lượng token của prompt. Tiếng Việt nhiều ký tự nhiều byte nên dùng
    ~3,5 ký tự/token (thay vì 4 như tiếng Anh). Chỉ cần đủ gần để đặt ngân sách
    trả lời hợp lý — không cần chính xác tuyệt đối."""
    n = sum(len(str(m.get("content", ""))) for m in messages or [])
    return int(n / 3.5) + 16 * len(messages or [])


class TokenMemory:
    """Nhớ số token mà mỗi (model, vai trò) thực sự cần, để lượt sau khỏi bị cắt.

    Vấn đề quan sát được: cùng một vai trò "critic" nhưng prompt của critic
    cuối lớn gấp ~3 lần critic đầu. Ngân sách cố định thì cắt ở bước này, thừa ở
    bước kia. Ở đây lưu số token đã dùng thật của lần gần nhất rồi cộng 15% biên
    an toàn — lượt sau khỏi phải mất một request + nửa phút chỉ để thử lại.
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
            # giữ nguyên giá trị lớn nhất từng thấy cho tới khi người dùng xoá cài đặt
            if int(used_tokens) <= int(self.data.get(k, 0)):
                return
            self.data[k] = int(used_tokens)
            try:
                storage.set_setting(self.KEY, self.data)
            except Exception:
                pass

    def all(self) -> dict:
        return dict(self.data)
