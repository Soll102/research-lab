"""Offline MT-Bench input and review contracts. The CLI checks only the real corpus."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).with_name("mt_fixture.jsonl")
FIXTURE_SHA256 = "0e9771e3166a4bd21475e2705418e852a9b96d0c805462f6f9e7b5be354bae63"
FIXTURE_SOURCE = {
    "id": "qa01-mt-synthetic-v1",
    "license": "CC0-1.0",
    "usage_rights": "Repository-authored synthetic content for offline tests.",
}

# FastChat release pinned by run_mt_bench. Never derive this from the input or fixture.
CANONICAL_SOURCE_REVISION = "587d5cfa1609a43d192cedb8441cac3c17db105d"
CANONICAL_SOURCE_SHA256 = "119565adbab82227089cefdb44c8d7e2cf04dc0a0ec233634c82e7d4e2a944f7"


def validate_questions(rows: list[dict], *, canonical: bool) -> None:
    """Check IDs and follow-ups separately from the byte-level source binding."""
    ids = set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("question_id")) is not int:
            raise ValueError("Every MT-Bench item needs an integer question_id")
        ids.add(row["question_id"])
        turns = row.get("turns")
        if (not isinstance(turns, list) or len(turns) != 2
                or any(not isinstance(turn, str) or not turn.strip() for turn in turns)):
            raise ValueError("Every MT-Bench item must retain both original turns")
        if not canonical and row.get("source") != FIXTURE_SOURCE:
            raise ValueError("Synthetic MT-Bench source or usage rights differ from the fixture")
    if canonical:
        if len(rows) != 80 or ids != set(range(81, 161)):
            raise ValueError("Expected the canonical 80 MT-Bench question IDs 81..160")
    elif len(rows) != 3 or ids != {9001, 9002, 9003}:
        raise ValueError("Expected the three synthetic MT-Bench question IDs 9001..9003")


def _load_bound(path: Path, *, canonical: bool) -> list[dict]:
    raw = path.read_bytes()
    expected = CANONICAL_SOURCE_SHA256 if canonical else FIXTURE_SHA256
    if hashlib.sha256(raw).hexdigest() != expected:
        source = "pinned FastChat release" if canonical else "synthetic fixture"
        raise ValueError(f"MT-Bench source SHA-256 differs from the {source}")
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    validate_questions(rows, canonical=canonical)
    return rows


def load_fixture_questions(path: Path = FIXTURE) -> list[dict]:
    return _load_bound(path, canonical=False)


def load_canonical_questions(path: Path) -> list[dict]:
    if not path.is_file():
        raise FileNotFoundError(f"Canonical MT-Bench corpus is required for integration checks: {path}")
    return _load_bound(path, canonical=True)


def _unfence(text: str) -> str:
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text.strip(), re.I | re.S)
    return fence.group(1) if fence else text


def clean_trivia(text: str) -> str:
    """Remove harmless JSON fences, trailing commas and escaped line trivia."""
    text = _unfence(text)
    out: list[str] = []
    quoted = escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if quoted:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
            index += 1
            continue
        if char == '"':
            quoted = True
        if char == "\\" and index + 1 < len(text) and text[index + 1] in "nrt":
            out.append(" ")
            index += 2
            continue
        if char == ",":
            probe = index + 1
            while probe < len(text) and text[probe].isspace():
                probe += 1
            if probe < len(text) and text[probe] in ",}]":
                index += 1
                continue
        out.append(char)
        index += 1
    return "".join(out)


def recover(raw: str) -> list[dict[str, Any]]:
    """Recover independently parseable review rows from malformed JSON."""
    text = clean_trivia(raw)
    decoder = json.JSONDecoder()
    starts = list(re.finditer(r'\{\s*"question_id"\s*:\s*\d+', text))
    rows: list[dict[str, Any]] = []
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(text)
        chunk = text[match.start():end]
        try:
            value, _ = decoder.raw_decode(chunk)
        except ValueError:
            boundary = re.search(r'"findings"\s*:', chunk)
            if not boundary:
                continue
            try:
                value = json.loads(chunk[:boundary.start()].rstrip().rstrip(",") + "}")
            except ValueError:
                continue
            findings: list[dict[str, Any]] = []
            for finding_start in re.finditer(r'\{\s*"kind"\s*:', chunk):
                try:
                    finding, _ = decoder.raw_decode(chunk[finding_start.start():])
                    if isinstance(finding, dict):
                        findings.append(finding)
                except ValueError:
                    continue
            value["findings"] = findings
            value["serialization_recovered"] = True
        if isinstance(value, dict):
            rows.append(value)
    return rows


def validate_review(raw: str, article: str) -> dict[str, Any]:
    """Validate a review and reject quotes that are absent from the article."""
    data = json.loads(_unfence(raw))
    if (not isinstance(data, dict) or type(data.get("score")) not in (int, float)
            or not 1 <= data["score"] <= 10 or not math.isfinite(data["score"])):
        raise ValueError("Review needs a finite score from 1 to 10")
    if type(data.get("answers_question")) is not bool or not isinstance(data.get("findings"), list):
        raise ValueError("Review needs answers_question boolean and findings list")
    for finding in data["findings"]:
        if (not isinstance(finding, dict)
                or any(not isinstance(finding.get(key), str)
                       for key in ("kind", "quote", "reason", "expected"))):
            raise ValueError("Every finding needs kind, quote, reason and expected strings")
        if finding["quote"] and finding["quote"] not in article:
            raise ValueError("Review quotation does not occur in the complete article")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical", required=True, type=Path, metavar="QUESTIONS.jsonl",
                        help="Explicit path to the original FastChat 80-question file")
    args = parser.parse_args(argv)
    try:
        questions = load_canonical_questions(args.canonical)
    except OSError as exc:
        parser.error(f"blocked: {exc}")
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps({"count": len(questions), "revision": CANONICAL_SOURCE_REVISION,
                      "sha256": CANONICAL_SOURCE_SHA256}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
