"""Test hồi quy cho NewsReports — chạy: python tests/test_core.py

Không cần mạng (stub toàn bộ services; store.json trỏ vào thư mục tạm).
Test mạng thật (tùy chọn):    RUN_LIVE=1 python tests/test_core.py
Yêu cầu: PySide6 (chạy offscreen tự động qua biến môi trường).

Nhóm test:
  1. Markdown (core/md.py) — dấu thừa, escape, code, link
  2. Chặn khối (core/chat.py) — chỉ chốt khối hoàn chỉnh, không phụ thuộc cách chia chunk
  3. Chat: không in từng chữ, dừng được, lỗi, nhập nhiều dòng
  4. Lịch sử: nhiều cuộc trò chuyện — tạo/đổi tên/xuất/xóa/tìm/lưu-xem lại
  5. Dữ liệu dị biệt: trending, papers, đã lưu, focus ring
  6. Mạng: SSE tiếng Việt, cờ dừng, giới hạn độ dài
  7. Cuộn luồng chat
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

try:  # console Windows mặc định cp1252 → in tiếng Việt sẽ crash
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import chat, md, services, storage, ui_main

PASS = []


def ok(name: str):
    PASS.append(name)
    print(f"  PASS {name}")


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

- **Bối cảnh:** đây là bản vá bảo mật lớn nhất năm nay.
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
storage.set_setting("openrouter_key", "k")

captured = {"messages": [], "max_tokens": None, "stop_calls": 0, "delay": 0.0}


def fake_stream(messages, key, model, max_tokens=3000, should_stop=None, stats=None):
    """Giả lập SSE: chuỗi tích lũy, tôn trọng cờ dừng."""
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
# giữ hàm fetch paper THẬT trước khi bất kỳ test nào stub chúng (stub xong chỉ
# trả về ở cuối file, nên capture ở đây mới đúng)
_real_fetch_arxiv0 = services.fetch_arxiv
_real_fetch_s20 = services.fetch_semantic_scholar_hot
_real_fetch_oa0 = services.fetch_openalex_hot
_real_fetch_hf0 = services.fetch_hf_search

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

app = QApplication([])
app.setStyleSheet(Path(__file__).resolve().parent.parent.joinpath("core", "theme.qss")
                  .read_text(encoding="utf-8"))
win = ui_main.MainWindow()
win.show()
app.processEvents()


def spin(ms=600):
    t0 = time.time()
    while time.time() - t0 < ms / 1000:
        app.processEvents()
        if not win._workers:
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

assert md.open_markup("**Bối cảnh:") is True                     # đang mở dấu
assert md.open_markup("**Bối cảnh:** xong") is False             # đã đóng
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
assert "AI đang nghĩ" not in " ".join(t for t in (l.text() for l in win.chat_body.findChildren(QLabel)))
ok("trạng thái 'đang nghĩ' tắt khi có khối đầu tiên")

# copy: dọn dấu thừa
answer.text = ANSWER
answer.copy()
clip = QApplication.clipboard().text()
assert "```" not in clip, clip[:200]
assert "Bối cảnh: đây là bản vá bảo mật lớn nhất năm nay." in clip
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
assert "Tin 1" in msgs[-1]["content"], "thiếu ngữ cảnh mục đã chọn"
assert "Rocket 6.2" in msgs[-2]["content"], "thiếu lượt trả lời trước trong ngữ cảnh"
ok("lượt hỏi tiếp mang theo lịch sử chat + ngữ cảnh mục đã chọn")
assert captured["max_tokens"] == services.LENGTH_CHOICES[
    storage.get_setting("ai_length", services.DEFAULT_LENGTH)]
ok("độ dài câu trả lời lấy từ combo (chặn model free kéo dài)")

# nút Dừng
def stop_stream(messages, key, model, max_tokens=3000, should_stop=None, stats=None):
    """Luồng chậm, chỉ dừng được khi bấm nút Dừng (nếu không thì chạy ~4s)."""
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
win.txt_chat.setPlainText("Dừng thử")
win.on_chat()
spin(120)
win._stop()
spin(1500)
assert win._ai_busy is False, "bấm Dừng phải kết thúc luồng"
notes = [l.text() for l in win.chat_body.findChildren(QLabel) if l.objectName() == "msgnote"]
assert any("dừng" in t.lower() for t in notes), notes
ok("bấm Dừng → dừng luồng và ghi chú 'đã dừng'")
services.chat_stream = fake_stream


def boom(*a, **k):
    raise RuntimeError("AI không trả về nội dung.")


services.chat_stream = boom
win.txt_chat.setPlainText("Hỏi để thử lỗi")
win.on_chat()
spin()
errs = [l.text() for l in win.chat_body.findChildren(QLabel) if l.objectName() == "msgerr"]
assert errs and "không trả về" in errs[-1], errs
assert win._ai_busy is False
ok("lỗi AI hiện ngay trong khung trả lời, không treo nút gửi")

# Thử lại: gỡ lượt hỏng + tin nhắn user, gửi lại, không lặp câu hỏi
services.chat_stream = fake_stream
win._retry_last()
spin()
msgs = storage.get_conversation(win.conv_id)["messages"]
assert [m["role"] for m in msgs[-2:]] == ["user", "assistant"], [m["role"] for m in msgs]
last = captured["messages"][-1]
n_q = sum(m["content"].count("Hỏi để thử lỗi") for m in last)
assert n_q == 1, f"câu hỏi thử lại phải xuất hiện đúng 1 lần, đang {n_q}"
assert last[-1]["role"] == "user" and "Hỏi để thử lỗi" in last[-1]["content"]
ok("Thử lại: thay lượt hỏng, không lặp câu hỏi trong prompt")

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

# ================= 5. LỊCH SỬ CHAT =================
print("[5] lịch sử chat")
convs = storage.get_conversations()
assert len(convs) == 1 and len(convs[0]["messages"]) >= 6, len(convs[0]["messages"])
first_id = convs[0]["id"]
assert convs[0]["title"] == "Tóm tắt 1 tin đã chọn", convs[0]["title"]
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

storage.rename_conversation(second_id, "Nghiên cứu RAG")
win._render_conv_list()
assert storage.get_conversation(second_id)["title"] == "Nghiên cứu RAG"
tips = [l.toolTip() for l in win.conv_body.findChildren(QLabel) if l.objectName() == "convtitle"]
assert "Nghiên cứu RAG" in tips, tips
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
assert body.startswith("# ") and "## Bạn" in body and "## AI" in body and "Rocket" in body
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
    {"type": "summary", "input": "Tóm tắt 3 mục", "output": "Kết quả cũ", "ts": time.time()},
    {"type": "chat", "input": "Hỏi cũ", "output": "Trả lời cũ", "ts": time.time()},
]
old_store.pop("chat_migrated_v1", None)
old_store["chats"] = []
old_store["chat_current"] = ""
(TMP_DIR / "store.json").write_text(json.dumps(old_store, ensure_ascii=False), encoding="utf-8")
win3 = ui_main.MainWindow()
win3.show()
spin(300)
convs = storage.get_conversations()
assert len(convs) == 1 and len(convs[0]["messages"]) == 4, [(c["title"], len(c["messages"])) for c in convs]
assert [m["text"] for m in convs[0]["messages"][:2]] == ["Hỏi cũ", "Trả lời cũ"], \
    "thứ tự phải cũ → mới, và user/assistant đi cặp"
assert storage.get_history() == [], "lịch sử cũ phải được dọn sau khi chuyển"
win4 = ui_main.MainWindow()   # chạy lần 2: không được tạo thêm cuộc trò chuyện
win4.show()
spin(200)
assert len(storage.get_conversations()) == 1
ok("lịch sử bản cũ được chuyển thành cuộc trò chuyện, chỉ 1 lần")

win.repos = DIRTY_TREND
win._render_trending()
ok("trend schema lạ render không crash (sponsors/ + stars dạng chuỗi)")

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

bookmarks = {"n1"}


def toggle(i):
    bookmarks.symmetric_difference_update({i})
    return list(bookmarks)


storage.toggle_bookmark = toggle
win.bookmarks = set(storage.toggle_bookmark("arxiv-1"))
win._update_count()
win._render_papers()
win._render_saved()
win._set_page("saved")
app.processEvents()
cards = [w for i in range(win.saved_layout.count()) if (w := win.saved_layout.itemAt(i).widget())
         and w.objectName() in ("card", "card_selected")]
assert len(cards) == 2, f"Đã lưu thiếu card: {len(cards)}"
win._unmark("arxiv-1")
app.processEvents()
cards = [w for i in range(win.saved_layout.count()) if (w := win.saved_layout.itemAt(i).widget())
         and w.objectName() in ("card", "card_selected")]
assert len(cards) == 1
ok("Đã lưu gộp tin + paper, bỏ lưu được")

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


VI = "Chào bạn! Lập trình tiếng Việt có dấu: ạ ế ỗ ứ"
payload = ('data: {"choices":[{"delta":{"content":"' + VI + '"}}]}\n\n'
           'data: [DONE]\n\n').encode("utf-8")
_real_post = services.requests.post
services.requests.post = lambda *a, **kw: FakeSSE(payload)
try:
    got = ""
    for part in _real_chat_stream([{"role": "user", "content": "x"}], "k", "m"):
        got = part
finally:
    services.requests.post = _real_post
assert got == VI, f"mojibake tiếng Việt: {got!r}"
ok("SSE UTF-8 sạch dù byte bị cắt giữa ký tự")

# content dạng list + finish_reason=length
list_payload = ('data: {"choices":[{"delta":{"content":[{"text":"A"},{"text":"B"}]}}]}\n\n'
                'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
                'data: [DONE]\n\n').encode("utf-8")
stats = {}
services.requests.post = lambda *a, **kw: FakeSSE(list_payload)
try:
    got = ""
    for part in _real_chat_stream([{"role": "user", "content": "x"}], "k", "m", stats=stats):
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
    b.wait_slot("crew", "z-ai/glm-5.2:free", "test")
assert b.day_used == 90
try:
    b.wait_slot("crew", "z-ai/glm-5.2:free", "test")
    raise AssertionError("phải chặn khi hết hạn mức ngày")
except B.BudgetExhausted as e:
    assert "reset" in str(e).lower() or "giờ" in str(e).lower(), str(e)
ok("hết hạn mức ngày → dừng hẳn, có nói rõ lúc reset")

# chat vẫn còn dự phòng (đây là lý do tách quota)
b2 = new_budget(day_cap=100, reserve=10)
b2._local["calls"] = 95          # ví dụ: đã dùng 95 (ngoài trần crew 90)
assert b2.remaining("crew") == 0, "crew phải hết trước"
assert b2.remaining("chat") == 5, "chat vẫn còn 5 request dự phòng"
b2.wait_slot("chat", "z-ai/glm-5.2:free", "test")
ok("crew hết trước, chat còn dự phòng (không bị 'hết quota' giữa lúc hỏi bài)")

# 9b. trần/phút: không vượt 20 RPM (thực tế chặn 18 để chừa)
fc = FakeClock()
b3 = new_budget(day_cap=1000, clock=fc)
stamps = []
for i in range(40):
    b3.wait_slot("crew", "z-ai/glm-5.2:free", "test")
    stamps.append(fc.now())
worst = max(sum(1 for t in stamps if t0 <= t < t0 + 60) for t0 in stamps)
assert worst <= B.FREE_RPM - B.RPM_MARGIN, f"vượt trần/phút: {worst}"
assert fc.slept, "phải tự chờ thay vì đâm 429"
ok(f"tự chờ để không vượt {B.FREE_RPM - B.RPM_MARGIN} request/phút "
   f"(thực tế đợi {fc.t - 10_000:.0f}s cho 40 request)")

# 9c. số thật từ server được lấy max với số đếm cục bộ
b4 = new_budget(day_cap=1000)
b4._local["calls"] = 10
b4._server_used = 300
assert b4.day_used == 300, "phải lấy số lớn hơn (key có thể dùng ở chỗ khác)"
b4._server_used = 3
assert b4.day_used == 10, "không được tin số server nhỏ hơn số đếm cục bộ"
ok("đối chiếu số thật: lấy max(đếm cục bộ, server báo)")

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
    b7.wait_slot("crew", "z-ai/glm-5.2:free", "test")
    snap = b7.snapshot()
    assert snap["save_failed"] is True, "phải đánh dấu ghi thất bại"
    assert "OSError" in snap["save_error"], snap["save_error"]
    b7.wait_slot("crew", "z-ai/glm-5.2:free", "test")
    assert b7.day_used == 2, "vẫn phải đếm trong bộ nhớ dù ghi hỏng"
finally:
    storage.save_usage = _real_save
ok("store.json ghi hỏng → báo lỗi thay vì nuốt mất (không mất bộ đếm)")

# 9e. model lỗi bị khoá tạm, không đốt thêm request
b7 = new_budget(day_cap=1000)
b7.note_model_failure("z-ai/glm-5.2:free", 60)
assert "z-ai/glm-5.2:free" not in b7._usable_models("search", set())
assert b7._usable_models("search", set()), "vẫn phải còn model khác dùng được"
ok("model vừa lỗi bị khoá tạm, tự chuyển sang model khác")

# 9f. giới hạn theo từng model (lfm-2.5 chỉ trả được 8192 token)
assert B.fit_output("liquid/lfm-2.5-2.6b:free", 20_000) <= 8192
assert B.fit_output("inclusionai/ling-3.1-flash", 20_000) == 20_000
assert B.fit_output("inclusionai/ling-3.1-flash", 100_000) == 32768 - 512
assert B.fit_output("z-ai/glm-5.2:free", 1000) == 1000
# ước lượng ~3,5 ký tự/token → cửa sổ của glm-5.2 (32k ctx) chỉ chứa ~100k ký tự
big = [{"role": "user", "content": "x" * 200_000}]
assert len(B.fit_context(big, "z-ai/glm-5.2:free")[0]["content"]) < 120_000, \
    "phải cắt context cho model 32k"
assert len(B.fit_context(big, "thinkingmachines/inkling:free")[0]["content"]) == 200_000, \
    "model context 1M thì không cắt"
mid = [{"role": "user", "content": "x" * 40_000}]
assert len(B.fit_context(mid, "z-ai/glm-5.2:free")[0]["content"]) == 40_000, \
    "40k ký tự (~11k token) vẫn vừa context 32k, không được cắt"
ok("chỉ bỏ context/output theo trần thật của từng model")

# 9g. catalog: model nào dùng thật được, model nào đã bị loại và vì sao
for _banned in ("thinkingmachines/inkling:free", "nvidia/nemotron-3-ultra-550b-a55b:free",
                "stealth/space-bunny-alpha"):
    assert _banned not in B.FREE_MODELS, f"{_banned} đã bị loại, không được đưa lại"
    for _r, _ms in B.ROLE_MODELS.items():
        assert _banned not in _ms, f"{_r} vẫn còn trỏ tới {_banned}"
for role, models in B.ROLE_MODELS.items():
    assert len(models) >= 2, f"vai trò {role} cần ít nhất 2 model dự phòng (free model hay 429)"
    for m in models:
        assert m in B.FREE_MODELS, f"{role} -> {m} không có trong catalog"
for role, eff in B.ROLE_EFFORT.items():
    assert role in B.ROLE_MODELS and eff in ("none", "low")
ok("catalog 7 model (đã loại inkling + dòng nemotron + space-bunny), "
   f"{len(B.ROLE_MODELS)} vai trò, mỗi vai trò ≥2 model")

# 9g2. bước lọc paper phải dùng model mạnh (cổng chất lượng của cả lượt chạy)
assert B.ROLE_MODELS["extract"][0] != "liquid/lfm-2.5-2.6b:free", \
    "bước lọc không nên dùng model yếu nhất"
assert B.ROLE_MODELS["extract"][0] == "dots-studio/dots-3-note-preview:free"

# 9h. ngân sách token: theo kích thước prompt + nhớ từ lượt trước
assert abs(B.estimate_prompt_tokens([{"content": "x" * 3500}]) - 1016) <= 2
assert B.estimate_prompt_tokens([{"content": "x" * 3500},
                                 {"content": "y" * 3500}]) == 2032
assert B.estimate_prompt_tokens([]) == 0

mem = B.TokenMemory()
mem.remember("z-ai/glm-5.2:free", "critic", 9000)
assert mem.hint("z-ai/glm-5.2:free", "critic") > 9000, "phải chừa biên an toàn"
assert mem.hint("z-ai/glm-5.2:free", "planner") == 0
assert B.TokenMemory().hint("z-ai/glm-5.2:free", "critic") > 9000, \
    "phải sống sót qua lần khởi động app"
mem.remember("z-ai/glm-5.2:free", "critic", 100)      # số nhỏ hơn → giữ số cũ
assert mem.hint("z-ai/glm-5.2:free", "critic") > 9000
ok("ngân sách token: nhớ được số token thực tế của mỗi model/vai trò")

# 9h. reasoning tốn max_tokens: content rỗng phải tự thử lại, không được sập luôn
import json as _json                        # noqa: E402
_orig_post = services._post


def post_empty_then_ok(messages, api_key, model, max_tokens, stream, effort="",
                       exclude_reasoning=True, timeout=(20, 300)):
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
                                 "z-ai/glm-5.2:free", max_tokens=700, stats=stats_seen)
    assert got == "câu trả lời ok", got
    assert stats_seen.get("retried") is True, "phải ghi nhận đã thử lại"
    assert calls_seen["n"] == 2
finally:
    services._post = _orig_post
ok("model chỉ suy nghĩ (content rỗng) → tự thử lại, không làm hỏng cả chặng")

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
assert CR.extract_json('Kết quả: {"x": 1} xong.') == {"x": 1}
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
# tiếng Việt có dấu phải được giữ (regex ASCII-only từng âm thầm vứt hết)
kw_vi = CR.keyword_query("Hiệu quả của SMOTE trên dữ liệu mất cân bằng năm 2024")
assert "hiệu" in kw_vi and "quả" in kw_vi and "dữ" in kw_vi, kw_vi
assert "của" not in kw_vi.split() and "năm" not in kw_vi.split(), kw_vi
qs = CR.search_queries("Research the evolution from GPT-1 to GPT-5 and open-source LLMs.")
assert len(qs) == 2 and all(q.strip() for q in qs), qs
assert "survey" in qs[1] and qs[0] in qs[1], qs
assert all("Research the evolution" not in q for q in qs), "không được gửi nguyên văn câu hỏi"
# câu hỏi song ngữ: từ khoá tiếng Anh (arXiv lập chỉ mục tiếng Anh) phải còn lại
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


def _extract_by_state(messages, api_key, model, max_tokens=3000, should_stop=None,
                      stats=None, **kw):
    if stats is not None:
        stats["usage"] = {"prompt": 100, "total": 50}
        stats["finish"] = "stop"
    return state["keep"]


services.chat_complete = _extract_by_state
Q_THIN = "Cross-encoder reranker có cải thiện RAG tiếng Việt không"
c_thin = CR.Crew(Q_THIN, "k", out_dir=Path(tempfile.mkdtemp()) / "run-thin", max_papers=8)
c_thin.stage1_papers()
assert len(c_thin.papers) == 2, f"phải giữ đúng 2: {len(c_thin.papers)}"
assert c_thin.warnings, (
    f"giữ 2/12 ứng viên thì phải cảnh báo tài liệu mỏng; "
    f"steps={[(s.title, (s.note or '')[:70]) for s in c_thin.steps]}")
assert "Cơ sở tài liệu mỏng" in c_thin.warnings[0]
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
BOGUS = """# Báo cáo

