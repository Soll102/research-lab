"""Local, bounded checks. All offsets are Python character positions in the reviewed text."""
from __future__ import annotations

from bisect import bisect_right
import csv
from decimal import Decimal, localcontext
from io import StringIO
import re

NUMBER = r"[+\-−]?(?:\d{1,32}(?:\.\d{1,20})?|\.\d{1,20})"
UNITS = {
    "ms": "ms", "millisecond": "ms", "milliseconds": "ms",
    "s": "s", "sec": "s", "second": "s", "seconds": "s",
    "us": "us", "µs": "us", "μs": "us", "microsecond": "us", "microseconds": "us",
    "ns": "ns", "%": "%", "percent": "%", "mb": "mb", "gb": "gb", "gib": "gib",
    "mib": "mib", "kb": "kb", "kib": "kib", "hz": "hz", "khz": "khz", "mhz": "mhz",
    "mm": "mm", "cm": "cm", "km": "km", "kg": "kg", "mg": "mg", "ml": "ml",
}
MEASUREMENT = re.compile(
    r"(?<![\w.+\-−])(" + NUMBER + r")[ \t\u00a0]*(" + "|".join(UNITS) + r")(?!\w)", re.I
)
EQUATION = re.compile(
    rf"(?<![\w.+\-−])({NUMBER})[ \t]*([+*/×÷−-])[ \t]*({NUMBER})[ \t]*=[ \t]*({NUMBER})(?![\w%]|\.\d)"
)


def number_key(value):
    """Decimal equivalence, without rounding long numbers or dropping a minus sign."""
    sign = "-" if value[0] in "-−" else ""
    main, _, fraction = value.lstrip("+-−").partition(".")
    whole = main.lstrip("0") or "0"
    fraction = fraction.rstrip("0")
    if not fraction and whole == "0":
        return "0"
    return sign + whole + ("." + fraction if fraction else "")


def _hit(src, a, b, line, **extra):
    left = max(0, a - 42)
    right = min(len(src.text), b + 42)
    if src.page_starts:
        page = bisect_right(src.page_starts, a)
        left = max(left, src.page_starts[page - 1])
        if page < len(src.page_starts):
            right = min(right, src.page_starts[page])
    else:
        page = None
    return {"source_id": src.source_id, "source_sha256": src.sha256, "scope": src.scope,
            "line": line, "page": page, "start": a, "end": b, "quote": src.text[left:right].strip(),
            "matched_text": src.text[a:b], **extra}


def _fields(raw, separator):
    """Spans for cells in a logical CSV record, including quoted delimiters and newlines."""
    start, quoted = 0, False
    for i, char in enumerate(raw):
        if char == '"':
            quoted = not quoted
        elif char == separator and not quoted:
            yield start, i
            start = i + 1
    yield start, len(raw.rstrip("\r\n"))


def _table_hits(src, values, separator):
    stream = StringIO(src.text, newline="")
    rows = csv.reader(stream, delimiter=separator, strict=True)
    header = next(rows, [])
    if not header or len(header) > 256:
        return
    if len(header) == 1 and separator not in src.text:
        yield from _text_hits(src, values)
        return
    names = [cell.strip() for cell in header]
    if len(set(n.casefold() for n in names)) != len(names) or not all(names):
        return
    unit_cols = [i for i, name in enumerate(names) if name.casefold() in ("unit", "units")]
    header_units = {}
    header_spans = list(_fields(src.text[:stream.tell()], separator))
    if len(header_spans) != len(header):
        return
    for col, name in enumerate(names):
        match = re.search(r"[\[(]\s*([%a-zµμ]+)\s*[\])]\s*$", name, re.I)
        if match and match[1].lower() in UNITS:
            lo, hi = header_spans[col]
            position = src.text.rfind(match[1], lo, hi)
            if position >= 0:
                header_units[col] = (match[1].lower(), position, name)
    while True:
        row = rows.line_num + 1
        start = stream.tell()
        cells = next(rows, None)
        if cells is None:
            return
        if len(cells) != len(header):
            continue
        raw = src.text[start:stream.tell()]
        spans = list(_fields(raw, separator))
        if len(spans) != len(cells):
            continue
        for col, (lo, hi) in enumerate(spans):
            field = raw[lo:hi]
            for match in MEASUREMENT.finditer(field):
                val = number_key(match[1])
                if val in values:
                    a, b = start + lo + match.start(), start + lo + match.end()
                    yield _hit(src, a, b, row + raw.count("\n", 0, a - start), row=row, column=names[col],
                               matched_value=val, matched_unit=UNITS[match[2].lower()], unit_column=names[col],
                               unit_start=start + lo + match.start(2), unit_end=start + lo + match.end(2))
            raw_value = cells[col].strip()
            if not re.fullmatch(NUMBER, raw_value) or number_key(raw_value) not in values:
                continue
            unit_spec = header_units.get(col)
            if len(unit_cols) == 1 and names[col].casefold() in ("value", "measurement", "result", "estimate", "mean"):
                u = unit_cols[0]
                unit = cells[u].strip()
                if unit.lower() in UNITS:
                    left, right = spans[u]
                    pos = raw.find(unit, left, right)
                    if pos >= 0:
                        unit_spec = (unit.lower(), start + pos, names[u])
            if not unit_spec:
                continue
            unit, position, label = unit_spec
            a = raw.find(raw_value, lo, hi)
            if a < 0:
                continue
            yield _hit(src, start + a, start + a + len(raw_value), row + raw.count("\n", 0, a),
                       row=row, column=names[col], unit_column=label, unit_start=position,
                       unit_end=position + len(unit), matched_value=number_key(raw_value), matched_unit=UNITS[unit])


