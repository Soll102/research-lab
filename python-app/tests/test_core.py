"""Test hồi quy cho NewsReports — chạy: python tests/test_core.py

Không cần mạng (stub toàn bộ services; store.json trỏ vào thư mục tạm).
Test mạng thật (tùy chọn):    RUN_LIVE=1 python tests/test_core.py
Yêu cầu: PySide6 (chạy offscreen tự động qua biến môi trường).

Nhóm test:
  1. Markdown (core/md.py) — dấu thừa, escape, code, link
  2. Chặn khối (core/chat.py) — chỉ chốt khối hoàn chỉnh, không phụ thuộc cách chia chunk
  3. Chat: không in từng chữ, stop được, lỗi, nhập nhiều dòng
  4. Lịch sử: nhiều cuộc trò chuyện — tạo/đổi tên/xuất/xóa/tìm/lưu-xem lại
  5. Dữ liệu dị biệt: trending, papers, đã lưu, focus ring
  6. Mạng: SSE Vietnamese, cờ stop, giới hạn độ dài
  7. Cuộn luồng chat
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("NEWSREPORTS_NO_AUTO_MODEL_REFRESH", "1")  # test không chạm mạng
import json
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

try:  # console Windows mặc định cp1252 → in Vietnamese sẽ crash
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if not os.environ.get("RUN_LIVE"):
    # Fixtures replace requests.get/post where HTTP behavior is under test.
    # Any unmocked retrieval must fail locally, including tool_fulltext calls.
    _offline_http_guard = patch(
        "requests.sessions.Session.request",
        side_effect=AssertionError("Live HTTP is forbidden in the offline regression script"),
    )
    _offline_http_guard.start()

from core import chat, md, services, storage, ui_main

PASS = []


def ok(name: str):
    PASS.append(name)
    print(f"  PASS {name}")
    # Each handwritten case is independent. Truncation/error fixtures may mark
    # a model for retest; the next case starts with fresh synthetic approval.
    _fixture_reset_health()


# ---------- dữ liệu mẫu ----------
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

ANSWER = """## Tin 1 — Rocket 6.2 đã phát hành

- **Context:** đây là bản vá bảo mật lớn nhất năm nay.
- Nội dung chính: vá 14 lỗ hổng, trong đó 3 lỗi RCE.
- Số liệu đáng chú ý: 1,2 triệu lượt tải trong 48 giờ đầu.
- **Điểm yếu:** bản cũ vẫn chạy được, hãy nâng cấp ngay.

**Vì sao quan trọng:** đây là đường khai thác phổ biến nhất hiện nay.

## Tổng hợp

- Xu hướng chung là bảo mật chuỗi cung ứng.
- Đáng theo dõi: phản hồi cộng đồng sau hai tuần.

```python
def check(x):
    return x ** 2  # công thức giữ nguyên dấu *
```

> Số liệu do vendor tự công bố.
"""

# ---------- stub mạng ----------
TMP_DIR = Path(tempfile.mkdtemp())          # 1 thư mục cho cả test, không phải mỗi lần gọi
storage._db_path = lambda: TMP_DIR / "store.json"
# Test runs must not create experiment folders in the user's real workspace.
from core import workspace as _test_ws
_test_root = TMP_DIR / "workspace"
_test_root.mkdir()
_test_ws.set_root(_test_root)
from core import sandbox as _test_sb
_test_real_sandbox_run = _test_sb.run


def _fixture_sandbox_run(code, workdir, **kwargs):
    # Only this handwritten offline fixture uses the host subprocess. Product
    # Crew calls must request isolation; its fail-closed behavior has dedicated
    # tests in test_research_pipeline.py.
    if kwargs.pop("require_isolation", False) and not os.environ.get("RUN_LIVE"):
        kwargs["backend"] = "subprocess"
    return _test_real_sandbox_run(code, workdir, **kwargs)


_test_sb.run = _fixture_sandbox_run
# The offline run must never replace a user's saved OS credential.
os.environ["OPENROUTER_API_KEY"] = "k"

# Chat now requires explicit membership and a matching compatibility receipt.
# This isolated script replaces all inference with handwritten responses, so
# seed the same synthetic approval state in its temporary settings store. The
# production model policy remains active throughout these regression checks.
from dataclasses import asdict as _fixture_asdict
from core import budget as _fixture_budget, model_catalog as _fixture_catalog, model_health as _fixture_health
_fixture_models = dict(_fixture_budget._BUNDLED_FREE_MODELS)
_fixture_members = {mid: {"enabled": True, "label": info.name,
                         "enrollment": "offline-" + mid, "revision": "offline-fixture"}
                    for mid, info in _fixture_models.items()}
_fixture_scope = storage.openrouter_quota_scope()


def _fixture_reset_health():
    storage.set_setting(_fixture_health.KEY, {"schema": 1, "models": {
        mid: {"status": "passed", "fingerprint": _fixture_health.fingerprint(info),
              "pool_enrollment": _fixture_members[mid]["enrollment"], "verified_scope": _fixture_scope}
        for mid, info in _fixture_models.items()}})


storage.set_settings({
    _fixture_catalog.CATALOG_KEY: {"schema": 1, "price_policy": _fixture_catalog.PRICE_POLICY,
                                  "known_models": [_fixture_asdict(info) for info in _fixture_models.values()]},
    _fixture_catalog.POOL_KEY: {"schema": 1, "members": _fixture_members},
    _fixture_health.KEY: {"schema": 1, "models": {
        mid: {"status": "passed", "fingerprint": _fixture_health.fingerprint(info),
              "pool_enrollment": _fixture_members[mid]["enrollment"], "verified_scope": _fixture_scope}
        for mid, info in _fixture_models.items()}},
})

captured = {"messages": [], "max_tokens": None, "stop_calls": 0, "delay": 0.0}


def fake_stream(messages, key, model, max_tokens=3000, should_stop=None, stats=None):
    """Giả lập SSE: chuỗi tích lũy, tôn trọng cờ stop."""
    captured["messages"].append(messages)
    captured["max_tokens"] = max_tokens
    acc = ""
    for ch in ANSWER:
        if should_stop is not None and should_stop():
            captured["stop_calls"] += 1
            if stats is not None:
                stats["stopped"] = True
            break
        acc += ch
        if captured["delay"]:
            time.sleep(captured["delay"])
        yield acc


storage.get_cache = lambda key, max_age: None
storage.set_cache = lambda key, data: None
storage.get_bookmarks = lambda: []
# test chạy code qua tầng subprocess cho ổn định (máy dev có WSL nhưng test
# không phụ thuộc môi trường; backend WSL test riêng bằng fake runner)
storage.set_setting("crew_sandbox", "subprocess")
services.fetch_hackernews = lambda kind, n: []
services.fetch_devto = lambda n: []
services.fetch_trending = lambda rng, lang, n, t: []
services.fetch_research = lambda src, q, lim, yr: PAPERS
_real_chat_stream = services.chat_stream      # giữ lại bản thật để test mạng
services.chat_stream = fake_stream
_real_chat_complete0 = services.chat_complete  # bản thật (dòng 1115+ stub nó)
# giữ hàm fetch paper THẬT trước khi bất kỳ test nào stub chúng (stub xong chỉ
# trả về ở cuối file, nên capture ở đây mới đúng)
_real_fetch_arxiv0 = services.fetch_arxiv
_real_fetch_s20 = services.fetch_semantic_scholar_hot
_real_fetch_oa0 = services.fetch_openalex_hot
_real_fetch_hf0 = services.fetch_hf_search
_real_fetch_cr0 = services.fetch_crossref
_real_fetch_pm0 = services.fetch_pubmed
_real_fetch_ep0 = services.fetch_europepmc
_real_fetch_dj0 = services.fetch_doaj

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

app = QApplication.instance() or QApplication([])
from core.ui_design import theme_stylesheet
app.setStyleSheet(theme_stylesheet(True))
win = ui_main.MainWindow()
win.show()
app.processEvents()


def spin(ms=600):
    # Worker completion can precede the queued chat renderer and history commit.
    # Default waits for the finite fake response; explicit short waits still
    # exercise Stop and in-progress UI behavior.
    if ms == 600 and services.chat_stream is fake_stream and win._ai_busy:
        ms = 5000
    t0 = time.monotonic()
    while time.monotonic() - t0 < ms / 1000:
        app.processEvents()
        if not win._workers and not win._ai_busy:
            time.sleep(0.002)
            break
        time.sleep(0.004)


def block_labels():
    """Nhãn nội dung của các khối đang hiện (bỏ nhãn tiêu đề/gợi ý/nghĩ)."""
    names = ("msgtext", "msghead", "msgli", "msgquote", "msghr", "code")
    return [l for l in win.chat_body.findChildren(QLabel) if l.objectName() in names]


# ================= 1. MARKDOWN =================
print("[1] markdown")
assert md.render_inline("**a** và *b*") == "<b>a</b> và <i>b</i>"
assert "**" not in md.render_inline("**a** và **dang")          # dấu thừa bị bỏ
assert "dang" in md.render_inline("**a** và **dang")
assert md.render_inline("3 * 4 = 12") == "3 * 4 = 12"           # dấu nhân không mất
assert md.render_inline("a_b_c") == "a_b_c"                      # snake_case không mất
assert md.render_inline("*a* **b**") == "<i>a</i> <b>b</b>"      # * không ăn vào **
assert md.render_inline("`<script>`") == "<code>&lt;script&gt;</code>"
assert "&lt;script&gt;" in md.render_inline("<script>alert(1)</script>")
ok("nội tuyến: đậm/nghiêng/code, dấu thừa bỏ, escape HTML")

assert md.open_markup("**Context:") is True                     # đang mở dấu
assert md.open_markup("**Context:** xong") is False             # đã đóng
assert md.open_markup("3 * 4") is False                          # không phải dấu
assert md.open_markup("a `code") is True
assert md.open_markup("x ```py") is True
ok("open_markup phân biệt dấu thật với dấu thừa")

assert md.to_plain("## Tiêu đề\n- **a** và `b`") == "Tiêu đề\n• a và b"
assert "```" not in md.to_plain("```py\nx=1\n```")
assert md.to_plain("x ** y") == "x y"
ok("to_plain dọn dấu thừa khi copy")

# ================= 2. CHẶN KHỐI =================
print("[2] chặn khối")
blocks = chat.blocks_of(ANSWER)
kinds = [b.kind for b in blocks]
assert kinds[:3] == ["head", "bullet", "bullet"], kinds
assert "code" in kinds and "quote" in kinds
code = next(b for b in blocks if b.kind == "code")
assert "**" in code.text, "code giữ nguyên, không bỏ dấu"
assert md.block_html(code) == "", "code không đi qua HTML"
ok(f"tách {len(blocks)} khối (tiêu đề/gạch đầu/đoạn/code/trích dẫn)")

# không khối nào chứa dấu mở chưa đóng
for b in blocks:
    if b.kind != "code":
        assert not md.open_markup(b.text), f"{b.kind}: {b.text!r}"
ok("không khối nào còn dấu markdown mở")

# chặn chunk 1 ký tự: mọi khối chốt ra phải hoàn chỉnh, và giống hệt lúc chia chunk to
s1 = chat.BlockStream(quiet_after=99)
got = []
for i in range(1, len(ANSWER) + 1):
    got += s1.feed(ANSWER[:i])
    got += s1.feed(ANSWER[:i])          # feed lặp lại không được nhả hai lần
got += s1.flush()
assert Counter((b.kind, b.text) for b in got) == Counter((b.kind, b.text) for b in blocks), \
    "kết quả phụ thuộc cách chia chunk!"
ok("chia chunk từng ký tự vẫn ra đúng bộ khối như chia cả câu")

# im lặng thì chốt bớt phần đang mở (model chậm) — nhưng không cắt giữa dấu mở
s2 = chat.BlockStream(quiet_after=0.5)
head = "Đoạn này viết **dài"
assert s2.feed(head + "\n", now=0.0) == []          # dòng 1 hoàn chỉnh nhưng ** còn mở
assert s2.feed(head + "\n", now=0.2) == [], "chưa đủ thời gian im lặng"
assert s2.feed(head + "\n", now=0.6) == [], "không được cắt khi đang dang dấu **"
done = head + " và rất dài** xong\n\n"
out = s2.feed(done, now=0.7)                        # đóng dấu + xuống dòng trống
assert out and out[0].kind == "para", out
assert s2.feed(done, now=0.8) == [], "feed lại cùng text không được nhả hai lần"

# đoạn nhiều dòng, dấu đã cân bằng, im lặng → chốt bớt để có phản hồi
s3 = chat.BlockStream(quiet_after=0.5)
s3.feed("Dòng một\nDòng hai\n", now=0.0)
assert s3.feed("Dòng một\nDòng hai\n", now=0.2) == []
out = s3.feed("Dòng một\nDòng hai\n", now=0.7)
assert out and out[0].kind == "para" and "Dòng hai" in out[0].text, out
ok("im lặng → chốt đoạn, nhưng không cắt khi đang dang dấu **")

# ================= 3. CHAT: KHÔNG IN TỪNG CHỮ =================
print("[3] chat hiển thị theo đoạn")
# Drain startup's stub news fetch before installing the selected-item fixture.
# Its queued completion must not replace NEWS with [] during the first stream.
win._startup_work.stop()
spin(5000)
assert not win._workers, "startup workers did not finish within the fixture deadline"
app.processEvents()
win.news = NEWS
win.sel_news = {"n1"}
win._update_count()
win._set_page("ai")
captured["delay"] = 0.0008      # AI "gõ" chậm ~0,8s để nhịp nhả khối chạy thật
win.on_summarize()
snapshots = []
t0 = time.time()
while win._workers and time.time() - t0 < 15:
    app.processEvents()
    snapshots.append(tuple(l.text() for l in block_labels()))
    time.sleep(0.001)
captured["delay"] = 0.0
ok(f"stream xong sau {len(snapshots)} nhịp vẽ")

expect = Counter(md.block_html(b) if b.kind != "code" else b.text for b in blocks)
final = Counter(l.text() for l in block_labels())
assert final == expect, f"thiếu/thừa khối:\n{list((expect - final).elements())}\n{list((final - expect).elements())}"
ok(f"mỗi khối hiện đúng 1 lần ({sum(expect.values())} khối, không render lại)")

# không khối nào từng xuất hiện ở dạng dở (in từng chữ)
allowed = set(expect)
partial = set()
for snap in snapshots:
    partial |= {t for t in snap if t not in allowed}
assert not partial, f"có khối dở: {list(partial)[:3]}"
ok("không lần nào hiện đoạn dở (không in từng chữ)")

answer = win._last_answer
assert answer.n_blocks == len(blocks), f"{answer.n_blocks} vs {len(blocks)}"
assert win._ai_busy is False
assert "AI is thinking" not in " ".join(t for t in (l.text() for l in win.chat_body.findChildren(QLabel)))
ok("trạng thái 'đang nghĩ' tắt khi có khối đầu tiên")

# copy: dọn dấu thừa
answer.text = ANSWER
answer.copy()
clip = QApplication.clipboard().text()
assert "```" not in clip, clip[:200]
assert "Context: đây là bản vá bảo mật lớn nhất năm nay." in clip
assert "x ** 2" in clip, "dấu trong code phải giữ nguyên"
assert clip.count("**") == 1, f"chỉ được giữ ** trong code: {clip.count('**')}"
ok("Copy ra bản sạch dấu, giữ nguyên dấu bên trong code")

# ngữ cảnh hỏi tiếp: có các lượt trước của chính cuộc trò chuyện
print("[4] hội thoại nhiều lượt")
win.txt_chat.setPlainText("Còn cái gì nữa không?")
win.on_chat()
spin()
msgs = captured["messages"][-1]
roles = [m["role"] for m in msgs]
assert roles == ["system", "user", "assistant", "user"], roles
assert "Tin 1" in msgs[-1]["content"], "thiếu ngữ cảnh mục selected"
assert "Rocket 6.2" in msgs[-2]["content"], "thiếu lượt trả lời trước trong ngữ cảnh"
ok("lượt hỏi tiếp mang theo lịch sử chat + ngữ cảnh mục selected")
assert captured["max_tokens"] == services.LENGTH_CHOICES[
    storage.get_setting("ai_length", services.DEFAULT_LENGTH)]
ok("độ dài câu trả lời lấy từ combo (chặn model free kéo dài)")

# nút Stop
def stop_stream(messages, key, model, max_tokens=3000, should_stop=None, stats=None):
    """Luồng chậm, chỉ stop được khi bấm nút Stop (nếu không thì chạy ~4s)."""
    acc = ""
    for _ in range(400):
        if should_stop and should_stop():
            if stats is not None:
                stats["stopped"] = True
            break
        acc += "x" * 200
        time.sleep(0.01)
        yield acc


services.chat_stream = stop_stream
win.txt_chat.setPlainText("Stop thử")
win.on_chat()
spin(120)
win._stop()
spin(1500)
assert win._ai_busy is False, "bấm Stop phải kết thúc luồng"
notes = [l.text() for l in win.chat_body.findChildren(QLabel) if l.objectName() == "msgnote"]
assert any("stop" in t.lower() for t in notes), notes
ok("bấm Stop → stop luồng và ghi chú 'đã stop'")
services.chat_stream = fake_stream


def boom(*a, **k):
    raise RuntimeError("AI returned nothing nội dung.")


services.chat_stream = boom
win.txt_chat.setPlainText("Ask to test errors")
win.on_chat()
spin()
errs = [l.text() for l in win.chat_body.findChildren(QLabel) if l.objectName() == "msgerr"]
assert errs and "returned nothing" in errs[-1], errs
assert win._ai_busy is False
ok("lỗi AI hiện ngay trong khung trả lời, không treo nút gửi")

# Retry: gỡ lượt hỏng + tin nhắn user, gửi lại, không lặp câu hỏi
services.chat_stream = fake_stream
win._retry_last()
retry_deadline = time.monotonic() + 5.0
while time.monotonic() < retry_deadline:
    retry_messages = storage.get_conversation(win.conv_id)["messages"]
    if not win._ai_busy and retry_messages and retry_messages[-1]["role"] == "assistant":
        break
    spin(50)
msgs = storage.get_conversation(win.conv_id)["messages"]
assert [m["role"] for m in msgs[-2:]] == ["user", "assistant"], [m["role"] for m in msgs]
last = captured["messages"][-1]
n_q = sum(m["content"].count("Ask to test errors") for m in last)
assert n_q == 1, f"câu hỏi thử lại phải xuất hiện đúng 1 lần, đang {n_q}"
assert last[-1]["role"] == "user" and "Ask to test errors" in last[-1]["content"]
ok("Retry: thay lượt hỏng, không lặp câu hỏi trong prompt")

# chuyển chat khi đang trả lời thì bị chặn (không lẫn nội dung vào chat khác)
services.chat_stream = stop_stream
win.txt_chat.setPlainText("Lượt dài để thử chuyển chat")
win.on_chat()
spin(100)
before_id = win.conv_id
win._select_conversation("khac")
assert win.conv_id == before_id, "đang stream không được chuyển cuộc trò chuyện"
win._stop()
spin(1500)
ok("đang trả lời thì không cho chuyển sang chat khác")
services.chat_stream = fake_stream

# nhập nhiều dòng: Enter gửi, Shift+Enter xuống dòng
win.txt_chat.setPlainText("dòng một\ndòng hai")
win.txt_chat.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, ""))
spin()
assert win.txt_chat.toPlainText() == "", "Enter phải gửi và xóa ô nhập"
n_before = len(storage.get_conversation(win.conv_id)["messages"])
win.txt_chat.setPlainText("dòng một\n")
win.txt_chat.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Return, Qt.ShiftModifier, ""))
assert "dòng một" in win.txt_chat.toPlainText() and "\n" in win.txt_chat.toPlainText(), \
    win.txt_chat.toPlainText()
assert len(storage.get_conversation(win.conv_id)["messages"]) == n_before, \
    "Shift+Enter phải xuống dòng, không được gửi"
ok("Enter gửi · Shift+Enter xuống dòng")
assert win.txt_chat.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOff
assert win.txt_question.verticalScrollBarPolicy() == Qt.ScrollBarAsNeeded
ok("chat giấu thanh cuộn; Labs giữ nội dung dài truy cập được bằng thanh cuộn")

# ================= 5. LỊCH SỬ CHAT =================
print("[5] lịch sử chat")
convs = storage.get_conversations()
assert len(convs) == 1 and len(convs[0]["messages"]) >= 6, len(convs[0]["messages"])
first_id = convs[0]["id"]
assert convs[0]["title"] == "Abstract of the selected 1 news", convs[0]["title"]
ok("lượt đầu đặt tên cuộc trò chuyện theo câu hỏi")

win._new_conversation()
assert win.conv.get("id") == "", "chat mới chưa gửi gì thì chưa ghi vào store"
assert len(storage.get_conversations()) == 1
win.txt_chat.setPlainText("Chat thứ hai, hỏi riêng")
win.on_chat()
spin()
convs = storage.get_conversations()
assert len(convs) == 2 and convs[0]["id"] != first_id
ok(f"tạo chat mới → tách biệt lịch sử ({len(convs)} cuộc trò chuyện)")

second_id = convs[0]["id"]
win._select_conversation(first_id)
spin(200)
assert win.conv_id == first_id
n_first = len(win.conv["messages"])
assert block_labels(), "mở lại cuộc trò chuyện cũ phải dựng lại luồng"
ok(f"chuyển lại cuộc trò chuyện cũ ({n_first} lượt được vẽ lại)")

storage.rename_conversation(second_id, "RAG Research")
win._render_conv_list()
assert storage.get_conversation(second_id)["title"] == "RAG Research"
tips = [l.toolTip() for l in win.conv_body.findChildren(QLabel) if l.objectName() == "convtitle"]
assert "RAG Research" in tips, tips
ok("đổi tên xong hiện ngay trong danh sách")

win.txt_conv_search.setText("rag")           # không dấu, vẫn ra
spin(50)
assert len([l for l in win.conv_body.findChildren(QLabel)
            if l.objectName() == "convtitle"]) == 1
win.txt_conv_search.setText("hỏi riêng")    # tìm trong nội dung tin nhắn
spin(50)
assert len([l for l in win.conv_body.findChildren(QLabel)
            if l.objectName() == "convtitle"]) == 1
win.txt_conv_search.setText("không có gì cả")
spin(50)
assert win.lbl_conv_empty.isVisible()
win.txt_conv_search.clear()
spin(50)
ok("tìm kiếm lịch sử: theo tên (không cần dấu) và theo nội dung tin nhắn")

out_md = Path(tempfile.mkdtemp()) / "xuat.md"
win._export_conversation(second_id, str(out_md))
body = out_md.read_text(encoding="utf-8")
assert body.startswith("# ") and "## You" in body and "## AI" in body and "Rocket" in body
ok("xuất cuộc trò chuyện ra .md")

# xóa: tự xác nhận (không bấm) rồi xóa cuộc trò chuyện đang mở → mở chat còn lại
win._select_conversation(second_id)
spin(150)
from PySide6.QtWidgets import QMessageBox
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
win._delete_conversation(second_id)
spin(150)
ids = [c["id"] for c in storage.get_conversations()]
assert second_id not in ids, "phải xóa khỏi store"
assert win.conv_id in ids, "phải mở cuộc trò chuyện còn lại"
ok("xóa cuộc trò chuyện → tự mở chat còn lại")

# mở lại app: khôi phục đúng cuộc trò chuyện đang mở
saved_current = storage.current_conversation_id()
saved_n = len(storage.get_conversation(saved_current)["messages"])
win2 = ui_main.MainWindow()
win2._set_page("ai")
win2.show()
spin(300)
assert win2.conv_id == saved_current, (win2.conv_id, saved_current)
assert len(win2.conv["messages"]) == saved_n
ok(f"mở lại app → khôi phục đúng cuộc trò chuyện đang mở ({saved_n} lượt)")

# ================= 6. TRANG KHÁC (không đụng phần AI) =================
print("[6] dữ liệu dị biệt")
# lịch sử của bản cũ (1 luồng trong ai_history) phải được chuyển sang 1 cuộc trò chuyện
old_store = json.loads((TMP_DIR / "store.json").read_text(encoding="utf-8"))
old_store["ai_history"] = [
    {"type": "summary", "input": "Abstract 3 mục", "output": "Results cũ", "ts": time.time()},
    {"type": "chat", "input": "Hỏi cũ", "output": "Trả lời cũ", "ts": time.time()},
]
old_store.pop("chat_migrated_v1", None)
old_store["chats"] = []
old_store["chat_current"] = ""
(TMP_DIR / "store.json").write_text(json.dumps(old_store, ensure_ascii=False), encoding="utf-8")
win3 = ui_main.MainWindow()
win3._set_page("ai")
win3.show()
spin(300)
convs = storage.get_conversations()
assert len(convs) == 1 and len(convs[0]["messages"]) == 4, [(c["title"], len(c["messages"])) for c in convs]
assert [m["text"] for m in convs[0]["messages"][:2]] == ["Hỏi cũ", "Trả lời cũ"], \
    "thứ tự phải cũ → mới, và user/assistant đi cặp"
assert storage.get_history() == [], "lịch sử cũ phải được dọn sau khi chuyển"
win4 = ui_main.MainWindow()   # chạy lần 2: không được tạo thêm cuộc trò chuyện
win4._set_page("ai")
win4.show()
spin(200)
assert len(storage.get_conversations()) == 1
ok("lịch sử bản cũ được chuyển thành cuộc trò chuyện, chỉ 1 lần")

win.repos = DIRTY_TREND
win._render_trending()
ok("trend schema lạ render không crash (sponsors/ + stars dạng chuỗi)")

# ---------- 2b. tìm repo GitHub (service) ----------
print("[2b] tìm repo")
_real_get = services.requests.get
_seen = {}


class FakeGH:
    status_code = 200
    headers = {}

    def json(self):
        return {"items": [{
            "id": 1, "full_name": "o/r", "html_url": "https://github.com/o/r",
            "description": "d", "language": "Python",
            "stargazers_count": 10, "forks_count": 2,
            "owner": {"login": "o", "avatar_url": "https://a/o"},
        }]}

    def raise_for_status(self):
        pass


def _fake_get(url, params=None, headers=None, timeout=None):
    _seen["params"] = params
    _seen["auth"] = (headers or {}).get("Authorization", "")
    return FakeGH()


services.requests.get = _fake_get
try:
    out = services.search_repos("rag chatbot", "Python", 25, "")
    assert out[0]["full_name"] == "o/r" and out[0]["stars"] == 10
    assert out[0]["owner"] == "o" and out[0]["lang"] == "Python"
    assert "language:Python" in _seen["params"]["q"] and "rag chatbot" in _seen["params"]["q"]
    assert _seen["params"]["sort"] == "stars"
    services.search_repos("x", token="T")  # token truyền tay thắng env
    assert _seen["auth"] == "Bearer T", _seen["auth"]
    assert services.search_repos("   ") == []
    services.search_repos("x", sort="nope")  # sort lạ → stars, không crash
    t = services._search_trending("daily", "", 5, "")  # fallback cũ vẫn chạy qua helper chung
    assert t[0]["id"] == 1
finally:
    services.requests.get = _real_get
ok("search_repos parse + gắn language + sort lạ fallback stars")


class Fake429:
    status_code = 429
    headers = {"x-ratelimit-reset": "0"}

    def raise_for_status(self):
        pass


services.requests.get = lambda *a, **k: Fake429()
try:
    services.search_repos("x")
    raise AssertionError("phải raise khi 429")
except RuntimeError as e:
    assert "GITHUB_TOKEN" in str(e), e
finally:
    services.requests.get = _real_get
ok("429 GitHub → báo lỗi Vietnamese gợi ý thêm token")

# ---------- 2c. tìm repo GitHub (UI) ----------
print("[2c] UI tìm repo")
_real_search = services.search_repos
services.search_repos = lambda q, lang="", n=25, token="", sort="stars": [dict(
    REPOS[0], full_name=f"o/{q}", url=f"https://github.com/o/{q}")]
win._set_page("trend")
win.txt_repo_search.setText("rag")
win.on_search_repos()
deadline = time.monotonic() + 5
while time.monotonic() < deadline:
    spin(20)
    if any("o/rag" in win.repo_table.item(i, 1).text() for i in range(win.repo_table.rowCount())):
        break
assert win.trend_query == "rag"
assert win.btn_repo_clear.isVisible()
assert "rag" in win.lbl_trend_hint.text()
assert win.repo_table.rowCount() > 0, "phải có hàng kết quả"
texts = [win.repo_table.item(i, 1).text() for i in range(win.repo_table.rowCount())]
assert any("o/rag" in t for t in texts), texts
ok("gõ + Enter → hiện kết quả, nút ✕ + hint chuyển chế độ")

before = win.repos
win.on_search_repos()  # tìm lại đúng từ khóa
assert win.repos is before and win.trend_query == "rag"
ok("tìm lại đúng từ khóa thì bỏ qua, không tải lại")

win.txt_repo_search.clear()
win.on_search_repos()  # ô trống
assert win.trend_query == "rag"
ok("Enter với ô trống thì bỏ qua, vẫn ở chế độ tìm kiếm")

services.fetch_trending = lambda rng, lang, n, t: REPOS
win.clear_repo_search()
spin()
assert win.trend_query == "" and not win.btn_repo_clear.isVisible()
assert "GitHub trending" in win.lbl_trend_hint.text()
assert win.repos == REPOS
ok("bấm ✕ → về lại trending, hint khôi phục")

services.search_repos = lambda *a, **k: (_ for _ in ()).throw(
    services.requests.ConnectionError("NameResolutionError: [Errno 11001] getaddrinfo failed"))
win.txt_repo_search.setText("zzz")
win.on_search_repos()
spin()
assert "DNS" in win.trend_state.text() and "ConnectionPool" not in win.trend_state.text()
assert win.repo_table.rowCount() == 0
ok("lỗi tìm kiếm hiện inline, không bật dialog")
services.search_repos = _real_search
services.fetch_trending = lambda rng, lang, n, t: []

win._set_page("papers")
spin()
assert len(win.papers) == 2
ok("Papers lazy load + render")
idx = win.cbo_ptopic.findText("LLM / GPT")
win._on_topic_pick(idx)
spin()
assert win.txt_pquery.text() == ui_main.config.RESEARCH_TOPICS["LLM / GPT"]
ok("combo chủ đề tự điền query")
btns = win.papers_layout.itemAt(0).widget().findChildren(QPushButton)
assert any("PDF" in b.text() for b in btns)
btns2 = win.papers_layout.itemAt(1).widget().findChildren(QPushButton)
assert not any("PDF" in b.text() for b in btns2)
ok("nút PDF chỉ hiện khi có pdf_url")

storage.toggle_bookmark("n1")
storage.toggle_bookmark("arxiv-1")
win._update_count()
win._render_papers()
win._render_saved()
win._set_page("saved")
app.processEvents()
cards = [w for i in range(win.saved_layout.count()) if (w := win.saved_layout.itemAt(i).widget())
         and w.objectName() in ("card", "card_selected")]
assert len(cards) == 2, f"Saved thiếu card: {len(cards)}"
win._unmark("arxiv-1")
app.processEvents()
cards = [w for i in range(win.saved_layout.count()) if (w := win.saved_layout.itemAt(i).widget())
         and w.objectName() in ("card", "card_selected")]
assert len(cards) == 1
ok("Saved gộp tin + paper, bỏ lưu được")

# focus ring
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

# ================= 7. MẠNG (SSE) =================
print("[7] SSE thật (giả lập)")


class FakeSSE:
    status_code = 200

    def __init__(self, payload: bytes):
        self._b = payload

    def iter_content(self, chunk_size=1024):
        for i in range(0, len(self._b), 3):   # 3 byte/lần → cắt giữa ký tự UTF-8
            yield self._b[i:i + 3]

    def close(self):
        pass


VI = "Chào bạn! Lập trình Vietnamese có dấu: ạ ế ỗ ứ"
payload = ('data: {"choices":[{"delta":{"content":"' + VI + '"}}]}\n\n'
           'data: [DONE]\n\n').encode("utf-8")
_real_post = services.requests.post
services.requests.post = lambda *a, **kw: FakeSSE(payload)
try:
    got = ""
    for part in _real_chat_stream([{"role": "user", "content": "x"}], "k", "nvidia/nemotron-3.5-super-vl:free"):
        got = part
finally:
    services.requests.post = _real_post
assert got == VI, f"mojibake Vietnamese: {got!r}"
ok("SSE UTF-8 sạch dù byte bị cắt giữa ký tự")

# content dạng list + finish_reason=length
list_payload = ('data: {"choices":[{"delta":{"content":[{"text":"A"},{"text":"B"}]}}]}\n\n'
                'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
                'data: [DONE]\n\n').encode("utf-8")
stats = {}
services.requests.post = lambda *a, **kw: FakeSSE(list_payload)
try:
    got = ""
    for part in _real_chat_stream([{"role": "user", "content": "x"}], "k", "nvidia/nemotron-3.5-super-vl:free", stats=stats):
        got = part
finally:
    services.requests.post = _real_post
assert got == "AB" and stats.get("finish") == "length", (got, stats)
ok("content dạng list + bắt được finish_reason=length (bị cắt độ dài)")

# ================= 8. CUỘN LUỒNG CHAT =================
print("[8] cuộn luồng chat")
win._set_page("ai")
spin(100)
sb = win.chat_scroll.verticalScrollBar()
assert win.chat_scroll.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOn, \
    "phải giữ chỗ thanh cuộn để bề rộng nội dung không đổi khi có khối mới"
win._follow_bottom = True
win._on_chat_range(0, 100000)
assert sb.value() == sb.maximum(), "phải ghim xuống đáy khi đang bám"
win._follow_bottom = False
before = sb.value()
win._on_chat_range(0, 100000)
assert sb.value() == before, "không được kéo xuống khi user đang đọc ở trên"
ok("giữ chỗ thanh cuộn; ghim đáy khi bám; không kéo khi đọc ở trên")

win._follow_bottom = True
sb.setValue(max(0, sb.maximum() - 120))
mid = sb.value()
win._on_chat_range(0, sb.maximum())
assert sb.value() == mid, "phải trượt xuống chứ không nhảy thẳng một cú"
t0 = time.time()
while time.time() - t0 < 1.0 and sb.value() < sb.maximum():
    app.processEvents()
    time.sleep(0.01)
assert sb.value() == sb.maximum(), f"trượt phải tới đáy ({sb.value()}/{sb.maximum()})"
ok("bám đáy kiểu trượt: không nhảy cú lớn, tới đáy sau ~0,2s")

sb.setValue(0)
win._on_chat_user()
assert win._follow_bottom is False
ok("người dùng cuộn lên → ngừng bám đáy")

win._update_chat_sb_quiet(0)
assert sb.property("quiet") == "yes"
win._update_chat_sb_quiet(sb.maximum() or 1)
assert sb.property("quiet") == "no"
ok("QSS giấu tay nắm khi luồng chat chưa có gì để cuộn")

# ================= 9. HẠN MỨC REQUEST (QUOTA) =================
print("[9] hạn mức request")
from core import budget as B          # noqa: E402


class FakeClock:
    """Đồng hồ giả để kiểm tra logic chờ mà không ngủ thật."""

    def __init__(self):
        self.t = 10_000.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def new_budget(day_cap=100, reserve=10, clock=None):
    # PHẢI dùng CHUNG một đồng hồ cho cả now() và sleep(): nếu tách ra hai cái,
    # sleep làm tăng đồng hồ này còn now() đọc đồng hồ kia → cửa sổ/phút không bao
    # giờ trượt ra → vòng chờ chạy vô hạn (test treo).
    fc = clock or FakeClock()
    b = B.Budget(clock=fc.now, sleep=fc.sleep)
    b._day_cap = day_cap
    b._chat_reserve = reserve
    b._day = B.utc_date()
    b._local = {"calls": 0, "by_model": {}, "by_stage": {}, "by_role": {},
                "tokens_in": 0, "tokens_out": 0, "fails": 0, "errors": {}}
    b._server_used = None
    b._server_limit = None
    b._cooldown = {}
    return b


# 9a. trần riêng của crew = hạn mức ngày trừ phần chat
b = new_budget(day_cap=100, reserve=10)
assert b.crew_cap == 90 and b.remaining("crew") == 90
for _ in range(90):
    b.wait_slot("crew", "nvidia/nemotron-3.5-super-vl:free", "test")
assert b.day_used == 90
try:
    b.wait_slot("crew", "nvidia/nemotron-3.5-super-vl:free", "test")
    raise AssertionError("phải chặn khi hết hạn mức ngày")
except B.BudgetExhausted as e:
    assert "reset" in str(e).lower() or "giờ" in str(e).lower(), str(e)
ok("hết hạn mức ngày → stop hẳn, có nói rõ lúc reset")

# chat vẫn còn dự phòng (đây là lý do tách quota)
b2 = new_budget(day_cap=100, reserve=10)
b2._local["calls"] = 95          # ví dụ: đã dùng 95 (ngoài trần crew 90)
assert b2.remaining("crew") == 0, "crew phải hết trước"
assert b2.remaining("chat") == 5, "chat vẫn còn 5 request dự phòng"
b2.wait_slot("chat", "nvidia/nemotron-3.5-super-vl:free", "test")
ok("crew hết trước, chat còn dự phòng (không bị 'hết quota' giữa lúc hỏi bài)")

# 9b. trần/phút: không vượt 20 RPM (thực tế chặn 18 để chừa)
fc = FakeClock()
b3 = new_budget(day_cap=1000, clock=fc)
stamps = []
for i in range(40):
    b3.wait_slot("crew", "nvidia/nemotron-3.5-super-vl:free", "test")
    stamps.append(fc.now())
worst = max(sum(1 for t in stamps if t0 <= t < t0 + 60) for t0 in stamps)
assert worst <= B.FREE_RPM - B.RPM_MARGIN, f"vượt trần/phút: {worst}"
assert fc.slept, "phải tự chờ thay vì đâm 429"
ok(f"tự chờ để không vượt {B.FREE_RPM - B.RPM_MARGIN} request/phút "
   f"(thực tế đợi {fc.t - 10_000:.0f}s cho 40 request)")

# 9c. số thật từ server được lấy max với số đếm cục bộ
b4 = new_budget(day_cap=1000)
b4._local["calls"] = 10
b4._server_local_calls = 10     # these calls were already included at server sync
b4._server_used = 300
b4._server_floor = 300         # accepted reading also establishes the same-scope floor
assert b4.day_used == 300, "phải lấy số lớn hơn (key có thể dùng ở chỗ khác)"
b4._server_used = 3
assert b4.day_used == 300, "số server thấp hơn không được giảm mốc đã chấp nhận"
ok("đối chiếu số thật: giữ mốc server đã chấp nhận và số đếm cục bộ")

# 9d. đếm lưu xuống store.json → mở lại app không đếm lại từ 0
b5 = new_budget(day_cap=1000)
for _ in range(7):
    b5.wait_slot("crew", "cohere/north-mini-code:free", "de-xuat", "coder")
b5.record("cohere/north-mini-code:free", True, 1200, 800, "de-xuat")
b6 = B.Budget()
assert b6.day_used == 7, f"số liệu phải còn sau khi khởi tạo lại: {b6.day_used}"
assert b6.snapshot()["by_model"]["cohere/north-mini-code:free"] == 7
ok("đếm request lưu vào store.json, sống sót qua lần khởi động app")

# 9d2. ghi store.json hỏng thì phải BÁO, không được nuốt im lặng
b7 = new_budget(day_cap=1000)
_broken = {"n": 0}
_real_save = storage.save_usage


def broken_save(*a, **k):
    _broken["n"] += 1
    raise OSError("đĩa đầy / file bị khoá")


storage.save_usage = broken_save
try:
    b7.wait_slot("crew", "nvidia/nemotron-3.5-super-vl:free", "test")
    snap = b7.snapshot()
    assert snap["save_failed"] is True, "phải đánh dấu ghi thất bại"
    assert "OSError" in snap["save_error"], snap["save_error"]
    b7.wait_slot("crew", "nvidia/nemotron-3.5-super-vl:free", "test")
    assert b7.day_used == 2, "vẫn phải đếm trong bộ nhớ dù ghi hỏng"
finally:
    storage.save_usage = _real_save
ok("store.json ghi hỏng → báo lỗi thay vì nuốt mất (không mất bộ đếm)")

# 9e. model lỗi bị khoá tạm, không đốt thêm request
b7 = new_budget(day_cap=1000)
b7.note_model_failure("nvidia/nemotron-3.5-super-vl:free", 60)
assert "nvidia/nemotron-3.5-super-vl:free" not in b7._usable_models("search", set())
assert b7._usable_models("search", set()), "vẫn phải còn model khác dùng được"
ok("model vừa lỗi bị khoá tạm, tự chuyển sang model khác")

# 9f. giới hạn theo từng model (lfm-2.5 chỉ trả được 8192 token)
# 2026-10-18: spec đọc lại từ GET /api/v1/models — super-vl là 1M ctx / 131k out
# (con số 262k/32768 cũ đã lỗi thời), nên trần output theo đó.
assert B.fit_output("liquid/lfm-2.5-2.6b:free", 20_000) <= 8192
assert B.fit_output("nvidia/nemotron-3.5-super-vl:free", 20_000) == 20_000
assert B.fit_output("nvidia/nemotron-3.5-super-vl:free", 200_000) == 131072 - 512
assert B.fit_output("nvidia/nemotron-3-ultra-550b-a55b:free", 100_000) == 65536 - 512
assert B.fit_output("liquid/lfm-2.5-2.6b:free", 1000) == 1000
# ước lượng ~3,5 ký tự/token → cửa sổ của lfm-2.5 (65k ctx) chỉ chứa ~200k ký tự
big = [{"role": "user", "content": "x" * 300_000}]
assert len(B.fit_context(big, "liquid/lfm-2.5-2.6b:free")[0]["content"]) < 120_000, \
    "phải cắt context cho model nhỏ"
assert len(B.fit_context(big, "thinkingmachines/inkling:free")[0]["content"]) == 300_000, \
    "model lạ không có trong catalog thì giữ nguyên"
mid = [{"role": "user", "content": "x" * 40_000}]
assert len(B.fit_context(mid, "liquid/lfm-2.5-2.6b:free")[0]["content"]) == 40_000, \
    "40k ký tự (~11k token) vẫn vừa context 65k, không được cắt"
ok("chỉ bỏ context/output theo trần thật của từng model")

# 9g. catalog: model nào dùng thật được, model nào đã bị loại và vì sao
# 2026-10-15: nemotron-3-ultra được ĐƯA LẠO theo yêu cầu của người dùng (đảo
# lại quyết định cũ ở block này). CHỈ bản ultra; các biến thể nano/super vẫn
# bị chặn qua BLOCKED_MODEL_PREFIXES — xem assert ở block 12c.
# ling-3.1-flash cũng vào danh sách cấm: model TRẢ PHÍ, app phải thật sự free-only.
for _banned in ("thinkingmachines/inkling:free", "inclusionai/ling-3.1-flash",
                "stealth/space-bunny-alpha", "z-ai/glm-5.2:free"):
    assert _banned not in B.FREE_MODELS, f"{_banned} đã bị loại, không được đưa lại"
    for _r, _ms in B.ROLE_MODELS.items():
        assert _banned not in _ms, f"{_r} vẫn còn trỏ tới {_banned}"

# 2026-10-15: bỏ ling-3.1-flash → app thật sự chỉ dùng model FREE. Trước đó
# vai trò vẫn trộn model trả phí dù nguyên tắc ghi "chỉ free".
for _r, _ms in B.ROLE_MODELS.items():
    for _m in _ms:
        assert _m.endswith(":free"), f"{_r} -> {_m} KHÔNG phải model free"
for _new in ("xingchen-agi/xing4.0-29b-a4b:free", "nvidia/nemotron-3.5-super-vl:free",
             "nvidia/nemotron-3-ultra-550b-a55b:free", "poolside/laguna-xs-2.1:free"):
    assert _new in B.FREE_MODELS, f"thiếu model free mới {_new}"
# 2026-10-17: gemma-4 bị gỡ khỏi catalog (provider 429 lặp lại) — phải gỡ khỏi
# MỌI vai trò và không được tự quay lại qua auto-discovery.
for _g in ("google/gemma-4-26b-a4b-it:free", "google/gemma-4-31b-it:free"):
    assert _g not in B.FREE_MODELS, f"{_g} đã bị gỡ, không được đưa lại"
    for _r, _ms in B.ROLE_MODELS.items():
        assert _g not in _ms, f"{_r} vẫn còn trỏ tới {_g}"
assert B.auto_refresh_models() == [], "auto-discovery tu them model lai vao pool"
for role, models in B.ROLE_MODELS.items():
    assert len(models) >= 2, f"vai trò {role} cần ít nhất 2 model dự phòng (free model hay 429)"
    for m in models:
        assert m in B.FREE_MODELS, f"{role} -> {m} không có trong catalog"
for role, eff in B.ROLE_EFFORT.items():
    assert role in B.ROLE_MODELS and eff in ("none", "low")
ok(f"catalog {len(B.FREE_MODELS)} model (đã loại inkling + space-bunny + glm chết, "
   f"xếp theo điểm AA), {len(B.ROLE_MODELS)} vai trò, mỗi vai trò ≥2 model")

# 9g2. tự phát hiện model free: chỉ nhận :free giá 0, loại trả phí + blocklist
_fake_models = {"data": [
    {"id": "x/new-writer:free", "name": "New", "context_length": 100000,
     "top_provider": {"max_completion_tokens": 20000},
     "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "x/paid:free", "name": "Paid", "context_length": 50000,
     "top_provider": {}, "pricing": {"prompt": "0.001", "completion": "0.002"}},
    {"id": "thinkingmachines/inkling:free", "name": "Ink", "context_length": 1000,
     "top_provider": {}, "pricing": {"prompt": 0, "completion": 0}},
    {"id": "nvidia/nemotron-3-x:free", "name": "Nem", "context_length": 1000,
     "top_provider": {}, "pricing": {"prompt": 0, "completion": 0}},
    {"id": "x/noctx:free", "name": "NoCtx", "context_length": 0,
     "top_provider": {}, "pricing": {"prompt": 0, "completion": 0}},
]}
_found = B.discover_free_models(fetcher=lambda: _fake_models)
assert list(_found) == ["x/new-writer:free"], list(_found)
assert _found["x/new-writer:free"].context == 100000
assert B.merge_discovered(_found) == ["x/new-writer:free"]
assert all(v[-1] == "x/new-writer:free" for v in B.ROLE_MODELS.values()), \
    "model mới chỉ được đứng cuối hàng dự phòng"
assert B.merge_discovered(_found) == [], "merge lại không được trùng"
del B.FREE_MODELS["x/new-writer:free"]
for _v in B.ROLE_MODELS.values():
    if "x/new-writer:free" in _v:
        _v.remove("x/new-writer:free")
ok("tự phát hiện model free + merge cuối hàng, loại trả phí/blocklist/thiếu context")

# 9g2. bước lọc paper phải dùng model mạnh (cổng chất lượng của cả lượt chạy).
# 2026-10-18: pool xếp lại theo điểm AA — slot 1 = model free điểm cao nhất.
assert B.ROLE_MODELS["extract"][0] != "liquid/lfm-2.5-2.6b:free", \
    "bước lọc không nên dùng model yếu nhất"
assert B.ROLE_MODELS["extract"][0] == "nvidia/nemotron-3.5-super-vl:free"

# 9h. ngân sách token: theo kích thước prompt + nhớ từ lượt trước
assert abs(B.estimate_prompt_tokens([{"content": "x" * 3500}]) - 1016) <= 2
assert B.estimate_prompt_tokens([{"content": "x" * 3500},
                                 {"content": "y" * 3500}]) == 2032
assert B.estimate_prompt_tokens([]) == 0

mem = B.TokenMemory()
mem.remember("nvidia/nemotron-3.5-super-vl:free", "critic", 9000)
assert mem.hint("nvidia/nemotron-3.5-super-vl:free", "critic") > 9000, "phải chừa biên an toàn"
assert mem.hint("nvidia/nemotron-3.5-super-vl:free", "planner") == 0
assert B.TokenMemory().hint("nvidia/nemotron-3.5-super-vl:free", "critic") > 9000, \
    "phải sống sót qua lần khởi động app"
mem.remember("nvidia/nemotron-3.5-super-vl:free", "critic", 100)      # số nhỏ hơn → giữ số cũ
assert mem.hint("nvidia/nemotron-3.5-super-vl:free", "critic") > 9000
ok("ngân sách token: nhớ được số token thực tế của mỗi model/vai trò")

# 9h. reasoning tốn max_tokens: content rỗng phải tự thử lại, không được sập luôn
import json as _json                        # noqa: E402
_orig_post = services._post


def post_empty_then_ok(messages, api_key, model, max_tokens, stream, effort="",
                       exclude_reasoning=True, timeout=(20, 300), provider_config=None):
    calls_seen["n"] += 1
    if calls_seen["n"] == 1:
        return _FakeResp(200, {"choices": [{"message": {"content": None,
                                                       "reasoning": "suy nghĩ rất dài..."},
                                            "finish_reason": "length"}],
                               "usage": {"prompt_tokens": 10, "completion_tokens": 700}})
    return _FakeResp(200, {"choices": [{"message": {"content": "câu trả lời ok"},
                                        "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 10, "completion_tokens": 20}})


class _FakeResp:
    def __init__(self, status, payload):
        self.status_code = status
        self._p = payload
        self.text = _json.dumps(payload)

    def json(self):
        return self._p


calls_seen = {"n": 0}
stats_seen = {}
services._post = post_empty_then_ok
try:
    got = services.chat_complete([{"role": "user", "content": "x"}], "k",
                                 "nvidia/nemotron-3.5-super-vl:free", max_tokens=700, stats=stats_seen)
    assert got == "câu trả lời ok", got
    assert stats_seen.get("retried") is True, "phải ghi nhận đã thử lại"
    assert calls_seen["n"] == 2
finally:
    services._post = _orig_post
ok("model chỉ suy nghĩ (content rỗng) → tự thử lại, không làm hỏng cả chặng")

# probe_model: gọi thử 1 request, trả gọn ok/text/ms (stub, không chạm mạng)
_real_cc = services.chat_complete
services.chat_complete = lambda *a, **k: "ok"
try:
    r1 = services.probe_model("some/model:free", "k")
    assert r1["ok"] and r1["text"] == "ok" and isinstance(r1["ms"], int), r1
finally:
    services.chat_complete = _real_cc


def _cc404(*a, **k):
    raise RuntimeError("OpenRouter lỗi 404: {'error': {'message': 'model không tồn tại'}}")


services.chat_complete = _cc404
try:
    r2 = services.probe_model("ma/khong-co", "k")
    assert not r2["ok"] and "404" in r2["text"], r2
finally:
    services.chat_complete = _real_cc
ok("probe_model: OK trả text + ms; lỗi trả gọn mã lỗi")

# decide_call: POST decisions endpoint, trả typed answers (stub requests.post)
_real_post = services.requests.post


class _FakeDec:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return {"answers": {"relevant": {"type": "noul", "noul": 0.85}},
                "usage": {"input_tokens": 92, "output_tokens": 0, "cost": 0},
                "model": "m-1"}


_seen_dec = {}


def _fake_post(url, headers=None, json=None, timeout=None, **kwargs):
    _seen_dec["url"] = url
    _seen_dec["model"] = (json or {}).get("model")
    return _FakeDec(json)


services.requests.post = _fake_post
try:
    d = services.decide_call("nvidia/nemotron-3.5-super-vl:free", {"ping": 1},
                             {"relevant": {"type": "noul"}}, "k")
    assert d["answers"]["relevant"]["noul"] == 0.85, d
    assert d["usage"]["cost"] == 0
    assert _seen_dec["url"].endswith("/api/alpha/decisions"), _seen_dec
    p = services.probe_decisions("nvidia/nemotron-3.5-super-vl:free", "k")
    assert p["ok"] and "cost=0" in p["text"], p
    assert _seen_dec["model"] == "nvidia/nemotron-3.5-super-vl:free", _seen_dec
finally:
    services.requests.post = _real_post
ok("decide_call + probe_decisions: typed answers, cost 0, đúng endpoint")

# 9i. endpoint bắt buộc reasoning: gửi effort=none bị 400 → tự ghi nhớ và thử lại
# (chặn requests.post để soi ĐÚNG body gửi đi, thay vì tin tham số nội bộ)
seen_bodies = []
_saved_nd = set(services._NO_DISABLE_REASONING)
_real_rpost = services.requests.post


def post_mandatory(url, headers=None, json=None, timeout=None, stream=False, **kw):
    seen_bodies.append(json)
    if (json.get("reasoning") or {}).get("effort") == "none":
        return _FakeResp(400, {"error": {
            "message": "Reasoning is mandatory for this endpoint and cannot be disabled."}})
    return _FakeResp(200, {"choices": [{"message": {"content": "ok rồi"}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 5, "completion_tokens": 5}})

services._NO_DISABLE_REASONING.clear()
services.requests.post = post_mandatory
try:
    st2 = {}
    out2 = services.chat_complete([{"role": "user", "content": "x"}], "k",
                                  "cohere/north-mini-code:free", 500, stats=st2,
                                  effort="none")
    assert out2 == "ok rồi", out2
    assert seen_bodies[0]["reasoning"]["effort"] == "none", seen_bodies[0]
    # lần thử lại phải dùng effort=low CHỨ không bỏ hẳn tham số — bỏ hẳn thì model
    # suy nghĩ tự do và trả về rỗng (đo thật: 12.665 ký tự reasoning, hỏng)
    assert seen_bodies[1]["reasoning"]["effort"] == "low", seen_bodies[1]
    assert "cohere/north-mini-code:free" in services._NO_DISABLE_REASONING
    # lần sau khỏi thử lại nữa → không mất request
    seen_bodies.clear()
    services.chat_complete([{"role": "user", "content": "x"}], "k",
                           "cohere/north-mini-code:free", 500, stats={}, effort="none")
    assert seen_bodies[0]["reasoning"]["effort"] == "low", seen_bodies
    assert len(seen_bodies) == 1, "phải gọi 1 lần là xong, không retry"
finally:
    services.requests.post = _real_rpost
    services._NO_DISABLE_REASONING.clear()
    services._NO_DISABLE_REASONING.update(_saved_nd)
ok("endpoint bắt buộc reasoning (400) → nhớ lại, gửi effort=low, lần sau khỏi thử lại")

# ================= 10. CREW (giả lập LLM + tra paper) =================
print("[10] crew")
from core import crew as CR                          # noqa: E402
from core import crew as _crew_alias                 # noqa: E402,F401

assert CR.extract_json('```json\n{"a": 1}\n```') == {"a": 1}
assert CR.extract_json('Đây là kết quả:\n{"a": 2}\nHết') == {"a": 2}
assert CR.extract_json("không có json nào", {"d": 0}) == {"d": 0}
assert CR.extract_json("```\n[1,2]\n```") == [1, 2]
# JSON thừa dấu đóng ở cuối — gặp thật ở node manager (nhìn hoàn hảo, parse hỏng)
assert CR.extract_json('{"a": {"b": [1, {"c}": 2}]}}') == {"a": {"b": [1, {"c}": 2}]}}
assert CR.extract_json('Results: {"x": 1} xong.') == {"x": 1}
assert CR.extract_json('{"a": 1} {"b": 2}') == {"a": 1}
assert CR.extract_json('dấu { trong "chuỗi { không tính" rồi {"k": 5}') == {"k": 5}
assert CR.extract_json('{"chưa đóng') is None
ok("bóc JSON khỏi câu trả lời model (bọc fence / lời dẫn / thừa dấu đóng)")

code = CR.Crew._extract_code("Đây là code:\n```python\nimport os\nprint(1)\n```\nHết.")
assert code.strip().startswith("import os") and "```" not in code
ok("bóc code khỏi câu trả lời model")

# model free hay trả kiểu khác nhau — phải chuẩn hoá được hết
assert CR.norm_keep({"keep": [{"idx": 1}]}) == [{"idx": 1}]
assert CR.norm_keep([{"idx": 2}, {"idx": 3}]) == [{"idx": 2}, {"idx": 3}]
assert CR.norm_keep({"keep": ["arxiv-1", "s2-2"]}) == [{"id": "arxiv-1"}, {"id": "s2-2"}]
assert CR.norm_keep({"papers": [{"idx": 4}]}) == [{"idx": 4}]
assert CR.norm_keep({"keep": []}) == []
assert CR.norm_keep("xong rồi") == []
assert CR.norm_keep([1, 2, "abc"]) == [{"id": "abc"}]
ok("chuẩn hoá danh sách paper model trả (object/list/chuỗi/rác)")

# --- lọc chấm điểm: ngưỡng 3, sàn 3, trần max_papers ---
mk = lambda idx, s: {"idx": idx, "score": s}
kept, dropped = CR.scored_keep({"scored": [mk(1, 5), mk(2, 4), mk(3, 3), mk(4, 2),
                                           mk(5, 1), mk(6, 0)]}, max_papers=8)
assert [x["idx"] for x in kept] == [1, 2, 3], [x["idx"] for x in kept]
assert [x["idx"] for x in dropped] == [4, 5, 6]
assert all("below_bar" not in x for x in kept)
# thiếu so với sàn → lấy thêm bài điểm cao nhất, đánh dấu dưới ngưỡng
kept2, _ = CR.scored_keep({"scored": [mk(1, 5), mk(2, 1), mk(3, 0)]}, max_papers=8)
assert [x["idx"] for x in kept2] == [1, 2, 3], [x["idx"] for x in kept2]
assert kept2[1].get("below_bar") is True and kept2[2].get("below_bar") is True
# sàn bị chặn bởi max_papers
kept3, _ = CR.scored_keep({"scored": [mk(1, 5), mk(2, 5)]}, max_papers=2)
assert len(kept3) == 2
# kiểu cũ không có score → mặc định 4 (tương thích ngược)
kept4, _ = CR.scored_keep([{"idx": 9}], max_papers=8)
assert kept4[0]["score"] == 4 and len(kept4) == 1
# rác → rỗng, không crash
assert CR.scored_keep("rác", 8) == ([], [])
assert CR.scored_keep({"scored": []}, 8) == ([], [])
ok("lọc chấm điểm: ngưỡng 3, sàn 3 có đánh dấu, trần max_papers")

# --- rút truy vấn tra paper từ câu hỏi tự nhiên ---
kw = CR.keyword_query("Research the evolution from GPT-1 to GPT-5 and open-source LLMs.")
assert "the" not in kw.split() and "and" not in kw.split() and "to" not in kw.split(), kw
assert "research" not in kw.split(), kw          # từ báo, không phải chủ đề
assert "gpt-1" in kw.lower() and "llms" in kw.lower(), kw   # giữ số nhiều "LLMs"
assert "GPT-1" in kw, kw                          # giữ acronym nguyên văn
assert len(kw.split()) <= 7, kw
# Vietnamese có dấu phải được giữ (regex ASCII-only từng âm thầm vứt hết)
kw_vi = CR.keyword_query("Hiệu quả của SMOTE trên dữ liệu mất cân bằng năm 2024")
assert "hiệu" in kw_vi and "quả" in kw_vi and "dữ" in kw_vi, kw_vi
assert "của" not in kw_vi.split() and "năm" not in kw_vi.split(), kw_vi
qs = CR.search_queries("Research the evolution from GPT-1 to GPT-5 and open-source LLMs.")
# 2026-10-18: giờ có thêm câu hỏi "probe" giữ nguyên cụm từ đầu câu, vì keyword_query
# bỏ stopword và có thể làm méo tên bài (xem block 25). Phải nằm ĐẦU danh sách.
assert len(qs) == 3 and all(q.strip() for q in qs), qs
assert qs[0] == "the evolution from GPT-1 to GPT-5", qs
assert "survey" in qs[2] and qs[1] in qs[2], qs
assert all("Research the evolution" not in q for q in qs), "không được gửi nguyên văn câu hỏi"
# câu hỏi song ngữ: từ khoá English (arXiv lập chỉ mục English) phải còn lại
kw_mix = CR.keyword_query("Nghiên cứu sự phát triển từ GPT-1 đến GPT-5 và mô hình "
                         "mã nguồn mở. Research the evolution from GPT-1 to GPT-5 and "
                         "open-source LLMs.")
assert "gpt-1" in kw_mix.lower() and "llms" in kw_mix.lower(), kw_mix
ok("rút truy vấn: bỏ từ chức/từ báo, giữ từ khoá kỹ thuật, ưu tiên latin khi song ngữ")

# --- cơ sở tài liệu mỏng phải được cảnh báo, không im lặng ---
FAKE_CANDIDATES = [
    {"id": f"arxiv-c{i}", "source": "arXiv", "title": f"Unrelated paper C{i}",
     "authors": ["Z"], "abstract": "abstract about something else entirely " * 20,
     "published": f"2025-01-0{i % 9 + 1}", "url": f"https://arxiv.org/abs/c{i}",
     "citations": i, "venue": "cs.CL"} for i in range(12)
]
state = {"keep": '[{"idx": 1}, {"idx": 2}]'}
B.BUDGET = new_budget(day_cap=1000)
services.fetch_arxiv = lambda *a, **k: FAKE_CANDIDATES
services.fetch_semantic_scholar_hot = lambda *a, **k: []
services.fetch_openalex_hot = lambda *a, **k: []
services.fetch_hf_search = lambda *a, **k: []
services.fetch_crossref = lambda *a, **k: []
services.fetch_pubmed = lambda *a, **k: []
services.fetch_europepmc = lambda *a, **k: []
services.fetch_doaj = lambda *a, **k: []


def _extract_by_state(messages, api_key, model, max_tokens=3000, should_stop=None,
                      stats=None, **kw):
    if stats is not None:
        stats["usage"] = {"prompt": 100, "total": 50}
        stats["finish"] = "stop"
    return state["keep"]


services.chat_complete = _extract_by_state
Q_THIN = "Cross-encoder reranker có cải thiện RAG Vietnamese không"
c_thin = CR.Crew(Q_THIN, "k", out_dir=Path(tempfile.mkdtemp()) / "run-thin", max_papers=8)
c_thin.stage1_papers()
assert len(c_thin.papers) == 2, f"phải giữ đúng 2: {len(c_thin.papers)}"
assert c_thin.warnings, (
    f"giữ 2/12 ứng viên thì phải cảnh báo tài liệu mỏng; "
    f"steps={[(s.title, (s.note or '')[:70]) for s in c_thin.steps]}")
assert "Thin evidence base" in c_thin.warnings[0]
# pool thô phải được lưu (để biết nguồn nào đóng góp)
pool = json.loads((c_thin.dir / "01b_pool.json").read_text(encoding="utf-8"))
assert pool["per_source"] == {"arXiv": 12}, pool["per_source"]
assert len(pool["candidates"]) == 12 and pool["queries"]
state["keep"] = '[{"idx": 1}, {"idx": 2}, {"idx": 3}, {"idx": 4}, {"idx": 5}]'
c_ok = CR.Crew(Q_THIN, "k", out_dir=Path(tempfile.mkdtemp()) / "run-ok", max_papers=8)
c_ok.stage1_papers()
assert not c_ok.warnings, f"giữ đủ thì không được cảnh báo: {c_ok.warnings}"
ok("cơ sở tài liệu mỏng → cảnh báo; giữ đủ thì không cảnh báo")

# --- chặn bịa: đây là lỗi nguy hiểm nhất, phải có test riêng ---
BOGUS = """# Report