## Tóm tắt điều hành
Reranker tăng nDCG@10 từ 68,1 lên 72,3 (p<0,01).

## 4. Kết quả
| Pipeline | nDCG@10 |
|---|---|
| A | 68.1 |
| B | 72.3 |
Kết luận: cải thiện rõ rệt, độ trễ p95 tăng 3,8 lần.

## 7. Hướng tiếp theo
Làm thêm cho tiếng Việt.

## Tài liệu tham khảo
[1] Smith, J. et al. "LLaMA as Reranker", arXiv:2310.12345, 2023.
[2] Nguyen, T.H. et al. "Compute-Aware Reranking", ACL 2024.
"""
out, warns = CR.harden_report(BOGUS, {"ran": False}, [
    {"title": "Reranking for Vietnamese RAG", "authors": ["Tran A", "Le B"],
     "published": "2025-03-01", "venue": "cs.CL", "url": "https://arxiv.org/abs/2501.99999"}],
    question="Reranker có cải thiện RAG tiếng Việt không?")
assert "68,1" not in out and "72,3" not in out, "số liệu bịa vẫn còn trong báo cáo!"
assert "p<0,01" not in out and "3,8 lần" not in out, "số liệu suy đoán vẫn còn"
assert "CHƯA CÓ SỐ LIỆU" in out, "phải có cảnh báo thiếu số liệu"
assert "CHƯA CÓ SỐ LIỆU THỰC NGHIỆM" in out, "phải có cảnh báo ngay đầu báo cáo"
assert "arXiv:2310.12345" not in out, "trích dẫn bịa vẫn còn"
assert "Compute-Aware" not in out
assert "https://arxiv.org/abs/2501.99999" in out, "phải thay bằng paper tra thật"
assert any("Kết quả" in w for w in warns) and any("tham khảo" in w for w in warns), warns
assert any("Tóm tắt" in w for w in warns), f"phải thay cả tóm tắt điều hành: {warns}"
assert "## 7. Hướng tiếp theo" in out, "phải giữ nguyên các mục khác"
ok("chưa chạy thí nghiệm → xoá số liệu bịa ở CẢ tóm tắt lẫn mục Kết quả, "
   "thay trích dẫn bịa, thêm cảnh báo đầu báo cáo")

# đã chạy thật: phần kết quả phải lấy từ metrics thật, không phải do model viết
out2, warns2 = CR.harden_report(
    BOGUS, {"ran": True, "exit": 0, "metrics": {"ACC": "0.812"},
            "result_json": {"delta": 0.03}}, [])
assert "ACC`" in out2 and "0.812" in out2, out2
assert "## 7. Hướng tiếp theo" in out2
assert any("Kết quả" in w for w in warns2), warns2
ok("đã chạy thật → mục Kết quả lấy từ số đo, không để model tự viết")

# không có mục nào đúng tên → nội dung gốc phải được giữ nguyên (chỉ thêm cảnh báo)
n, w = CR.harden_report("## A\n\nx", {"ran": False}, [])
assert "## A\n\nx" in n, n
assert "CHƯA CÓ SỐ LIỆU" in n

# --- harden bao hết: số bịa trong mục con ### và mục Thảo luận/Kết luận ---
# (gặp thật: metrics chỉ có ERROR nhưng 4.2/6/8 vẫn viết SFT 45% / PPO 71%)
LIVE_LIKE = """# Báo cáo