def _text_hits(src, values):
    line = 1
    offset = 0
    for match in MEASUREMENT.finditer(src.text):
        val = number_key(match[1])
        if val not in values:
            continue
        line += src.text.count("\n", offset, match.start())
        offset = match.start()
        yield _hit(src, offset, match.end(), line, matched_value=val, matched_unit=UNITS[match[2].lower()],
                   unit_start=match.start(2), unit_end=match.end(2))


def source_hits(src, values):
    if src.scope == "metadata":
        return {}
    if src.path.lower().endswith((".csv", ".tsv")):
        hits = _table_hits(src, values, "\t" if src.path.lower().endswith(".tsv") else ",")
    else:
        hits = _text_hits(src, values)
    result = {}
    try:
        for hit in hits:
            by_unit = result.setdefault(hit["matched_value"], {}).setdefault(hit["matched_unit"], [])
            if len(by_unit) < 8:
                by_unit.append(hit)
            else:
                by_unit[-1]["additional_matches"] = True
    except csv.Error:
        return {}  # A malformed row must never shift subsequent evidence addresses.
    return result


def literal_hits(src, literal):
    if src.scope == "metadata" or len(literal) < 12:
        return []
    start = 0
    result = []
    while len(result) < 8:
        a = src.text.find(literal, start)
        if a < 0:
            break
        start = a + len(literal)
        result.append(_hit(src, a, start, src.text.count("\n", 0, a) + 1))
    return result


def _calculation(match):
    a, op, b, result = match.groups()
    with localcontext() as ctx:
        ctx.prec = 120
        x, y, stated = (Decimal(number_key(n)) for n in (a, b, result))
        if op in "/÷":
            if not y:
                return "calculation_undefined", "Division by zero has no defined result."
            # Skip ambiguous rounding. Require an exactly representable decimal result.
            expected = x / y
            if expected * y != x or expected.as_tuple().exponent < -20:
                return
        elif op in "-−":
            expected = x - y
        elif op == "+":
            expected = x + y
        else:
            expected = x * y
        if expected != stated:
            return "calculation_mismatch", f"The stated equality gives {format(expected, 'f')}, not {result}."


def document_checks(text):
    """Check explicit binary equalities and Markdown table shapes without evaluating code."""
    offset, fence, previous, width = 0, "", 0, 0
    for line, raw in enumerate(text.splitlines(keepends=True), 1):
        start, offset = offset, offset + len(raw)
        token = re.match(r"^\s*(`{3,}|~{3,})", raw)
        if token:
            if not fence:
                fence = token[1]
            elif token[1][0] == fence[0] and len(token[1]) >= len(fence):
                fence = ""
            width = previous = 0
            continue
        if fence:
            continue
        for match in EQUATION.finditer(raw):
            left = raw[:match.start()].rstrip()
            right = raw[match.end():].lstrip()
            if (left.endswith(("*", "×", "÷", "/", "+", "-", "−", "^", "="))
                    or right.startswith(("*", "×", "÷", "/", "+", "-", "−", "^", "%", "="))
                    or left.count("`") % 2):
                continue
            problem = _calculation(match)
            if problem:
                yield (problem[0], problem[1], line, start + match.start(), start + match.end())
        stripped = raw.strip()
        if "|" not in stripped:
            width = previous = 0
            continue
        cells = re.split(r"(?<!\\)\|", stripped.removeprefix("|").removesuffix("|"))
        if previous and all(re.fullmatch(r"\s*:?-{3,}:?\s*", cell) for cell in cells):
            width = previous
        if width and len(cells) != width:
            message = f"This row contains {len(cells)} cells. The table header contains {width}."
            yield ("table_width_mismatch", message, line, start + len(raw) - len(raw.lstrip()), start + len(raw.rstrip()))
        previous = len(cells)


def location_label(quote):
    if quote.get("row"):
        return f"row {quote['row']} · {quote['column']}"
    if quote.get("page"):
        return f"page {quote['page']}"
    return f"line {quote.get('line', '?')}"