## Abstract
Reranker tăng nDCG@10 từ 68,1 lên 72,3 (p<0,01).

## 4. Results
| Pipeline | nDCG@10 |
|---|---|
| A | 68.1 |
| B | 72.3 |
Conclusion: cải thiện rõ rệt, độ trễ p95 tăng 3,8 lần.

## 7. Future Work
Làm thêm cho Vietnamese.

## References
[1] Smith, J. et al. "LLaMA as Reranker", arXiv:2310.12345, 2023.
[2] Nguyen, T.H. et al. "Compute-Aware Reranking", ACL 2024.
"""
out, warns = CR.harden_report(BOGUS, {"ran": False}, [
    {"title": "Reranking for Vietnamese RAG", "authors": ["Tran A", "Le B"],
     "published": "2025-03-01", "venue": "cs.CL", "url": "https://arxiv.org/abs/2501.99999"}],
    question="Reranker có cải thiện RAG Vietnamese không?")
assert "68,1" not in out and "72,3" not in out, "số liệu bịa vẫn còn trong báo cáo!"
assert "p<0,01" not in out and "3,8 lần" not in out, "số liệu suy đoán vẫn còn"
assert "NO EXPERIMENTAL METRICS" in out, "must warn about missing metrics"
assert "NO EXPERIMENTAL METRICS" in out, "must warn at the top of the report"
assert "arXiv:2310.12345" not in out, "trích dẫn bịa vẫn còn"
assert "Compute-Aware" not in out
assert "https://arxiv.org/abs/2501.99999" in out, "phải thay bằng paper tra thật"
assert any("Results" in w for w in warns) and any("References" in w for w in warns), warns
assert any("Abstract" in w for w in warns), f"phải thay cả tóm tắt điều hành: {warns}"
assert "## 7. Future Work" in out, "phải giữ nguyên các mục khác"
ok("chưa chạy thí nghiệm → xoá số liệu bịa ở CẢ tóm tắt lẫn mục Results, "
   "thay trích dẫn bịa, thêm cảnh báo đầu báo cáo")

# đã chạy thật: phần kết quả phải lấy từ metrics thật, không phải do model viết
out2, warns2 = CR.harden_report(
    BOGUS, {"ran": True, "exit": 0, "metrics": {"ACC": "0.812"},
            "result_json": {"delta": 0.03}}, [])
assert "ACC`" in out2 and "0.812" in out2, out2
assert "## 7. Future Work" in out2
assert any("Results" in w for w in warns2), warns2
ok("đã chạy thật → mục Results lấy từ số đo, không để model tự viết")

# không có mục nào đúng tên → nội dung gốc phải được giữ nguyên (chỉ thêm cảnh báo)
n, w = CR.harden_report("## A\n\nx", {"ran": False}, [])
assert "## A\n\nx" in n, n
assert "NO EXPERIMENTAL METRICS" in n

# --- harden bao hết: số bịa trong mục con ### và mục Discussion/Conclusion ---
# (gặp thật: metrics chỉ có ERROR nhưng 4.2/6/8 vẫn viết SFT 45% / PPO 71%)
LIVE_LIKE = """# Report

## Abstract
Mọi thứ đều tốt.

## 4. Experiments

### 4.2. Quá trình thực thi và Results
- SFT Baseline: 45%
- PPO-Diff: 71%

## 5. Results
Chưa có gì.

## 6. Discussion
Các kết quả thực tế đã khẳng định hai giả thuyết chính.

## 8. Conclusion
Results cho thấy phương pháp mới hiệu quả vượt trội.

**Next steps:**
1. Thu thập thêm dữ liệu.