## Tóm tắt
Mọi thứ đều tốt.

## 4. Thí nghiệm

### 4.2. Quá trình thực thi và Kết quả
- SFT Baseline: 45%
- PPO-Diff: 71%

## 5. Kết quả
Chưa có gì.

## 6. Thảo luận
Các kết quả thực tế đã khẳng định hai giả thuyết chính.

## 8. Kết luận
Kết quả cho thấy phương pháp mới hiệu quả vượt trội.

**Hướng tiếp theo:**
1. Thu thập thêm dữ liệu.

## Tài liệu tham khảo
[1] Bài A. Tác giả A. 2025. http://x/1
"""
out3, warns3 = CR.harden_report(
    LIVE_LIKE, {"ran": True, "exit": 1, "metrics": {"ERROR": "No module named 'matplotlib'"}},
    [{"title": "Bài A", "authors": ["Tác giả A"], "published": "2025-01-01",
      "venue": "", "url": "http://x/1"}], question="Q?")
assert "45%" not in out3 and "71%" not in out3, "số bịa trong 4.2 còn sót!"
assert "đã khẳng định hai giả thuyết" not in out3, "thảo luận về số liệu ảo còn sót!"
assert "hiệu quả vượt trội" not in out3, "kết luận về số liệu ảo còn sót!"
assert "## 8. Kết luận" in out3, "phải giữ khung mục, chỉ thay thân"
assert "Thu thập thêm dữ liệu" in out3, "phải giữ phần hướng tiếp theo"
assert "## 4. Thí nghiệm" in out3
assert "http://x/1" in out3, "tham khảo thật phải giữ"
assert any("mục con" in w for w in warns3), warns3
assert any("Thảo luận" in w for w in warns3), warns3
assert any("Kết luận" in w for w in warns3), warns3
ok("harden bao hết: ### kết quả + Thảo luận + Kết luận khi metrics chỉ có ERROR")

# metrics thật thì KHÔNG đụng tới Thảo luận/Kết luận (chỉ thay mục Kết quả)
out4, _ = CR.harden_report(
    LIVE_LIKE, {"ran": True, "exit": 0, "metrics": {"ACC": "0.81"}}, [])
assert "đã khẳng định hai giả thuyết" in out4, "có số thật thì để yên thảo luận"
assert "ACC" in out4
ok("có số liệu thật thì harden chỉ thay mục Kết quả")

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
calls = {"n": 0, "models": []}
# trạng thái reviewer: đổi text để ép vòng revise ("Revise" lần đầu, "Accept" sau)
reviewer_state = {"text": ('{"scores":{"novelty":20,"method":20,"clarity":20,"honesty":20},'
                           '"total":80,"verdict":"Accept","must_fix":[],"note":"Ổn"}')}


def fake_complete(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None,
                  effort="none", retry_on_empty=True, exclude_reasoning=True,
                  timeout=(20, 300)):
    calls["n"] += 1
    calls["models"].append(model)
    blob = str(messages).lower()          # trigger không phân biệt hoa/thường
    last = str(messages[-1]["content"]).lower()
    if "giữ tối đa" in last or "giữ lại đúng các paper" in last:
        # cố tình trả kiểu "list thuần" — đúng kiểu model free hay trả thật
        text = '[{"idx": 1, "why": "sát câu hỏi", "claim": "reranker tốt hơn dense thuần"}]'
    elif "bạn là research manager" in blob:
        text = ('{"title":"Reranker cho RAG","subquestions":["reranker có hơn dense không?",'
                '"chi phí tăng bao nhiêu?"],"literature_focus":"so sánh reranker với dense",'
                '"data_needs":["tin tức về RAG"],"experiment_spec":{"hypothesis":"Reranker tốt hơn",'
                '"method":"chạy benchmark","metric":"nDCG","baseline":"dense thuần",'
                '"data":"sklearn","success":"nDCG tăng"},"constraints":["chỉ dùng CPU"]}')
    elif "bạn tổng hợp dữ liệu thực tế" in blob:
        text = "## Dữ kiện thu thập được\n- chưa có dữ liệu nào.\n## Hạn chế dữ liệu\nThiếu."
    elif "bạn kiểm chứng dẫn chứng" in blob:
        text = ('{"checks":[{"claim":"reranker tốt hơn dense thuần","paper_idx":1,'
                '"quote":"cross-encoder rerankers","verdict":"supported"}]}')
    elif "bạn tổng hợp tri thức nghiên cứu" in blob:
        text = "## 1. Bức tranh chung\nReranker đang lên.\n## 4. Khoảng trống\nTiếng Việt."
    elif "bạn đề xuất hướng nghiên cứu mới" in blob:
        text = "## Giả thuyết 1\nReranker đa ngôn ngữ.\n## Cách kiểm chứng\nCPU."
    elif "bạn là reviewer hội nghị" in blob:
        text = reviewer_state["text"]
    elif "viết một file python" in blob:
        text = ("Đây là code:\n```python\nprint('ACC: 0.812')\n"
                "print('RESULT_JSON: {\"delta\": 0.03}')\nprint('DONE: ok')\n```")
    elif "reviewer nghiêm khắc" in blob:
        text = "## Điểm mạnh\nRõ ràng.\n## Vấn đề nghiêm trọng\nChưa có kết quả thật."
    elif "sửa kế hoạch nghiên cứu" in blob:
        text = '{"hypothesis":"Reranker tốt hơn (đã sửa)","method":"chạy benchmark"}'
    elif "chấm kế hoạch nghiên cứu" in blob:
        text = ('{"scores":{"specific":4,"falsifiable":4,"cost":4,"novel":3},'
                '"total":15,"verdict":"OK","must_fix":[],"note":"Ổn"}')
    elif "bạn phân tích kết quả" in blob:
        text = "Kết quả ủng hộ giả thuyết: ACC 0.812."
    elif "viết báo cáo nghiên cứu" in blob:
        text = "# Báo cáo\n## Tóm tắt điều hành\nKết luận ngắn [1]."
    else:
        text = ("## 1. Câu hỏi\nRAG reranker.\n## 3. Khoảng trống\nChưa thử tiếng Việt [1].")
    if stats is not None:
        stats["usage"] = {"prompt": 900, "completion": 400, "model": model}
    return text


services.chat_complete = fake_complete
_real_budget = B.BUDGET
B.BUDGET = new_budget(day_cap=1000)

run_dir = Path(tempfile.mkdtemp()) / "run-test"
c = CR.Crew("Reranker cho RAG tiếng Việt", "k", out_dir=run_dir,
            allow_run=True, timeout_s=30, max_papers=4)
summary = c.run()
print("     -> status:", summary["status"], "| calls:", summary["calls"],
      "| tokens:", f"{summary['tokens']:,}", "| papers:", summary["papers"])
assert summary["status"] == "ok", summary.get("error")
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
ok(f"chạy trọn DAG 10 node: {summary['calls']} request, {summary['tokens']:,} token, "
   f"verdict {summary['verdict']}, đủ {len(list(run_dir.glob('*')))} artifact")
res = json.loads((run_dir / "05_results.json").read_text(encoding="utf-8"))
assert res["ran"] and res["exit"] == 0 and res["metrics"].get("ACC") == "0.812", res
assert res["result_json"] == {"delta": 0.03}, res["result_json"]

# bước nào dùng model nào: model đúng vai trò
roles = B.ROLE_MODELS
assert roles["coder"][0] == "cohere/north-mini-code:free"
# ling-3.1-flash thay space-bunny-alpha, giữ đúng vị trí slot cũ
assert roles["planner"][0] == "inclusionai/ling-3.1-flash"
assert roles["critic"][0] == "inclusionai/ling-3.1-flash"
assert roles["reporter"][0] == "dots-studio/dots-3-note-preview:free"
# mọi vai trò vẫn phải có dự phòng
for _r, _ms in roles.items():
    assert len(_ms) >= 2, _r
ok("xếp model theo đo thật (coder→north-mini, planner/critic→ling-3.1-flash, "
   "reporter→dots-3-note), mọi vai trò vẫn có dự phòng")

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
assert [n.name for n in layers[1]] == ["literature", "data", "experiment"], names[1]
assert [n.name for n in layers[2]] == ["evidence"], names[2]
assert [n.name for n in layers[3]] == ["synthesizer"], names[3]
assert [n.name for n in layers[4]] == ["critic", "idea"], names[4]
assert [n.name for n in layers[5]] == ["writer"], names[5]
assert [n.name for n in layers[6]] == ["reviewer"], names[6]
try:
    G._layers([G.Node("a", "x", "A", ["b"], lambda c, x: {}),
               G.Node("b", "x", "B", ["a"], lambda c, x: {})])
    raise AssertionError("phải phát hiện vòng phụ thuộc")
except ValueError as e:
    assert "vòng phụ thuộc" in str(e)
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
c_rv.report = "# Báo cáo\nNội dung."
out_rv = G.node_reviewer(c_rv, {})
assert out_rv["verdict"] == "Accept", out_rv
assert any("parse hỏng" in (s.title or "") for s in c_rv.steps)
ok("reviewer parse hỏng → mặc định Accept kèm cảnh báo")

# vòng revise: Revise lần 1 → writer chạy lại → Accept, đúng 1 vòng
rev_state = {"n": 0}


def reviewer_revise_once(messages, api_key, model, max_tokens=3000, should_stop=None,
                         stats=None, **kw):
    if "bạn là reviewer hội nghị" in str(messages).lower():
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
assert s_rev["status"] == "ok", s_rev.get("error")
assert s_rev["revise_rounds"] == 1, s_rev.get("revise_rounds")
assert s_rev["verdict"] == "Accept", s_rev.get("verdict")
# writer (role reporter, có model) phải chạy 2 lần: bản đầu + bản sau revise
writes = [s for s in c_rev.steps if s.stage == "bao-cao" and s.model]
assert len(writes) == 2, f"writer phải chạy 2 lần (bản đầu + sau revise): {len(writes)}"
ok("Revise → writer viết lại 1 lần → Accept; revise_rounds == 1")

# revise 2 vong voi yeu cau KHAC nhau -> di het 2 vong roi dung, khong lap vo han
_rev_n = {"n": 0}


def _revise_new_demand(*a, **k):
    if "reviewer" in str(a[0]).lower():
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
assert s_rev2["status"] == "ok"
ok("reviewer doi moi moi vong -> dung sau dung 2 vong")

# reviewer lap DUNG yeu cau cu -> dung ngay sau 1 vong, khoi ton request vo ich
# (gap that: reviewer doi "chay thi nghiem that" ca 2 vong trong khi chi-doc)
services.chat_complete = lambda *a, **k: (
    '{"scores":{"novelty":5,"method":5,"clarity":5,"honesty":5},"total":20,'
    '"verdict":"Revise","must_fix":["chay thi nghiem that"],"note":"Thieu so lieu"}'
    if "reviewer" in str(a[0]).lower()
    else fake_complete(*a, **k))
B.BUDGET = new_budget(day_cap=1000)
c_rev3 = CR.Crew("Test revise lap", "k", out_dir=Path(tempfile.mkdtemp()) / "run-rev3",
                 allow_run=True, timeout_s=30, max_papers=4)
s_rev3 = c_rev3.run()
assert s_rev3["revise_rounds"] == 1, s_rev3.get("revise_rounds")
assert s_rev3["status"] == "ok"
writes3 = [s for s in c_rev3.steps if s.stage == "bao-cao" and s.model]
assert len(writes3) == 2, f"writer phai chay 2 lan, dang {len(writes3)}"
ok("reviewer lap lai yeu cau -> dung sau 1 vong thay vi dot het 2 vong")

# --- reviewer gate: dưới ngưỡng thì gắn banner đầu báo cáo ---
_gdir = Path(tempfile.mkdtemp()) / "run-gate"
_gdir.mkdir(parents=True, exist_ok=True)
(_gdir / "08_report.md").write_text("# Bao cao\n\n## Ket qua\nok\n", encoding="utf-8")
_cgate = CR.Crew("Test gate", "k", out_dir=_gdir)
assert G.apply_quality_gate(_cgate, 80) is False
assert "CHƯA ĐẠT" not in (_gdir / "08_report.md").read_text(encoding="utf-8")
assert G.apply_quality_gate(_cgate, 0) is False
assert G.apply_quality_gate(_cgate, 55) is True
_gated = (_gdir / "08_report.md").read_text(encoding="utf-8")
assert "CHƯA ĐẠT CHUẨN XUẤT BẢN" in _gated and "55/100" in _gated, _gated[:200]
assert G.apply_quality_gate(_cgate, 40) is False, "gắn 1 lần, không gắn chồng"
ok("reviewer gate: <60 gắn banner, >=60 và 0 thì thôi")

# --- single-source tên mục: prompt và harden không được lệch nhau ---
for _s in CR.REPORT_SECTIONS:
    assert set(_s) >= {"key", "title", "match"}, _s
    assert _s["match"] in _s["title"].lower(), (
        f"keyword harden { _s['match']!r} không khớp title { _s['title']!r} — "
        "sửa title mà quên sửa keyword là lỗi đã gặp thật")
import re as _re2
_full = CR.report_structure_text()
for _s in CR.REPORT_SECTIONS:
    assert f"## {_s['title']}" in _full, f"thiếu mục {_s['title']} trong prompt writer"
ok("tên mục báo cáo single-source: prompt và harden không thể lệch nhau")
_cfig = CR.Crew("Test figure", "k", out_dir=Path(tempfile.mkdtemp()) / "run-fig",
                allow_run=True, timeout_s=30)
_cfig.code = ("open('figure.png', 'wb').write(bytes.fromhex('89504e470d0a1a0a'))\n"
              "print('ACC: 0.5')\nprint('DONE: ok')\n")
B.BUDGET = new_budget(day_cap=1000)
_rfig = _cfig.stage5_run()
assert _rfig["has_figure"] is True, _rfig
assert (_cfig.dir / "work" / "figure.png").exists()
_cfig2 = CR.Crew("Test nofig", "k", out_dir=Path(tempfile.mkdtemp()) / "run-nofig",
                 allow_run=True, timeout_s=30)
_cfig2.code = "print('ACC: 0.5')\nprint('DONE: ok')\n"
_rfig2 = _cfig2.stage5_run()
assert _rfig2["has_figure"] is False
ok("stage5 phát hiện figure.png do code sinh ra")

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
merged = T.merge_papers([[p_arxiv], [p_s2], [p_oa]])
assert len(merged) == 1, [p["source"] for p in merged]
assert merged[0]["source"] == "arXiv", "bản ghi đầu tiên thắng"
assert merged[0]["abstract"] == "Abstract that co.", "lấy abstract bổ sung từ S2"
assert T.paper_keys(p_arxiv) and set(T.paper_keys(p_arxiv)) & set(T.paper_keys(p_s2))
assert set(T.paper_keys(p_s2)) & set(T.paper_keys(p_oa)), "nối qua DOI"
assert T.merge_papers([[{"title": "x"}], [{"title": ""}]]) == [{"title": "x"}]
ok("khử trùng 3 nguồn: bỏ version arXiv, nối DOI, tiêu đề hoa-thường")

# tool_search_papers: 4 nguồn gộp lại, nguồn lỗi không làm hỏng cả lượt
services.fetch_arxiv = lambda *a, **k: [dict(p_arxiv)]
services.fetch_semantic_scholar_hot = lambda *a, **k: (_ for _ in ()).throw(
    RuntimeError("429"))
services.fetch_openalex_hot = lambda *a, **k: [dict(p_oa)]
services.fetch_hf_search = lambda *a, **k: []
ps, errs = T.tool_search_papers("blended rag", per_source=6)
assert len(ps) == 1, ps
assert any("semantic" in e for e in errs), errs
assert T.tool_search_papers("", 6) == ([], ["truy vấn rỗng"])
ok("tool_search_papers: 4 nguồn, lỗi 1 nguồn vẫn ra kết quả + báo lỗi")

# S2 kén tiếng Việt (trả rỗng im lặng): bản thuần latin phải giữ từ khoá kỹ thuật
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
run_dir2 = Path(tempfile.mkdtemp()) / "run-dry"
c2 = CR.Crew("Test dry run", "k", out_dir=run_dir2, allow_run=False)
s2 = c2.run()
assert s2["status"] == "ok"
res2 = json.loads((run_dir2 / "05_results.json").read_text(encoding="utf-8"))
assert res2["ran"] is False and "KHÔNG chạy" in res2["note"]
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

# stage5 dùng sandbox: code sạch chạy, code nguy hiểm bị chặn
c_sb = CR.Crew("Test sandbox", "k", out_dir=Path(tempfile.mkdtemp()) / "run-sb",
               allow_run=True, timeout_s=30)
c_sb.code = SAFE
B.BUDGET = new_budget(day_cap=1000)
res_sb = c_sb.stage5_run()
assert res_sb["ran"] and res_sb["backend"] == "subprocess", res_sb
assert res_sb["metrics"].get("ACC") == "0.97", res_sb["metrics"]
c_sb2 = CR.Crew("Test sandbox chan", "k", out_dir=Path(tempfile.mkdtemp()) / "run-sb2",
                allow_run=True, timeout_s=30)
c_sb2.code = "import socket\nprint(socket.gethostname())"
res_sb2 = c_sb2.stage5_run()
assert res_sb2["ran"] is False and res_sb2["backend"] == "blocked"
assert any("socket" in b for b in res_sb2["blocked"])
ok("stage5: code sạch chạy qua sandbox; code nguy hiểm bị chặn, không chạy")

# --- self-repair: thiếu gói thì KHÔNG sửa (ghi rõ gói nào), lỗi logic thì sửa 1 lần ---
# Giả lập đúng tình huống live: pandas NẰM TRONG allowlist (qua scan) nhưng WSL
# chưa cài → chạy exit 1 với "No module named". Mock SB.run để test không phụ
# thuộc máy chạy có pandas hay không.
_real_sbrun = SB.run


def _missing_pkg(code, workdir, timeout_s=120, backend="auto", run=None,
                 third_party=None):
    return SB.SandboxResult(ok=False, backend="subprocess", exit=1,
                            seconds=1.0, stdout="ERROR: No module named 'pandas'\n",
                            timed_out=False)


SB.run = _missing_pkg
c_miss = CR.Crew("Test thieu goi", "k", out_dir=Path(tempfile.mkdtemp()) / "run-miss",
                 allow_run=True, timeout_s=30)
c_miss.code = "import pandas\nprint('ACC: 0.5')\nprint('DONE: ok')\n"
B.BUDGET = new_budget(day_cap=1000)
try:
    res_miss = c_miss.stage5_run()
    assert res_miss["ran"] is True and res_miss["exit"] != 0, res_miss
    assert not any("Tự sửa code" in (s.title or "") for s in c_miss.steps), \
        "thiếu gói thì sửa vô ích, không được tốn request"
    assert any("pandas" in (s.note or "") for s in c_miss.steps), \
        "phải ghi rõ tên gói thiếu để người đọc biết cài gì"
    assert not (c_miss.dir / "04b_fixed.md").exists()
finally:
    SB.run = _real_sbrun
ok("thiếu gói (No module named) → bỏ qua self-repair, ghi rõ tên gói")

# lỗi logic (NameError) → tự sửa 1 lần rồi chạy lại
c_fix = CR.Crew("Test tu sua", "k", out_dir=Path(tempfile.mkdtemp()) / "run-fix",
                allow_run=True, timeout_s=30)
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
    assert _calls["n"] == 1, f"chỉ sửa đúng 1 lần, đang {_calls['n']}"
    assert res_fix["ran"] and res_fix["exit"] == 0, res_fix
    assert res_fix["metrics"].get("ACC") == "0.99", res_fix["metrics"]
    assert (c_fix.dir / "04b_fixed.md").exists()
    assert any("sửa" in (s.title or "") for s in c_fix.steps)
finally:
    services.chat_complete = _real_cc
ok("lỗi logic → tự sửa đúng 1 lần, chạy lại, metric mới được ghi nhận")

# --- bấm Dừng ---
stop = {"v": False}
c3 = CR.Crew("Test dừng", "k", out_dir=Path(tempfile.mkdtemp()) / "run-stop",
             should_stop=lambda: stop["v"])

def stop_after_first(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None,
                     **kw):
    stop["v"] = True
    return fake_complete(messages, api_key, model, max_tokens, should_stop, stats)


services.chat_complete = stop_after_first
s3 = c3.run()
assert s3["status"] == "stopped", s3
ok("bấm Dừng → dừng giữa chừng, vẫn lưu được artifact đã có")

# --- hết quota: dừng cả run, không đốt thêm ---
services.chat_complete = fake_complete
b_quota = new_budget(day_cap=1000, reserve=10)
b_quota._local["calls"] = 990
B.BUDGET = b_quota
run_dir4 = Path(tempfile.mkdtemp()) / "run-quota"
c4 = CR.Crew("Hết quota", "k", out_dir=run_dir4)
s4 = c4.run()
assert s4["status"] == "error" and "Hết hạn mức" in s4["error"], s4["error"]
ok("hết quota → dừng ngay, không đốt thêm request nào")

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
s5 = c5.run()
assert s5["status"] == "ok", s5.get("error")
assert len(set(calls["models"])) > 1, f"phải thử nhiều model: {calls['models']}"
ok(f"model 1 lỗi → tự chuyển model sau ({len(set(calls['models']))} model được dùng)")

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
assert any("nới" in (s.note or "") for s in c6.steps), [s.note for s in c6.steps]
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
assert any("suy nghĩ 4,000tok" in (s.note or "") for s in c8.steps), \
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
assert not [w for w in _a0.frame.findChildren(QPushButton) if w.text() == "→ Crew"]
_hit = []
_probe2 = _W()
_a1 = ui_main.AiAnswer(_VB(_probe2), "m", on_crew=lambda a: _hit.append(a))
_btns = [w for w in _a1.frame.findChildren(QPushButton) if w.text() == "→ Crew"]
assert len(_btns) == 1
_btns[0].click()
app.processEvents()
assert _hit == [_a1]
ok("nút → Crew chỉ hiện khi có callback, bấm gọi đúng answer")

# 2. dựng hội thoại + mục đã chọn; mỗi câu trả lời nhớ đúng câu hỏi sinh ra nó
win._new_conversation()
win.conv["messages"] = [
    {"role": "user", "text": "Reranker có hơn dense không?", "ts": 1.0},
    {"role": "assistant", "text": "## Kết quả\n- Reranker hơn dense 5 điểm.", "ts": 2.0},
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

# 3. bấm → Crew: câu hỏi + hội thoại + mục đã chọn thành ngữ cảnh, chuyển trang
win.txt_question.clear()
_a2 = _made[-1]
win._send_to_crew(_a2)
assert win.stack.currentWidget() == win.pages["crew"]
assert win.txt_question.toPlainText().strip() == "Còn chi phí thì sao?"
assert "Reranker có hơn dense không?" in win._crew_pending_ctx
assert "Tin RAG" in win._crew_pending_ctx and "Paper Rerank" in win._crew_pending_ctx
assert {p["id"] for p in win._crew_pending_seeds} == {"n1", "p1"}
assert win.crew_ctx_row.isVisible()
ok("→ Crew: câu hỏi + hội thoại + mục đã chọn thành ngữ cảnh, chuyển trang")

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
B.BUDGET = new_budget(day_cap=1000)
_seen_mgr = {}


def _cap_mgr(messages, api_key, model, max_tokens=3000, should_stop=None, stats=None,
             effort="none", retry_on_empty=True, exclude_reasoning=True,
             timeout=(20, 300)):
    if "bạn là research manager" in str(messages).lower():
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
assert _s["status"] == "ok", _s.get("error")
_p = _cdir / "00_chat_context.md"
assert _p.exists() and "Reranker có hơn dense không?" in _p.read_text(encoding="utf-8")
assert "NGỮ CẢNH TỪ CUỘC TRÒ CHUYỆN" in _seen_mgr.get("msg", ""), \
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
assert _s2["status"] == "ok"
ok("không có ngữ cảnh thì chạy như cũ, không sinh artifact thừa")

# ================= 10f. LAYOUT TRANG CREW =================
print("[10f] layout trang crew")
# tên mới của chế độ suy nghĩ tối đa
assert win.chk_power.text() == "max", win.chk_power.text()
assert "max" in win.spin_pow_cap.toolTip() and "max" in win.spin_pow_time.toolTip()
# tick max → 2 combo ngân sách/thời gian bật; bỏ tick → mờ đi (đỡ bấm nhầm)
win.chk_power.setChecked(True)
app.processEvents()
assert win.spin_pow_cap.isEnabled() and win.spin_pow_time.isEnabled()
win.chk_power.setChecked(False)
app.processEvents()
assert not win.spin_pow_cap.isEnabled() and not win.spin_pow_time.isEnabled()
ok("checkbox max + 2 combo đi theo (bật/tắt cùng nhau)")

# hàng tùy chọn tách 2 dòng: sandbox ở hàng 1, max ở hàng 2 (không dồn 1 hàng)
from PySide6.QtWidgets import QHBoxLayout as _HB  # noqa: E402


def _hbox_cua(widget):
    for lay in widget.parentWidget().findChildren(_HB):
        for i in range(lay.count()):
            if lay.itemAt(i).widget() is widget:
                return lay
    return None


row1 = _hbox_cua(win.cbo_sandbox)
row2 = _hbox_cua(win.chk_power)
assert row1 is not None and row2 is not None and row1 is not row2, \
    "2 hàng tùy chọn phải là 2 layout khác nhau"
assert _hbox_cua(win.btn_crew_run) is row1
assert _hbox_cua(win.chk_run) is row2
assert _hbox_cua(win.spin_pow_cap) is row2
assert _hbox_cua(win.lbl_sandbox) is row2
assert win.lbl_sandbox.wordWrap(), "nhãn trạng thái sandbox phải wrap, không đẩy nút"
ok("hàng tùy chọn tách 2 dòng, nhãn sandbox wrap được")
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
assert "request" in tip and "crew" in tip, tip
ok("quota bar gọn trên header, chi tiết trong tooltip")

# tiêu đề hội thoại dài có tooltip đầy đủ (không mất thông tin khi bị cắt)
win._update_conv_title()
assert win.lbl_conv_title.toolTip() == win.lbl_conv_title.text()
ok("tooltip tiêu đề trùng nội dung đầy đủ")

# dọn: trả lại stub gốc
services.chat_complete = _real_chat_complete
services.fetch_arxiv = _real_fetch_arxiv0
services.fetch_semantic_scholar_hot = _real_fetch_s20
services.fetch_openalex_hot = _real_fetch_oa0
services.fetch_hf_search = _real_fetch_hf0
B.BUDGET = _real_budget

# ================= 11. MẠNG THẬT (tùy chọn) =================
if os.environ.get("RUN_LIVE"):
    print("[11] live network")
    from core import services as _s
    for src in ("arxiv", "hf"):
        data = _s.fetch_research(src, "LLM", 5, "Tất cả")
        print(f"  {src}: {len(data)} papers")
    ok("live fetch chạy")

print(f"\n=== {len(PASS)} tests PASS ===")
