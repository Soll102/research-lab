"""Regression tests cho NewsReports — chạy: python tests/test_core.py

Không cần mạng (stub toàn bộ services/storage). Test mạng thật (tùy chọn):
    RUN_LIVE=1 python tests/test_core.py
Yêu cầu: PySide6 (chạy offscreen tự động qua biến môi trường).
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import services, storage, ui_main

PASS = []


def ok(name: str):
    PASS.append(name)
    print(f"  PASS {name}")


# ---------- dữ liệu mẫu + stub ----------
PAPERS = [
    {"id": "arxiv-1", "source": "arXiv", "title": "Paper A", "authors": ["X"],
     "abstract": "abs", "published": "2026-01-01", "url": "https://arxiv.org/abs/1",
     "pdf_url": "https://arxiv.org/pdf/1.pdf", "citations": 0, "venue": "cs.AI"},
    {"id": "s2-1", "source": "Semantic Scholar", "title": "Paper B", "authors": ["Y"],
     "abstract": "", "published": "2025-06-01", "url": "https://s2/b", "pdf_url": "",
     "categories": [], "citations": 4213, "venue": "NeurIPS"},
]
NEWS = [
    {"id": "n1", "source": "HackerNews", "title": "Tin 1", "url": "https://x/1",
     "points": 10, "comments": 2, "author": "a", "published": "", "desc": "mô tả 1"},
    {"id": "n2", "source": "Dev.to", "title": "Tin 2", "url": "https://x/2",
     "points": 5, "comments": 1, "author": "b", "published": "", "desc": ""},
]
REPOS = [{"id": "r1", "full_name": "o/r", "desc": "d", "stars": 100, "forks": 10,
          "lang": "Go", "url": "https://github.com/o/r"}]
DIRTY_TREND = [{"id": "x", "full_name": "sponsors/rohitg00", "url": "", "desc": "",
                "lang": "", "stars": "12,345", "forks": None,
                "stars_period": "today", "period": "today"}]
HIST = [
    {"type": "chat", "input": "Câu hỏi cũ?", "output": "**Trả lời cũ 2**", "ts": time.time()},
    {"type": "summary", "input": "Tóm tắt 1 mục", "output": "**Trả lời cũ 1**", "ts": time.time()},
]

captured = {"sum_papers": None, "ask_ctx": [], "stream_parts": []}


def stream_sum(n, r, k, m, p=()):
    captured["sum_papers"] = p
    for part in ["**phần 1**", "**phần 1** tiếp"] if (n or r or p) else iter([]):
        captured["stream_parts"].append(part)
        yield part


def stream_ask(ctx, q, k, m):
    captured["ask_ctx"].append(ctx)
    yield "trả lời: " + q


storage.get_cache = lambda key, max_age: None
storage.set_cache = lambda key, data: None
storage.get_bookmarks = lambda: []
storage.get_history = lambda: HIST
storage.push_history = lambda e: [e]
storage.clear_history = lambda: None
storage.get_api_key = lambda: "k"
storage.get_model = lambda: "nex-agi/nex-n2.5-pro:free"
storage.get_github_token = lambda: ""
services.fetch_hackernews = lambda kind, n: []
services.fetch_devto = lambda n: []
services.fetch_trending = lambda rng, lang, n, t: []
services.fetch_research = lambda src, q, lim, yr: PAPERS
services.summarize_stream = stream_sum
services.suggest_ideas_stream = lambda n, r, k, m, p=(): iter(["ý tưởng"])
services.ask_stream = stream_ask

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QPushButton

app = QApplication([])
app.setStyleSheet(Path(__file__).resolve().parent.parent.joinpath("core", "theme.qss")
                  .read_text(encoding="utf-8"))
win = ui_main.MainWindow()
win.show()
app.processEvents()


def spin():
    for _ in range(300):
        app.processEvents()
        if not win._workers:
            break
        time.sleep(0.01)


def count_cards(layout):
    return sum(1 for i in range(layout.count())
               if (w := layout.itemAt(i).widget())
               and w.objectName() in ("card", "card_selected"))


# ---------- 1. cache dị biệt không được làm crash ----------
print("[1] dirty-cache render")
win.repos = DIRTY_TREND
win._render_trending()
ok("trend schema lạ render không crash (sponsors/ + stars dạng chuỗi)")

# ---------- 2. luồng AI: streaming + khôi phục + nối mạch ----------
print("[2] AI chat")
assert win._last_ai_out == "**Trả lời cũ 2**", "restore sai thứ tự lịch sử"
ok("khôi phục 2 lượt chat, _last_ai_out = mới nhất")
win.news = NEWS
win.repos = REPOS
win.sel_news = {"n1"}
win.sel_repos = {"r1"}
win._update_count()
win.on_summarize()
spin()
assert win._last_ai_out == "**phần 1** tiếp", "streaming không đổ đủ"
ok("streaming tóm tắt đổ dần vào luồng")
win.txt_chat.setText("hỏi thêm?")
win.on_chat()
spin()
assert "Tin 1" in captured["ask_ctx"][-1], "ngữ cảnh thiếu tin đã chọn"
ok("hỏi thêm có ngữ cảnh tin/repo")

# ---------- 3. Papers: lazy load + topic + PDF + bookmark ----------
print("[3] Papers")
win._set_page("papers")
spin()
assert len(win.papers) == 2 and count_cards(win.papers_layout) == 2
ok("lazy load + render 2 paper")
assert win.cbo_ptopic.count() == 1 + len(ui_main.config.RESEARCH_TOPICS)
idx = win.cbo_ptopic.findText("LLM / GPT")
win._on_topic_pick(idx)
spin()
assert win.txt_pquery.text() == ui_main.config.RESEARCH_TOPICS["LLM / GPT"]
ok("combo chủ đề tự điền query")
btns = win.papers_layout.itemAt(0).widget().findChildren(QPushButton)
assert any("PDF" in b.text() for b in btns), "card 1 thiếu nút PDF"
btns2 = win.papers_layout.itemAt(1).widget().findChildren(QPushButton)
assert not any("PDF" in b.text() for b in btns2), "card 2 không được có PDF"
ok("nút PDF chỉ hiện khi có pdf_url")

bookmarks = {"n1"}
storage.toggle_bookmark = lambda i: (bookmarks.symmetric_difference_update({i}), list(bookmarks))[1]
win.bookmarks = set(storage.toggle_bookmark("arxiv-1"))
win._update_count()
win._render_papers()
win._render_saved()
win._set_page("saved")
app.processEvents()
assert count_cards(win.saved_layout) == 2, f"Đã lưu thiếu card: {count_cards(win.saved_layout)}"
ok("Đã lưu gộp tin + paper đã bookmark")
win._unmark("arxiv-1")
app.processEvents()
assert count_cards(win.saved_layout) == 1
ok("bỏ lưu paper")

# ---------- 4. feedback states của nút Tải papers ----------
print("[4] feedback")
state = {"mode": "ok"}
services.fetch_research = lambda src, q, lim, yr: (
    (_ for _ in ()).throw(RuntimeError("mạng chết")) if state["mode"] == "error"
    else [] if state["mode"] == "empty" else PAPERS)
win.load_papers(True)
spin()
assert win.b_load.isEnabled() and win.b_load.text() == "Tải papers"
ok("nút khôi phục sau khi tải")
state["mode"] = "error"
win.load_papers(True)
spin()
errs = [win.papers_layout.itemAt(i).widget() for i in range(win.papers_layout.count())]
assert any(w and "Lỗi tải papers" in w.text() for w in errs if w)
ok("lỗi hiển thị inline trên trang")
state["mode"] = "empty"
win.load_papers(True)
spin()
assert "0 paper" in win.lbl_papers_info.text()
ok("kết quả rỗng có thông báo riêng")

# ---------- 5. focus ring: nút focus không có viền trắng ----------
print("[5] focus ring")
b = QPushButton("Tải papers")
b.setObjectName("primary")
b.resize(140, 36)
b.show()
b.setFocus()
app.processEvents()
img = b.grab().toImage()
white = sum(1 for x in range(img.width()) for y in (0, img.height() - 1)
            if img.pixelColor(x, y).red() > 235 and img.pixelColor(x, y).green() > 235
            and img.pixelColor(x, y).blue() > 235)
b.hide()
assert white == 0, f"focus ring trắng còn {white} px"
ok("nút focus không có viền trắng")

# ---------- 6. streaming UTF-8: tiếng Việt không được mojibake ----------
print("[6] streaming tiếng Việt")


class FakeSSE:
    status_code = 200

    def __init__(self, payload: bytes):
        self._b = payload

    def iter_content(self, chunk_size=1024):
        for i in range(0, len(self._b), 3):  # 3 byte/lần → ký tự UTF-8 bị cắt giữa chừng
            yield self._b[i:i + 3]


VI = "Chào bạn! Lập trình tiếng Việt có dấu: ạ ế ỗ ứ"
payload = ('data: {"choices":[{"delta":{"content":"' + VI + '"}}]}\n\n'
           'data: [DONE]\n\n').encode("utf-8")
_real_post = services.requests.post
services.requests.post = lambda *a, **kw: FakeSSE(payload)
try:
    got = ""
    for part in services._chat_stream([{"role": "user", "content": "x"}], "k", "m"):
        got = part
finally:
    services.requests.post = _real_post
assert got == VI, f"mojibake tiếng Việt: {got!r}"
ok("SSE UTF-8 sạch dù byte bị cắt giữa ký tự (bug latin-1 của iter_lines)")

# ---------- 7. throttle streaming: gom chunk, không vẽ mỗi chunk ----------
print("[7] throttle streaming")
from PySide6.QtWidgets import QLabel

_lbl = QLabel("chờ")
_lbl.setObjectName("msgtext")
chunk, stop_stream = win._throttled_stream(_lbl)
for i in range(60):  # 60 chunk bắn liên tiếp trong vài ms
    chunk(f"**phần {i}**")
app.processEvents()
assert _lbl.text() == "chờ", "phải gom chunk lại, không vẽ ngay từng cái"
_t0 = time.time()
while time.time() - _t0 < 0.6:
    app.processEvents()
    time.sleep(0.01)
assert "phần 59" in _lbl.text(), _lbl.text()
stop_stream()
ok("60 chunk dồn trong 1 tick vẽ, nội dung là bản mới nhất")

# ---------- 8. ghim đáy khi streaming + nút Tóm tắt ở Trending ----------
print("[8] ghim đáy + nút Trending")
_sb = win.chat_scroll.verticalScrollBar()
win._follow_bottom = True
win._on_chat_range(0, 100000)  # giả lập nội dung cao lên khi AI xuống dòng
assert _sb.value() == _sb.maximum(), "phải ghim xuống đáy khi đang bám"
win._follow_bottom = False
_before = _sb.value()
win._on_chat_range(0, 100000)
assert _sb.value() == _before, "không được kéo xuống khi user đang đọc ở trên"
ok("ghim đáy cùng nhịp layout; không kéo khi đang đọc ở trên")

from PySide6.QtWidgets import QPushButton as _QPB

_trend_btns = [b.text() for b in win.pages["trend"].findChildren(_QPB)]
assert "Tóm tắt" in _trend_btns and "Gợi ý ý tưởng" in _trend_btns, _trend_btns
ok("Trending có nút Tóm tắt + Gợi ý ý tưởng")

# ---------- 9. khôi phục luồng: rút gọn output dài ----------
print("[9] restore rút gọn")
storage.get_history = lambda: [
    {"type": "summary", "input": "Tóm tắt dài", "output": "x" * 5000, "ts": time.time()}]
_before = win.chat_layout.count()
win._restore_thread()
app.processEvents()
assert win.chat_layout.count() > _before
assert any("rút gọn" in l.text() for l in win.chat_body.findChildren(QLabel)), \
    "phải rút gọn bản dài khi khôi phục"
assert len(win._last_ai_out) == 5000, "hỏi nối mạch vẫn dùng bản đầy đủ"
ok("restore rút gọn output dài, _last_ai_out giữ bản đầy đủ")

# ---------- 10. (tùy chọn) mạng thật ----------
if os.environ.get("RUN_LIVE"):
    print("[10] live network")
    from core import services as _s
    for src in ("arxiv", "hf"):
        data = _s.fetch_research(src, "LLM", 5, "Tất cả")
        print(f"  {src}: {len(data)} papers")
    assert len(data) >= 0
    ok("live fetch chạy")

print(f"\n=== {len(PASS)} tests PASS ===")