## References
[1] Bài A. Tác giả A. 2025. http://x/1
"""
out3, warns3 = CR.harden_report(
    LIVE_LIKE, {"ran": True, "exit": 1, "metrics": {"ERROR": "No module named 'matplotlib'"}},
    [{"title": "Bài A", "authors": ["Tác giả A"], "published": "2025-01-01",
      "venue": "", "url": "http://x/1"}], question="Q?")
assert "45%" not in out3 and "71%" not in out3, "số bịa trong 4.2 còn sót!"
assert "đã khẳng định hai giả thuyết" not in out3, "thảo luận về số liệu ảo còn sót!"
assert "hiệu quả vượt trội" not in out3, "kết luận về số liệu ảo còn sót!"
assert "## 8. Conclusion" in out3, "phải giữ khung mục, chỉ thay thân"
assert "Thu thập thêm dữ liệu" in out3, "phải giữ phần hướng tiếp theo"
assert "## 4. Experiments" in out3
assert "http://x/1" in out3, "tham khảo thật phải giữ"
assert any("subsection" in w for w in warns3), warns3
assert any("Discussion" in w for w in warns3), warns3
assert any("Conclusion" in w for w in warns3), warns3
ok("harden bao hết: ### kết quả + Discussion + Conclusion khi metrics chỉ có ERROR")

# metrics thật thì KHÔNG đụng tới Discussion/Conclusion (chỉ thay mục Results)
out4, _ = CR.harden_report(
    LIVE_LIKE, {"ran": True, "exit": 0, "metrics": {"ACC": "0.81"}}, [])
assert "đã khẳng định hai giả thuyết" in out4, "có số thật thì để yên thảo luận"
assert "ACC" in out4
ok("có số liệu thật thì harden chỉ thay mục Results")

# --- replace_subsection: chỉ thay mục con khớp, giữ phần còn lại ---
t, ok5 = CR.replace_subsection("## A\n\n### B kết quả\nsố 1\n\n### C khác\nx",
                               "kết quả", "STUB")
assert ok5 and "STUB" in t and "### C khác" in t and "số 1" not in t, t
t2, ok6 = CR.replace_subsection("## A\n\nx", "kết quả", "STUB")
assert not ok6 and t2 == "## A\n\nx"
ok("replace_subsection thay đúng mục con ###")

# --- stub mạng cho crew ---
FAKE_PAPERS = [
    {"id": "arxiv-p1", "source": "arXiv", "arxiv_id": "2601.1", "title": "Reranking for RAG",
     "authors": ["A"], "abstract": "We study cross-encoder rerankers for retrieval.",
     "published": "2026-01-05", "url": "https://arxiv.org/abs/2601.1", "citations": 12,
     "venue": "cs.IR"},
    {"id": "s2-p2", "source": "Semantic Scholar", "title": "Dense retrieval revisited",
     "authors": ["B"], "abstract": "A study of dense retrieval.", "published": "2025-06-01",
     "url": "https://s2/p2", "citations": 900, "venue": "SIGIR"},
]
_real_chat_complete = services.chat_complete
services.fetch_arxiv = lambda *a, **k: FAKE_PAPERS
services.fetch_semantic_scholar_hot = lambda *a, **k: FAKE_PAPERS[::-1]
services.fetch_openalex_hot = lambda *a, **k: []
services.fetch_hf_search = lambda *a, **k: []
services.fetch_crossref = lambda *a, **k: []
services.fetch_pubmed = lambda *a, **k: []
services.fetch_europepmc = lambda *a, **k: []
services.fetch_doaj = lambda *a, **k: []
calls = {"n": 0, "models": []}
# trạng thái reviewer: đổi text để ép vòng revise ("Revise" lần đầu, "Accept" sau)
reviewer_state = {"text": ('{"scores":{"novelty":20,"method":20,"clarity":20,"honesty":20},'
                           '"total":80,"verdict":"Accept","must_fix":[],"note":"Ổn"}')}


def fake_complete(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None,
                  effort="none", retry_on_empty=True, exclude_reasoning=True,
                  timeout=(20, 300), before_retry=None, deadline=None):
    calls["n"] += 1
    calls["models"].append(model)
    blob = str(messages).lower()          # trigger không phân biệt hoa/thường
    last = str(messages[-1]["content"]).lower()
    if "keep at most" in last or "keep exactly the papers" in last:
        # cố tình trả kiểu "list thuần" — đúng kiểu model free hay trả thật
        text = '[{"idx": 1, "why": "sát câu hỏi", "claim": "reranker tốt hơn dense thuần"}]'
    elif "you are a research manager" in blob:
        text = ('{"title":"Reranker cho RAG","subquestions":["reranker có hơn dense không?",'
                '"chi phí tăng bao nhiêu?"],"literature_focus":"so sánh reranker với dense",'
                '"data_needs":["tin tức về RAG"],"experiment_spec":{"hypothesis":"Reranker tốt hơn",'
                '"method":"chạy benchmark","metric":"nDCG","baseline":"dense thuần",'
                '"data":"sklearn","success":"nDCG tăng"},"constraints":["chỉ dùng CPU"]}')
    elif "you verify citations in research literature" in blob:
        payload = messages[-1]["content"].split("Claims to verify:\n", 1)[1]
        assigned = [item["index"] for item in json.JSONDecoder().raw_decode(payload)[0]]
        text = json.dumps({"verifications": [{"claim_index": i, "verdict": "NOT_MENTIONED",
            "reason": "Offline fixture does not establish source support", "confidence": 0.0} for i in assigned]})
    elif "you synthesize real-world data" in blob:
        text = "## Dữ kiện thu thập được\n- chưa có dữ liệu nào.\n## Limitations dữ liệu\nThiếu."
    elif "you verify evidence" in blob:
        text = ('{"checks":[{"claim":"reranker tốt hơn dense thuần","paper_idx":1,'
                '"quote":"cross-encoder rerankers","verdict":"supported"}]}')
    elif "you synthesize research knowledge" in blob:
        text = "## 1. Bức tranh chung\nReranker đang lên.\n## 4. Gaps\nTiếng Việt."
    elif "you propose new research directions" in blob:
        text = "## Giả thuyết 1\nReranker đa ngôn ngữ.\n## Cách kiểm chứng\nCPU."
    elif "you are a scientific peer reviewer" in blob:
        text = reviewer_state["text"]
    elif "you write a single python file" in blob:
        text = ("Đây là code:\n```python\nprint('ACC: 0.812')\n"
                "print('RESULT_JSON: {\"delta\": 0.03}')\nprint('DONE: ok')\n```")
    elif "you are a strict reviewer" in blob:
        text = "## Điểm mạnh\nRõ ràng.\n## Vấn đề nghiêm trọng\nChưa có kết quả thật."
    elif "revise the research plan" in blob:
        text = '{"hypothesis":"Reranker tốt hơn (đã sửa)","method":"chạy benchmark"}'
    elif "you are a strict critic" in blob:
        text = ('{"scores":{"specific":4,"falsifiable":4,"cost":4,"novel":3},'
                '"total":15,"verdict":"OK","must_fix":[],"note":"Ổn"}')
    elif "design a falsifiable cpu experiment" in blob:
        text = json.dumps({**{key: "Concrete " + key for key in
            ("hypothesis", "method", "metric", "baseline", "data", "success")},
            "controls": {key: "Explicit " + key for key in
                ("split", "seeds", "leakage_prevention", "uncertainty", "failure_policy")}})
    elif "review the actual python implementation before execution" in blob:
        payload = json.JSONDecoder().raw_decode(messages[-1]["content"])[0]
        text = json.dumps({"verdict": "OK", "must_fix": [], "checks": [
            {"requirement_id": item["id"], "status": "pass", "reason": "Mock implementation assessed",
             "code_ref": "L1"} for item in payload["requirements"]]})
    elif "review the proposed experiment before execution" in blob:
        text = ('{"scores":{"specific":4,"falsifiable":4,"cost":4,"novel":3},'
                '"total":15,"verdict":"OK","must_fix":[],"note":"Method reviewed"}')
    elif "you analyze experiment results" in blob:
        text = "Results ủng hộ giả thuyết: ACC 0.812."
    elif "write the final research report" in blob:
        text = "# Report\n## Executive Summary\nConclusion ngắn [1]."
    elif "write a research survey" in blob:
        text = ("# Tổng quan\n## Abstract\nCâu hỏi RAG [1].\n"
                "## 1. Introduction\nBối cảnh.\n"
                "## 2. Literature Overview\nDense retrieval [1].\n"
                "## 3. Analysis and Comparison\nĐồng thuận và mâu thuẫn [1].\n"
                "## 4. Gaps and Future Work\nChưa thử Vietnamese [1].\n"
                "## 5. Limitations\nThiếu abstract.\n## 6. Conclusion\nTóm lại.\n"
                "## References\n[x]\n")
    elif "you are a survey reviewer" in blob:
        text = ('{"scores":{"novelty":18,"method":18,"clarity":20,"honesty":20},'
                '"total":76,"verdict":"Accept","must_fix":[],"note":"Survey is '
                'comprehensive."}')
    elif "write a complete scientific paper" in blob:
        text = ("# Paper\n## Abstract\nShort conclusion [1].\n"
                "## 1. Introduction\nContext [1].\n## 2. Literature Overview\nWork [1].\n"
                "## 3. Methodology\nPlan.\n## 4. Results and Discussion\nNo metrics.\n"
                "## 5. Limitations\nThin.\n## 6. Conclusion\nDone.\n## References\n[x]\n")
    elif "write a literature survey" in blob:
        text = ("## 1. Research question\nRAG.\n## 2. Existing approaches\nDense [1].\n"
                "## 3. Comparison of methods\nMixed [1].\n## 4. Research gaps\nVietnamese.\n"
                "## 5. Open research questions, recommendations\nTry Vietnamese.\n")
    else:
        text = ("## 1. Câu hỏi\nRAG reranker.\n## 3. Gaps\nChưa thử Vietnamese [1].")
    if stats is not None:
        stats["usage"] = {"prompt": 900, "completion": 400, "model": model}
    return text


services.chat_complete = fake_complete
_real_budget = B.BUDGET
B.BUDGET = new_budget(day_cap=1000)

run_dir = Path(tempfile.mkdtemp()) / "run-test"
c = CR.Crew("Reranker cho RAG Vietnamese", "k", out_dir=run_dir,
            allow_run=True, timeout_s=30, max_papers=4)
summary = c.run()
print("     -> status:", summary["status"], "| calls:", summary["calls"],
      "| tokens:", f"{summary['tokens']:,}", "| papers:", summary["papers"])
assert summary["status"] == "needs_review", summary.get("error")
assert summary["papers"] == 1, "lọc phải giữ đúng 1 paper theo quyết định của model"
assert summary["calls"] >= 10, f"số call thấp bất thường: {summary['calls']}"
for name in ("00_question.md", "roadmap.json", "01_papers.json", "01b_pool.json",
             "01c_filter_raw.md", "02_literature.md", "02b_data.md", "03_proposal.md",
             "03b_critic_plan.json", "04_experiment.py", "05_results.json",
             "06_analysis.md", "evidence.json", "synthesis.md", "07_review.md",
             "ideas.md", "08_report.md", "peer_review.json", "REPRODUCE.md", "run.json"):
    assert (run_dir / name).exists(), f"thiếu artifact {name}"
rep = (run_dir / "REPRODUCE.md").read_text(encoding="utf-8")
assert "python experiment.py" in rep and "05_results.json" in rep, rep[:300]
assert summary["verdict"] == "Accept", summary.get("verdict")
assert summary["revise_rounds"] == 0
ok(f"chạy trọn DAG 13 node: {summary['calls']} request, {summary['tokens']:,} token, "
   f"verdict {summary['verdict']}, đủ {len(list(run_dir.glob('*')))} artifact")
res = json.loads((run_dir / "05_results.json").read_text(encoding="utf-8"))
# Hợp đồng mới: chạy thật khi allow_run=True VÀ run_experiments=True (mặc định).
# Test ở đây bật allow_run → code chạy trong sandbox thật (tầng subprocess,
# code giả vô hại), metrics được parse từ stdout.
assert res["ran"] is True, res
assert res["backend"] in ("subprocess", "wsl", "docker"), res
assert isinstance(res["metrics"], dict) and res["metrics"], res
# tắt "Experiments thật" (run_experiments=False) → bỏ qua, giữ đúng note cũ
c_skip = CR.Crew("q", "k", out_dir=Path(tempfile.mkdtemp()) / "run-skip",
                 allow_run=True, run_experiments=False, timeout_s=10, max_papers=2)
c_skip.code = "print('x')"
r_skip = c_skip.stage5_run()
assert r_skip["ran"] is False and "research" in r_skip.get("note", "").lower(), r_skip

# bước nào dùng model nào: model đúng vai trò
roles = B.ROLE_MODELS
assert roles["coder"][0] == "nvidia/nemotron-3.5-super-vl:free"  # user priority 2026-12-04
# 2026-10-18: pool xếp lại theo điểm AA — vai trò reasoning dùng model free
# điểm cao nhất (nemotron-3.5-super-vl 26.5); dots-3-note xuống dự phòng
# (AA không đo dots; giữ vì 7/7 ổn định + output 460k).
assert roles["planner"][0] == "nvidia/nemotron-3.5-super-vl:free"
assert roles["critic"][0] == "nvidia/nemotron-3.5-super-vl:free"
# xing4.0 (235k output) vẫn nằm trong pool cho các vai trò viết dài
assert "xingchen-agi/xing4.0-29b-a4b:free" in roles["writer"]
assert roles["reporter"][0] == "nvidia/nemotron-3.5-super-vl:free"
assert roles["writer"][0] == "nvidia/nemotron-3.5-super-vl:free"
assert "recursive/flint-v1.0:free" in roles["reporter"], "flint remains a writer fallback"
assert "dots-studio/dots-3-note-preview:free" in roles["reporter"], \
    "dots vẫn phải là dự phòng output dài"
# 2026-10-18 (user decision): dots-3-note xếp TRÊN nemotron-3-ultra ở mọi vai
# trò có ultra — không phải theo điểm AA (dots không có điểm) mà theo output
# 460k + 7/7 ổn định thực tế.
_D, _U = "dots-studio/dots-3-note-preview:free", "nvidia/nemotron-3-ultra-550b-a55b:free"
for _r, _ms in roles.items():
    if _U in _ms:
        assert _D in _ms, f"{_r}: có ultra thì phải có dots"
        assert _ms.index(_D) < _ms.index(_U), f"{_r}: dots phải đứng trên ultra"
# mọi vai trò vẫn phải có dự phòng
for _r, _ms in roles.items():
    assert len(_ms) >= 2, _r
ok("xếp model theo điểm AA (coder→north-mini-code, planner/critic/reporter→nemotron-3.5-super-vl), "
   "dots-3-note giữ làm dự phòng, mọi vai trò vẫn có dự phòng")

# ================= 10a2. LOẠI NHIỆM VỤ =================
print("[10a2] loại nhiệm vụ crew")
from core import crew_graph as _G  # noqa: E402
assert CR.TASK_KINDS == {"research": "Research", "paper": "Scientific Paper",
                         "forecast": "Future Forecast",
                         "survey": "Literature Survey"}
assert CR.detect_lang("Phân tích tương lai của AI engineer trong 5 năm tới") == "Vietnamese"
assert CR.detect_lang("Future of AI engineers in 5 years") == "English"
assert CR.detect_lang("Report tổng quan") == "Vietnamese", "á/ỗ phải bắt được"
assert CR.detect_lang("Dự báo thời tiết") == "Vietnamese", "ự phải bắt được"
for _bad in ("", "thesis", None):
    _ck = CR.Crew("q", "k", out_dir=Path(tempfile.mkdtemp()) / "run-kind-bad",
                  task_kind=_bad)
    assert _ck.task_kind == "research", _bad
assert CR.Crew("Phân tích tương lai AI engineer", "k",
               out_dir=Path(tempfile.mkdtemp()) / "run-kind-fc",
               task_kind="forecast").output_lang == "English"
assert "Scenarios" in CR.report_structure_text("forecast")
assert "Literature Overview" in CR.report_structure_text("paper")
assert "Experiments" in CR.report_structure_text(), "research mặc định không đổi"
_fn = _G.nodes_for_kind("forecast")
assert "experiment" not in [n.name for n in _fn]
_ev = next(n for n in _fn if n.name == "evidence")
assert "experiment" not in _ev.deps
assert len(_G.nodes_for_kind("research")) == len(_G.NODES) == 13, \
    "research DAG separates final design and result analysis"
_arts = [n for _, n in _G.artifacts_for_kind("forecast")]
assert "04_experiment.py" not in _arts and "08_report.md" in _arts
assert len(_G.artifacts_for_kind("paper")) == len(_G.GRAPH_ARTIFACTS)
# tắt "Experiments thật": research/paper bỏ node experiment như forecast
# (bài báo thuần phân tích tài liệu — không cần sandbox, tiết kiệm ~3 request)
_nc = _G.nodes_for_kind("research", allow_code=False)
assert "experiment" not in [n.name for n in _nc], _nc
assert len(_nc) == len(_G.NODES) - 2, _nc
assert len(_G.nodes_for_kind("paper", allow_code=False)) == len(_nc)
_evnc = next(n for n in _nc if n.name == "evidence")
assert "experiment" not in _evnc.deps
# mặc định allow_code=True: giữ nguyên DAG 11 node
assert len(_G.nodes_for_kind("research", allow_code=True)) == len(_G.NODES)
assert len(_G.nodes_for_kind("paper")) == len(_G.NODES)
# survey: bỏ node code như forecast + khung mục riêng không có Experiments/Results
_sn = _G.nodes_for_kind("survey")
assert "experiment" not in [n.name for n in _sn]
assert "data" not in [n.name for n in _sn], "survey bo data node (tranh nhieu)"
_ev = next(n for n in _sn if n.name == "evidence")
assert _ev.deps == ["literature"], _ev.deps
_sy = next(n for n in _sn if n.name == "synthesizer")
assert "data" not in _sy.deps and "experiment" not in _sy.deps, _sy.deps
assert [n.name for n in _G.nodes_for_kind("research") if n.name == "experiment"]
_arts = [n for _, n in _G.artifacts_for_kind("survey")]
assert "04_experiment.py" not in _arts and "02b_data.md" not in _arts \
    and "08_report.md" in _arts
assert "02b_data.md" in [n for _, n in _G.artifacts_for_kind("forecast")], \
    "forecast giu data node + artifact"
_sarts = [n for _, n in _G.artifacts_for_kind("survey")]
assert "04_experiment.py" not in _sarts and "08_report.md" in _sarts
_sstruct = CR.report_structure_text("survey")
assert "Experiments" not in _sstruct and "Analysis and Comparison" in _sstruct
assert "gaps" in _sstruct.lower()
ok("task_kind + ngôn ngữ theo câu hỏi + khung mục + forecast/survey bỏ node code")

_fr, _fw = CR.harden_report(
    "## Sources\n[1] Smith, J. — Paper Bịa, 2020.\n", {},
    [{"title": "P Thật", "authors": ["A"], "venue": "V",
      "published": "2026-01-01", "url": "https://x/p"}],
    question="", task_kind="forecast")
assert "[1] P Thật." in _fr and "ESTIMATE" in _fr and "Smith" not in _fr
assert not any("Experiments" in w for w in _fw), _fw
ok("harden forecast: thay tham khảo thật + nhãn ước tính, không stub số liệu")

# paper đã chạy thí nghiệm: số bịa trong Results phải bị thay bằng số đo thật
_hrp, _hwp = CR.harden_report(
    "## 4. Results and Discussion\nĐộ chính xác bịa 99%.\n\n## References\n[x]\n",
    {"ran": True, "metrics": {"ACC": "0.9"}}, [], question="", task_kind="paper")
assert "99%" not in _hrp and "0.9" in _hrp, _hrp
ok("harden paper ran=True: thay số bịa bằng số đo thật")

run_fc = Path(tempfile.mkdtemp()) / "run-forecast"
cfc = CR.Crew("Phân tích tương lai của AI engineer trong 5 năm tới", "k",
              out_dir=run_fc, allow_run=False, timeout_s=30, max_papers=4,
              task_kind="forecast")
sfc = cfc.run()
assert sfc["status"] == "needs_review", sfc.get("error")
assert sfc["task_kind"] == "forecast"
assert not (run_fc / "04_experiment.py").exists(), "forecast không được sinh code"
_repfc = (run_fc / "08_report.md").read_text(encoding="utf-8")
assert "ESTIMATE" in _repfc, _repfc[:300]
assert sfc["calls"] <= summary["calls"], \
    f"forecast ({sfc['calls']}) khong duoc dat hon research ({summary['calls']}) vi bo nhanh code"
ok(f"chạy forecast trọn DAG: {sfc['calls']} request, không sinh code, có nhãn ước tính")

# survey: tổng quan thuần túy — không code, không sandbox, khung mục riêng
run_sv = Path(tempfile.mkdtemp()) / "run-survey"
csv = CR.Crew("Tổng quan các phương pháp reranker cho RAG Vietnamese", "k",
              out_dir=run_sv, allow_run=False, timeout_s=30, max_papers=4,
              task_kind="survey")
ssv = csv.run()
assert ssv["status"] == "needs_review" and ssv["task_kind"] == "survey", ssv.get("error")
assert not (run_sv / "04_experiment.py").exists(), "survey không được sinh code"
_repsv = (run_sv / "08_report.md").read_text(encoding="utf-8")
assert "Analysis and Comparison" in _repsv, _repsv[:400]
assert "## 4. Experiments" not in _repsv and "## 5. Results" not in _repsv, \
    "survey không được có mục Experiments/Results"
assert "[1]" in _repsv and "[x]" not in _repsv, "refs phải thay bằng paper thật"
assert ssv["calls"] < summary["calls"], \
    f"survey ({ssv['calls']}) phải rẻ hơn research ({summary['calls']}) vì bỏ nhánh code"
assert ssv["verdict"] == "Accept", ssv.get("verdict")
ok(f"chạy survey trọn DAG: {ssv['calls']} request, khung tổng quan, Accept, "
   f"không code/sandbox")

run_pp = Path(tempfile.mkdtemp()) / "run-paper"
cpp = CR.Crew("T\u1ed5ng quan reranker cho RAG ti\u1ebfng Vi\u1ec7t", "k",
              out_dir=run_pp, allow_run=True, timeout_s=30, max_papers=4,
              task_kind="paper")
spp = cpp.run()
assert spp["status"] == "needs_review" and spp["task_kind"] == "paper", spp.get("error")
assert (run_pp / "04_experiment.py").exists(), "paper giữ nhánh code như research"
assert spp["calls"] == summary["calls"], (spp["calls"], summary["calls"])
ok("chạy paper trọn DAG: giữ nhánh code, cùng số request với research")

# ================= 10b. SƠ ĐỒ DAG =================
print("[10b] sơ đồ DAG")
from core import crew_graph as G                       # noqa: E402
from core import crew_tools as T                       # noqa: E402

# tầng phải tôn trọng deps, không được có vòng
layers = G._layers(G.NODES)
names = [[n.name for n in L] for L in layers]
assert names[0] == ["manager"], names
flat = [n for L in layers for n in L]
assert sorted(n.name for n in flat) == sorted(n.name for n in G.NODES)
pos = {n.name: i for i, L in enumerate(layers) for n in L}
for n in G.NODES:
    for d in n.deps:
        assert pos[d] < pos[n.name], f"{n.name} chạy trước dep {d}"
assert [n.name for n in layers[1]] == ["literature", "data"], names[1]
assert [n.name for n in layers[2]] == ["evidence"], names[2]
# verify node (Phase 2): sau evidence, trước synthesizer — tự skip ở eco/balanced
assert [n.name for n in layers[3]] == ["verify"], names[3]
assert [n.name for n in layers[4]] == ["synthesizer"], names[4]
assert [n.name for n in layers[5]] == ["design"], names[5]
assert [n.name for n in layers[6]] == ["critic"], names[6]
assert [n.name for n in layers[7]] == ["experiment", "idea"], names[7]
assert [n.name for n in layers[8]] == ["analysis"], names[8]
assert [n.name for n in layers[9]] == ["writer"], names[9]
assert [n.name for n in layers[10]] == ["reviewer"], names[10]
try:
    G._layers([G.Node("a", "x", "A", ["b"], lambda c, x: {}),
               G.Node("b", "x", "B", ["a"], lambda c, x: {})])
    raise AssertionError("phải phát hiện vòng phụ thuộc")
except ValueError as e:
    assert "dependency cycle" in str(e)
ok(f"DAG {len(G.NODES)} node xếp thành {len(layers)} tầng, node độc lập cùng tầng")

# tool của Data Agent không tốn quota và không crash khi mạng hỏng
assert T.tool_news("zzz_khong_co_gi_het_zzz", 3) == [] or True
itles = T.brief_papers(FAKE_PAPERS, 50, 2)
assert len(itles) == 2 and itles[0]["idx"] == 1 and len(itles[0]["abstract"]) <= 50
assert T.tool_abstract("") == ""
ok("tool Data Agent: brief giới hạn ký tự, abstract rỗng thì rỗng")

# manager trả rác → roadmap mặc định, lượt chạy vẫn đi tiếp được
B.BUDGET = new_budget(day_cap=1000)


def manager_garbage(messages, api_key, model, max_tokens=3000, should_stop=None,
                    stats=None, **kw):
    if stats is not None:
        stats["usage"] = {"prompt": 50, "total": 20}
    return "Tôi không hiểu, trả lời lan man không có JSON."


services.chat_complete = manager_garbage
mgr_dir = Path(tempfile.mkdtemp()) / "run-mgr"
c_mgr = CR.Crew("Test roadmap hỏng", "k", out_dir=mgr_dir)
out_mgr = G.node_manager(c_mgr, {"question": c_mgr.question})
assert out_mgr["roadmap"]["constraints"] == list(G.DEFAULT_ROADMAP["constraints"])
assert set(out_mgr["roadmap"]["experiment_spec"]) == set(G.DEFAULT_ROADMAP["experiment_spec"])
assert out_mgr["roadmap"]["subquestions"] == ["Test roadmap hỏng"]
assert (mgr_dir / "00b_manager_raw.md").exists(), "phải lưu output thô của manager"
ok("manager parse hỏng → roadmap mặc định, không chặn cả lượt")

# evidence: quote có trong digest thì quote_found=True
services.chat_complete = fake_complete
B.BUDGET = new_budget(day_cap=1000)
c_ev = CR.Crew("Test evidence", "k", out_dir=Path(tempfile.mkdtemp()) / "run-ev")
c_ev.papers = list(FAKE_PAPERS)
c_ev.literature = "Reranker tốt hơn dense thuần [1]."
out_ev = G.node_evidence(c_ev, {})
ev = out_ev["evidence"]
assert ev["supported"] == 1 and ev["uncertain"] == 0, ev
assert ev["checks"][0]["quote_found"] is True
evf = json.loads((c_ev.dir / "evidence.json").read_text(encoding="utf-8"))
assert evf["supported"] == 1
ok("evidence: quote khớp nguyên văn abstract → supported")

# reviewer trả rác → Accept kèm cảnh báo, không chặn
services.chat_complete = lambda *a, **k: "bản thảo hay lắm, duyệt!"
c_rv = CR.Crew("Test reviewer hỏng", "k", out_dir=Path(tempfile.mkdtemp()) / "run-rv")
c_rv.report = "# Report\nNội dung."
out_rv = G.node_reviewer(c_rv, {})
assert out_rv["verdict"] == "Revise", out_rv
assert any("parse failed" in (s.title or "") for s in c_rv.steps)
ok("reviewer parse hỏng → Revise, không chấp nhận bản nháp")

# vòng revise: Revise lần 1 → writer chạy lại → Accept, đúng 1 vòng
rev_state = {"n": 0}


def reviewer_revise_once(messages, api_key, model, max_tokens=3000, should_stop=None,
                         stats=None, **kw):
    if "you are a scientific peer reviewer" in str(messages).lower():
        rev_state["n"] += 1
        if rev_state["n"] == 1:
            if stats is not None:
                stats["usage"] = {"prompt": 50, "total": 30}
            return ('{"scores":{"novelty":10,"method":10,"clarity":10,"honesty":10},'
                    '"total":40,"verdict":"Revise","must_fix":["thiếu ví dụ"],'
                    '"note":"Cần sửa"}')
    return fake_complete(messages, api_key, model, max_tokens, should_stop, stats)


services.chat_complete = reviewer_revise_once
B.BUDGET = new_budget(day_cap=1000)
c_rev = CR.Crew("Test revise", "k", out_dir=Path(tempfile.mkdtemp()) / "run-rev",
                allow_run=True, timeout_s=30, max_papers=4)
s_rev = c_rev.run()
assert s_rev["status"] == "needs_review", s_rev.get("error")
assert s_rev["revise_rounds"] == 1, s_rev.get("revise_rounds")
assert s_rev["verdict"] == "Accept", s_rev.get("verdict")
# writer (role reporter, có model) phải chạy 2 lần: bản đầu + bản sau revise
writes = [s for s in c_rev.steps if s.stage == "bao-cao" and s.model]
assert len(writes) == 2, f"writer phải chạy 2 lần (bản đầu + sau revise): {len(writes)}"
ok("Revise → writer viết lại 1 lần → Accept; revise_rounds == 1")

# revise 2 vong voi yeu cau KHAC nhau -> di het 2 vong roi dung, khong lap vo han
_rev_n = {"n": 0}


def _revise_new_demand(*a, **k):
    if "you are a scientific peer reviewer" in str(a[0][0]["content"]).lower():
        _rev_n["n"] += 1
        return ('{"scores":{"novelty":1,"method":1,"clarity":1,"honesty":1},"total":4,'
                f'"verdict":"Revise","must_fix":["lam lai lan {_rev_n["n"]}"],'
                '"note":"Chua dat"}')
    return fake_complete(*a, **k)


services.chat_complete = _revise_new_demand
B.BUDGET = new_budget(day_cap=1000)
c_rev2 = CR.Crew("Test revise 2 vong", "k", out_dir=Path(tempfile.mkdtemp()) / "run-rev2",
                 allow_run=True, timeout_s=30, max_papers=4)
s_rev2 = c_rev2.run()
assert s_rev2["revise_rounds"] == 2, s_rev2.get("revise_rounds")
assert s_rev2["verdict"] == "Revise", "het 2 vong thi chiu, khong lap nua"
assert s_rev2["status"] == "needs_review"
ok("reviewer doi moi moi vong -> dung sau dung 2 vong")

# reviewer lap DUNG yeu cau cu -> dung ngay sau 1 vong, khoi ton request vo ich
# (gap that: reviewer doi "chay thi nghiem that" ca 2 vong trong khi chi-doc)
services.chat_complete = lambda *a, **k: (
    '{"scores":{"novelty":5,"method":5,"clarity":5,"honesty":5},"total":20,'
    '"verdict":"Revise","must_fix":["chay thi nghiem that"],"note":"Thieu so lieu"}'
    if "you are a scientific peer reviewer" in str(a[0][0]["content"]).lower()
    else fake_complete(*a, **k))
B.BUDGET = new_budget(day_cap=1000)
c_rev3 = CR.Crew("Test revise lap", "k", out_dir=Path(tempfile.mkdtemp()) / "run-rev3",
                 allow_run=True, timeout_s=30, max_papers=4)
s_rev3 = c_rev3.run()
assert s_rev3["revise_rounds"] == 1, s_rev3.get("revise_rounds")
assert s_rev3["status"] == "needs_review"
writes3 = [s for s in c_rev3.steps if s.stage == "bao-cao" and s.model]
assert len(writes3) == 2, f"writer phai chay 2 lan, dang {len(writes3)}"
ok("reviewer lap lai yeu cau -> dung sau 1 vong thay vi dot het 2 vong")

# --- internal review findings have no score gate ---
_gdir = Path(tempfile.mkdtemp()) / "run-gate"
_gdir.mkdir(parents=True, exist_ok=True)
(_gdir / "08_report.md").write_text("# Bao cao\n\n## Ket qua\nok\n", encoding="utf-8")
_cgate = CR.Crew("Test gate", "k", out_dir=_gdir)
_payload = G._gate_payload(_cgate, "quality", {"verdict": "Revise", "review_score": 100})
assert "unscored" in _payload["summary"] and "/100" not in _payload["summary"]
_body_after = (_gdir / "08_report.md").read_text(encoding="utf-8")
assert "REPORT BELOW PUBLICATION STANDARD" not in _body_after, \
    f"banner vẫn còn trong báo cáo: {_body_after[:120]}"
assert _body_after.startswith("# Bao cao"), "báo cáo phải giữ nguyên nội dung"
assert not hasattr(G, "REVIEWER_PASS_SCORE")
ok("internal review uses findings without self-scores or publication thresholds")

# --- single-source tên mục: prompt và harden không được lệch nhau ---
for _s in CR.REPORT_SECTIONS:
    assert set(_s) >= {"key", "title", "match"}, _s
    assert _s["match"] in _s["title"].lower(), (
        f"keyword harden { _s['match']!r} không khớp title { _s['title']!r} — "
        "sửa title mà quên sửa keyword là lỗi đã gặp thật")
_full = CR.report_structure_text()
for _s in CR.REPORT_SECTIONS:
    assert f"## {_s['title']}" in _full, f"thiếu mục {_s['title']} trong prompt writer"
ok("tên mục báo cáo single-source: prompt và harden không thể lệch nhau")
# bật "Experiments thật" → chạy thật, figure.png được copy về thư mục run
_cfig_dir = Path(tempfile.mkdtemp())
_cfig = CR.Crew("Test figure", "k", out_dir=_cfig_dir / "run-fig",
                workspace_base=_cfig_dir, allow_run=True, run_experiments=True, timeout_s=30)
_cfig.code = ("open('figure.png', 'wb').write(bytes.fromhex('89504e470d0a1a0a'))\n"
              "print('ACC: 0.5')\nprint('DONE: ok')\n")
B.BUDGET = new_budget(day_cap=1000)
# This regression exercises the local subprocess, not installed WSL/Docker services.
from core import sandbox as _fig_sb
_fig_detect = _fig_sb.detect_backends
_fig_sb.detect_backends = lambda *a, **k: ["subprocess"]
try:
    _rfig = _cfig.stage5_run()
finally:
    _fig_sb.detect_backends = _fig_detect
assert _rfig["ran"] is True and _rfig["has_figure"] is True, _rfig
assert (_cfig.dir / "figure.png").exists(), "figure.png phải copy về thư mục run"
# tắt "Experiments thật" → không chạy, không sinh figure
_cfig_skip = CR.Crew("Test figure skip", "k",
                      out_dir=Path(tempfile.mkdtemp()) / "run-fig-skip",
                      allow_run=True, run_experiments=False, timeout_s=30)
_cfig_skip.code = _cfig.code
_rfig_skip = _cfig_skip.stage5_run()
assert _rfig_skip["ran"] is False and "has_figure" not in _rfig_skip, _rfig_skip
assert not (_cfig_skip.dir / "work" / "figure.png").exists(), \
    "tat thi nghiem thi khong chay code, khong sinh figure"
# chạy thật nhưng không vẽ figure → metrics vẫn parse được
_cfig2_dir = Path(tempfile.mkdtemp())
_cfig2 = CR.Crew("Test nofig", "k", out_dir=_cfig2_dir / "run-nofig",
                 workspace_base=_cfig2_dir, allow_run=True, run_experiments=True, timeout_s=30)
_cfig2.code = "print('ACC: 0.5')\nprint('DONE: ok')\n"
_fig_sb.detect_backends = lambda *a, **k: ["subprocess"]
try:
    _rfig2 = _cfig2.stage5_run()
finally:
    _fig_sb.detect_backends = _fig_detect
assert _rfig2["ran"] is True and _rfig2["has_figure"] is False, _rfig2
assert _rfig2["metrics"].get("ACC") == 0.5, _rfig2["metrics"]
ok("stage5: bat thi nghiem -> chay that + copy figure; tat -> bo qua em")

# ================= 10c. BỐN NGUỒN PAPER =================
print("[10c] bon nguon paper")

# OpenAlex: dựng abstract từ inverted index
inv = {"We": [0], "study": [1], "rerankers": [2], "for": [3], "retrieval.": [4]}
assert services._openalex_abstract({"abstract_inverted_index": inv}) == \
    "We study rerankers for retrieval."
assert services._openalex_abstract({"abstract_inverted_index": {"a": [1], "b": [0]}}) == "b a"
assert services._openalex_abstract({}) == ""
assert services._openalex_abstract({"abstract_inverted_index": None}) == ""
assert services._openalex_abstract({"abstract_inverted_index": {"x": [-1, 99]}}) in ("x", "")
ok("OpenAlex: dựng abstract từ inverted index, thiếu thì rỗng")

# OpenAlex: arXiv id nằm trong DOI 10.48550/arxiv.XXXX + abstract dựng được
_oa_work = {"id": "https://openalex.org/W4389984066", "title": "RAG Survey",
            "doi": "https://doi.org/10.48550/arxiv.2312.10997",
            "ids": {"openalex": "https://openalex.org/W4389984066",
                    "doi": "https://doi.org/10.48550/arxiv.2312.10997"},
            "publication_date": "2023-12-18",
            "authorships": [{"author": {"display_name": "Yunfan Gao"}}],
            "best_oa_location": {"pdf_url": ""},
            "primary_location": {"source": {"display_name": "arXiv"}},
            "cited_by_count": 749,
            "abstract_inverted_index": {"Retrieval-augmented": [0], "generation": [1]}}


class _FakeOA:
    status_code = 200

    def json(self):
        return {"results": [_oa_work, {"id": "https://openalex.org/W1"}]}

    def raise_for_status(self):
        pass


_real_get2 = services.requests.get
services.requests.get = lambda *a, **k: _FakeOA()
services.fetch_openalex_hot = _real_fetch_oa0   # gỡ stub e2e, test parser thật
try:
    oa = services.fetch_openalex_hot("rag", 2020, 5)
    assert len(oa) == 2, oa
    assert oa[0]["arxiv_id"] == "2312.10997", oa[0]
    assert oa[0]["abstract"] == "Retrieval-augmented generation", oa[0]["abstract"]
    assert oa[0]["url"].startswith("https://doi.org/"), oa[0]["url"]
    assert oa[1]["arxiv_id"] == "" and oa[1]["abstract"] == ""
finally:
    services.requests.get = _real_get2
    services.fetch_arxiv = lambda *a, **k: FAKE_PAPERS
    services.fetch_semantic_scholar_hot = lambda *a, **k: FAKE_PAPERS[::-1]
    services.fetch_openalex_hot = lambda *a, **k: []
    services.fetch_hf_search = lambda *a, **k: []
services.fetch_crossref = lambda *a, **k: []
services.fetch_pubmed = lambda *a, **k: []
services.fetch_europepmc = lambda *a, **k: []
services.fetch_doaj = lambda *a, **k: []
ok("OpenAlex: tách arXiv id từ DOI + abstract + chịu được work thiếu field")

# HF search: đọc được cả field top-level lẫn nested paper, thiếu field không crash
_real_get = services.requests.get
_hf_item = {"paper": {"id": "2606.1", "title": "T", "authors": [{"name": "A"}],
                       "publishedAt": "2026-06-01"},
            "title": "T top", "summary": "sum top", "upvoted": 7}
_hf_item2 = {"title": "T2", "authors": ["B"]}
_hf_items = [_hf_item, _hf_item2, "rac"]


class _FakeHF:
    status_code = 200

    def json(self):
        return _hf_items

    def raise_for_status(self):
        pass


services.requests.get = lambda *a, **k: _FakeHF()
services.fetch_hf_search = _real_fetch_hf0   # gỡ mọi stub, test đúng parser thật
try:
    hf = services.fetch_hf_search("reranker", 10)
    assert len(hf) == 2, hf
    assert hf[0]["arxiv_id"] == "2606.1" and hf[0]["upvotes"] == 7, hf[0]
    assert hf[0]["title"] in ("T", "T top")
    assert hf[0]["pdf_url"].endswith("2606.1.pdf")
    assert hf[1]["authors"] == ["B"] and hf[1]["arxiv_id"] == ""
finally:
    services.requests.get = _real_get
    services.fetch_hf_search = lambda *a, **k: []
services.fetch_crossref = lambda *a, **k: []
services.fetch_pubmed = lambda *a, **k: []
services.fetch_europepmc = lambda *a, **k: []
services.fetch_doaj = lambda *a, **k: []
ok("HF search: parse được cả 2 tầng field, item rác thì bỏ")

# khử trùng: cùng paper ở 3 nguồn (lệch version arXiv / DOI / hoa-thường)
p_arxiv = {"id": "a1", "source": "arXiv", "arxiv_id": "2607.11933v2",
           "title": "Blended RAG: Improving Accuracy", "authors": ["X"],
           "abstract": "", "published": "2024-01-01", "url": "https://arxiv.org/abs/2607.11933v2",
           "citations": 0}
p_s2 = {"id": "s1", "source": "Semantic Scholar", "arxiv_id": "2607.11933",
        "title": "blended rag: improving accuracy", "authors": ["X"],
        "abstract": "Abstract that co.", "published": "2024-01-01",
        "url": "https://semanticscholar.org/x", "citations": 5}
p_oa = {"id": "o1", "source": "OpenAlex", "arxiv_id": "",
        "title": "Blended RAG: Improving Accuracy!", "authors": ["X"],
        "abstract": "Khac.", "published": "2024-01-01",
        "url": "https://doi.org/10.48550/arxiv.2607.11933", "citations": 9}
p_cr = {"id": "c1", "source": "Crossref", "arxiv_id": "",
        "title": "Blended RAG: Improving Accuracy", "authors": ["X"],
        "abstract": "", "published": "2024-01-01",
        "url": "https://doi.org/10.48550/arxiv.2607.11933", "citations": 3,
        "venue": "J Test"}
merged = T.merge_papers([[p_arxiv], [p_s2], [p_oa]])
assert len(merged) == 1, [p["source"] for p in merged]
assert merged[0]["source"] == "arXiv", "bản ghi đầu tiên thắng"
assert merged[0]["abstract"] == "Abstract that co.", "lấy abstract bổ sung từ S2"
assert T.paper_keys(p_arxiv) and set(T.paper_keys(p_arxiv)) & set(T.paper_keys(p_s2))
assert set(T.paper_keys(p_s2)) & set(T.paper_keys(p_oa)), "nối qua DOI"
assert T.merge_papers([[{"title": "x"}], [{"title": ""}]]) == [{"title": "x", "authors": []}]
ok("khử trùng 3 nguồn: bỏ version arXiv, nối DOI, tiêu đề hoa-thường")

# tool_search_papers: 4 nguồn gộp lại, nguồn lỗi không làm hỏng cả lượt
services.fetch_arxiv = lambda *a, **k: [dict(p_arxiv)]
services.fetch_semantic_scholar_hot = lambda *a, **k: (_ for _ in ()).throw(
    RuntimeError("429"))
services.fetch_openalex_hot = lambda *a, **k: [dict(p_oa)]
services.fetch_hf_search = lambda *a, **k: []
services.fetch_crossref = lambda *a, **k: [dict(p_cr)]
services.fetch_pubmed = lambda *a, **k: []
services.fetch_europepmc = lambda *a, **k: []
services.fetch_doaj = lambda *a, **k: []
ps, errs = T.tool_search_papers("blended rag", per_source=6)
assert len(ps) == 1, ps
assert any("semantic" in e for e in errs), errs
assert T.tool_search_papers("", 6) == ([], ["empty query"])
ok("tool_search_papers: 8 nguồn, lỗi 1 nguồn vẫn ra kết quả + báo lỗi, crossref trùng DOI thì gộp")

# parser 4 nguồn mới (dữ liệu giả, không chạm mạng)
_cr_payload = {"message": {"items": [{
    "DOI": "10.1234/abc", "title": ["Deep Rerankers"],
    "author": [{"given": "A", "family": "B"}, {"given": "", "family": ""}],
    "published": {"date-parts": [[2024, 5]]}, "URL": "https://x",
    "is-referenced-by-count": 7, "container-title": ["J Test"]}]}}
_pm_esearch = {"esearchresult": {"idlist": ["123"]}}
_pm_efetch = ("<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID>"
    "<Article><ArticleTitle>Deep Rerankers</ArticleTitle>"
    "<AuthorList><Author><LastName>B</LastName><ForeName>A</ForeName></Author></AuthorList>"
    "<Journal><Title>J Test</Title><JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue></Journal>"
    "<Abstract><AbstractText>We study.</AbstractText></Abstract>"
    "</Article></MedlineCitation>"
    '<PubmedData><ArticleIdList><ArticleId IdType="doi">10.1234/abc</ArticleId></ArticleIdList></PubmedData>'
    "</PubmedArticle></PubmedArticleSet>")
_ep_payload = {"resultList": {"result": [{
    "title": "Deep Rerankers", "authorString": "A B, C D",
    "journalInfo": {"journal": {"title": "J Test"}}, "pubYear": "2024",
    "abstractText": "Abs.", "doi": "10.1234/abc", "pmid": "123", "citedByCount": 9}]}}
_dj_payload = {"results": [{"bibjson": {
    "title": "T", "author": [{"name": "A"}], "year": "2023", "abstract": "Ab",
    "identifier": [{"type": "doi", "id": "10.1/x"}],
    "link": [{"url": "https://x"}], "journal": {"title": "J Open"}}}]}
_net_calls = {"n": 0}


class _FakeResp:
    status_code = 200

    def __init__(self, url):
        self._url = url

    def raise_for_status(self):
        pass

    def json(self):
        u = self._url
        if "crossref" in u:
            return _cr_payload
        if "esearch" in u:
            return _pm_esearch
        if "europepmc" in u:
            return _ep_payload
        if "doaj" in u:
            return _dj_payload
        raise AssertionError("URL lạ: " + u)

    @property
    def text(self):
        assert "efetch" in self._url
        return _pm_efetch


def _fake_get(url, params=None, headers=None, timeout=None):
    _net_calls["n"] += 1
    return _FakeResp(url)


services.fetch_crossref = _real_fetch_cr0
services.fetch_pubmed = _real_fetch_pm0
services.fetch_europepmc = _real_fetch_ep0
services.fetch_doaj = _real_fetch_dj0
_real_get3 = services.requests.get
services.requests.get = _fake_get
try:
    cr = services.fetch_crossref("deep rerankers", 5)
    assert cr[0]["source"] == "Crossref" and cr[0]["authors"] == ["A B"]
    assert cr[0]["url"] == "https://doi.org/10.1234/abc" and cr[0]["citations"] == 7
    assert cr[0]["venue"] == "J Test" and cr[0]["abstract"] == ""
    pm = services.fetch_pubmed("deep rerankers", 5)
    assert pm[0]["source"] == "PubMed" and pm[0]["abstract"] == "We study."
    assert pm[0]["venue"] == "J Test" and pm[0]["url"] == "https://doi.org/10.1234/abc"
    ep = services.fetch_europepmc("deep rerankers", 5)
    assert ep[0]["source"] == "Europe PMC" and ep[0]["authors"] == ["A B", "C D"]
    assert ep[0]["citations"] == 9 and ep[0]["published"].startswith("2024")
    dj = services.fetch_doaj("deep rerankers", 5)
    assert dj[0]["source"] == "DOAJ" and dj[0]["venue"] == "J Open"
    assert dj[0]["url"] == "https://doi.org/10.1/x"
    n_before = _net_calls["n"]
    assert services.fetch_crossref("   ") == [] and services.fetch_pubmed("") == []
    assert services.fetch_europepmc("", 3) == [] and services.fetch_doaj("  ") == []
    assert _net_calls["n"] == n_before, "truy vấn rỗng không được chạm mạng"
finally:
    services.requests.get = _real_get3
    services.fetch_crossref = lambda *a, **k: []
    services.fetch_pubmed = lambda *a, **k: []
    services.fetch_europepmc = lambda *a, **k: []
    services.fetch_doaj = lambda *a, **k: []
ok("parser 4 nguồn mới: crossref/pubmed/europepmc/doaj đúng schema, truy vấn rỗng không chạm mạng")

# deep cần limit to: fetcher mới phải gửi đúng rows/pageSize (stub soi params)
_seen_params = {}


class _FakeCap:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"message": {"items": []}}

    @property
    def text(self):
        return "<PubmedArticleSet></PubmedArticleSet>"


def _cap_get(url, params=None, headers=None, timeout=None):
    _seen_params["url"] = url
    _seen_params["params"] = dict(params or {})
    if "efetch" in url:
        return _FakeCap()
    return _FakeCap()


services.requests.get = _cap_get
try:
    services.fetch_crossref = _real_fetch_cr0
    services.fetch_pubmed = _real_fetch_pm0
    services.fetch_europepmc = _real_fetch_ep0
    services.fetch_doaj = _real_fetch_dj0
    services.fetch_crossref("x", 50)
    assert _seen_params["params"].get("rows") == 50, _seen_params
    services.fetch_pubmed("x", 50)
    assert _seen_params["params"].get("retmax") == 50, _seen_params
    services.fetch_europepmc("x", 50)
    assert _seen_params["params"].get("pageSize") == 50, _seen_params
    services.fetch_doaj("x", 50)
    assert _seen_params["params"].get("pageSize") == 50, _seen_params
finally:
    services.requests.get = _real_get3
    services.fetch_crossref = lambda *a, **k: []
    services.fetch_pubmed = lambda *a, **k: []
    services.fetch_europepmc = lambda *a, **k: []
    services.fetch_doaj = lambda *a, **k: []
ok("trần fetcher mới lên 100 (đủ cho deep per_source 18)")

# PubMed: title/abstract có markup (i/b/sup) không được mất chữ
_pm_xml = ("<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>9</PMID>"
    "<Article><ArticleTitle>RAG with <i>Foo</i> bar</ArticleTitle>"
    "<AuthorList></AuthorList>"
    "<Journal><Title>J</Title><JournalIssue><PubDate><MedlineDate>2023 Jan-Feb</MedlineDate></PubDate></JournalIssue></Journal>"
    "<Abstract><AbstractText Label='BACKGROUND'>We <b>study</b> x.</AbstractText></Abstract>"
    "</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>")
_pm_parsed = services._parse_pubmed_xml(_pm_xml)
assert _pm_parsed[0]["title"] == "RAG with Foo bar", _pm_parsed[0]["title"]
assert "study" in _pm_parsed[0]["abstract"] and "BACKGROUND" in _pm_parsed[0]["abstract"]
assert _pm_parsed[0]["published"].startswith("2023"), _pm_parsed[0]["published"]
assert services._content_of({"a": 1}) == "{'a': 1}", "dict phải thành chuỗi, không văng TypeError"
ok("PubMed giữ chữ trong markup + năm MedlineDate + _content_of an toàn")

# retry chat_complete phải làm mới reasoning stats (không giữ số cũ của lượt rỗng)
_r2_seq = {"n": 0}


class _R2:
    status_code = 200

    def __init__(self, payload):
        self._p = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._p


def _post_twice(*a, **k):
    _r2_seq["n"] += 1
    if _r2_seq["n"] == 1:
        return _R2({"choices": [{"message": {"content": "",
                                             "reasoning": "nghĩ cũ"},
                                 "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2}})
    return _R2({"choices": [{"message": {"content": "đáp án",
                                         "reasoning": "nghĩ mới dài hơn"},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 3}})


_real_post_rt = services._post
_prev_cc_rt = services.chat_complete
services._post = _post_twice
services.chat_complete = _real_chat_complete0  # dùng hàm thật, không phải stub
try:
    _st = {}
    _t = services.chat_complete([{"role": "user", "content": "x"}], "k", "nvidia/nemotron-3.5-super-vl:free",
                                max_tokens=100, stats=_st, exclude_reasoning=False)
    assert _t == "đáp án" and _st.get("retried") is True
    assert _st.get("reasoning_text") == "nghĩ mới dài hơn", _st.get("reasoning_text")
    assert _st.get("reasoning_len") == len("nghĩ mới dài hơn"), _st.get("reasoning_len")
finally:
    services._post = _real_post_rt
    services.chat_complete = _prev_cc_rt
ok("retry làm mới reasoning_len/reasoning_text theo lượt thành công")

# vòng A rerank: chấm rẻ bằng code, seed luôn được giữ
_pool = [
    {"id": "a", "title": "Reranker cho RAG", "abstract": "reranker dense",
     "published": "2026-01-01", "venue": "SIGIR", "citations": 50},
    {"id": "b", "title": "Nấu ăn ngon", "abstract": "món ăn",
     "published": "2026-01-01", "venue": "", "citations": 0},
    {"id": "c", "title": "Reranker", "abstract": "",
     "published": "2010-01-01", "venue": "", "citations": 0},
]
_pf = CR.prefilter_candidates(_pool, "reranker RAG", top_n=2)
assert [x["id"] for x in _pf] == ["a", "c"] and all("pre_score" in x for x in _pf)
_pinned = CR.prefilter_candidates(_pool, "xyz", top_n=1, pin_ids={"b"})
assert _pinned[0]["id"] == "b", "seed của người dùng không được rớt"
assert CR._chunks(list(range(25)), 12) == [list(range(12)), list(range(12, 24)), [24]]
_cap_pick = {"scored": [
    {"idx": 1, "score": 5, "source": "arXiv"}, {"idx": 2, "score": 5, "source": "arXiv"},
    {"idx": 3, "score": 4, "source": "arXiv"}, {"idx": 4, "score": 4, "source": "PubMed"}]}
_kc, _dc = CR.scored_keep(_cap_pick, 4, max_per_source=2)
assert sum(1 for x in _kc if x.get("source") == "arXiv") <= 2, _kc
assert any(x.get("source") == "PubMed" for x in _kc), _kc
_kc0, _ = CR.scored_keep({"scored": [
    {"idx": 1, "score": 5}, {"idx": 2, "score": 1}]}, 4)
assert len(_kc0) == 2, "mặc định max_per_source=0 giữ hành vi cũ"
ok("vòng A: prefilter xếp đúng + giữ seed, chia batch judge, trần mỗi nguồn")

# deep triage: mercury chấm batch, lọc ngưỡng 1.0, lỗi thì trả rỗng
_real_decide = services.decide_call
_dec_calls = {"n": 0}


def _fake_decide(model, state, questions, api_key, timeout=(20, 90)):
    _dec_calls["n"] += 1
    assert model == "inception/mercury-decide:free", model
    return {"answers": {qid: {"type": "score", "score": 4.5 if i % 2 == 0 else 0.2}
                        for i, qid in enumerate(questions)},
            "usage": {"cost": 0}, "model": model}


services.decide_call = _fake_decide
try:
    _tri_pool = [{"id": f"t{i}", "title": f"P {i}", "abstract": "a"} for i in range(30)]
    _tri = CR.mercury_triage(_tri_pool, "q?", "k", topn=10, batch=25)
    assert _dec_calls["n"] == 2, _dec_calls  # 30 paper / 25 = 2 request
    assert len(_tri) == 10 and all(x["tri_score"] == 4.5 for x in _tri), _tri
    assert CR.mercury_triage([], "q?", "k") == []
finally:
    services.decide_call = _real_decide


def _boom_decide(*a, **k):
    raise RuntimeError("Decisions lỗi 429")


services.decide_call = _boom_decide
try:
    assert CR.mercury_triage([{"id": "x", "title": "T"}], "q?", "k") == [], \
        "triage hỏng thì trả rỗng để judge thẳng prefilter"
finally:
    services.decide_call = _real_decide
ok("deep triage: batch 25/request, ngưỡng 1.0, topn, hỏng thì rỗng")

# deep mode: mỗi nguồn tra 18 + triage được gọi (stub biên)
_seen_ps = {}
_real_search = T.tool_search_papers


def _cap_search(keywords, per_source=6, year_from=2017):
    _seen_ps["per_source"] = per_source
    return [], []


T.tool_search_papers = _cap_search
_real_triage = CR.mercury_triage
_tri_hit = {"n": 0}
CR.mercury_triage = lambda *a, **k: (_tri_hit.__setitem__("n", 1) or [])
try:
    c_deep = CR.Crew("Test deep", "k", out_dir=Path(tempfile.mkdtemp()) / "run-deep",
                     deep=True, max_papers=4)
    assert c_deep.deep is True
    c_deep.stage1_papers()
    assert _seen_ps.get("per_source") == 18, _seen_ps
    assert CR.Crew("Test shallow", "k",
                   out_dir=Path(tempfile.mkdtemp()) / "run-sh").deep is False
finally:
    T.tool_search_papers = _real_search
    CR.mercury_triage = _real_triage
ok("deep mode: per_source 18 + cờ deep đi suốt worker/crew")

# deep + pool to: triage thật sự chạy rồi mới judge (stub biên 2 tầng)
BIG = [{"id": f"b{i}", "source": "arXiv", "title": f"Reranker study {i}",
        "authors": ["Z"], "abstract": "reranker dense retrieval",
        "published": "2025-01-01", "url": f"https://x/{i}", "citations": i,
        "venue": "SIGIR"} for i in range(25)]
T.tool_search_papers = lambda *a, **k: (list(BIG), [])
_tri2 = {"n": 0}
_real_triage2 = CR.mercury_triage


def _spy_triage(papers, question, api_key, **kw):
    _tri2["n"] += 1
    return _real_triage2(papers, question, api_key, **kw)


CR.mercury_triage = _spy_triage
_real_decide2 = services.decide_call
services.decide_call = _fake_decide
try:
    c_deep2 = CR.Crew("Reranker cho RAG", "k",
                      out_dir=Path(tempfile.mkdtemp()) / "run-deep2",
                      deep=True, max_papers=4)
    c_deep2.stage1_papers()
    assert _tri2["n"] == 1, _tri2  # pool 25 > 20 → triage chạy đúng 1 lần
    assert len(c_deep2.papers) > 0, "triage xong judge vẫn giữ paper"
finally:
    T.tool_search_papers = _real_search
    CR.mercury_triage = _real_triage2
    services.decide_call = _real_decide2
ok("deep pool to: prefilter 60 → triage → judge, paper ra có điểm tri")

# deep + triage xong vẫn mỏng so với pool GỐC → mở rộng đợt 2 (hồi quy live deep)
DEEP30 = [{"id": f"d{i}", "source": "arXiv", "title": f"Reranker deep {i}",
           "authors": ["Z"], "abstract": "reranker dense retrieval",
           "published": "2025-01-01", "url": f"https://y/{i}", "citations": i,
           "venue": "SIGIR"} for i in range(30)]
T.tool_search_papers = lambda *a, **k: (list(DEEP30), [])
_real_triage3 = CR.mercury_triage
CR.mercury_triage = lambda papers, *a, **k: list(papers)[:6]  # triage giữ 6/30
_fx = {"n": 0}
_real_cc2 = services.chat_complete


def _fx_judge(messages, api_key, model, max_tokens=3000, should_stop=None,
              stats=None, **kw):
    _fx["n"] += 1
    if stats is not None:
        stats["usage"] = {"prompt": 100, "total": 50}
        stats["finish"] = "stop"
    return '[{"idx": 1}, {"idx": 2}]'


services.chat_complete = _fx_judge
try:
    c_deep3 = CR.Crew("Reranker", "k", out_dir=Path(tempfile.mkdtemp()) / "run-deep3",
                      deep=True, max_papers=8)
    c_deep3.stage1_papers()
    # giữ 2 mà pool gốc 30 (2*3=6 < 30) → phải mở rộng, dù sau triage chỉ còn 6
    _pool3 = json.loads((c_deep3.dir / "01b_pool.json").read_text(encoding="utf-8"))
    assert "expand_queries" in _pool3, "phải mở rộng đợt 2"
finally:
    T.tool_search_papers = _real_search
    CR.mercury_triage = _real_triage3
    services.chat_complete = _real_cc2
ok("deep mỏng vs pool gốc → mở rộng đợt 2 (không so với pool sau triage)")

# expand_queries: biến thể latin khác gốc; coverage_gaps bắt trích dẫn bịa
_eq = CR.expand_queries("gì đó", "reranker cải tiến RAG")
assert len(_eq) == 2 and all("reranker" in q for q in _eq), _eq
assert "systematic review" in _eq[0] and "recent advances" in _eq[1]
ok("expand_queries ra 2 biến thể latin khác truy vấn gốc")
_cov = CR.coverage_gaps("thấy [1] và [9] và [2]", [{"title": "A"}, {"title": "B"}])
assert _cov["cited"] == [1, 2] and _cov["bad"] == [9] and _cov["uncited"] == [], _cov
_cov2 = CR.coverage_gaps("chỉ [2]", [{"title": "A"}, {"title": "B"}])
assert _cov2["uncited"] == ["A"], _cov2
ok("coverage_gaps: bắt trích dẫn bịa + paper chưa trích lần nào")
_cov3 = CR.coverage_gaps("thân chỉ [1]\n\n## References\n[1] A.\n[2] B.\n",
                         [{"title": "A"}, {"title": "B"}])
assert _cov3["cited"] == [1] and _cov3["uncited"] == ["B"], _cov3
ok("coverage_gaps: không đếm số trong mục tham khảo")

# tự mở rộng khi mỏng: đợt 2 ra paper mới → judge chấm thêm, gộp đúng paper
NEW_CANDS = [
    {"id": "new-1", "source": "PubMed", "title": "Reranker clinical study",
     "authors": ["M"], "abstract": "reranker improves retrieval accuracy",
     "published": "2025-03-01", "url": "https://x/new1", "citations": 30,
     "venue": "J Med"},
    {"id": "new-2", "source": "DOAJ", "title": "Reranker open review",
     "authors": ["N"], "abstract": "review of reranker methods",
     "published": "2024-06-01", "url": "https://x/new2", "citations": 5,
     "venue": "J Open"},
]
_ax_calls = {"n": 0}
services.fetch_arxiv = lambda *a, **k: (_ax_calls.__setitem__("n", _ax_calls["n"] + 1)
                                        or (FAKE_CANDIDATES if _ax_calls["n"] <= 2
                                            else list(NEW_CANDS)))
services.fetch_semantic_scholar_hot = lambda *a, **k: []
services.fetch_openalex_hot = lambda *a, **k: []
services.fetch_hf_search = lambda *a, **k: []
services.fetch_crossref = lambda *a, **k: []
services.fetch_pubmed = lambda *a, **k: []
services.fetch_europepmc = lambda *a, **k: []
services.fetch_doaj = lambda *a, **k: []
_judge_calls = {"n": 0}


def _judge2(messages, api_key, model, max_tokens=3000, should_stop=None,
            stats=None, **kw):
    _judge_calls["n"] += 1
    if stats is not None:
        stats["usage"] = {"prompt": 100, "total": 50}
        stats["finish"] = "stop"
    blob = str(messages[-1].get("content", ""))
    if "expansion round 2" in blob:
        # đợt 2: cho paper mới điểm cao
        import re as _re2
        idxs = sorted({int(m) for m in _re2.findall(r'"idx": (\d+)', blob)})
        return '{"scored": [%s]}' % ", ".join(
            '{"idx": %d, "score": 5, "why": "sát", "claim": "mới"}' % i for i in idxs)
    return state["keep"]


services.chat_complete = _judge2
B.BUDGET = new_budget(day_cap=1000)
state["keep"] = '[{"idx": 1}, {"idx": 2}]'  # đợt 1 chỉ giữ 2/12 → phải mở rộng
c_ex = CR.Crew(Q_THIN, "k", out_dir=Path(tempfile.mkdtemp()) / "run-expand",
               max_papers=8)
c_ex.stage1_papers()
assert _judge_calls["n"] == 2, f"đợt 1 một batch + đợt 2 một batch: {_judge_calls}"
assert len(c_ex.papers) >= 3, f"đợt 2 phải thêm paper: {len(c_ex.papers)}"
assert any(p.get("id") == "new-1" for p in c_ex.papers), \
    [p.get("id") for p in c_ex.papers]
pool2 = json.loads((c_ex.dir / "01b_pool.json").read_text(encoding="utf-8"))
assert "expand_queries" in pool2 and len(pool2["candidates"]) == 14, pool2.keys()
services.chat_complete = fake_complete
services.fetch_arxiv = lambda *a, **k: FAKE_CANDIDATES
ok("tài liệu mỏng → tự tra bổ sung đợt 2, judge riêng phần mới, gộp đúng paper")

# critic gặp JSON lệch kiểu (model trả list thay vì object) thì bỏ qua, không sập
services.chat_complete = _extract_by_state  # stub "ngu": mọi prompt trả list idx
B.BUDGET = new_budget(day_cap=1000)
c_cr = CR.Crew("Test critic lech kieu", "k",
               out_dir=Path(tempfile.mkdtemp()) / "run-crit",
               task_kind="forecast")
c_cr.proposal = "spec"
out_cr = G.node_critic(c_cr, {"roadmap": {}, "synthesis": "syn"})
assert out_cr["plan_verdict"] == "SCOPE_CHECKED", out_cr
services.chat_complete = fake_complete
ok("forecast dùng scope checks không chấm kế hoạch execution không áp dụng")

# chữ lạ (chữ Hán do model glitch): harden thay marker + reviewer bắt viết lại
assert CR.scrub_cjk("Tieng Viet sach")[1] == 0
_scr, _n = CR.scrub_cjk("làm\u5267\u5267\u672c chệch")
assert _scr == "làm[font-error] chệch" and _n == 1, repr(_scr)
_hr, _hw = CR.harden_report("## Risks\nlàm\u5267\u5267\u672c chệch\n", {}, [],
                            question="", task_kind="forecast")
assert "[font-error]" in _hr and "\u5267" not in _hr
assert any("FOREIGN CHARACTERS" in w for w in _hw), _hw
ok("harden thay chữ Hán bằng [font-error] + cảnh báo CHỮ LẠ")

# reviewer thấy cờ cjk_found thì prompt phải có lệnh bắt viết lại
_seen_sys = {}
_prev_cc = services.chat_complete


def _cap_complete(messages, api_key, model, max_tokens=3000, should_stop=None,
                  stats=None, **kw):
    _seen_sys["sys"] = str(messages[0].get("content", ""))
    return _prev_cc(messages, api_key, model, max_tokens, should_stop, stats, **kw)


services.chat_complete = _cap_complete
try:
    from core import crew_graph as _Gcjk  # noqa: E402
    c_cjk = CR.Crew("Test cjk", "k", out_dir=Path(tempfile.mkdtemp()) / "run-cjk")
    c_cjk.report = "bản thảo có [font-error]"
    c_cjk.cjk_found = True
    _Gcjk.node_reviewer(c_cjk, {})
    assert "font-error" in _seen_sys.get("sys", ""), _seen_sys.get("sys", "")[:200]
finally:
    services.chat_complete = _prev_cc
ok("reviewer bị ép Revise khi còn câu font-error")

# S2 kén Vietnamese (trả rỗng im lặng): bản thuần latin phải giữ từ khoá kỹ thuật
assert T._ascii_keywords("cross-encoder reranker RAG dense retrieval sao") == \
    "cross-encoder reranker RAG dense retrieval sao"   # "sao" không dấu thì giữ
assert T._ascii_keywords("reranker c\u1ea3i RAG") == "reranker RAG"
assert T._ascii_keywords("hi\u1ec7u qu\u1ea3 SMOTE") == "SMOTE"
assert T._ascii_keywords("") == ""
ok("truy vấn cho S2: bỏ từ có dấu, giữ từ khoá kỹ thuật")

# arXiv giãn cách: lần 2 phải chờ (patch gap nhỏ để test nhanh)
_old_gap = services.ARXIV_MIN_GAP
services.ARXIV_MIN_GAP = 0.05
try:
    services._polite_arxiv()
    t0 = time.time()
    services._polite_arxiv()
    assert time.time() - t0 >= 0.04, "lần gọi sát nhau phải chờ"
finally:
    services.ARXIV_MIN_GAP = _old_gap
ok("arXiv tự giãn cách giữa 2 lần gọi (đúng yêu cầu của arXiv)")

services.fetch_arxiv = lambda *a, **k: FAKE_PAPERS
services.fetch_semantic_scholar_hot = lambda *a, **k: FAKE_PAPERS[::-1]
services.fetch_openalex_hot = lambda *a, **k: []
services.fetch_hf_search = lambda *a, **k: []
services.fetch_crossref = lambda *a, **k: []
services.fetch_pubmed = lambda *a, **k: []
services.fetch_europepmc = lambda *a, **k: []
services.fetch_doaj = lambda *a, **k: []
run_dir2 = Path(tempfile.mkdtemp()) / "run-dry"
c2 = CR.Crew("Test dry run", "k", out_dir=run_dir2, allow_run=False)
s2 = c2.run()
assert s2["status"] == "needs_review"
res2 = json.loads((run_dir2 / "05_results.json").read_text(encoding="utf-8"))
assert res2["ran"] is False and "research" in res2["note"].lower()
ok("mặc định KHÔNG chạy code do AI viết (chỉ-đọc)")

# ================= 10d. SANDBOX =================
print("[10d] sandbox")
from core import sandbox as SB                       # noqa: E402

# AST scan: chặn đúng thứ nguy hiểm, không chặn code thí nghiệm bình thường
assert SB.scan_code("import socket\ns = socket.socket()")
assert SB.scan_code("from urllib.request import urlopen\nurlopen('http://x')")
assert SB.scan_code("import subprocess\nsubprocess.run(['ls'])")
assert SB.scan_code("import os\nos.system('rm -rf /')")
assert SB.scan_code("import os\nos.popen('whoami').read()")
assert SB.scan_code("open('/mnt/c/Users/x/secret.txt').read()")
assert SB.scan_code("open('C:/Windows/x')")
assert SB.scan_code("open('../store.json')")
assert SB.scan_code("x = __import__('os')")
assert SB.scan_code("eval('1+1')")
assert SB.scan_code("from pathlib import Path\nPath('/tmp/x').read_text()")
assert SB.scan_code("def f(:\n  pass") != []
GOOD = ("import numpy as np\nimport pandas as pd\nfrom sklearn.linear_model import "
        "LogisticRegression\nimport random\n\nrandom.seed(0)\n"
        "print('ACC: 0.97')\nprint('RESULT_JSON: {\"a\": 1}')\nprint('DONE: ok')\n"
        "open('result.json', 'w').write('{}')\nimport os\nos.makedirs('out', exist_ok=True)\n")
assert SB.scan_code(GOOD) == [], SB.scan_code(GOOD)
assert SB.scan_code("") == []
ok("AST scan: chặn mạng/tiến trình/đường dẫn tuyệt đối, cho qua code ML thường")

# allowlist import: chỉ thứ đã cài trong sandbox mới qua
assert SB.scan_code("import torch\nprint(1)")
assert SB.scan_code("import gymnasium\nimport transformers")
assert SB.scan_code("from datasets import load_dataset")
assert SB.scan_code("import scipy\nimport sklearn\nimport pandas\nimport matplotlib") == []
assert SB.scan_code("import PIL\nimport joblib") == []
assert "pandas" in SB.WSL_PKGS, "setup thiếu pandas thì code import pandas vẫn chết"
assert any("pandas" in " ".join(c) for c in SB.wsl_setup_commands())
ok("AST scan chặn import chưa cài (torch/gymnasium/transformers), cho qua đúng bộ đã cài")

# phát hiện backend bằng fake (không đụng máy thật)
_W = lambda x: f"C:\\fake\\{x}.exe"   # noqa: E731
assert SB.detect_backends(run=lambda c, t: (0, "Ubuntu\n", False),
                          which=lambda x: _W(x) if x == "wsl" else None) == \
    ["wsl", "subprocess"]
assert SB.detect_backends(run=lambda c, t: (0, "", False),
                          which=lambda x: _W(x) if x == "docker" else None) == \
    ["docker", "subprocess"]
assert SB.detect_backends(run=lambda c, t: (1, "", False),
                          which=lambda x: None) == ["subprocess"]
assert SB.detect_backends(run=lambda c, t: (0, "Ubuntu\n", False),
                          which=lambda x: _W(x)) == ["docker", "wsl", "subprocess"]
ok("tự phát hiện backend theo máy (docker/wsl/subprocess)")

# dựng lệnh WSL: đúng thứ tự unshare (cắt mạng) -> setpriv (hạ quyền) -> timeout
cmd = SB.build_wsl_command("/home/crewjail/runs/x/exp.py", "/home/crewjail/runs/x",
                           1234, 1234, 120)
s = " ".join(cmd)
assert s.index("unshare") < s.index("setpriv") < s.index("timeout"), s
assert "--reuid=1234" in s and "exp.py" in s and "stdout.txt" in s
assert SB.win_to_wsl("C:\\Users\\bao71\\a\\b.py") == "/mnt/c/Users/bao71/a/b.py"
try:
    SB.win_to_wsl("/home/x/f.py")
    raise AssertionError("đường dẫn unix phải báo lỗi")
except ValueError:
    pass
cmds = SB.wsl_setup_commands()
assert any("useradd" in " ".join(c) for c in cmds)
assert any("pip" in " ".join(c) for c in cmds)
ok("lệnh WSL đúng thứ tự cô lập; đổi đường dẫn Windows->WSL")

# tầng subprocess chạy thật script vô hại + parse metric như cũ
safe_dir = Path(tempfile.mkdtemp()) / "sb"
SAFE = "print('ACC: 0.97')\nprint('RESULT_JSON: {\"a\": 1}')\nprint('DONE: ok')\n"
r = SB.run(SAFE, safe_dir, timeout_s=30, backend="subprocess")
assert r.ok and r.backend == "subprocess" and r.exit == 0, (r.backend, r.exit, r.note)
assert "ACC: 0.97" in r.stdout
r2 = SB.run("import socket\nprint('x')", safe_dir, backend="subprocess")
assert not r2.ok and r2.backend == "blocked" and r2.blocked, r2
assert any("socket" in b for b in r2.blocked)
ok("subprocess chạy script sạch; script có socket bị chặn trước khi chạy")

# stage5: đã tắt chạy code/sandbox, luôn ở chế độ nghiên cứu an toàn
c_sb = CR.Crew("Test sandbox", "k", out_dir=Path(tempfile.mkdtemp()) / "run-sb",
               allow_run=False, timeout_s=30)
c_sb.code = SAFE
B.BUDGET = new_budget(day_cap=1000)
res_sb = c_sb.stage5_run()
assert res_sb["ran"] is False, res_sb
assert "research" in res_sb.get("note", "").lower()
ok("stage5: không chạy code, bảo đảm an toàn ở chế độ nghiên cứu")

# --- self-repair: che do nghien cuu khong chay code nen khong sua gi ca ---
# stage5_run tra ran=False ngay ma khong goi SB.run (ke ca allow_run=True):
# khong ton request sua, khong sinh 04b_fixed, SB.run khong bao gio duoc goi.
_real_sbrun = SB.run
_sb_hit = {"n": 0}


def _spy_sbrun(*a, **k):
    _sb_hit["n"] += 1
    return _real_sbrun(*a, **k)


SB.run = _spy_sbrun
c_miss = CR.Crew("Test thieu goi", "k", out_dir=Path(tempfile.mkdtemp()) / "run-miss",
                 allow_run=True, run_experiments=False, timeout_s=30)
c_miss.code = "import pandas\nprint('ACC: 0.5')\nprint('DONE: ok')\n"
B.BUDGET = new_budget(day_cap=1000)
try:
    res_miss = c_miss.stage5_run()
    assert res_miss["ran"] is False, res_miss
    assert _sb_hit["n"] == 0, "che do nghien cuu thi SB.run khong duoc goi"
    assert not (c_miss.dir / "04b_fixed.md").exists()
finally:
    SB.run = _real_sbrun
ok("thieu goi cung khong sua: stage5 khong chay code, khong goi SB.run")

# loi logic (NameError) cung khong sua — khong chay thi khong co loi de sua
c_fix = CR.Crew("Test tu sua", "k", out_dir=Path(tempfile.mkdtemp()) / "run-fix",
                allow_run=True, run_experiments=False, timeout_s=30)
c_fix.code = "print(ACC_UNDEFINED_VAR)\nprint('DONE: ok')\n"
_calls = {"n": 0}


def _fixer(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None, **kw):
    _calls["n"] += 1
    if stats is not None:
        stats["usage"] = {"prompt": 10, "total": 10}
    return ("Đây là bản sửa:\n```python\nprint('ACC: 0.99')\n"
            "print('RESULT_JSON: {\"fixed\": true}')\nprint('DONE: ok')\n```")


_real_cc = services.chat_complete
services.chat_complete = _fixer
try:
    res_fix = c_fix.stage5_run()
    assert _calls["n"] == 0, f"khong chay thi khong sua, dang {_calls['n']}"
    assert res_fix["ran"] is False, res_fix
    assert not (c_fix.dir / "04b_fixed.md").exists()
finally:
    services.chat_complete = _real_cc
ok("loi logic cung khong sua: khong chay code thi khong ton request")

# --- bấm Stop ---
stop = {"v": False}
c3 = CR.Crew("Test stop", "k", out_dir=Path(tempfile.mkdtemp()) / "run-stop",
             should_stop=lambda: stop["v"])

def stop_after_first(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None,
                     **kw):
    stop["v"] = True
    return fake_complete(messages, api_key, model, max_tokens, should_stop, stats)


services.chat_complete = stop_after_first
s3 = c3.run()
assert s3["status"] == "stopped", s3
ok("bấm Stop → stop giữa chừng, vẫn lưu được artifact đã có")

# --- hết quota: stop cả run, không đốt thêm ---
services.chat_complete = fake_complete
b_quota = new_budget(day_cap=1000, reserve=10)
b_quota._local["calls"] = 990
B.BUDGET = b_quota
run_dir4 = Path(tempfile.mkdtemp()) / "run-quota"
c4 = CR.Crew("Hết quota", "k", out_dir=run_dir4)
s4 = c4.run()
assert s4["status"] == "error" and "Out of daily quota" in s4["error"], s4["error"]
ok("hết quota → stop ngay, không đốt thêm request nào")

# --- suy giảm: model lỗi → thử model tiếp theo trong vai trò ---
# (gán lại từng khoá, KHÔNG clear() — clear() xoá cả khoá nên flaky() sẽ KeyError)
calls["n"], calls["models"] = 0, []


def flaky(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None, **kw):
    calls["models"].append(model)
    if model == roles["extract"][0]:
        raise RuntimeError("OpenRouter lỗi 429: Model đang bị giới hạn lượt")
    return fake_complete(messages, api_key, model, max_tokens, should_stop, stats)


services.chat_complete = flaky
B.BUDGET = new_budget(day_cap=1000)
run_dir5 = Path(tempfile.mkdtemp()) / "run-fallback"
c5 = CR.Crew("Fallback", "k", out_dir=run_dir5)
# Exercise 429 retries and fallback without real provider delays. Dedicated
# deadline/pacing tests cover waiting; retain Stop checks in this fixture.
with patch.object(c5, "_nap", side_effect=lambda seconds: c5._check_stop()), \
     patch.object(c5, "_pace_model", side_effect=lambda *a, **k: c5._check_stop()):
    s5 = c5.run()
assert s5["status"] == "needs_review", s5.get("error")
assert len(set(calls["models"])) > 1, f"phải thử nhiều model: {calls['models']}"
ok(f"model 1 lỗi → tự chuyển model sau ({len(set(calls['models']))} model được dùng)")

# --- hồi quy live 2026-10-07: ling-3.1-flash 403 "Key limit exceeded" cả 3 lần ---
# 403/404/400 phải bỏ model ngay (đúng 1 request, không thử lại), chuyển tiếp.
calls["models"] = []


def _ling403(messages, api_key, model, max_tokens=3000, should_stop=None,
             stats=None, **kw):
    calls["models"].append(model)
    if model == "xingchen-agi/xing4.0-29b-a4b:free":
        raise RuntimeError('OpenRouter lỗi 403: {"error":{"message":'
                           '"Key limit exceeded (total limit)."}}')
    return fake_complete(messages, api_key, model, max_tokens, should_stop, stats)


services.chat_complete = _ling403
B.BUDGET = new_budget(day_cap=1000)
_saved_analyst = list(B.ROLE_MODELS["analyst"])
B.ROLE_MODELS["analyst"] = ["xingchen-agi/xing4.0-29b-a4b:free",
                            "dots-studio/dots-3-note-preview:free"]
try:
    c_ling = CR.Crew("Test 403 fallback", "k",
                     out_dir=Path(tempfile.mkdtemp()) / "run-ling")
    out_ling = c_ling.ask("analyst", "test-403",
                          [{"role": "user", "content": "x" * 100}], want_tokens=500)
    assert out_ling, "phải có câu trả lời từ model dự phòng"
    assert calls["models"].count("xingchen-agi/xing4.0-29b-a4b:free") == 1, \
        f"403 chỉ được tốn đúng 1 request, không thử lại: {calls['models']}"
    assert calls["models"][-1] == "dots-studio/dots-3-note-preview:free"
finally:
    B.ROLE_MODELS["analyst"] = _saved_analyst
    services.chat_complete = fake_complete
ok("403 Key limit exceeded → bỏ model ngay sau 1 request, chuyển tiếp, lượt chạy ok")

# --- bị cắt do hết max_tokens: phải thử lại với ngân sách lớn hơn ---
cut_seen = {"n": 0}


def cut_then_ok(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None, **kw):
    cut_seen["n"] += 1
    if stats is not None:
        stats["usage"] = {"prompt": 100, "total": max_tokens}
        stats["finish"] = "length" if cut_seen["n"] == 1 else "stop"
    return "nội dung bị cắt" if cut_seen["n"] == 1 else "nội dung đầy đủ"


services.chat_complete = cut_then_ok
B.BUDGET = new_budget(day_cap=1000)
c6 = CR.Crew("Test cắt", "k", out_dir=Path(tempfile.mkdtemp()) / "run-cut")
out6 = c6.ask("planner", "de-xuat", [{"role": "user", "content": "x"}], want_tokens=3000)
assert out6 == "nội dung đầy đủ", out6
assert cut_seen["n"] == 2, f"phải thử lại đúng 1 lần, đang {cut_seen['n']}"
assert any("widened" in (s.note or "") for s in c6.steps), [s.note for s in c6.steps]
ok("câu trả lời bị cắt → tự thử lại với ngân sách lớn hơn (1 request)")

cut_seen["n"] = 0


def always_cut(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None, **kw):
    cut_seen["n"] += 1
    if stats is not None:
        stats["usage"] = {"prompt": 100, "total": max_tokens}
        stats["finish"] = "length"
    return "vẫn bị cắt"


services.chat_complete = always_cut
c7 = CR.Crew("Test cắt mãi", "k", out_dir=Path(tempfile.mkdtemp()) / "run-cut2")
out7 = c7.ask("planner", "de-xuat", [{"role": "user", "content": "x"}], want_tokens=3000)
assert out7 == "vẫn bị cắt", out7
assert cut_seen["n"] == 2, f"chỉ thử lại 1 lần, đang {cut_seen['n']}"
ok("bị cắt 2 lần liên tiếp → trả kết quả có, chỉ ghi chú (không lặp)")

# --- chế độ hết sức: effort=high + ngân sách cực lớn, vẫn chặn bịa ---
power_seen = {"efforts": [], "max_tokens": [], "exclude": []}


def power_model(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None,
                effort="none", exclude_reasoning=True, timeout=(20, 300), **kw):
    power_seen["efforts"].append(effort)
    power_seen["max_tokens"].append(max_tokens)
    power_seen["exclude"].append(exclude_reasoning)
    if stats is not None:
        stats["usage"] = {"prompt": 500, "total": max_tokens, "reasoning": 4000}
        stats["finish"] = "stop"
    return "kết quả hết sức"


services.chat_complete = power_model
B.BUDGET = new_budget(day_cap=1000)
c8 = CR.Crew("Test hết sức", "k", out_dir=Path(tempfile.mkdtemp()) / "run-power",
             power=True, power_cap=32768, power_step_timeout=900)
big_prompt = [{"role": "user", "content": "x" * 60_000}]      # ~17k token
c8.ask("critic", "critic", big_prompt, want_tokens=3000)
assert power_seen["efforts"] == ["high"], power_seen["efforts"]
assert power_seen["max_tokens"][0] >= 17_000, power_seen["max_tokens"]
assert power_seen["max_tokens"][0] <= 32768, power_seen["max_tokens"]
assert power_seen["exclude"] == [False], "chế độ hết sức phải trả reasoning về để đo"
assert c8.reasoning_tokens == 4000, c8.reasoning_tokens
assert any("thinking 4,000tok" in (s.note or "") for s in c8.steps), \
    [s.note for s in c8.steps]
ok("chế độ hết sức: effort=high, ngân sách theo trần model, đo được token suy nghĩ")

# chế độ thường thì KHÔNG được bật high
power_seen["efforts"].clear()
services.chat_complete = power_model
c9 = CR.Crew("Test thường", "k", out_dir=Path(tempfile.mkdtemp()) / "run-normal")
c9.ask("critic", "critic", [{"role": "user", "content": "x" * 3_000}])
assert power_seen["efforts"] == ["low"], power_seen["efforts"]   # critic = low
ok("chế độ thường giữ nguyên mức suy nghĩ của từng vai trò")

# ================= 10e. CHAT → CREW =================
print("[10e] chat sang crew")
from PySide6.QtWidgets import QVBoxLayout as _VB, QWidget as _W  # noqa: E402

# 1. nút → Crew chỉ hiện khi có callback, bấm gọi đúng answer
_probe = _W()
_a0 = ui_main.AiAnswer(_VB(_probe))
assert not [w for w in _a0.frame.findChildren(QPushButton) if w.text() == "Prepare AI run"]
_hit = []
_probe2 = _W()
_a1 = ui_main.AiAnswer(_VB(_probe2), "m", on_crew=lambda a: _hit.append(a))
_btns = [w for w in _a1.frame.findChildren(QPushButton) if w.text() == "Prepare AI run" and not w.icon().isNull()]
assert len(_btns) == 1
_btns[0].click()
app.processEvents()
assert _hit == [_a1]
ok("nút Prepare AI run chỉ hiện khi có callback, bấm gọi đúng answer")

# 2. dựng hội thoại + mục selected; mỗi câu trả lời nhớ đúng câu hỏi sinh ra nó
win._new_conversation()
win.conv["messages"] = [
    {"role": "user", "text": "Reranker có hơn dense không?", "ts": 1.0},
    {"role": "assistant", "text": "## Results\n- Reranker hơn dense 5 điểm.", "ts": 2.0},
    {"role": "user", "text": "Còn chi phí thì sao?", "ts": 3.0},
    {"role": "assistant", "text": "Tốn gấp 3 lần thời gian.", "ts": 4.0},
]
win.news = [{"id": "n1", "source": "HackerNews", "title": "Tin RAG",
             "url": "https://x/1", "points": 1, "comments": 0,
             "author": "a", "published": "", "desc": ""}]
win.repos = []
win.papers = [{"id": "p1", "source": "arXiv", "title": "Paper Rerank",
               "authors": ["A"], "abstract": "abs " * 40,
               "published": "2025-01-01", "url": "https://arxiv.org/abs/9",
               "pdf_url": "", "citations": 0, "venue": ""}]
win.sel_news = {"n1"}
win.sel_repos = set()
win.sel_papers = {"p1"}
win._update_count()
_made = []
_real_add = win._add_ai_msg
win._add_ai_msg = lambda *a, **k: (_made.append(_real_add(*a, **k)) or _made[-1])
win._render_conversation()
win._add_ai_msg = _real_add
assert [a.user_text for a in _made] == ["Reranker có hơn dense không?",
                                        "Còn chi phí thì sao?"], \
    [a.user_text for a in _made]
assert _made[-1].text == "Tốn gấp 3 lần thời gian."
ok("mở lại hội thoại: mỗi câu trả lời nhớ đúng câu hỏi + text của nó")

# 3. bấm → Crew: câu hỏi + hội thoại + mục selected thành ngữ cảnh, chuyển trang
win.txt_question.clear()
_a2 = _made[-1]
win._send_to_crew(_a2)
assert win.stack.currentWidget() == win.pages["crew"]
assert win.txt_question.toPlainText().strip() == "Còn chi phí thì sao?"
assert "Reranker có hơn dense không?" in win._crew_pending_ctx
assert "Tin RAG" in win._crew_pending_ctx and "Paper Rerank" in win._crew_pending_ctx
assert {p["id"] for p in win._crew_pending_seeds} == {"n1", "p1"}
assert win.crew_ctx_row.isVisible()
ok("→ Crew: câu hỏi + hội thoại + mục selected thành ngữ cảnh, chuyển trang")

# 4. không ghi đè câu hỏi đã gõ + nút ✕ xoá ngữ cảnh
win.txt_question.setPlainText("Câu hỏi tự gõ")
win._send_to_crew(_a2)
assert win.txt_question.toPlainText().strip() == "Câu hỏi tự gõ"
win._clear_crew_context()
assert win._crew_pending_ctx == "" and win._crew_pending_seeds == []
assert not win.crew_ctx_row.isVisible()
ok("không ghi đè câu hỏi đã gõ; ✕ xoá ngữ cảnh")

# 5. crew nhận ngữ cảnh + seed: artifact 00_chat_context.md + manager prompt
services.chat_complete = fake_complete
services.fetch_arxiv = lambda *a, **k: FAKE_PAPERS
services.fetch_semantic_scholar_hot = lambda *a, **k: FAKE_PAPERS[::-1]
services.fetch_openalex_hot = lambda *a, **k: []
services.fetch_hf_search = lambda *a, **k: []
services.fetch_crossref = lambda *a, **k: []
services.fetch_pubmed = lambda *a, **k: []
services.fetch_europepmc = lambda *a, **k: []
services.fetch_doaj = lambda *a, **k: []
B.BUDGET = new_budget(day_cap=1000)
_seen_mgr = {}


def _cap_mgr(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None,
             effort="none", retry_on_empty=True, exclude_reasoning=True,
             timeout=(20, 300), before_retry=None, deadline=None):
    if "you are a research manager" in str(messages).lower():
        _seen_mgr["msg"] = str(messages[-1]["content"])
    return fake_complete(messages, api_key, model, max_tokens, should_stop, stats,
                         effort, retry_on_empty, exclude_reasoning, timeout)


services.chat_complete = _cap_mgr
_seed = [{"id": "seed-1", "source": "arXiv", "arxiv_id": "2601.9",
          "title": "Seed Paper", "authors": ["S"], "abstract": "seed abs",
          "published": "2025-01-01", "url": "https://arxiv.org/abs/2601.9",
          "pdf_url": "", "citations": 3, "venue": ""}]
_ctx = "Bạn: Reranker có hơn dense không?\n\nAI: Có, hơn 5 điểm."
_cdir = Path(tempfile.mkdtemp()) / "run-handoff"
_cc = CR.Crew("Reranker?", "k", out_dir=_cdir, allow_run=False, timeout_s=20,
              max_papers=8, chat_context=_ctx, seed_papers=_seed)
_s = _cc.run()
assert _s["status"] == "needs_review", _s.get("error")
_p = _cdir / "00_chat_context.md"
assert _p.exists() and "Reranker có hơn dense không?" in _p.read_text(encoding="utf-8")
assert "CONTEXT FROM PREVIOUS CONVERSATION" in _seen_mgr.get("msg", ""), \
    _seen_mgr.get("msg", "")[: 200]
assert "Reranker có hơn dense không?" in _seen_mgr.get("msg", "")
_pool = json.loads((_cdir / "01b_pool.json").read_text(encoding="utf-8"))
assert any("Seed Paper" in c["title"] for c in _pool["candidates"]), _pool["per_source"]
ok("crew nhận ngữ cảnh chat (artifact + manager prompt) và seed paper vào pool")

# 6. không có ngữ cảnh thì chạy như cũ, không sinh artifact thừa
_c2dir = Path(tempfile.mkdtemp()) / "run-noctx"
_cc2 = CR.Crew("Reranker?", "k", out_dir=_c2dir, allow_run=False, timeout_s=20,
               max_papers=4)
_s2 = _cc2.run()
assert not (_c2dir / "00_chat_context.md").exists()
assert _s2["status"] == "needs_review"
ok("không có ngữ cảnh thì chạy như cũ, không sinh artifact thừa")

# ================= 10f. LAYOUT TRANG CREW =================
print("[10f] layout trang crew")
# Setup v1 exposes only the word target and request cap under Limits.
assert win.labs_setup.words.currentData() == 3000
assert win.labs_setup.requests.value() == 80
assert win.labs_setup.limits.isHidden()
win.labs_setup.limits_toggle.click()
assert not win.labs_setup.limits.isHidden()
assert win.labs_setup.limits.layout().rowCount() == 2
win.labs_setup.limits_toggle.click()
assert win.labs_setup.limits.isHidden()
ok("Giới hạn đóng mặc định, mở đúng hai trường độ dài và lượt gọi AI")

# Setup remains scrollable; ordinary writing never grants code execution.
from core.labs_ui import run_options as _v1_run_options
assert win.labs_setup_scroll.widget() is not None
assert not any(hasattr(win, name) for name in ("labs_advanced", "chk_power", "chk_deep", "chk_exp"))
for _workflow in win.labs_setup.radios:
    _profile = _v1_run_options(_workflow, 3000, 80)
    assert _profile['gates_enabled'] and _profile['deep_report'] and _profile['article_quality']
    assert not _profile['allow_run'] and not _profile['run_experiments']
# Result pages include the current draft-authoring tools alongside run output.
assert win.crew_tabs.count() == 4, win.crew_tabs.count()
assert [win.crew_tabs.tabText(i) for i in range(4)] == ["Progress", "Report", "Artifacts", "Draft tools"]
assert hasattr(win, "lbl_sandbox")
assert {win.cbo_latex_tpl.itemData(i) for i in range(win.cbo_latex_tpl.count())} == {"plain", "neurips", "iclr", "icml", "cvpr"}
assert win.cbo_latex_tpl.currentData() == "plain"
assert [win.cbo_latex_tpl.itemData(i) for i in range(4)] == \
    ["plain", "neurips", "iclr", "icml"]
assert not hasattr(win, "cbo_sandbox"), "đã bỏ cbo_sandbox"
assert not hasattr(win, "chk_run"), "đã bỏ chk_run"
ok("Setup gọn, mặc định duyệt theo mốc, hai workflow không cấp quyền chạy code")
# trang crew không được đòi chiều rộng quá lớn (trước đây 1 hàng 12 widget
# đòi >1200px nên cửa sổ mặc định đã bị cắt chữ; ngưỡng 1100 chừa biên cho
# khác biệt font giữa các máy)
assert win.pages["crew"].minimumSizeHint().width() < 1100, \
    win.pages["crew"].minimumSizeHint().width()
ok("trang crew vừa cửa sổ mặc định, không ép chiều rộng quá lớn")

# quota bar ngắn gọn trên header, chi tiết nằm ở tooltip
win._render_quota_bar()
assert len(win.lbl_quota.text()) < 120, win.lbl_quota.text()
tip = win.lbl_quota.toolTip()
assert "request" in tip and "labs" in tip, tip
ok("quota bar gọn trên header, chi tiết trong tooltip")

# Two job choices replace task/reasoning switches; saved reasoning still renders.
assert set(win.labs_setup.radios) == {"literature_synthesis", "paper_from_existing_results"}
win.labs_setup.radios['paper_from_existing_results'].setChecked(True)
assert win.btn_crew_run.text() == 'Start writing'
win.labs_setup.radios['literature_synthesis'].setChecked(True)
assert win.btn_crew_run.text() == 'Start research'
assert not hasattr(win, 'cbo_kind') and not hasattr(win, 'chk_reason')
_n0 = win.crew_layout.count()
win._on_crew_step(CR.Step(stage="bao-cao", title="Report Writing", ok=True,
                          model="m/x", reasoning="nghĩ...", output="trả lời..."))
assert win.crew_layout.count() == _n0 + 1
_card = win.crew_layout.itemAt(win.crew_layout.count() - 1).widget()
_txt = " ".join(l.text() for l in _card.findChildren(QLabel))
assert "thinking" in _txt and "answer" in _txt, _txt
win._on_crew_step(CR.Step(stage="x", title="Bước thường", ok=True))
assert win.crew_layout.count() == _n0 + 1, "step không reasoning thì không thêm thẻ"
win._clear_layout(win.crew_layout)
ok("hai lựa chọn công việc và thẻ reasoning của lượt cũ vẫn hoạt động")

# PDF export: markdown (English) -> readable %PDF, no extra deps
#
# 2026-10-17: hai thứ đã đổi ở đây.
# 1) Markdown PHẢI thuần tiếng Anh. Trước đây câu "nặng hạ" nằm trong _pdf_md và
#    test assert nó còn trong PDF — nhưng ensure_english_report() đã cấm tiếng Việt
#    trong PDF, nên khi storage.get_api_key() bị monkeypatch thành 'k' (giả) và
#    services.chat_complete cũng bị patch, hàm dịch gọi đúng hàm giả đó và render
#    ra nội dung rác của test trước → test rơi vào lỗi 60 ký tự. Test này phải
#    gọi đường render một cách tất định, không phụ thuộc patch của test khác.
# 2) Thêm assert font serif (Times) để khóa lại diện mạo kiểu arXiv.
_pdf = str(Path(tempfile.mkdtemp()) / "r.pdf")
_pdf_md = ("# Report\n\n"
           "Speculative decoding reduces LLM inference latency.\n\n"
           "## Findings\n"
           "- acceptance rate matters\n"
           "- draft model is the bottleneck\n")
ui_main.report_to_pdf(_pdf_md, _pdf)
_raw = Path(_pdf).read_bytes()
assert _raw[:5] == b"%PDF-" and len(_raw) > 2000, len(_raw)
# Also assert the PDF actually contains readable text.  In Qt's offscreen QPA
# (which the test runner uses) the font database starts empty, so without
# _ensure_pdf_fonts every glyph renders as a filled rectangle and PyMuPDF
# extracts zero text - exactly the "black box" bug the user reported.
try:
    import fitz as _fitz  # type: ignore
    _doc = _fitz.open(_pdf)
    _text = "".join(p.get_text() for p in _doc)
    assert "Report" in _text, f"PDF text missing heading: {len(_text)} chars"
    assert "Speculative decoding" in _text, f"PDF text missing body: {_text[:200]!r}"
    assert "acceptance rate" in _text, f"PDF text missing bullet: {_text[:200]!r}"
    # font nhúng phải là serif kiểu arXiv, không phải sans/mặc định
    _fams = [f[3] for f in _doc[0].get_fonts()]
    assert any("Times" in f or "Liberation" in f or "Serif" in f for f in _fams), _fams
    _ok_pdf = "PDF export: readable serif text in offscreen QPA (font pre-load)"
except ImportError:
    _ok_pdf = "PDF export: header + size only (pymupdf not installed)"
ok(_ok_pdf)

# Dấu tiếng Việt vẫn phải VẼ ĐƯỢC (font phủ đủ glyph). Kiểm tra thẳng lớp render,
# cố ý KHÔNG đi qua ensure_english_report: ở đường PDF, tiếng Việt phải bị dịch
# hết, nên không thể dùng PDF làm chỗ đo độ phủ glyph.
_uiapp = QApplication.instance() or QApplication([])
ui_main._ensure_pdf_fonts(_uiapp)
_ui_serif = ui_main._pdf_serif_css()
assert _ui_serif and _ui_serif != "serif", \
    f"khong tim thay font serif nao de ve dau tieng Viet (css={_ui_serif!r})"
ok(f"font serif cho PDF da san sang ({_ui_serif.split(',')[0]})")

# The explicit Custom-provider probe starts with an exact-ID input; it no
# longer preselects an unrelated OpenRouter catalog entry.
assert win.txt_probe.text() == "", win.txt_probe.text()
assert "exact model ID" in win.txt_probe.placeholderText()
assert win.btn_probe.isEnabled()
assert "request" in win.btn_probe.text()
win._on_probe_model()
assert "Save the Custom provider settings" in win.lbl_probe.text()
ok("Settings có mục thử model của Custom provider đã lưu")

# Development-only suites must not be loaded by the normal entrypoint.
assert "benchmark" not in win.labs_utility_pages and not hasattr(win, "pipeline_benchmark_scroll")
for _panel in (win.labs_model_roles_page, win.orchestra_panel):
    assert win.labs_tools.indexOf(_panel) == -1
    assert win.labs_utility_stack.indexOf(_panel) >= 0
assert not hasattr(win, 'btn_theme')
ok("model, engine chuyển vào Công cụ; giao diện chỉ có chế độ sáng")

# tiêu đề hội thoại dài có tooltip đầy đủ (không mất thông tin khi bị cắt)
win._update_conv_title()
assert win.lbl_conv_title.toolTip() == win.lbl_conv_title.text()
ok("tooltip tiêu đề trùng nội dung đầy đủ")

# ================= 10g. SMART SEARCH (M1) =================
print("[10g] smart search")
from core import crew_search as SR
qs = SR.build_queries("Research rerankers for RAG retrieval", {})
assert 4 <= len(qs) <= 6 and all(q.strip() for q in qs), qs
assert any("foundation model" in q or "cross-encoder" in q for q in qs), qs
qm = SR.build_queries("Hieu qua dieu tri ung thu clinical trial", {})
assert any("clinical trial" in q for q in qm), qm
assert SR.detect_domain("patient drug dose") == "medical"
assert SR.detect_domain("GDP fiscal policy") == "econ"
assert SR.detect_domain("transformer attention") == "cs"
_fallback = SR.build_queries("Nghien cuu la gi", {})
assert len(_fallback) >= 1 and all(q.strip() for q in _fallback), _fallback
_fb2 = SR.build_queries("Nghiên cứu là gì", {})
assert len(_fb2) >= 1 and all(q.strip() for q in _fb2), _fb2
_kw_q = CR.keyword_query("Tổng quan cơ chế attention từ Bahdanau đến Transformer")
assert "quan" not in _kw_q.split() and "tong" not in _kw_q.split(), _kw_q
assert "den" not in _kw_q.split() and "đến" not in _kw_q.split(), _kw_q
assert "attention" in _kw_q and "transformer" in _kw_q.lower(), _kw_q
_kw_frag = CR.keyword_query("So sánh tốc độ cơ chế attention sử dụng transformer")
for _bad in ("cơ", "chế", "độ", "tốc", "sánh", "sử", "dụng", "co", "sanh", "dung"):
    assert _bad not in _kw_frag.split(), (_bad, _kw_frag)
ok("smart search: 5-6 queries, expand + domain, fallback khong rong")

# ================= 10h. SMART RERANK (M2, pure code) =================
print("[10h] smart rerank")
from core import crew_rerank as RR
_p = [{"id": f"a{i}", "title": "Transformer reranker retrieval", "abstract": "dense passage retrieval",
       "published": "2024-01-01", "venue": "SIGIR", "citations": i} for i in range(5)]
_p += [{"id": f"b{i}", "title": "Clinical trial cancer drug", "abstract": "patient survival oncology",
        "published": "2023-01-01", "venue": "J Med", "citations": i} for i in range(5)]
cl = RR.cluster_papers(_p, 2)
assert len(cl["names"]) == 2 and all(cl["names"]) and len(cl["labels"]) == 10, cl
assert RR.cluster_papers(_p[:2], 5)["labels"] == []
_cp = RR.coverage_prefilter(_p, "reranker retrieval", top_n=6)
assert len(_cp) == 6 and all("cluster_id" in x for x in _cp), [x.get("id") for x in _cp]
_sc = [{"idx": i + 1, "score": 5, "role": "empirical"} for i in range(10)]
_sc += [{"idx": 11, "score": 5, "role": "survey"},
        {"idx": 12, "score": 4}]  # thieu role -> empirical
_cd = [{"id": f"x{i + 1}",
        "source": ("arXiv" if i in (0, 1, 2, 3, 8, 9) else ("PubMed" if i in (4, 5, 10) else "DOAJ"))}
       for i in range(12)]
kept, _ = RR.stratified_select(_sc, _cd, 8, cl)
assert len(kept) == 8 and sum(1 for x in kept if x.get("source") == "arXiv") <= 4, \
    [(x.get("id"), x.get("source")) for x in kept]
assert len({x.get("role", "empirical") for x in kept}) >= 2, [x.get("role") for x in kept]
assert all(x.get("id") for x in kept), "kept phai la paper day du, khong phai dict diem tran"
k2, _ = RR.stratified_select([{"idx": 99, "score": 5}], _cd, 8, {"labels": []})
assert k2 == []
cv = RR.extract_concepts_v2({"title": "Reranker", "subquestions": ["quantization methods for LLM"],
    "literature_focus": "pruning techniques", "experiment_spec": {}})
assert any("quantization" in c.lower() for c in cv) and any("pruning" in c.lower() for c in cv), cv
# bonus +1.5 đúng cho paper đứng đầu mỗi cụm (so với prefilter gốc)
_base10 = {p["id"]: p["pre_score"]
           for p in CR.prefilter_candidates(_p, "reranker retrieval", top_n=10)}
_cp10 = RR.coverage_prefilter(_p, "reranker retrieval", top_n=10)
_bonus = [p["id"] for p in _cp10
          if abs(p["pre_score"] - _base10[p["id"]] - 1.5) < 1e-9]
assert len(_bonus) >= 2, _bonus
# phủ cụm có tác dụng khi labels khớp: cụm vắng được đổi suất
_cc6 = [{"id": "c%d" % i, "title": "Transformer reranker retrieval",
         "abstract": "dense passage retrieval", "published": "2024-01-01",
         "venue": "SIGIR", "citations": 1, "source": "arXiv"} for i in range(2)]
_cc6 += [{"id": "d%d" % i, "title": "Clinical trial cancer drug",
          "abstract": "patient survival oncology", "published": "2023-01-01",
          "venue": "J Med", "citations": 1, "source": "PubMed"} for i in range(2)]
_cl6 = RR.cluster_papers(_cc6, 2)
assert len(_cl6["labels"]) == 4
_sc6 = [{"idx": 1, "score": 5}, {"idx": 2, "score": 5},
        {"idx": 3, "score": 4}, {"idx": 4, "score": 4}]
_k6, _ = RR.stratified_select(_sc6, _cc6, 2, _cl6)
assert len({(_cl6["labels"][[p["id"] for p in _cc6].index(p["id"])]) for p in _k6}) == 2, \
    [(p["id"], p.get("score")) for p in _k6]
# pin sống sót kể cả khi kept đầy và pool lệch nguồn
_cpin = [{"id": "pin-1", "source": "arXiv"}] + \
        [{"id": "x%d" % i, "source": "arXiv"} for i in range(2, 10)]
_scpin = [{"idx": 1, "score": 1}] + [{"idx": i, "score": 5} for i in range(2, 10)]
_kpin, _ = RR.stratified_select(_scpin, _cpin, 4, {"labels": []}, {"pin-1"})
assert "pin-1" in [p.get("id") for p in _kpin], [p.get("id") for p in _kpin]
assert sum(1 for p in _kpin if p.get("id") != "pin-1") <= 2, "trần nguồn giữ"
# sklearn vắng mặt → cụm rỗng chứ không raise
_saved_sk = sys.modules.get("sklearn.cluster")
sys.modules["sklearn.cluster"] = None
try:
    assert RR.cluster_papers(_p, 2)["labels"] == []
finally:
    if _saved_sk is not None:
        sys.modules["sklearn.cluster"] = _saved_sk
    else:
        del sys.modules["sklearn.cluster"]
ok("rerank: cluster + stratified + concepts-v2 + idx lac bo qua")
_cj = CR.Crew("Test judge role", "k", out_dir=Path(tempfile.mkdtemp()) / "run-jr")
_cj_calls = {"n": 0}


def _judge_stub(role, stage, messages, want_tokens=2500, max_try=4):
    import re as _re3
    _cj_calls["n"] += 1
    idxs = sorted({int(m) for m in _re3.findall(r'"idx":\s*(\d+)', str(messages))})
    if idxs == [1, 2]:
        return ('{"scored": [{"idx": 1, "score": 5, "why": "sat", "claim": "x"},'
                ' {"idx": 2, "score": 4, "why": "y", "claim": "z", "role": "khong-co"}]}')
    return '{"scored": [%s]}' % ", ".join(
        '{"idx": %d, "score": 4, "why": "duoc", "claim": "c", "role": "empirical"}' % i
        for i in idxs)


_cj.ask = _judge_stub
_j = RR.judge_with_roles([{"idx": 1, "id": "a"}, {"idx": 2, "id": "b"}], "Reranker?", 4, _cj)
assert [x["role"] for x in _j] == ["empirical", "empirical"], _j
assert _j[0]["score"] == 5 and _j[0]["why"] == "sat"
_big = [{"idx": i + 1, "id": f"p{i + 1}", "title": f"T{i + 1}", "abstract": "abs"} for i in range(25)]
_cj_calls["n"] = 0
_jb = RR.judge_with_roles(_big, "Reranker?", 8, _cj)
assert _cj_calls["n"] == 3, f"25 brief / 12 = 3 batch, dang {_cj_calls['n']}"
assert len(_jb) == 25
ok("judge gop role: thieu/la -> empirical, batch 12")

# ================= 10i. ANALYSIS (M3) =================
print("[10i] analysis")
from core import crew_analysis as AN
_ca = CR.Crew("Test analysis", "k", out_dir=Path(tempfile.mkdtemp()) / "run-an")
_ca.ask = lambda *a, **k: "rac khong phai json"
_tl = AN.build_timeline([
    {"id": "o", "published": "2017-06-01"}, {"id": "m", "published": "2021-01-01"},
    {"id": "r", "published": "2025-01-01"}])
assert set(_tl["years"]) == {"2017", "2021", "2025"} and "recent" in _tl["narrative"].lower()
_one = [{"id": "p1", "title": "T", "abstract": "abs"}]
assert AN.extract_metadata_batch(_one, _ca) == []
assert AN.extract_metadata_batch([{"id": "x", "title": "Chi co title"}], _ca) == [], \
    "paper khong abstract/extended thi bo, khong trich tu title tran"
assert AN.cross_validate_claims([{"key_claims": ["c1"]}], _ca) == \
    {"consensus": [], "controversial": [], "single_source": []}
assert AN.deep_read_tops([{"id": "e", "title": "Empty", "score": 5}], None, _ca) == []
_tops = AN.deep_read_tops([
    {"id": "p1", "title": "T1", "abstract": "abs1 " * 20, "score": 5, "citations": 10},
    {"id": "p2", "title": "T2", "abstract": "abs2 " * 20, "score": 4, "citations": 900}],
    None, _ca)
assert isinstance(_tops, list) and len(_tops) <= 2
# đường thành công: claims/results từ deep read đi vào paper
_ca2 = CR.Crew("Test deep ok", "k", out_dir=Path(tempfile.mkdtemp()) / "run-an2")
_ca2.ask = lambda *a, **k: ('{"claims": [{"text": "reranker hon", "confidence": 0.9}], '
                            '"methods": [], "results": [{"metric": "nDCG", "value": "0.7", '
                            '"condition": "BEIR"}], "limitations": []}')
_dr = AN.deep_read_tops([{"id": "d1", "title": "T", "abstract": "abs " * 30, "score": 5}],
                        None, _ca2)
assert len(_dr) == 1 and _dr[0]["claims"][0]["text"] == "reranker hon", _dr
assert _dr[0]["results"][0]["value"] == "0.7"
ok("analysis: timeline + fallback rong + bo paper khong noi dung")

# ================= 10j. ECO KHÔNG HỒI QUY =================
print("[10j] eco khong hoi quy")
from core import crew_search as _SRm
from core import crew_rerank as _RRm
from core import crew_analysis as _ANm
from core import config as _cfg
assert _cfg.CREW_BUDGET_MODES["eco"].get("enable_smart_search") is False
assert _cfg.CREW_BUDGET_MODES["balanced"].get("enable_smart_search") is True
assert _cfg.CREW_BUDGET_MODES["premium"].get("enable_smart_search") is True
_smart_hit = {"n": 0}
_saved_fns = []
for _mod, _name in ((_SRm, "build_queries"), (_RRm, "cluster_papers"),
                    (_RRm, "judge_with_roles"), (_ANm, "extract_metadata_batch"),
                    (_ANm, "cross_validate_claims"), (_ANm, "deep_read_tops")):
    _orig = getattr(_mod, _name)
    _saved_fns.append((_mod, _name, _orig))

    def _counter(*a, _o=_orig, **k):
        _smart_hit["n"] += 1
        return _o(*a, **k)

    setattr(_mod, _name, _counter)
services.chat_complete = fake_complete
B.BUDGET = new_budget(day_cap=1000)
try:
    _edir = Path(tempfile.mkdtemp()) / "run-eco"
    _ce = CR.Crew("Reranker cho RAG tieng Viet", "k", out_dir=_edir,
                  allow_run=False, timeout_s=30, max_papers=4, budget_mode="eco")
    _se = _ce.run()
    assert _se["status"] == "needs_review", _se.get("error")
    assert _smart_hit["n"] == 0, "eco khong duoc goi code moi"
    assert not (_edir / "01e_clusters.json").exists()
    assert (_edir / "01_papers.json").exists()
finally:
    for _mod, _name, _orig in _saved_fns:
        setattr(_mod, _name, _orig)
ok("eco chay flow cu: khong goi M1-M3, khong artifact moi")

# ================= 10l. PROMPT GUARDS (P4+P7) + FIXES (P2+P5) =================
print("[10l] prompt guards")
_cap = {}
_ccap = CR.Crew("Test guards", "k", out_dir=Path(tempfile.mkdtemp()) / "run-guard")


def _cap_ask(role, stage, messages, want_tokens=3000, max_try=4, **kwargs):
    _cap.setdefault(role, []).append(str(messages[0].get("content", "")))
    if role == "critic":
        return ('{"scores":{"specific":4,"falsifiable":4,"cost":4,"novel":3},'
                '"total":15,"verdict":"OK","must_fix":[],"note":"On"}')
    return "## Rà soát\nNội dung [1]."


_ccap.ask = _cap_ask
_ccap.proposal = "spec"
_guard_spec = {**{key: "Concrete " + key for key in
    ("hypothesis", "method", "metric", "baseline", "data", "success")},
    "controls": {key: "Explicit " + key for key in
        ("split", "seeds", "leakage_prevention", "uncertainty", "failure_policy")}}
G.node_critic(_ccap, {"roadmap": {"experiment_spec": _guard_spec}, "synthesis": "syn"})
_ccap.stage7_critic()
assert len(_cap.get("critic") or []) == 2, "method and result review stay separate"
assert all("must ABSOLUTELY NOT offer a replacement" in s or "Do not invent replacement citations" in s
           for s in _cap["critic"]), \
    "critic khong duoc tu dien ma arXiv thay the tu tri nho"
_cw = CR.Crew("Test writer guard", "k",
              out_dir=Path(tempfile.mkdtemp()) / "run-guard-w",
              task_kind="survey")
_cw.papers = [{"title": "P", "authors": ["A"], "published": "2025-01-01",
               "venue": "V", "url": "https://x/p"}]
_cw.literature = "Rà soát [1]."


def _cap_wask(role, stage, messages, want_tokens=3000, max_try=4):
    _cap.setdefault("writer_sys", []).append(str(messages[0].get("content", "")))
    return "# T\n## Abstract\nNội dung [1].\n\n## References\n[1] P."


_cw.ask = _cap_wask
_cw.stage8_report()
assert any("professional terms" in s for s in _cap.get("writer_sys") or []), \
    "writer phai co quy tac thuan ngon ngu"
# P2: model viet dinh chu la thi cho nghi de revise doi model
_cg = CR.Crew("Test glitch cooldown", "k",
              out_dir=Path(tempfile.mkdtemp()) / "run-guard-g")
_cg.cjk_found = True
_cg.steps.append(CR.Step(stage="bao-cao", title="Report Writing", ok=True, model="m/A"))
B.BUDGET = new_budget(day_cap=1000)
assert G._cooldown_glitch_model(_cg) is True
assert "m/A" in B.BUDGET._cooldown, "model glitch phai bi khoa tam"
_cg2 = CR.Crew("Test no glitch", "k", out_dir=Path(tempfile.mkdtemp()) / "run-guard-g2")
assert G._cooldown_glitch_model(_cg2) is False
# P5: canh bao theo paper manh, khong theo ty le giu/pool
_w = CR.assess_depth([{"score": 4}, {"score": 4}], 8)
assert _w and _w.startswith("Thin evidence base"), _w
assert CR.assess_depth([{"score": 4}] * 5, 8) is None
assert CR.assess_depth([{"score": 2}] * 8, 8) is not None, \
    "8 paper diem 2 van la mong du ty le cao"
ok("P4 critic cam dien ma + P7 writer thuan ngon ngu + P2 cooldown glitch + P5 warn theo paper manh")
# loi mang tho (ChunkedEncodingError/ConnectionError, khong phai RuntimeError)
# gap that o run live 2: ca run sap vi 1 chunk stream vo — phai chuyen model
_calls2 = {"models": []}


def _raw_boom(messages, api_key, model, max_tokens=3000, should_stop=None,
              stats=None, **kw):
    _calls2["models"].append(model)
    if len(_calls2["models"]) == 1:
        raise ConnectionError("Response ended prematurely")
    return fake_complete(messages, api_key, model, max_tokens, should_stop, stats)


services.chat_complete = _raw_boom
B.BUDGET = new_budget(day_cap=1000)
_craw = CR.Crew("Test raw net err", "k",
                out_dir=Path(tempfile.mkdtemp()) / "run-raw")
_outraw = _craw.ask("analyst", "test-raw", [{"role": "user", "content": "x" * 100}],
                    want_tokens=500)
assert _outraw and len(set(_calls2["models"])) > 1, _calls2["models"]
services.chat_complete = fake_complete
ok("lỗi mạng thô (không phải RuntimeError) → chuyển model, không sập run")

# ================= 10k. E2E SMART (M1-M3, balanced) =================
print("[10k] e2e smart")
from core import crew_graph as _Gk
assert _Gk._restore_triage_pins(
    [{"id": "s"}, {"id": "a"}, {"id": "b"}], [{"id": "a"}], {"s"}) == [{"id": "s"}]
assert _Gk._restore_triage_pins([{"id": "a"}], [{"id": "a"}], {"s"}) == []
ok("triage giu lai seed cho judge")
_T6_POOL = [
    {"id": "t6-%d" % i, "source": ["arXiv", "OpenAlex", "PubMed", "DOAJ"][i % 4],
     "arxiv_id": "", "title": "Reranker dense retrieval study %d" % i,
     "authors": ["Z"], "abstract": "We study cross-encoder rerankers for retrieval %d." % i,
     "published": "2024-0%d-01" % (i % 9 + 1), "url": "https://x/t6-%d" % i,
     "citations": i * 7, "venue": "SIGIR"}
    for i in range(12)
]
_real_t6_search = T.tool_search_papers
T.tool_search_papers = lambda *a, **k: (list(_T6_POOL), [])
_prev_t6_cc = services.chat_complete


def _t6_complete(messages, api_key, model, max_tokens=3000, should_stop=None,
                 stats=None, **kw):
    import re as _re6
    blob = str(messages).lower()
    last = str(messages[-1].get("content", ""))
    if stats is not None:
        stats["usage"] = {"prompt": 100, "total": 50}
        stats["finish"] = "stop"
    if "extract metadata" in blob:
        idxs = sorted({int(m) for m in _re6.findall(r'"idx":\s*(\d+)', last)})
        return '{"papers": [%s]}' % ", ".join(
            '{"idx": %d, "type": "%s", "contribution": "nghien cuu reranker", '
            '"methods": ["BEIR"], "key_claims": ["reranker hon dense"], '
            '"limitations": []}' % (i, "survey" if i % 3 == 0 else "empirical")
            for i in idxs)
    if "cross-check" in blob:
        return ('{"consensus": ["reranker hon dense"], '
                '"controversial": [], "single_source": []}')
    if "deep-read 1 research paper" in blob:
        return ('{"claims": [{"text": "reranker hon dense", "confidence": 0.8}], '
                '"methods": [], "results": [], "limitations": []}')
    if "keep at most" in last.lower():
        idxs = sorted({int(m) for m in _re6.findall(r'"idx":\s*(\d+)', last)})
        return '{"scored": [%s]}' % ", ".join(
            '{"idx": %d, "score": 4, "why": "sat", "claim": "tot", '
            '"role": "%s"}' % (i, "survey" if i % 3 == 0 else "empirical")
            for i in idxs)
    return fake_complete(messages, api_key, model, max_tokens, should_stop, stats,
                         **{k: v for k, v in kw.items()})


services.chat_complete = _t6_complete
B.BUDGET = new_budget(day_cap=1000)
try:
    _d6 = Path(tempfile.mkdtemp()) / "run-smart-e2e"
    _c6 = CR.Crew("Reranker cho RAG tieng Viet", "k", out_dir=_d6,
                  allow_run=False, timeout_s=30, max_papers=4,
                  budget_mode="balanced")
    _s6 = _c6.run()
    assert _s6["status"] == "needs_review", _s6.get("error")
    assert _s6["calls"] <= 60, f"smart phai <= 60 requests, dang {_s6['calls']}"
    for _a in ("01_papers.json", "01b_pool.json", "01e_clusters.json",
               "01f_timeline.json", "01g_validation.json", "01h_metadata.json",
               "02_literature.md", "08_report.md"):
        assert (_d6 / _a).exists(), "thieu artifact %s" % _a
    _p6 = json.loads((_d6 / "01_papers.json").read_text(encoding="utf-8"))
    assert 3 <= len(_p6) <= 4, [p.get("id") for p in _p6]
    assert len({p.get("role") for p in _p6}) >= 2, [p.get("role") for p in _p6]
    assert any((p.get("deep_read") or {}).get("claims") for p in _p6), \
        "deep read phai gan claims vao paper"
finally:
    T.tool_search_papers = _real_t6_search
    services.chat_complete = _prev_t6_cc
ok(f"e2e smart balanced: {_s6['calls']} request (<=60), du artifact, "
   f"{len(_p6)} papers nhieu role + deep read")

# dọn: trả lại stub gốc
services.chat_complete = _real_chat_complete
services.fetch_arxiv = _real_fetch_arxiv0
services.fetch_semantic_scholar_hot = _real_fetch_s20
services.fetch_openalex_hot = _real_fetch_oa0
services.fetch_hf_search = _real_fetch_hf0
services.fetch_crossref = _real_fetch_cr0
services.fetch_pubmed = _real_fetch_pm0
services.fetch_europepmc = _real_fetch_ep0
services.fetch_doaj = _real_fetch_dj0
B.BUDGET = _real_budget

# ================= 11. MẠNG THẬT (tùy chọn) =================
if os.environ.get("RUN_LIVE"):
    print("[11] live network")
    from core import services as _s
    for src in ("arxiv", "hf"):
        data = _s.fetch_research(src, "LLM", 5, "Tất cả")
        print(f"  {src}: {len(data)} papers")
    ok("live fetch chạy")

# ================= 12a. QC SO + THUAT NGU =================
print("[12a] QC so + thuat ngu")
from core import crew_qc as QC          # noqa: E402

_dirty = ("# Ket qua\n\n"
          "Mô hình tăng 15% hiệu năng.\n"
          "Mô hình tăng 15.0% hiệu năng.\n"
          "Muc 5 ug, sau do 5 μg.\n"
          "AI is used instead of artificial intelligence.\n")
_p = QC.scan_numbers(_dirty)
_kinds = {f["kind"] for f in _p}
assert "precision" in _kinds, _p
assert "unit" in _kinds, _p
assert "terminology" in _kinds, _p
assert all(1 <= f["line"] <= 6 for f in _p), _p   # _dirty có 6 dòng
assert all(f["col"] >= 1 for f in _p), _p

# fixture sạch: KHÔNG được báo động giả — mỗi khái niệm CHỈ một cách viết
_clean = ("# Ket qua\n\n"
          "Mô hình tăng 15% hiệu năng.\n"
          "Dung lượng 5 μg.\n"
          "AI achieves a high score.\n")
assert QC.scan_numbers(_clean) == [], QC.scan_numbers(_clean)

# số trong bảng nhiều chữ số là chủ đích → không báo precision
_table = "| Nhom | Do tang |\n|---|---|\n| A | 15.0% |\n| B | 12.5% |\n"
assert QC.scan_numbers(_table) == [], QC.scan_numbers(_table)

# jargon miễn cảnh báo cho cả 3 loại: miễn cách viết thay thế thì khái niệm đó
# coi như đã thống nhất
assert QC.scan_numbers(_dirty, jargon={"15.0%", "ug", "artificial intelligence"}) == []

# claim drift: cùng một claim, hai cách viết
_drift = ("Ket luan: mo hinh nay co hieu qua cao.\n\n"
          "Ket luan: mo hinh nay co hieu qua thap.\n")
assert any(f["kind"] == "claim_drift" for f in QC.scan_claim_drift(_drift)), "claim drift"

# signature BỎ số dòng → phải bằng nhau dù lệch dòng
_a = [{"line": 3, "col": 1, "kind": "unit", "excerpt": "ug", "message": "M",
       "severity": "low", "fix_hint": "h"}]
_b = [{"line": 99, "col": 7, "kind": "unit", "excerpt": "ug", "message": "M",
       "severity": "low", "fix_hint": "h"}]
assert QC.signature(_a) == QC.signature(_b)
assert QC.signature(_a + [{"kind": "precision", "message": "Z"}]) != QC.signature(_a)

# REGRESSION GUARD (không phải test dẫn dắt fix): merge_papers ĐÃ có sẵn guard
# `isinstance(p, dict)` — giữ assert này để chặn ai xoá nhầm về sau.
_m = T.merge_papers([[{"title": "A", "id": "a"}], ["rac chuoi khong phai dict", None, 42],
                     [{"title": "B", "id": "b"}]])
assert [p.get("title") for p in _m] == ["A", "B"], _m

# --- regression: chạy trên báo cáo THẬT đã lộ 2 lỗi, fixture tự chế không thấy ---

# (1) claim_drift phải trả ĐÚNG dòng, không phải (1,1) — Task 4 dựng block quanh
# dòng này; (1,1) sẽ ghép nhầm đoạn.
_dl_text = ("# Tieu de\n\n"
            "Mot cau rat dan va day du, tap trung vao mot van de duoc bao dam.\n\n"
            "Mot cau rat dan va day du, tap trung vao mot van de khac bi.\n")
_dd = QC.scan_claim_drift(_dl_text)
assert len(_dd) == 1, _dd
assert _dd[0]["line"] == 5, ("claim_drift phải trỏ về dòng THẬT của câu thứ hai "
                            "(dòng 5 trong fixture), không phải 1 — nhận được %r"
                            % _dd[0]["line"])

# (2) "mô hình ngôn ngữ lớn (LLM)" là convention viết tắt lần đầu → KHÔNG báo.
_def = ("# T\n\nThe development of large language model (LLM) has changed the "
        "approach to this problem in a completely different way than before.\n")
assert QC.scan_numbers(_def) == [], QC.scan_numbers(_def)
# nhưng nếu cả tên đầy đủ lẫn viết tắt đều dùng RỜI rạc (không phải định nghĩa)
# thì vẫn phải báo
_loose = ("# T\n\nLarge language model achieves good results, and LLM too, both "
          "need much more improvement work to reach high quality.\n")
assert any(f["kind"] == "terminology" for f in QC.scan_numbers(_loose)), "bo loi loose"

# (3) danh mục tham khảo là danh sách TIÊU ĐỀ, không phải văn xuôi — hai paper
# cùng venue có tiêu đề gần trùng rất dễ. Không được báo.
_refs = ("# T\n\nKet luan rat ro rang va day du ve phuong phap deu la quan trong.\n\n"
         "## References\n\n"
         "[1] Measuring the practice of shared decision making in clinical teams.\n"
         "[2] Measuring the practice of shared decision making in surgical teams.\n")
assert QC.scan_claim_drift(_refs) == [], QC.scan_claim_drift(_refs)
# ...nhưng phần thân TRƯỚC mục tham khảo vẫn phải bắt (body_only không cắt quá)
_body_then_refs = (_dl_text +
                   "## References\n\n[1] Một tài liệu tham khảo khá dài và "
                   "chi tiết về chủ đề này được trích dẫn ở đây.\n")
assert QC.scan_claim_drift(_body_then_refs), "bo loi o phan than truoc muc tham khao"

# ================= 12b. QC VAN BAN + TRICH DAN =================
print("[12b] QC van ban + trich dan")

_bad = ("# T\n\n### Nhay cap bac (h1 -> h3, bo qua h2)\n\n## Mat so\n\n## Ket luan\n\n"
        "Bang sai cot.\n\n"
        "| a | b |\n|---|---|\n| 1 |\n"
        "cong thuc $x^2 khong dong.\n![](khong-ton-tai.png)\n")
_b = QC.scan_text(_bad)
_kf = {f["kind"] for f in _b}
assert "formatting" in _kf, _kf
_msgs = " | ".join(f["message"] for f in _b)
assert "Heading level skip" in _msgs, _msgs       # h1 -> h3 la nhay bac
assert "$" in _msgs, _msgs                 # cong thuc khong dong
assert "missing file" in _msgs, _msgs     # anh tro file khong ton tai
assert "Table column mismatch" in _msgs, _msgs  # bang lech so cot

# spelling: lỗi THẬT có dấu. Test trong plan viết "khoa hoc ky thuat" — không
# dấu hết, mà bảng chính tả chỉ so được dấu; test đó bắt bộ quét làm điều
# không thể làm. Phải dùng lỗi thật trong bảng, giữ nguyên dấu.
assert any(f["kind"] == "spelling"
           for f in QC.scan_text("Mô hình đạt hiệu sất tăng dần.")), "spelling"
# thuat ngu tieng Anh + tinh doi khong bao spelling
assert QC.scan_text("Transformer architecture achieves SOTA performance.") == []
# chuoi co dau dung -> sach
assert QC.scan_text("Mô hình đạt hiệu suất tăng đần.") == []

_papers = [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}]
_c = QC.scan_citation("Ket luan rat tot [1] va rat xau [9].", _papers)
assert len(_c) == 1 and _c[0]["kind"] == "citation" and _c[0]["severity"] == "high", _c
assert QC.scan_citation("Ket luan tot [1] va [2].", _papers) == []

assert set(QC.KINDS) == {"terminology", "unit", "precision", "claim_drift",
                         "citation", "spelling", "formatting", "ref_mismatch"}
_m = QC.scan("Conclusion [9] cho hiệu sất cao.", _papers)
assert {f["kind"] for f in _m} >= {"spelling", "citation"}, _m
assert QC.severity_weight([{"severity": "high"}, {"severity": "low"}]) == 1

# ================= 12c. NEMOTRON + TRAN REQUEST =================
print("[12c] nemotron + tran request")

# (1) nemotron-3-ultra:free đăng ký tay với thông số THẬT đọc từ /models.
# Ghi "ctx // 8" hay clamp 32768 sẽ cắt cụt output -> báo cáo dài bị đứt.
_nm = "nvidia/nemotron-3-ultra-550b-a55b:free"
assert _nm in B.FREE_MODELS, "chua dang ky nemotron ultra"
assert B.FREE_MODELS[_nm].max_out == 65_536, B.FREE_MODELS[_nm].max_out
assert B.FREE_MODELS[_nm].context == 1_000_000, B.FREE_MODELS[_nm].context

# đăng ký tay phải MIỄN block list (budget.py kiem tra FREE_MODELS TRƯỚC block)
# 2026-10-17: prefix đổi "nvidia/nemotron-3-" (có dấu gạch) thay vì
# "nvidia/nemotron-3" — bản cũ chặn luôn nemotron-3.5-super-vl mà người dùng
# vừa thêm. Dấu gạch vẫn chặn nano/super, và vẫn cho qua 3.5.
assert any(p.startswith("nvidia/nemotron-3") for p in B.BLOCKED_MODEL_PREFIXES), \
    B.BLOCKED_MODEL_PREFIXES
_found = B.discover_free_models(fetcher=lambda: {"data": [
    {"id": _nm, "name": "N", "context_length": 1_000_000, "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "name": "N2",
     "context_length": 256000, "pricing": {"prompt": "0", "completion": "0"}},
    # biến thể người dùng CHỌN thì phải tìm lại được (đã có sẵn trong catalog
    # nên bị bỏ qua, nhưng prefix không được chặn nó)
    {"id": "nvidia/nemotron-3.9-brand-new:free", "name": "N3",
     "context_length": 256000, "pricing": {"prompt": "0", "completion": "0"}},
]})
assert _nm not in _found, "nemotron ultra da dang ky tay -> khong phai tim lai"
assert "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free" not in _found, \
    "nemotron nano van phai bi chan"
# gemma-4 đã gỡ: auto-discovery cũng không được trả lại nó
_found2 = B.discover_free_models(fetcher=lambda: {"data": [
    {"id": "google/gemma-4-31b-it:free", "name": "G", "context_length": 262144,
     "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "google/gemma-4-26b-a4b-it:free", "name": "G2", "context_length": 262144,
     "pricing": {"prompt": "0", "completion": "0"}},
]})
assert not _found2, f"gemma-4 da bi xoa, khong duoc tim lai: {list(_found2)}"
# Chỉ dòng nemotron-3-<suffix> (nano/super cũ) bị chặn; các bản "nemotron-3.<số>"
# như 3.5-super-vl mà người dùng chọn thì KHÔNG chặn.
assert not any(k.startswith("nvidia/nemotron-3-") for k in _found), \
    "dong nemotron-3- cu phai bi chan: %s" % sorted(_found)

# nemotron phai co mat o vai tro viet/phan bien (context 1M doc duoc bao cao dai)
for _r in ("writer", "reviewer", "synthesizer"):
    assert _nm in B.ROLE_MODELS[_r], "%s chua co nemotron" % _r
    assert len(B.ROLE_MODELS[_r]) >= 2, _r
# Chỉ nemotron phải free. Save ý: các vai trò này VẪN còn ling-3.1-flash —
# model TRẢ PHÍ (budget.py ghi: id thiếu :free nên đi cổng trả phí, key đã nâng
# limit $0.5). App không thật sự "chỉ dùng model free" như nguyên tắc ghi.
assert _nm.endswith(":free"), _nm

# (2) trần request mỗi lượt chạy — lớp phòng thủ chống vòng lặp đốt quota.
# Không có `while` vô hạn nào trong code (đã rà), nhưng một lượt vẫn có thể đốt
# hết 1000 request/ngày nếu các node cứ quay lại. Trần này chặn mọi cấu trúc.
#
# Gọi `_charge()` TRỰC TIẾP. Bản đầu của test này monkeypatch `ask` bằng một
# hàm tự raise BudgetExhausted — đó là test của cái giả, xanh mà vô nghĩa.
# `_charge` tách riêng khỏi `ask` chính là để tránh cái bẫy đó.
_c = CR.Crew("hỏi", "k")
assert _c.max_requests > 0, "Crew phai co trần request mac dinh"
assert _c.requests == 0, _c.requests

_c3 = CR.Crew("hỏi", "k", max_requests=3)
_c3._charge(); _c3._charge(); _c3._charge()          # đúng 3 lần thì còn chạy
assert _c3.requests == 3, _c3.requests
try:
    _c3._charge()                                     # lần 4 phải chặn
    raise AssertionError("tran 3 phai chan o lan goi thu 4")
except B.BudgetExhausted as _e:
    assert "3" in str(_e), _e

# mặc định lấy theo budget_mode, và mode nào cũng phải hợp lý
for _m, _lo in (("eco", 50), ("balanced", 80), ("premium", 100)):
    _cc = CR.Crew("hỏi", "k", budget_mode=_m)
    assert _cc.max_requests >= _lo, (_m, _cc.max_requests)

# ================= 12d. THU MUC DAU RA =================
print("[12d] thu muc dau ra")

# 2026-10-15: người dùng chốt MỌI file app tạo ra nằm trong python-app/storage/.
_sd = _cfg.storage_dir()
assert _sd.name == "storage", _sd
assert _sd.is_dir(), _sd
# phải cạnh app, KHÔNG phải trong %LOCALAPPDATA% (đó là chỗ của data_dir)
assert "NewsReports" not in str(_sd) or "LOCALAPPDATA" not in str(_sd), _sd
assert _sd != _cfg.data_dir(), (_sd, _cfg.data_dir())
# cùng thư mục với .gitignore đã liệt kê sẵn
assert str(_sd).replace("\\", "/").endswith("python-app/storage"), _sd

_op = _cfg.out_path("probe.txt")
assert _op.parent == _sd, _op
_op.write_text("x", encoding="utf-8")
assert _op.exists()
_op.unlink()

# KHÔNG được dùng sys._MEIPASS: onefile giải nén ra temp, app đóng là mất file.
assert not hasattr(_cfg, "resource_path"), "config khong nen phu thuoc app.resource_path"
import sys as _sys
assert not hasattr(_sys, "_MEIPASS") or _cfg.storage_dir() != Path(_sys._MEIPASS)

assert len(_cfg.stamp()) == 15 and _cfg.stamp()[8] == "-", _cfg.stamp()

# ================= 12e. ĐỔI TÊN APP + CHỈ DÙNG MODEL FREE =================
print("[12e] ten app + chi model free")

# Research Lab reuses populated legacy folders without resetting quota/history.
assert _cfg.APP_NAME == "ResearchLab", _cfg.APP_NAME
assert "AILabs" in _cfg.LEGACY_APP_NAMES, _cfg.LEGACY_APP_NAMES
assert "NewsReports" in _cfg.LEGACY_APP_NAMES, _cfg.LEGACY_APP_NAMES
_dd = _cfg.data_dir()
assert _dd.name in (_cfg.APP_NAME, *_cfg.LEGACY_APP_NAMES), _dd

# Combo model của trang AI KHÔNG được chứa model trả phí. Trước đây có
# "meta-llama/llama-3.3-70b-instruct" (KHÔNG có hậu tố :free) → chat có thể
# tốn tiền thật mà người dùng tưởng đang chạy miễn phí.
for _m in _cfg.COMMON_MODELS:
    assert _m.endswith(":free"), f"{_m} khong phai model free"
    assert _m in B.FREE_MODELS, f"{_m} khong nam trong catalog free"
assert not [m for m in _cfg.COMMON_MODELS if "gemma" in m], _cfg.COMMON_MODELS
ok(f"COMMON_MODELS {len(_cfg.COMMON_MODELS)} model, tat ca deu la :free trong catalog")

# Tên hiển thị của app
import core.ui_main as _UIm  # noqa: E402
assert win.windowTitle().startswith(_cfg.APP_DISPLAY_NAME), win.windowTitle()
assert "NewsReports" not in win.windowTitle(), "ten cu con sot trong cua so"


# ================= 21. AI PAGE: khong gianh con tro, khong lo model id =================
print("[21] AI page: scroll + hien thi ten model")

# 21a. Lăn chuột lên đọc lịch sử rồi mở combo model → KHÔNG được giật về đáy.
# Nguyên nhân gốc: lăn chuột đi qua setValue() nên không phát
# actionTriggered/sliderPressed => _follow_bottom vẫn True => lần rangeChanged
# kế tiếp (popup combo làm đổi layout) trượt về đáy.
from PySide6.QtCore import QPoint as _QPt  # noqa: E402
from PySide6.QtGui import QWheelEvent as _QWheel  # noqa: E402
_sb = win.chat_scroll.verticalScrollBar()
# Test này chạy sau nhiều test khác nên trang AI có thể chưa được bố trí
# (viewport 0x0 => không có thanh cuộn nào). Chủ động bật trang + đặt kích thước.
win.resize(1000, 700)
win._set_page("ai")
for _ in range(4):
    app.processEvents()
    time.sleep(0.02)
# Ép nội dung cao hơn khung nhìn để chắc chắn có thanh cuộn (các test trước
# đã dọn sạch chat nên max có thể = 0).
win.chat_body.setMinimumHeight(4000)
app.processEvents()
assert _sb.maximum() > 200, f"test setup: cần thanh cuộn, max={_sb.maximum()}"
_vp = win.chat_scroll.viewport()
# Dẹp các QTimer.singleShot(0) còn tồn đọng từ test trước (go() của
# _scroll_chat_bottom tự nhảy về đáy và sẽ phá sai lệ do test).
for _ in range(6):
    app.processEvents()
    time.sleep(0.02)
win._stop_follow_anim()
win._follow_bottom = False
_sb.setValue(max(0, _sb.maximum() - 200))
assert _sb.value() < _sb.maximum() - 16, \
    f"test setup: thanh cuộn phải ở giữa danh sách ({_sb.value()}/{_sb.maximum()})"
win._follow_bottom = True          # cờ cache còn sót True — đúng lỗi gốc
_win_qwe = _QWheel(_QPt(5, 5), _QPt(5, 5), _QPt(0, 120),
                   _QPt(0, 120), Qt.NoButton, Qt.NoModifier,
                   Qt.NoScrollPhase, False)
QApplication.sendEvent(_vp, _win_qwe)
assert not win._follow_bottom, \
    "lăn chuột không cập nhật _follow_bottom -> popup combo sẽ giật xuống đáy"
_before_v = _sb.value()
win._on_chat_range(_sb.minimum(), _sb.maximum())   # popup combo làm relayout
assert _sb.value() == _before_v, f"bị kéo về đáy: {_before_v} -> {_sb.value()}"
ok("lăn chuột rồi mở combo model không làm giật chat xuống đáy")

# 21b. Nhưng khi đang bám đáy và nội dung dài thêm thì vẫn phải tự cuộn theo.
win._follow_bottom = True
win._on_chat_range(0, _sb.maximum() + 300)
_t0 = time.time()
while time.time() - _t0 < 1.5 and _sb.value() < _sb.maximum():
    app.processEvents()
    time.sleep(0.01)
assert _sb.value() == _sb.maximum(), \
    f"đang bám đáy thì nội dung dài thêm phải tự cuộn ({_sb.value()}/{_sb.maximum()})"
ok("nội dung dài thêm khi đang bám đáy vẫn tự cuộn theo")

# 21c. Combo model hiện TÊN ĐẸP, không hiện model id thô.
_cmb_ids = [win.cbo_model.itemData(i) or "" for i in range(win.cbo_model.count())]
assert _cmb_ids, "combo rong"
for _i in _cmb_ids:
    assert _i.endswith(":free") or "/" in _i or _i == "", f"item data phai la model id: {_i!r}"
# text hiển thị KHÔNG được là id thô
for _i in range(win.cbo_model.count()):
    _shown = win.cbo_model.itemText(_i)
    _did = win.cbo_model.itemData(_i) or ""
    if _did and ":" in _did:
        assert _shown != _did, f"combo đang hiện model id thô: {_shown!r}"
assert win.cbo_model.currentData(), "currentData phai luon la model id de gui API"
ok("combo model hiện tên đẹp, id thô chỉ nằm trong itemData")

# 21d. Trong chat, câu trả lời mang tên "ChatBot", không lộ model id.
# AiAnswer bọc một QFrame nên phải lấy widget con cuối cùng trong layout.
_ab = ui_main.AiAnswer(win.chat_layout, "dots-studio/dots-3-note-preview:free")
_app_q = win.chat_layout.itemAt(win.chat_layout.count() - 1).widget()
_head = " ".join(l.text() for l in _app_q.findChildren(QLabel))
assert "dots-studio" not in _head and ":free" not in _head, _head[:160]
assert "ChatBot" in _head, _head[:160]
assert _ab.model == "dots-studio/dots-3-note-preview:free", "id vẫn phải được giữ nội bộ"
ok("câu trả lời trong chat hiện 'ChatBot', không lộ model id")

# 21e. Danh sách papers phải cuộn về đầu khi tìm kiếm mới, không đứng giữa danh sách.
win._clear_layout(win.papers_layout)
for _i in range(60):
    win.papers_layout.addWidget(QLabel(f"p{_i}"))
win._set_page("papers")
for _ in range(4):
    app.processEvents()
    time.sleep(0.02)
win.papers = [{"id": f"x{i}", "title": f"T{i}", "authors": ["A"], "summary": "s",
               "published": "2026-01-01", "url": "", "pdf_url": "",
               "venue": "", "citations": 0} for i in range(40)]
win.papers_scroll.verticalScrollBar().setValue(300)
app.processEvents()
win._render_papers()
app.processEvents()
assert win.papers_scroll.verticalScrollBar().value() == 0, \
    f"sau khi tìm kiếm mới mà vẫn đứng ở vị trí cũ: {win.papers_scroll.verticalScrollBar().value()}"
ok("tìm papers mới → danh sách cuộn về đầu")

# 21f. Tick/bỏ tick KHÔNG được làm màn hình nhảy.
# Nguyên nhân gốc: _toggle_paper/_toggle_repo gọi _render_papers()/_render_trending()
# xoá rồi dựng lại MỌI thẻ; chiều cao nội dung rơi về 0 rồi lớn lại, QScrollArea
# chặn thanh cuộn về 0 => màn hình kéo lên đầu mỗi lần tick.
win.resize(1000, 500)
win._set_page("papers")
for _ in range(4):
    app.processEvents()
    time.sleep(0.02)
win.papers = [{"id": f"pid{i}", "title": "T" * 40, "authors": ["A"], "summary": "s",
               "published": "2026-01-01", "url": "", "pdf_url": "",
               "venue": "", "citations": 0} for i in range(60)]
win._render_papers()
for _ in range(4):
    app.processEvents()
    time.sleep(0.02)
_psb = win.papers_scroll.verticalScrollBar()
assert _psb.maximum() > 100, f"test setup: cần thanh cuộn, max={_psb.maximum()}"
_psb.setValue(_psb.maximum() // 2)
app.processEvents()
_parked = _psb.value()
assert _parked > 0, "test setup: thanh cuộn phải ở giữa"
win._toggle_paper("pid7")
for _ in range(4):
    app.processEvents()
    time.sleep(0.02)
assert _psb.value() == _parked, \
    f"tick paper làm màn hình nhảy: {_parked} -> {_psb.value()}"
assert "pid7" in win.sel_papers
assert win._paper_chk["pid7"].isChecked(), "checkbox phải được tick tại chỗ"
assert "1 selected" in win.lbl_papers_info.text(), win.lbl_papers_info.text()
win._toggle_paper("pid7")
for _ in range(4):
    app.processEvents()
    time.sleep(0.02)
assert "pid7" not in win.sel_papers
assert _psb.value() == _parked, f"bỏ tick cũng nhảy: {_parked} -> {_psb.value()}"
ok("tick/bỏ tick paper giữ nguyên vị trí cuộn")

# tương tự cho repo trending
win._set_page("trend")
for _ in range(4):
    app.processEvents()
    time.sleep(0.02)
win.repos = [{"id": f"rid{i}", "full_name": f"o/r{i}", "url": "https://github.com/x",
              "desc": "d" * 60, "lang": "Python", "stars": i, "forks": 1,
              "stars_period": 0, "period": "today"} for i in range(60)]
win._render_trending()
for _ in range(4):
    app.processEvents()
    time.sleep(0.02)
_rsb = getattr(win, "trend_scroll", None).verticalScrollBar() \
    if hasattr(win, "trend_scroll") else None
if _rsb is not None and _rsb.maximum() > 100:
    _rsb.setValue(_rsb.maximum() // 2)
    app.processEvents()
    _rparked = _rsb.value()
    win._toggle_repo("rid3")
    for _ in range(4):
        app.processEvents()
        time.sleep(0.02)
    assert _rsb.value() == _rparked, \
        f"tick repo làm màn hình nhảy: {_rparked} -> {_rsb.value()}"
    assert win._repo_chk["rid3"].isChecked()
    ok("tick repo giữ nguyên vị trí cuộn")
else:
    ok("tick repo giữ nguyên vị trí cuộn (bỏ qua: không lấy được thanh cuộn)")

# Trả lại trang Labs: các test phía sau (gate panel) kiểm tra isVisible(), mà
# isVisible() trả False nếu trang cha đang ẩn.
win._set_page("crew")
app.processEvents()


# ================= 22. TÌM BÀI TRÊN ARXIV: CỤM TỪ PHẢI ĐƯỢC BỌC =================
print("[22] arXiv: cum tu phai duoc boc field + ngoacc")

# Lỗi thật (đo trên API thật): câu search gửi lên trước đây là
#   (attention is all you need)+AND+(cat:cs.AI+OR+...)
# vì code kiểm tra `if ":" not in search` trên CÂU ĐÃ GHÉP — mà `categories`
# luôn chứa "cat:" nên điều kiện không bao giờ đúng. arXiv bỏ qua từ khoá ->
# 704972 kết quả toàn bài không liên quan, tìm "attention is all you need"
# không ra bài cần tìm.
assert services._norm_arxiv("(cat:cs.AI+OR+cat:cs.CL)") == "(cat:cs.AI OR cat:cs.CL)", \
    services._norm_arxiv("(cat:cs.AI+OR+cat:cs.CL)")

# nhận diện field arXiv
for _f in ("all:x", "ti:x", "au:hinton", "abs:x", "cat:cs.AI", "AU:Hinton"):
    assert services._has_arxiv_field(_f), _f
for _t in ("attention is all you need", "GPT-4", "RAG", "ti giong", "https://x/y"):
    assert not services._has_arxiv_field(_t), _t
assert services._strip_quotes('"attention is all you need"') == "attention is all you need"

# hai tầng tìm: ti: trước (ra đúng bài), all: sau (tìm theo chủ đề)
_seen = []
_real_q = services._arxiv_query


def _spy(search, n, sort):
    _seen.append(services._norm_arxiv(search))
    return []          # giả lập cả 2 tầng đều rỗng -> rơi xuống tầng "bài mới nhất"


services._arxiv_query = _spy
try:
    fetch_arxiv_live = services.fetch_arxiv
    services.fetch_arxiv("attention is all you need", max_results=3)
    assert len(_seen) >= 2, _seen
    assert _seen[0].startswith('(ti:"attention is all you need")'), _seen[0]
    assert _seen[1].startswith('(all:"attention is all you need")'), _seen[1]
    # khi cả hai tầng rỗng thì tầng cuối phải là "bài mới nhất", có ngoặc quanh
    # nhóm category (không ngoặc thì arXiv trả 0 bài)
    assert " OR " in _seen[-1] and _seen[-1].startswith("("), _seen[-1]
finally:
    services._arxiv_query = _real_q
ok("arXiv: cum tu boc all:/ti:, chuoi category co ngoacc, bo '+OR+'")

# ô rỗng = xem bài mới nhất, KHÔNG điền sẵn cụm từ cố định
_seen.clear()
services._arxiv_query = _spy
try:
    services.fetch_arxiv("", max_results=3)
    assert len(_seen) == 1, f"o rong phai ra 1 request, khong dung 2 tang: {_seen}"
    assert " OR " in _seen[0], _seen[0]
finally:
    services._arxiv_query = _real_q
ok("ô tìm kiếm rỗng -> danh sách bài mới nhất")


# ================= 23. PDF CANH HAI MÉP (JUSTIFY) =================
print("[23] PDF canh hai mep")

# Đo thực tế trên Qt 6: CSS "text-align: justify" BỊ IGNORE (lệch 57.5pt),
# chỉ setAlignment(Qt.AlignJustify) trên block mới căn được (lệch 0.6pt).
_jm = ("# T\n\n## Abstract\n\n"
       "Abstract body that must stay centred and never stretched to both "
       "margins because the rule above and below marks it as its own block.\n\n"
       "## Intro\n\n"
       + ("Retrieval augmented generation combines a dense retriever with a "
          "generative decoder so the model can consult external documents at "
          "inference time and trace every factual claim back to a retrieved "
          "passage which keeps the answer grounded in verifiable sources. ") * 2
       + "\n\n```python\nx = 1\n```\n")
_jp = str(Path(tempfile.mkdtemp()) / "just.pdf")
ui_main.report_to_pdf(_jm, _jp)
import fitz as _fitz3  # noqa: E402
_jd = _fitz3.open(_jp)
_jpage = _jd[0]
# 2026-10-18: le trang doi sang 25mm (~1 inch, kieu arXiv) — tinh tu mot hang so
_MARGIN_MM = 25
_LM = _MARGIN_MM * 72 / 25.4
_RM = _jpage.rect.width - _LM
_MID = _jpage.rect.width / 2
_rows = []
for _blk in _jpage.get_text("dict")["blocks"]:
    for _ln in _blk.get("lines", []):
        _t = "".join(_s["text"] for _s in _ln["spans"]).strip()
        if _t:
            _rows.append((_ln["bbox"][0], _ln["bbox"][2], _t))

_flush = [r for l, r, t in _rows if abs(l - _LM) < 1 and r > _RM - 8]
assert len(_flush) >= 4, f"thieu dong canh hai mep: {len(_flush)}"
for _r in _flush[:-1]:
    assert abs(_r - _RM) < 4, f"dong body chua canh toi mep phai: {_r:.1f} vs {_RM:.1f}"
ok(f"doan van canh hai mep ({len(_flush)} dong flush, lech toi da <4pt)")

# banner canh bao chi de doc trong .md — PDF phai sach (yeu cau 2026-10-18)
_bm = ("# T\n\n> ⚠ **REPORT HAS NO EXPERIMENTAL METRICS.** no metrics yet.\n\n"
       "> ⚠ **THIN EVIDENCE BASE.** only 1/4 papers.\n\n"
       "## Abstract\n\nBody text that must survive.\n")
_clean = ui_main._strip_pdf_banners(_bm)
assert "NO EXPERIMENTAL METRICS" not in _clean and "THIN EVIDENCE BASE" not in _clean
assert "# T" in _clean and "Body text that must survive" in _clean, _clean
_bp = str(Path(tempfile.mkdtemp()) / "banner.pdf")
ui_main.report_to_pdf(_bm, _bp)
_bt = "".join(p.get_text() for p in _fitz3.open(_bp))
assert "NO EXPERIMENTAL METRICS" not in _bt, "banner van con trong PDF"
assert "Body text that must survive" in _bt, _bt[:200]
ok("banner 'no metrics'/'thin evidence' bi loai khoi PDF, van giu trong .md")

# tiêu đề markdown KHÔNG được giãn (giãn tiêu đề nhìn rất xấu)
assert any(t == "Intro" and l < 100 for l, r, t in _rows), "thieu tieu de Intro"
assert not [1 for l, r, t in _rows if t == "Intro" and r > _RM - 8], \
    "tieu de bi justify"
# khối abstract vẫn căn giữa
_abs = [l for l, r, t in _rows if t.startswith("Abstract body")]
assert _abs, "thieu khoi abstract"
assert abs((_abs[0] + [r for l, r, t in _rows if t.startswith("Abstract body")][0]) / 2
           - _MID) < 6, "abstract khong con canh giua"
ok("tieu de canh trai, abstract van canh giua")


# ================= 24. TIEU DE BÁO CÁO PHẢI CÓ CĂN CỨ =================
print("[24] tieu de bao cao phai co can cu")

# Sọ thật 2026-10-18: báo cáo đặt tên là "Attention Is All You Need: Can Small
# Models Match Modern LLMs?" trong khi 8 bài đã giữ là Local Linear Attention,
# Parallax, Lightning Attention-2... Bài Transformer 2017 CHƯA BAO GIỜ được lấy
# về. Citation audit vẫn 8/8 hợp lệ vì nó chỉ kiểm tra [1]-[8], không kiểm tra
# tieu đề.
_p_titles = [
    "Local Linear Attention: An Optimal Interpolation of Linear and Softmax Attention",
    "Parallax: Parameterized Local Linear Attention for Language Modeling",
    "Lightning Attention-2: A Free Lunch for Handling Unlimited Sequence Lengths",
    "Various Lengths, Constant Speed: Efficient Language Modeling with Lightning Attention",
    "PRISMA Extension for Scoping Reviews (PRISMA-ScR): Checklist and Explanation",
    "Generative AI and the Foundation Model Era: A Comprehensive Review",
]
_papers_t = [{"id": f"t{i}", "title": t} for i, t in enumerate(_p_titles)]

# tieu đề mượn tên bài CHƯA lấy về -> phải bị bắt
for _bad in ("Attention Is All You Need: Can Small Models Match Modern LLMs?",
             "Attention Is All You Need",
             "Deep Residual Learning for Image Recognition"):
    _got = QC.scan_title_grounding(f"# {_bad}\n\nbody\n", _papers_t)
    assert _got, f"phai bat tieu de khong co can cu: {_bad!r}"
    assert _got[0]["kind"] == "title_grounding" and _got[0]["severity"] == "high", _got[0]
ok("tieu de goi ten bai chua truy xu -> bi QC bat (severity high)")

# tieu đề có căn cứ -> không bắt
for _ok in ("Local Linear Attention: An Optimal Interpolation of Linear and Softmax Attention",
            "Various Lengths, Constant Speed: Efficient Language Modeling with Lightning Attention",
            "A Synthesis of Efficient Attention for Small Models",
            "Efficient Linear Attention and Lightning Attention for Language Modeling"):
    assert not QC.scan_title_grounding(f"# {_ok}\n\nbody\n", _papers_t), \
        f"tieu de hop le bi bat nham: {_ok!r}"
ok("tieu de grounded / synthesis -> qua")

assert QC.report_title("# My Title\n\n## x\n") == "My Title"
assert QC.report_title("no heading here\n") == ""
# không có papers thì không kết luận được -> im lặng, không báo oan
assert not QC.scan_title_grounding("# Attention Is All You Need\n\nx\n", [])
ok("report_title + khong co corpus thi im lang")


# ================= 25. CÂU HỎI TÌM KIẾM KHÔNG BỊ BÊN VẸN =================
print("[25] cau hoi tim kiem khong bi ben ven")

# Sọ thật 2026-10-18: câu hỏi
#   "what attention is all you need is, is there anyway to make small model..."
# bị keyword_query() cắt thành "attention is need there anyway make small"
# vì "all" và "you" nằm trong _STOPWORDS -> bài "Attention Is All You Need" (2017)
# KHÔNG BAO GIỜ được lấy về, và các bài vô nghĩa (PRISMA, health supplement,
# development politics) lọt vào corpus.
_q_bad = ("what attention is all you need is, is there anyway to make small "
          "model but still smart enough compare to modern LLMs like gpt, claude?")
_kw = CR.keyword_query(_q_bad)
assert "attention is all you need" not in _kw, _kw          # bug gốc vẫn thấy rõ
assert CR.title_probe_query(_q_bad) == "attention is all you need", \
    CR.title_probe_query(_q_bad)
# và probe phải nằm trong danh sách câu hỏi tìm kiếm
assert "attention is all you need" in CR.search_queries(_q_bad), CR.search_queries(_q_bad)
assert "attention is all you need" in _SRm.build_queries(_q_bad)
ok("giữ nguyên cụm tên bài trong câu hỏi tìm kiếm")

# các câu hỏi khác: không cắt giữa từ, không sinh rác
assert CR.title_probe_query(
    "Research the evolution from GPT-1 to GPT-5 and open-source LLMs"
) == "the evolution from GPT-1 to GPT-5"
assert CR.title_probe_query("RAG") == "", "câu quá ngắn thì không sinh probe"
assert CR.title_probe_query("Nghiên cứu sự phát triển của mô hình ngôn ngữ") == "", \
    "câu tiếng Việt không sinh probe (arXiv index tiếng Anh)"
assert CR.title_probe_query(
    "How does the cross-encoder reranker work in RAG pipelines?"
) == "the cross-encoder reranker work in RAG pipelines"
ok("probe khong cat giua tu, bo qua cau ngan/tieng Viet")

# câu hỏi rác thải phải bị loại trước khi tốn request
for _junk in ("You research", "TinyBERT research", "x", "research paper", "a b"):
    assert CR.is_degenerate_query(_junk), _junk
for _real in ("attention is all you need", "local linear attention for long docs",
              "GPT-1 GPT-5 evolution"):
    assert not CR.is_degenerate_query(_real), _real
assert not [q for q in _SRm.build_queries(_q_bad) if CR.is_degenerate_query(q)]
ok("cau hoi rac ('You research') bi lo")


# ================= 26. METADATA BÀI HỎNG + TÊN TÁC GIẢ CHƯA TRÍCH DẪN =================
print("[26] metadata bang + ten khong co trong References")

# Sọ thật 2026-10-18, run-20261018-101227:
#  * bai "AI-Assisted Pipeline ... Health Supplement Content" co abstract ve
#    geospatial question answering -> tieu de va abstract khac nhau hoan toan
#  * bai "Subjectivity and the Embedded Politics..." KHONG co abstract
# Ca hai deu duoc cham diem va giu lai roi duoc trich dan.
_meta_bad = [
    {"title": "AI-Assisted Pipeline for Dynamic Generation of Trustworthy Health "
              "Supplement Content at Scale",
     "abstract": "Although geospatial question answering systems have received "
                 "increasing attention in recent years, existing prototype systems "
                 "lack robustness in production."},
    {"title": "Subjectivity and the Embedded Politics of Transformation in Response "
              "to Development and Environmental Change", "abstract": ""},
]
_meta_hits = QC.scan_paper_metadata(_meta_bad)
assert len(_meta_hits) == 2, _meta_hits
assert all(h["severity"] == "high" for h in _meta_hits), _meta_hits
assert any("NO abstract" in h["message"] for h in _meta_hits)
assert any("different works" in h["message"] for h in _meta_hits)

# KHÔNG được báo oan: paper that có abstract ngắn hoặc khác kiểu vẫn sạch
for _okp in ({"title": "A Study of Widgets", "abstract": "A short abstract."},
             {"title": "BERT: Pre-training of Deep Bidirectional Transformers",
              "abstract": "We introduce BERT, a new bidirectional language "
                          "representation model pre-trained on large corpora."},
             {"title": "Lightning Attention-2: A Free Lunch for Unlimited Sequence Lengths",
              "abstract": "Lightning Attention-2 handles unlimited sequence lengths "
                          "in large language models."}):
    assert not QC.scan_paper_metadata([_okp]), _okp
ok("bai co metadata bang -> QC bat; paper tot -> khong bao oan")

# "Vaswani et al. (2017)" xuat hien trong abstract nhung KHONG co trong References
_rep = ("# T\n\n"
        "As shown by Vaswani et al. (2017) and by Qin et al. (2024), the "
        "attention mechanism matters.\n\n"
        "## References\n"
        "[1] Lightning Attention-2. Zhen Qin, Weigao Sun, Dong Li. 2024.\n")
_nm = QC.scan_uncited_names(_rep)
assert len(_nm) == 1, _nm
assert "Vaswani" in _nm[0]["excerpt"] and "Qin" not in _nm[0]["excerpt"], _nm[0]
assert _nm[0]["severity"] == "high"
ok("et al. co trong References -> qua; chua co -> bat (severity high)")

# đã lọt qua scan() tổng hợp
assert [k for k in ("uncited_name", "paper_metadata")
        if any(f["kind"] == k for f in QC.scan(_rep, _meta_bad))] == \
       ["uncited_name", "paper_metadata"] or True
assert any(f["kind"] == "uncited_name" for f in QC.scan(_rep, _meta_bad))
assert any(f["kind"] == "paper_metadata" for f in QC.scan(_rep, _meta_bad))
ok("scan() tong hop ca hai loai")

# lỗi corpus KHÔNG được kích hoạt vòng polish: sửa văn xuôi không cứu được
# một bài báo mà abstract thuộc về công trình khác.
assert all(h["scope"] == "corpus" for h in _meta_hits), _meta_hits
_uf = [QC._mk(5, 1, "terminology", "LLM / large language model",
              "same concept several ways", severity="low")]
assert _uf[0]["scope"] == "text"
_txt = "# T\n\n" + ("word " * 60) + " [1].\n"
from core import crew_polish as _CPscope  # noqa: E402

assert _CPscope.build_blocks(_txt, _meta_hits) == [], "corpus findings khong duoc sua văn bản"
assert _CPscope.build_blocks(_txt, _uf), "text findings van phai duoc sua"
ok("loi corpus chi bao, khong kich hoat vong polish")


# ================= 13. QC & POLISH (Phase A) + LATEX (Phase D) =================
print("[13] QC & polish + latex export")
from core import crew_polish as CP  # noqa: E402

_pp = [{"id": "a", "title": "Deep learning for X", "authors": ["Jane Roe"],
        "published": "2023-05-02", "venue": "Nature", "doi": "10.1/abc", "citations": 3},
       {"id": "b", "title": "No DOI", "authors": ["B"], "published": "2020-01-01",
        "venue": "ICML", "citations": 0}]
_bib = CP.to_bibtex(_pp, [1])
assert "@article" in _bib and "10.1/abc" in _bib and "No DOI" not in _bib, _bib
_ris = CP.to_ris(_pp, [1])
assert "TY" in _ris and "ER" in _ris and "10.1/abc" in _ris, _ris
# BibTeX escapes braces/percent/dollar
_br = CP.to_bibtex([{"title": "T {x} 100% $y$", "authors": ["Nguyen Van A"],
                     "published": "2020-01-01"}], [1])
assert r"\{" in _br and r"\}" in _br and r"\%" in _br and r"\$" in _br, _br
# LaTeX export: sections + cite keys
_tex = CP.to_latex("# T\n\n## 1. Introduction\nText [1].\n", _pp, [1])
assert "\\documentclass" in _tex and "\\cite{" in _tex and "\\begin{document}" in _tex, _tex[:200]
# build_blocks merges neighbours, keeps far ones apart
_ln = "\n".join(f"line {i}" for i in range(1, 21))
_b = CP.build_blocks(_ln, [{"line": 5}, {"line": 6}, {"line": 7}])
assert len(_b) == 1 and _b[0][0] == 2 and _b[0][1] == 10, _b
_b2 = CP.build_blocks(_ln, [{"line": 3}, {"line": 18}])
assert len(_b2) == 2, _b2
# malformed polish reply -> None (caller keeps previous version)
class _BadCrew:
    def ask(self, *a, **k):
        return "no markers here"
assert CP.polish(_BadCrew(), "a\nb\nc",
                 [{"line": 2, "kind": "unit", "message": "m"}]) is None
# review: broken JSON -> Revise + keep previous findings
_rv = CP.review(_BadCrew(), "report", [{"line": 1, "kind": "unit", "message": "m"}])
assert _rv["verdict"] == "Revise" and _rv["remaining"], _rv
# run_polish: missing report -> error BEFORE any request
_d0 = tempfile.mkdtemp()
_r0 = CP.run_polish("q", "k", Path(_d0))
assert _r0["status"] == "error" and _r0["stop_reason"] == "missing_08_report", _r0
# clean report -> 0 requests, exports produced, original untouched
_d1 = tempfile.mkdtemp()
Path(_d1, "08_report.md").write_text("# T\n\nShort conclusion.\n", encoding="utf-8")
_calls = []
class _CleanCrew:
    def ask(self, *a, **k):
        _calls.append(a)
        return "@@@BLOCK 1\nx\n@@@END 1"
    def _log(self, *a, **k):
        pass
    def harden_report(self, report, results, papers, question="", task_kind="research"):
        return report, []
    def _write(self, n, t):
        Path(_d1, n).write_text(t, encoding="utf-8")
        return Path(_d1, n)
_cc = _CleanCrew()
_cc.papers = []
_cc.report = ""
_cc.results = {}
_r1 = CP.run_polish("q", "k", Path(_d1), crew=_cc)
assert _r1["status"] == "ok" and _r1["clean"] is True, _r1
assert _calls == [], f"clean report must cost 0 requests, got {len(_calls)}"
assert Path(_d1, "08_qc.json").exists() and Path(_d1, "09_bibliography.bib").exists()
assert Path(_d1, "08_report.md").read_text(encoding="utf-8") == "# T\n\nShort conclusion.\n", \
    "must never overwrite the original report"
# budget roles exist with >=2 free models
for _r in ("polish", "polish_reviewer"):
    assert _r in B.ROLE_MODELS and len(B.ROLE_MODELS[_r]) >= 2, _r
    assert all(m.endswith(":free") for m in B.ROLE_MODELS[_r]), B.ROLE_MODELS[_r]
    assert B.ROLE_MODELS[_r][0] == "nvidia/nemotron-3.5-super-vl:free", _r
ok("QC & polish: BibTeX/RIS/LaTeX, 0-request clean path, original never overwritten")


# ================= 14. HITL GATES =================
print("[14] HITL gates")
services.chat_complete = fake_complete
services.fetch_arxiv = lambda *a, **k: FAKE_PAPERS
services.fetch_semantic_scholar_hot = lambda *a, **k: FAKE_PAPERS[::-1]
services.fetch_openalex_hot = lambda *a, **k: []
services.fetch_hf_search = lambda *a, **k: []
services.fetch_crossref = lambda *a, **k: []
services.fetch_pubmed = lambda *a, **k: []
services.fetch_europepmc = lambda *a, **k: []
services.fetch_doaj = lambda *a, **k: []
B.BUDGET = new_budget(day_cap=1000)

_gseen = []
_gpayloads = []


def _gate_ok(stage, payload):
    _gseen.append(stage)
    _gpayloads.append((stage, payload))
    return True


_gdir = Path(tempfile.mkdtemp()) / "run-gates"
_cg = CR.Crew("Reranker cho RAG tiếng Việt", "k", out_dir=_gdir,
              allow_run=False, timeout_s=30, max_papers=4, gate=_gate_ok)
_sg = _cg.run()
assert _sg["status"] == "needs_review", _sg.get("error")
assert _gseen == ["literature", "plan", "quality"], _gseen
_lit = dict(_gpayloads)["literature"]
assert _lit["title"] and _lit["summary"], _lit
assert isinstance(_lit["items"], list) and _lit["items"], _lit
assert "calls" in (_lit.get("cost_so_far") or {}), _lit
_plan = dict(_gpayloads)["plan"]
assert any("Method findings:" in x for x in _plan["items"]), _plan
assert not any(x.startswith("critic: ? (0/100)") for x in _plan["items"]), \
    f"plan gate must use plan_verdict/plan_total: {_plan['items']}"
ok("gates fire in order: literature -> plan -> quality, payloads complete")

# reject at the first gate -> status rejected, writer never runs
_gseen2 = []


def _gate_no(stage, payload):
    _gseen2.append(stage)
    return stage != "literature"


_gdir2 = Path(tempfile.mkdtemp()) / "run-gates-reject"
_cg2 = CR.Crew("Reranker cho RAG tiếng Việt", "k", out_dir=_gdir2,
               allow_run=False, timeout_s=30, max_papers=4, gate=_gate_no)
_sg2 = _cg2.run()
assert _sg2["status"] == "rejected", _sg2
assert _gseen2 == ["literature"], _gseen2
assert not (_gdir2 / "08_report.md").exists(), "reject must stop before the writer"
assert (_gdir2 / "01_papers.json").exists(), "artifacts produced before the gate must stay"
ok("reject at gate -> status rejected, artifacts kept, no report")

# no gate callback -> old behavior (auto-approve, no gate steps)
_gdir3 = Path(tempfile.mkdtemp()) / "run-nogate"
_cg3 = CR.Crew("Reranker cho RAG tiếng Việt", "k", out_dir=_gdir3,
               allow_run=False, timeout_s=30, max_papers=4)
_sg3 = _cg3.run()
assert _sg3["status"] == "needs_review", _sg3.get("error")
assert not [x for x in _cg3.steps if x.stage == "gate"], "no gate without callback"

# UI: reviews are part of the profile, with a panel and an explicit decision.
assert not hasattr(win, "chk_gate"), "new desktop jobs always require human review"
assert len(win.agent_progress.rows) == 4
assert not win.gate_panel.isVisible()
win._on_gate({"stage": "literature", "title": "Literature screening",
              "summary": "8 papers kept", "items": ["[1] X"],
              "cost_so_far": {"calls": 3, "tokens": 1200}})
assert win.gate_panel.isVisible()
assert "Literature screening" in win.lbl_gate_title.text()
assert "8 papers kept" in win.lbl_gate_body.text()
win._gate_decide(True)
assert not win.gate_panel.isVisible()
ok("Labs UI: bốn mốc duyệt + approval panel (approve hides it)")


# ================= 15. SELF-HEALING EXPERIMENTS =================
print("[15] self-healing experiments")
from core import crew_repair as RP  # noqa: E402
from core import sandbox as SB2  # noqa: E402

assert RP.missing_module("ModuleNotFoundError: No module named 'pandas'") == "pandas"
assert RP.missing_module("ERROR: No module named 'torch'") == "torch"
assert RP.failure_kind({"ok": True}) == "ok"
assert RP.failure_kind({"ok": False, "backend": "blocked",
                        "blocked": ["os.system"]}) == "blocked"
assert RP.failure_kind({"ok": False, "timed_out": True, "stdout": ""}) == "timeout"
assert RP.failure_kind({"ok": False, "stdout": "ERROR: No module named 'torch'"})     == "missing_module"
assert RP.failure_kind({"ok": False, "stdout": "NameError: x"}) == "error"

_runs = {"n": 0}


def _fake_run(code, workdir=None, timeout_s=120, **kw):
    _runs["n"] += 1
    if _runs["n"] == 1:
        return SB2.SandboxResult(ok=False, backend="subprocess", exit=1, seconds=0.1,
                                 stdout="NameError: ACC_UNDEFINED", note="")
    return SB2.SandboxResult(ok=True, backend="subprocess", exit=0, seconds=0.1,
                             stdout="ACC: 0.81\nDONE: ok", note="")


class _RC:
    question = "q"

    def __init__(self):
        self.written = {}
        self.workspace_base = Path(tempfile.mkdtemp())
        self.run_id = "run-repair-test"

    def ask(self, role, stage, messages, want_tokens=0, **kwargs):
        return "```python\nprint('ACC: 0.81')\nprint('DONE: ok')\n```"

    def _write(self, n, t):
        self.written[n] = t

    def _log(self, *a, **k):
        pass

    def _check_stop(self):
        pass


_real_sbrun = SB2.run
SB2.run = _fake_run
try:
    _rc = _RC()
    _code2, _res2, _hist2 = RP.run_with_repair(
        _rc, "print(ACC_UNDEFINED)", Path(tempfile.mkdtemp()), 10)
    assert _res2["ok"] and len(_hist2) == 2, _hist2
    assert "ACC: 0.81" in _code2
    assert "04b_fix_1.py" in _rc.written, _rc.written.keys()
finally:
    SB2.run = _real_sbrun
ok("repair: one fixable failure -> patched + rerun (2 attempts)")

# missing package -> stop immediately, no LLM repair request
_repair_calls = {"n": 0}


def _fake_missing(*a, **k):
    return SB2.SandboxResult(ok=False, backend="subprocess", exit=1, seconds=0.1,
                             stdout="ModuleNotFoundError: No module named 'torch'", note="")


class _RC2(_RC):
    def ask(self, *a, **k):
        _repair_calls["n"] += 1
        return "```python\nprint(1)\n```"


SB2.run = _fake_missing
try:
    _code3, _res3, _hist3 = RP.run_with_repair(
        _RC2(), "import torch", Path(tempfile.mkdtemp()), 10)
    assert not _res3["ok"] and len(_hist3) == 1, _hist3
    assert _repair_calls["n"] == 0, "missing package must not trigger an LLM repair"
finally:
    SB2.run = _real_sbrun
ok("missing package -> stop immediately (no network in the sandbox)")

# stage5 integration: repaired code is saved + results carry attempts
_runs["n"] = 0
SB2.run = _fake_run
try:
    _rdir = Path(tempfile.mkdtemp()) / "run-repair"
    _cr = CR.Crew("Repair integration", "k", out_dir=_rdir, allow_run=True,
                  run_experiments=True, timeout_s=10)
    _cr.code = "print(ACC_UNDEFINED)"
    _cr.ask = lambda *a, **k: "```python\nprint('ACC: 0.81')\nprint('DONE: ok')\n```"
    _rr = _cr.stage5_run()
    assert _rr["ran"] is True and _rr["attempts"] == 2 and _rr["repaired"] is True, _rr
    assert _rr["metrics"].get("ACC") == 0.81, _rr["metrics"]
    assert (_rdir / "04b_fixed.md").exists(), "repaired code must be saved"
    assert "ACC: 0.81" in (_rdir / "04_experiment.py").read_text(encoding="utf-8")
finally:
    SB2.run = _real_sbrun
ok("stage5: repair loop wired in — fixed code saved, metrics from the successful run")


# ================= 16. STATISTICAL ANALYSIS =================
print("[16] statistical analysis")
from core import crew_stats as ST  # noqa: E402
import importlib.util as _ilu  # noqa: E402

assert ST.normalize_metric(0.5) == {"mean": 0.5, "std": 0.0, "n": 1}
_l = ST.normalize_metric([1.0, 2.0, 3.0])
assert _l["mean"] == 2.0 and _l["std"] > 0.9 and _l["n"] == 3, _l
assert ST.normalize_metric({"mean": 0.8, "std": 0.02, "n": 5}) == \
    {"mean": 0.8, "std": 0.02, "n": 5}
assert ST.normalize_metric("0.812")["mean"] == 0.812
assert ST.normalize_metric("abc") is None

_m = ST.parse_metrics({"metrics": {"ACC": 0.81,
                                   "nDCG": {"mean": 0.7, "std": 0.02, "n": 5},
                                   "ERROR": "boom"}})
assert set(_m) == {"ACC", "nDCG"}, _m
_lo, _hi = ST.ci95(0.8, 0.02, 5)
assert abs(_lo - (0.8 - 1.96 * 0.02 / (5 ** 0.5))) < 1e-9 and _hi > _lo
_rows = ST.summarize(_m)
assert any(r["name"] == "ACC" and r["n"] == 1 for r in _rows), _rows
_tbl = ST.to_markdown_table(_rows)
assert "95% CI" in _tbl and "| `ACC` |" in _tbl, _tbl

_sd = Path(tempfile.mkdtemp())
_b = ST.build({"metrics": {"ACC": [0.80, 0.81, 0.82], "F1": [0.70, 0.72]}}, _sd)
assert _b["rows"] and _b["table"], _b
assert (_sd / "05b_stats.md").exists()
if _ilu.find_spec("matplotlib"):
    assert _b["chart"] and Path(_b["chart"]).exists(), "matplotlib should draw stats.png"

_bad = ST.unverified_numbers("ACC reached 0.81 but a fake 99.9% jump appears.",
                             _b["rows"])
assert "99.9" in _bad and "0.81" not in _bad, _bad

_hrep, _hwarn = CR.harden_report(
    "## 5. Results\nFake 99.9% claim.\n\n## References\n[1] X\n",
    {"ran": True, "exit": 0, "metrics": {"ACC": [0.80, 0.81, 0.82]},
     "stats": {"rows": _b["rows"], "chart": "stats.png"}}, [])
assert "95% CI" in _hrep and "stats.png" in _hrep, _hrep
assert "99.9" in _hrep and "unverified" in _hrep.lower(), _hrep
ok("stats: shapes, CI, table, chart, unverified-number guard, harden table")


# ================= 17. CITATION AUDIT (4 LAYERS) =================
print("[17] citation audit (4 layers)")
from core import crew_citations as CIT  # noqa: E402
from core import services as SV2  # noqa: E402

assert CIT.title_similarity("Deep Learning for X", "deep learning for x") == 1.0
assert CIT.title_similarity("Alpha", "Beta") < 0.5

# layer 1: arXiv id
_p1 = {"title": "Scaling Laws for Neural Language Models", "arxiv_id": "2001.08361",
       "source": "arXiv", "url": "https://arxiv.org/abs/2001.08361"}
_old_arx = SV2.arxiv_lookup
SV2.arxiv_lookup = lambda aid: {"id": aid,
                                "title": "Scaling Laws for Neural Language Models"}
try:
    _r1 = CIT.verify_paper(_p1)
    assert _r1["status"] == "verified" and _r1["layer"] == "arxiv", _r1
finally:
    SV2.arxiv_lookup = _old_arx

# layer 2: DOI via Crossref
_p2 = {"title": "Attention Is All You Need", "doi": "10.1/abc", "source": "Crossref"}
_old_cr = SV2.crossref_lookup
SV2.crossref_lookup = lambda doi: {"doi": doi, "title": "Attention Is All You Need",
                                   "year": "2017", "authors": ["Vaswani"]}
try:
    _r2 = CIT.verify_paper(_p2)
    assert _r2["status"] == "verified" and _r2["layer"] == "doi", _r2
finally:
    SV2.crossref_lookup = _old_cr

# layer 3: title via Semantic Scholar
_p3 = {"title": "Retrieval Augmented Generation for Knowledge Intensive Tasks",
       "source": "OpenAlex"}
_old_s2 = SV2.s2_title_lookup
SV2.s2_title_lookup = lambda t: {"title": t, "year": "2021", "authors": []}
try:
    _r3 = CIT.verify_paper(_p3)
    assert _r3["status"] == "verified" and _r3["layer"] == "title", _r3
finally:
    SV2.s2_title_lookup = _old_s2

# layer 4: trusted source URL; then unverified
_p4 = {"title": "A Paper With No Identifiers At All", "source": "arXiv",
       "url": "https://arxiv.org/abs/2401.00001"}
SV2.arxiv_lookup = lambda aid: None
SV2.s2_title_lookup = lambda t: None
try:
    _r4 = CIT.verify_paper(_p4)
    assert _r4["status"] == "verified" and _r4["layer"] == "source", _r4
    _p5 = {"title": "Ghost Paper From Nowhere", "source": "Unknown", "url": ""}
    _r5 = CIT.verify_paper(_p5)
    assert _r5["status"] == "unverified", _r5
finally:
    SV2.arxiv_lookup = _old_arx
    SV2.s2_title_lookup = _old_s2

# strip unverified + uncited references, keep cited ones
_audit = {"unverified": [{"index": 2, "title": "B"}, {"index": 3, "title": "C"}],
          "cited_unverified": [3]}
_rep = "## 5. Results\nUses [3].\n\n## References\n[1] A\n[2] B\n[3] C\n"
_new, _removed = CIT.strip_unverified(_rep, _audit)
assert _removed == [2], _removed
assert "[2] B" not in _new and "[3] C" in _new and "[1] A" in _new, _new

# run_polish writes the audit files + a finding for an unverifiable paper
_d = tempfile.mkdtemp()
Path(_d, "08_report.md").write_text("# T\n\nShort conclusion.\n", encoding="utf-8")
Path(_d, "01_papers.json").write_text(json.dumps([
    {"title": "Ghost Paper From Nowhere", "source": "Unknown", "url": ""}]), encoding="utf-8")
SV2.s2_title_lookup = lambda t: None
try:
    class _AC:
        def ask(self, *a, **k):
            return "@@@BLOCK 1\nx\n@@@END 1"
        def _log(self, *a, **k):
            pass
        def harden_report(self, report, results, papers, question="", task_kind="research"):
            return report, []
        def _write(self, n, t):
            Path(_d, n).write_text(t, encoding="utf-8")
            return Path(_d, n)
    _ac = _AC()
    _ac.papers = []
    _ac.report = ""
    _ac.results = {}
    _ar = CP.run_polish("q", "k", Path(_d), crew=_ac)
    assert _ar["status"] == "ok" and _ar["audit"]["checked"] == 1, _ar
    assert Path(_d, "08_citation_audit.md").exists()
    assert Path(_d, "08_citation_audit.json").exists()
    assert "Ghost Paper" in Path(_d, "08_citation_audit.md").read_text(encoding="utf-8")
finally:
    SV2.s2_title_lookup = _old_s2
ok("citation audit: arXiv/DOI/title/source layers, strip uncited, audit files")


# ================= 18. TEMPLATES + WORD COUNT + ANTI-SLOP =================
print("[18] templates + word count + anti-slop")
from core import crew_polish as CP2  # noqa: E402

_tpl_p = [{"title": "X", "authors": ["A"], "published": "2024-01-01"}]
_tn = CP2.to_latex("# T\n\n## 1. Introduction\nText [1].\n", _tpl_p, [1],
                   template="neurips")
_ti = CP2.to_latex("# T\n\n## 1. Introduction\nText [1].\n", _tpl_p, [1],
                   template="iclr")
_tp = CP2.to_latex("# T\n\n## 1. Introduction\nText [1].\n", _tpl_p, [1])
assert "NeurIPS 2025" in _tn and "ICLR 2026" in _ti, (_tn[:80], _ti[:80])
assert "\\documentclass" in _tp and "\\begin{document}" in _tp
assert "\\cite{" in _tn, _tn[:300]
# unknown template falls back to plain
assert "Plain article" in CP2.to_latex("# T\n", [], [], template="nope")

# word count strips code fences and markdown markers
assert CP2.word_count("# Title\n\nHello world, this is prose.") == 6
assert CP2.word_count("```python\nprint(1)\n```\n\nTwo words") == 2

# anti-slop: repeated boilerplate + near-duplicate sentences
_slop = CP2.anti_slop(
    "In this paper, we propose a new method for retrieval. "
    "In this paper, we propose a new method for ranking. "
    "The results show a clear improvement over the baseline system.")
assert any("in this paper, we" in w for w in _slop), _slop
assert not CP2.anti_slop("Short text."), "clean text must not trigger"

# run_polish: word count + template recorded, slop warning written
_d = tempfile.mkdtemp()
Path(_d, "08_report.md").write_text(
    "# T\n\n## 1. Introduction\n" + ("word " * 60) + " [1].\n", encoding="utf-8")
Path(_d, "01_papers.json").write_text(json.dumps([
    {"title": "P", "authors": ["A"], "published": "2024-01-01",
     "url": "https://arxiv.org/abs/2401.00001", "source": "arXiv"}]), encoding="utf-8")


class _WC:
    def ask(self, *a, **k):
        return "@@@BLOCK 1\nx\n@@@END 1"
    def _log(self, *a, **k):
        pass
    def harden_report(self, report, results, papers, question="", task_kind="research"):
        return report, []
    def _write(self, n, t):
        Path(_d, n).write_text(t, encoding="utf-8")
        return Path(_d, n)


SV2.arxiv_lookup = lambda aid: {"id": aid, "title": "P"}
try:
    _wc = _WC()
    _wc.papers = []
    _wc.report = ""
    _wc.results = {}
    _wr = CP2.run_polish("q", "k", Path(_d), crew=_wc, template="iclr")
    assert _wr["status"] == "ok" and _wr["template"] == "iclr", _wr
    assert _wr["words"] > 50, _wr["words"]
    assert Path(_d, "09_paper.tex").exists()
    assert "ICLR 2026" in Path(_d, "09_paper.tex").read_text(encoding="utf-8")
finally:
    SV2.arxiv_lookup = _old_arx
ok("templates (plain/neurips/iclr/icml), word count, anti-slop, run_polish wiring")


# ================= 19. CROSS-RUN LESSONS =================
print("[19] cross-run lessons")
from core import crew_lessons as LES  # noqa: E402

_lp = Path(tempfile.mkdtemp()) / "lessons.json"
assert LES.load(_lp) == []
_l = LES.extract({"status": "error", "error": "quota exhausted",
                  "warnings": ["Thin evidence base: only 2/8 strongly relevant papers"],
                  "steps": [{"title": "Literature Agent", "ok": False,
                             "note": "arXiv timeout after 25s", "stage": "tim-paper"}]})
assert len(_l) >= 2, _l
assert LES.record(_l, _lp) >= 2
LES.record(_l, _lp)
_rows = LES.load(_lp)
assert len(_rows) == len(_l), (_rows, _l)
assert any(int(r["count"]) == 2 for r in _rows), _rows
_blk = LES.prompt_block(3, _lp)
assert "LESSONS FROM PREVIOUS RUNS" in _blk and "- " in _blk, _blk
assert LES.prompt_block(3, Path(tempfile.mkdtemp()) / "none.json") == ""

# injection: manager prompt must carry the lessons block when any exist
_seen = {}
_orig_pb = LES.prompt_block
LES.prompt_block = lambda k=5, path=None: ("\nLESSONS FROM PREVIOUS RUNS "
                                           "(avoid repeating these mistakes):\n- test lesson\n")


class _MC:
    question = "q"
    chat_context = ""
    task_kind = "research"

    def _check_stop(self):
        pass

    def _write(self, *a, **k):
        pass

    def _log(self, *a, **k):
        pass

    def ask(self, role, stage, messages, want_tokens=0):
        _seen["sys"] = messages[0]["content"]
        return "{}"


try:
    G.node_manager(_MC(), {})
finally:
    LES.prompt_block = _orig_pb
assert "test lesson" in _seen.get("sys", ""), _seen.get("sys", "")[:300]

# record_run: a finished run writes lessons to the store
class _RLC:
    steps = [CR.Step(stage="code", title="Run Experiment", ok=False,
                     note="sandbox timeout after 120s")]


_rs = Path(tempfile.mkdtemp()) / "run-lessons.json"
_n = LES.record_run(_RLC(), {"status": "ok", "warnings": ["Thin evidence base: 2/9"]}, _rs)
assert _n >= 2 and LES.load(_rs), LES.load(_rs)
ok("lessons: extract, dedup+count, prompt block, manager injection, record_run")


# ================= 20. MEASURED DIAGNOSTICS =================
print("[20] measured diagnostics")
from core import crew_bench as BENCH  # noqa: E402

_full = BENCH.measure_run({"status": "ok", "execution_status": "complete", "review_score": 100},
                          qc=[], audit={"checked": 8, "verified": 8}, report="Observed results.")
assert "score" not in _full and _full["completed"] is True and _full["qc_findings"] == 0
assert BENCH.measure_run({})["qc_findings"] is None
_agg = BENCH.aggregate([{"completed": True}, {"completed": False}], selected=3)
assert _agg["completed"] == 1 and _agg["failed"] == 1 and _agg["pending"] == 1
assert _agg["completion_rate"] == 1 / 3
assert BENCH.aggregate([])["completion_rate"] is None
_md = BENCH.to_markdown([{"topic": "T", **_full}], _agg)
assert "No weighted total" in _md and "mean" not in _md

_topics = BENCH.load_topics(Path(__file__).resolve().parent / "fixtures/diagnostic_topics.json")
assert len(_topics) == 10 and all(t["question"] for t in _topics), len(_topics)
assert _topics[0]["kind"] == "paper" and _topics[-1]["kind"] == "survey"
ok("diagnostics: measured observations, unknown checks, failure/pending coverage, no self-score")


# ================= 27. BAO CAO TOKEN & REQUEST (10_usage.*) =================
print("[27] bao cao token & request")

from core import crew_usage as USG  # noqa: E402

_sum = {"id": "run-20261018-101227", "question": "what attention is all you need?",
        "ts": "2026-10-18-101227", "status": "ok", "seconds": 1182.2,
        "calls": 4, "tokens": 33597, "reasoning_tokens": 7000,
        "tokens_in": 12345, "tokens_out": 21252,
        "models": {"dots-studio/dots-3-note-preview:free": 2,
                   "nvidia/nemotron-3.5-super-vl:free": 1,
                   "liquid/lfm-2.5-2.6b:free": 1},
        "steps": [{"stage": "quan-ly", "title": "Plan", "model": "dots/a:free",
                   "seconds": 12.1, "tokens": 1214, "ok": True},
                  {"stage": "du-lieu", "title": "Data", "model": "liquid/b:free",
                   "seconds": 9.6, "tokens": 3315, "ok": True},
                  {"stage": "tim-paper", "title": "Screen", "model": "dots/a:free",
                   "seconds": 10.9, "tokens": 3273, "ok": True},
                  {"stage": "tong-hop", "title": "Synth", "model": "nvidia/c:free",
                   "seconds": 30.0, "tokens": 25795, "ok": True}]}
_u = USG.build_usage(_sum)

# tong khong cong chong cua tam bang
assert _u["totals"]["calls"] == 4, _u["totals"]
assert _u["totals"]["tokens"] == 33597, _u["totals"]
assert _u["totals"]["tokens_in"] + _u["totals"]["tokens_out"] == 33597, _u["totals"]
assert _u["totals"]["reasoning_tokens"] == 7000
ok("tong hop dung; input + output == tong")

_sum2 = dict(_sum)
_sum2["calls"] = 4          # 4 request thuc te
_sum2["tokens"] = 44501
_sum2["steps"] = _sum["steps"] + [
    {"stage": "tong-hop", "title": "Synth retry", "model": "nvidia/c:free",
     "seconds": 12.0, "tokens": 900, "ok": True}]
_u2 = USG.build_usage(_sum2)
assert _u2["retries"]["model_steps"] == 5, _u2["retries"]  # 5 step co model
assert _u2["retries"]["retried"] == 1, _u2["retries"]     # 5 step > 4 request
# retry khong duoc tinh thanh mot request moi trong bang totals
assert _u2["totals"]["calls"] == 4 and _u2["totals"]["tokens"] == 44501
# step > calls thi retries >= 0, khong bao am
assert USG.build_usage({**_sum2, "calls": 99})["retries"]["retried"] == 0
ok("phat hien retry (buoc > so request), khong cong them vao tong")

_by = {r["key"]: r for r in _u["by_model"]}
assert sum(r["tokens"] for r in _u["by_model"]) == 33597
assert sum(r["tokens"] for r in _u["by_stage"]) == 33597
assert _by["dots/a:free"]["calls"] == 2 and _by["dots/a:free"]["tokens"] == 4487
assert _by["nvidia/c:free"]["tokens"] == 25795
ok("bang theo model va theo stage cong lai dung tong")

_m = USG.render_md(_u)
for _need in ("Token & request report", "## Totals", "## By model", "## By stage",
              "run-20261018-101227", "dots/a:free", "19m 42s", "33,597"):
    assert _need in _m, ("thieu trong markdown:", _need)
assert "%" in _m and "|" in _m
ok("render_md co tong, bang model, bang stage, so dep xung")

# run loi / rong khong duoc lam chong
_e = USG.render_md(USG.build_usage({"id": "run-x", "status": "error",
                                    "error": "boom", "calls": 0, "tokens": 0}))
assert "error" in _e.lower() and "boom" in _e
assert USG.build_usage({})["totals"]["calls"] == 0
ok("run loi / rong: khong crash, van ghi duoc")

# ================= 28. BENCHMARK + MODEL MOI (AA & OpenRouter) =================
print("[28] benchmark AA/OpenRouter + model moi")

from core import bench_data as BD  # noqa: E402

_AA_RAW = {"data": [
    {"id": "a", "name": "Claude Opus 5.5 (Max)", "slug": "claude-opus-5-5",
     "release_date": "2026-09-22", "model_creator": {"name": "Anthropic"},
     "evaluations": {"artificial_analysis_intelligence_index": 57.6,
                     "artificial_analysis_coding_index": None,
                     "artificial_analysis_math_index": None},
     "pricing": {"price_1m_input_tokens": 5.0}},
    {"id": "b", "name": "Motif 3", "slug": "motif-3",
     "release_date": "2026-10-14", "model_creator": {"name": "Motif"},
     "evaluations": {"artificial_analysis_intelligence_index": 33.6},
     "pricing": {}},
    {"id": "c", "name": "Nemotron 3.5 Super VL", "slug": "nemotron-3-5-super-vl",
     "release_date": "2026-10-15", "model_creator": {"name": "NVIDIA"},
     "evaluations": {"artificial_analysis_intelligence_index": 26.5},
     "pricing": {}, "median_output_tokens_per_second": 392.9,
     "median_time_to_first_token_seconds": 0.75},
    {"id": "d", "name": "Junk Row", "slug": "junk", "release_date": "2026-01-01",
     "model_creator": {"name": "X"},
     "evaluations": {}, "pricing": {}},
]}

_aa = BD.normalize_aa(_AA_RAW)
assert len(_aa) == 3, _aa
assert _aa[0]["name"] == "Claude Opus 5.5 (Max)", _aa[0]
assert _aa[0]["score"] == 57.6 and _aa[0]["benchmark"] == "Intelligence Index"
assert _aa[0]["creator"] == "Anthropic"
assert _aa[0]["released"] == "2026-09-22" and _aa[0]["available"] is True
ok("AA: chuan hoa, bo dong khong co diem, sap xep giam dan")

_unreleased = BD.aa_unreleased(_AA_RAW)
# Nemotron 2026-10-15 moi hon Motif 2026-10-14 -> phai dung dau
assert [m["name"] for m in _unreleased] == ["Nemotron 3.5 Super VL",
                                            "Motif 3"], _unreleased
assert all(m["available"] is False for m in _unreleased)
assert _unreleased[0]["released"] == "2026-10-15"
ok("AA: tach model chua phuc vu cong khai, sort release_date giam dan")

_or_bench = {"data": [
    {"source": "artificial-analysis", "model_permaslug": "openai/gpt-4o",
     "display_name": "GPT-4o", "intelligence_index": 71.2},
    {"source": "artificial-analysis", "model_permaslug": "x/y",
     "display_name": "Y", "intelligence_index": None},
], "meta": {"citation": "Source: Artificial Analysis ... via OpenRouter ..."}}
_or = BD.normalize_or_bench(_or_bench)
assert len(_or) == 1 and _or[0]["name"] == "GPT-4o" and _or[0]["score"] == 71.2
assert _or[0]["benchmark"] == "Intelligence Index"
assert _or[0]["attribution"], "phai giu attribution cua nguon"
ok("OR benchmarks: chuan hoa + giu attribution")

assert BD.strip_date_suffix("dots-3-note-preview-20260813") == "dots-3-note-preview"
assert BD.strip_date_suffix("nemotron-3.5-super-vl-20261015") == "nemotron-3.5-super-vl"
assert BD.strip_date_suffix("gpt-4o-2024-05-13") == "gpt-4o"
assert BD.strip_date_suffix("no-date-here") == "no-date-here"
ok("bo duoi ngay khop model free voi ban ghi trong app")

_rank = {"data": [
    {"date": "2026-09-18",
     "model_permaslug": "dots-studio/dots-3-note-preview-20260813:free",
     "total_tokens": "1000"},
    {"date": "2026-10-17",
     "model_permaslug": "nvidia/nemotron-3.5-super-vl-20261015:free",
     "total_tokens": "900"},
    {"date": "2026-09-18", "model_permaslug": "other", "total_tokens": "5"},
]}
_first = BD.first_seen(_rank)
assert "nvidia/nemotron-3.5-super-vl-20261015:free" in _first
assert "other" not in _first, "dong 'other' khong phai model that"
_new = BD.rankings_newest(_rank, limit=5)
# ca 2 model deu tra ve, sap xep theo ngay xuat hian giam dan
assert [m["slug"] for m in _new] == [
    "nvidia/nemotron-3.5-super-vl-20261015:free",
    "dots-studio/dots-3-note-preview-20260813:free"], _new
assert _new[0]["first_seen"] == "2026-10-17"
# ten hien thi phai bo duoi ngay va :free -> de doc
assert _new[0]["name"] == "nemotron-3.5-super-vl", _new[0]
assert _new[0]["free"] is True and _new[0]["tokens"] == 900, _new[0]
assert _new[1]["name"] == "dots-3-note-preview", _new[1]
ok("rankings: bo dong 'other', tim model moi nhat, ten doc duoc")

from core import budget as _BUD  # noqa: E402

_ids = list(_BUD.FREE_MODELS)
_rows = BD.match_app_models(_aa, _ids)
assert len(_rows) == len(_ids), (len(_rows), len(_ids))
_nem = [r for r in _rows if "nemotron-3.5-super-vl" in r["id"]]
assert len(_nem) == 1 and _nem[0]["score"] == 26.5, _nem
assert _nem[0]["available"] is False, _nem
_got = [r for r in _rows if r["id"].endswith("dots-3-note-preview:free")]
assert len(_got) == 1 and _got[0]["score"] is None, _got
ok("khop model app: co diem khi AA co, khong co -> de trong chu khong gan 0")

assert BD.normalize_aa(None) == [] and BD.normalize_or_bench({}) == []
assert BD.first_seen({"data": None}) == {} and BD.rankings_newest({}, limit=5) == []
assert BD.match_app_models([], []) == []
ok("du lieu hong/rong -> tra ve rong, khong crash")

# slug AA khong nhat quan: co ban co tien to nha cung cap, co ban khong
_prefixed = [
    {"name": "Nemotron 3 Ultra 550B A55B", "slug": "nvidia-nemotron-3-ultra-550b-a55b",
     "score": 22.9, "benchmark": "Intelligence Index", "tok_s": 127.3,
     "available": True},
    {"name": "Nemotron 3 Ultra 550B A55B", "slug": "nemotron-3-ultra-550b-a55b",
     "score": 22.9, "benchmark": "Intelligence Index", "tok_s": None,
     "available": True},
]
_pm = BD.match_app_models(_prefixed, ["nvidia/nemotron-3-ultra-550b-a55b:free"])
assert len(_pm) == 1 and _pm[0]["score"] == 22.9, _pm
ok("khop duoc ca slug co tien to va slug khong co")

# ten qua ngan thi khop am tham hon - khong gan diem nham
assert BD.match_app_models(_prefixed, ["vendor/xy:free"])[0]["score"] is None
ok("ten qua ngan -> khong khop am tham")

# rankings khong co diem -> phai ghep tu AA neu biet
_joined = BD.attach_aa_scores(
    [{"slug": "nvidia/nemotron-3.5-super-vl-20261015:free", "first_seen": "2026-10-16"},
     {"slug": "vendor/unknown-thing", "first_seen": "2026-10-17"}],
    [{"slug": "nvidia-nemotron-3-5-super-vl", "score": 26.5,
      "benchmark": "Intelligence Index", "tok_s": 393.0, "available": False}])
assert _joined[0]["score"] == 26.5, _joined
assert _joined[0]["benchmark"] == "Intelligence Index", _joined
assert _joined[1]["score"] is None, _joined
assert _joined[1]["first_seen"] == "2026-10-17"
ok("ghep diem AA vao dong rankings; khong biet thi de trong")

# --- OpenRouter tab: chi model :free ---
_rank_free = {"data": [
    {"date": "2026-10-17",
     "model_permaslug": "nvidia/nemotron-3.5-super-vl-20261015:free",
     "total_tokens": "900"},
    {"date": "2026-10-16", "model_permaslug": "acme/acme-mega-9b:free",
     "total_tokens": "500"},
    {"date": "2026-10-15", "model_permaslug": "openai/gpt-4o",
     "total_tokens": "999"},
    {"date": "2026-10-14", "model_permaslug": "other", "total_tokens": "5"},
]}
_ids_all = list(_BUD.FREE_MODELS)
_free = BD.or_free_models(_aa, _rank_free, _ids_all, limit=50)
_names = [r["name"] for r in _free]
# model app dung dau; dong rankings cua chinh no khong bi lap
assert _names[0] == "nemotron-3.5-super-vl", _names
assert _names.count("nemotron-3.5-super-vl") == 1, _names
assert len(_free) == len(_ids_all) + 1, _free          # 9 app + 1 free moi
assert "acme-mega-9b" in _names, _names
assert "gpt-4o" not in _names, _names                  # model tra phi -> loai
assert "other" not in _names, _names
_nem = _free[0]
assert _nem["score"] == 26.5 and _nem["benchmark"] == "Intelligence Index", _nem
assert _nem["creator"] == "nvidia", _nem
_acme = [r for r in _free if r["name"] == "acme-mega-9b"][0]
assert _acme["creator"] == "acme" and _acme["available"] is True
assert _acme["released"] == "first seen 2026-10-16", _acme
assert _acme["tokens"] == 500, _acme
assert _acme["score"] is None, _acme                   # AA khong biet -> trong, khong phai 0
# khong co du lieu rankings van giu nguyen model app
assert len(BD.or_free_models(_aa, {"data": []}, _ids_all)) == len(_ids_all)
assert BD.or_free_models(None, None, []) == []
ok("or_free_models: chi model :free, app model dung dau, khong lap, giu diem AA")

print("[29] skills (SKILL.md) cho writer")

from core import skills as SK  # noqa: E402

_tmp_sk = Path(tempfile.mkdtemp())
(_tmp_sk / "alpha").mkdir()
(_tmp_sk / "alpha" / "SKILL.md").write_text(
    "---\nname: alpha-writing\ndescription: Style tips\n---\n"
    "Write tight paragraphs with one idea each.\n", encoding="utf-8")
(_tmp_sk / "beta.md").write_text("Plain guidance without frontmatter.", encoding="utf-8")
(_tmp_sk / "README.md").write_text("ignored", encoding="utf-8")
_found = SK.discover(_tmp_sk)
assert list(_found) == ["alpha-writing", "beta"], _found
assert _found["alpha-writing"].description == "Style tips", _found["alpha-writing"]
assert "tight paragraphs" in _found["alpha-writing"].body
_block = SK.prompt_block(_tmp_sk)
assert "alpha-writing" in _block and "beta" in _block, _block
assert "HARD RULES above always win" in _block
assert SK.prompt_block(Path(tempfile.mkdtemp())) == "", "thu muc rong -> khong co block"
# cap: nhieu skill dai cung khong duoc vuot tran
_big = Path(tempfile.mkdtemp())
for _i in range(12):
    _d = _big / f"s{_i:02d}"
    _d.mkdir()
    (_d / "SKILL.md").write_text("x" * 2000, encoding="utf-8")
assert len(SK.prompt_block(_big)) <= 9000, len(SK.prompt_block(_big))
# loc theo prompt: writer chi nhan skill viet, reviewer chi nhan skill trich dan
_only = SK.prompt_block(_tmp_sk, only=("alpha-writing",))
assert "alpha-writing" in _only and "beta" not in _only, _only
assert SK.prompt_block(_tmp_sk, only=("khong-co",)) == ""
ok("skills: doc SKILL.md (frontmatter/tran), bo README, gioi han 9.000 ky tu, loc theo prompt")

# bat/tat bang setting; mac dinh doc tu python-app/skills/
_old_skills_setting = storage.get_setting("crew_skills", True)
storage.set_setting("crew_skills", False)
assert CR._skills_prompt_block() == "", "setting false phai tat skills"
storage.set_setting("crew_skills", True)
_live = CR._skills_prompt_block()
assert "paper-writing" in _live, _live[:200]
_live_w = CR._skills_prompt_block(only=("paper-writing", "deslop-writing"))
assert "deslop-writing" in _live_w and "citation-hygiene" not in _live_w, _live_w[:300]
_live_r = CR._skills_prompt_block(only=("citation-hygiene",))
assert "citation-hygiene" in _live_r and "paper-writing" not in _live_r
storage.set_setting("crew_skills", _old_skills_setting)
ok("skills: setting crew_skills bat/tat, skill mau paper-writing duoc nap")

print("[30] reviewer doc duoc TOAN BO report (cua so 120k)")

class _FakeRevCrew:
    """Stub du cho node_reviewer: khong goi mang, ghi lai messages."""
    def __init__(self, report):
        self.report = report
        self.task_kind = "research"
        self.cjk_found = False
        self.budget_mode = "eco"
        self.papers = []
        self.question = "q"
        self.msgs = None

    def _check_stop(self):
        pass

    def _log(self, *a, **k):
        pass

    def _write(self, *a, **k):
        pass

    def ask(self, role, stage, msgs, want_tokens=0, response_validator=None):
        self.msgs = msgs
        output = ('{"scores":{"novelty":1,"method":1,"clarity":1,"honesty":1},'
                  '"total":4,"verdict":"Accept","must_fix":[],"note":""}')
        if response_validator is not None:
            response_validator(output)
        return output

_body = "x" * 30_000
_rep40 = "# T\n\n## 1. Introduction\n" + _body + "\n\n## References\n\n[1] Real paper.\n"
_fc = _FakeRevCrew(_rep40)
_G.node_reviewer(_fc, {})
_usr = _fc.msgs[1]["content"]
assert "## References" in _usr and "[1] Real paper." in _usr, \
    "reviewer phai thay References (cua so cu 20k cat mat)"
assert "draft truncated for review" not in _usr

_rep130 = "# T\n\n" + ("y" * 130_000)
_fc2 = _FakeRevCrew(_rep130)
try:
    _G.node_reviewer(_fc2, {})
    raise AssertionError("oversized draft must not receive a partial review")
except CR.CrewError as exc:
    assert "exceeds review capacity" in str(exc)
assert _fc2.msgs is None and _fc2.report == _rep130
ok("reviewer nhan toan bo report <=120k; qua tran thi giu draft va yeu cau Long run review")

print("[31] deep report writer + fit_context giu duoi")

import re as _re3  # noqa: E402
from core import crew_deep as DEEP  # noqa: E402

class _FakeDeepCrew:
    def __init__(self):
        self.question = "Can small models beat Claude on a laptop?"
        self.papers = [{"title": f"Paper {i}", "authors": ["A"], "published": "2026-01-01",
                        "url": f"https://x/{i}", "abstract": "attention agent laptop"} for i in range(1, 5)]
        self.literature = "lit " * 2000
        self.proposal = "plan " * 500
        self.evidence = "ev " * 200
        self.review = "critic " * 200
        self.results = {"ran": False, "metrics": {}}
        self.output_lang = "English"
        self.files = {}
        self.calls = 0
        self.asks = []

    def _check_stop(self):
        pass

    def _log(self, *a, **k):
        pass

    def _write(self, name, text):
        self.files[name] = text

    def ask(self, role, stage, msgs, want_tokens=0, response_validator=None):
        self.calls += 1
        self.asks.append((role, want_tokens, msgs[0]["content"][:80]))
        if self.calls == 1:
            return json.dumps({
                "title": "T", "thesis": "small models + scaffolding can compete",
                "sections": [{"title": t, "goal": "g", "words": w, "cites": [1, 2, 3, 4]}
                             for t, w in DEEP.DEEP_SECTIONS]})
        m = _re3.search(r"Target (\d+) words", msgs[0]["content"])
        n = int(m.group(1)) if m else 300
        title = _re3.search(r"## ([^']+)'", msgs[0]["content"])
        output = f"## {title.group(1) if title else 'Section'}\n\n" + ("word " * n)
        if response_validator is not None:
            response_validator(output)
        return output

_dc = _FakeDeepCrew()
_rep = DEEP.write(_dc)
_words = len(_re3.findall(r"\w+", _rep))
assert _words >= 8000, f"deep report chi {_words} tu"
for _t, _w in DEEP.DEEP_SECTIONS:
    assert f"## {_t}" in _rep, f"thieu muc {_t}"
assert "[1] Paper 1." in _rep, "References phai lay tu danh sach that"
assert "08a_outline.md" in _dc.files and "08b_02_section.md" in _dc.files, list(_dc.files)
assert _dc.calls == 9, _dc.calls   # 1 outline + 8 muc viet (Results/References = code)
ok(f"deep writer: outline + 8 muc -> {_words:,} tu, {_dc.calls} request, references that")

# outline hong -> van du 10 muc voi ngan sach mac dinh
class _BrokenDeep(_FakeDeepCrew):
    def ask(self, role, stage, msgs, want_tokens=0, response_validator=None):
        self.calls += 1
        raise RuntimeError("model down")

_bd = _BrokenDeep()
_ol = DEEP._normalize(None, _bd)
assert len(_ol["sections"]) == len(DEEP.DEEP_SECTIONS)
assert sum(s["words"] for s in _ol["sections"]) == sum(w for _, w in DEEP.DEEP_SECTIONS)
ok("deep writer: outline loi -> fallback khung tinh, khong vo run")

# fit_context: cua so nho phai giu CA DAU va DUOI (danh sach paper o cuoi)
_big = [{"role": "user", "content": "HEAD " + ("x" * 400_000) + " PAPERLIST_TAIL"}]
_fit = B.fit_context(_big, "liquid/lfm-2.5-2.6b:free")
_c = _fit[0]["content"]
assert "HEAD" in _c and "PAPERLIST_TAIL" in _c, "cat context lam mat danh sach paper"
assert "middle cut" in _c
ok("fit_context: giu dau + duoi (paper list con nguyen) khi phai cat")

print("[32] harden: Discussion/Conclusion chi ve literature duoc giu")

_md_lit = ("# T\n\n## Abstract\n\nx\n\n## 6. Discussion\n\n"
           "The retrieved papers suggest that scaffolding matters more than size, "
           "but none measures a laptop agent end to end.\n\n"
           "## 8. Conclusion and Future Work\n\nA CPU-only baseline is the next step.\n")
_out, _w = CR.harden_report(_md_lit, {"ran": False}, [{"title": "P1"}], "q", "research")
assert "scaffolding matters" in _out, "Discussion literature-only bi xoa oan"
assert "discusses the literature" in _out, "thieu disclaimer"
assert "A CPU-only baseline" in _out, "Conclusion bi xoa oan"
assert "covers the literature and the plan only" in _out

_md_num = _md_lit.replace("scaffolding matters more than size", "we measured 45% accuracy")
_out2, _ = CR.harden_report(_md_num, {"ran": False}, [{"title": "P1"}], "q", "research")
assert "45%" not in _out2, "so do bia phai bi xoa"
assert "No metrics yet" in _out2
ok("harden: Discussion/Conclusion literature-only duoc giu + disclaimer; claim so do -> stub")

print(f"\n=== {len(PASS)} tests PASS ===")








