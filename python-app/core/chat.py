"""Lớp chat thuần logic (không Qt): biến text AI tích lũy thành các khối để hiển thị.

Vấn đề đang giải: bản cũ vẽ lại cả nhãn mỗi ~90ms nên AI "in từng chữ", đọc rất
khó chịu. Cách ở đây: **chỉ chốt những gì đã hoàn chỉnh rồi hiện nguyên khối, một
lần** — không sửa lại nội dung đã hiện (append-only), nên vừa mượt vừa không bao
giờ nhảy layout giữa chừng.

Một khối chỉ được chốt khi:
  1. nó đóng bằng dấu xuống dòng trống / khối mới (đoạn văn, trích dẫn, code), hoặc
  2. dòng đó KHÔNG còn dấu markdown mở dấu (`md.open_markup`), và
  3. đã im lặng `quiet_after` giây (model đang chậm / dừng giữa chừng).

Điểm mấu chốt của (2): dòng `**Bối cảnh:**` chưa có chữ sau dấu `**` thì chưa đem ra
hiển thị — chờ chunk sau đóng nốt. Nhờ vậy người đọc không bao giờ thấy `**` lơ lửng
hay ` ``` ` mở dang mà mọi đoạn sau bị nuốt mất.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import md

QUIET_AFTER = 0.55     # giây không có ký tự mới → chốt bớt phần đang mở
CODE_MIN_LINES = 3     # code dài hơn thế thì cũng chốt (người đọc chờ đủ lâu rồi)


@dataclass
class Block:
    """Một khối hiển thị: heading / đoạn / gạch đầu dòng / số / trích dẫn / code / kẻ ngang."""
    kind: str
    text: str
    level: int = 0
    indent: int = 0
    num: int = 0
    lang: str = ""


@dataclass
class _Open:
    kind: str = "none"
    lines: list = field(default_factory=list)
    lang: str = ""


class BlockStream:
    """Ăn text tích lũy, nhả khối đã chốt. Dùng cho cả streaming lẫn dựng lại
    một câu trả lời cũ (xem `blocks_of`)."""

    def __init__(self, quiet_after: float = QUIET_AFTER):
        self.quiet_after = quiet_after
        self._seen = ""      # toàn bộ text đã nhận (để chỉ xử lý phần mới)
        self._buf = ""       # phần sau xuống dòng cuối cùng (dòng đang viết dở)
        self._open = _Open()
        self._last_new = time.monotonic()
        self.count = 0       # số khối đã chốt (đo)

    # ---------- API ----------
    def feed(self, text: str, now: float | None = None) -> list[Block]:
        """`text` là TOÀN BỘ nội dung AI đã trả về (không phải phần mới)."""
        now = time.monotonic() if now is None else now
        if text != self._seen:
            if text.startswith(self._seen):
                self._buf += text[len(self._seen):]
            else:
                self._buf = text          # lệch chuỗi (đổi luồng) → lấy lại từ đầu
                self._seen = ""
            self._seen = text
            self._last_new = now
        out = self._drain()
        # Nhịp của UI gọi feed() lặp lại với cùng text khi AI đang im lặng — đó
        # chính là lúc cần chốt bớt đoạn đang mở, nên phần này phải nằm NGOÀI
        # nhánh "text không đổi" (trước đây bị return sớm → không bao giờ chốt).
        if self._open.kind != "none" and now - self._last_new >= self.quiet_after:
            out += self._release()
        if out:
            self.count += len(out)
        return out

    def flush(self) -> list[Block]:
        """Stream kết thúc → chốt nốt phần còn lại (dấu thừa sẽ bị bỏ khi render)."""
        out: list[Block] = []
        if self._buf.strip():
            out += self._line(self._buf)
        self._buf = ""
        out += self._close()
        if out:
            self.count += len(out)
        return out

    def pending(self) -> str:
        """Phần chưa chốt (để hiện trạng thái 'đang viết')."""
        return "\n".join(self._open.lines + ([self._buf] if self._buf.strip() else []))

    def is_idle(self) -> bool:
        return self._open.kind == "none" and not self._buf.strip()

    # ---------- nội bộ ----------
    def _drain(self) -> list[Block]:
        out: list[Block] = []
        if "\n" not in self._buf:
            return out
        parts = self._buf.split("\n")
        self._buf = parts[-1]
        for line in parts[:-1]:
            out += self._line(line)
        return out

    def _line(self, line: str) -> list[Block]:
        o = self._open
        # --- trong code fence ---
        if o.kind == "code":
            o.lines.append(line)
            if md.is_fence(line) and md.fence_char(line) == md.fence_char(o.lines[0]):
                return self._close()
            return []
        if md.is_fence(line):
            out = self._close()
            o.kind, o.lines, o.lang = "code", [line], md.fence_lang(line)
            return out

        kind, p = md.classify(line)
        if kind == "blank":
            return self._close()
        if kind == "hr":
            return self._close() + [Block("hr", "")]
        if kind == "head":
            return self._close() + [Block("head", p["text"], level=p["level"])]
        if kind in ("bullet", "number"):
            return self._close() + [Block(kind, p["text"],
                                         indent=p["indent"], num=p.get("num", 1))]
        if kind == "quote":
            return self._close() + [Block("quote", p["text"])]
        # đoạn văn: gom các dòng liên tiếp, chờ dấu kết thúc mới chốt
        if o.kind == "para":
            o.lines.append(p["text"])
        else:
            self._close()
            o.kind, o.lines = "para", [p["text"]]
        return []

    def _release(self) -> list[Block]:
        """Chốt bớt khi im lặng đã đủ lâu — nhưng KHÔNG cắt giữa dấu markdown mở."""
        o = self._open
        if o.kind in ("para", "quote"):
            joined = "\n".join(o.lines)
            if md.open_markup(joined):
                return []                      # đang dang dấu → chờ thêm
            return self._close()
        if o.kind == "code" and len(o.lines) >= CODE_MIN_LINES:
            return self._close()               # code chưa đóng fence, vẫn hiện được
        return []

    def _close(self) -> list[Block]:
        o = self._open
        lines, kind, lang = o.lines, o.kind, o.lang
        o.kind, o.lines, o.lang = "none", [], ""
        if kind == "none" or not lines:
            return []
        if kind == "code":
            if lines and md.is_fence(lines[0]):
                lines = lines[1:]                      # bỏ dòng mở fence
            if lines and md.is_fence(lines[-1]):
                lines = lines[:-1]                    # bỏ dòng đóng fence
            lines = [l for l in lines if l.strip()]
            return [Block("code", "\n".join(lines), lang=lang)] if lines else []
        text = "\n".join(lines).strip()
        return [Block(kind, text)] if text else []


def blocks_of(text: str) -> list[Block]:
    """Dựng lại toàn bộ khối từ một câu trả lời đã hoàn chỉnh (mở lại lịch sử)."""
    s = BlockStream(quiet_after=0)
    return s.feed(text or "") + s.flush()


def visible_text(blocks) -> str:
    """Ghép lại phần chữ của các khối (test: phải khớp text gốc đã sạch dấu)."""
    out = []
    for b in blocks:
        if b.kind == "hr":
            continue
        if b.kind in ("bullet", "number"):
            out.append(("• " if b.kind == "bullet" else f"{b.num}. ") + b.text)
        else:
            out.append(b.text)
    return "\n".join(out)
