"""Deterministic, offline regression for the explainer output contract."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_task_validation as TASK
from core.crew_article import word_count


QUESTION = (
    "How should an engineer tell whether retrieval is helping a question-answering system? "
    "Write an 800-1200 word explainer about DPR and RAG. "
    "Keep a single concise comparison block in separate bullets, not a Markdown table."
)
BASE = (
    "# Retrieval and Answer Quality\n\n"
    "## What the evidence supports\n\n"
    "- DPR returns candidate passages.\n\n"
    "- RAG conditions generated answers on retrieved passages.\n\n"
    "## How to verify it\n\n"
    "- Hold the generator fixed.\n"
    "- Use the same test questions.\n\n"
    "## Limits and next step\n\n"
)


def _report(words: int) -> str:
    return BASE + " ".join(["evidence"] * (words - word_count(BASE)))


@pytest.mark.parametrize("n", [800, 959, 1200])
def test_explicit_explainer_contract_passes_at_both_inclusive_bounds(n):
    report = _report(n)
    result = TASK.check(QUESTION, report)
    assert result["assessment_status"] == "passed" and result["passed"]
    assert result["requirements"] == [
        {"kind": "word_range", "min_words": 800, "max_words": 1200, "observed": n},
        {"kind": "single_comparison_bullet_block", "observed_blocks": 1, "observed_items": 2},
        {"kind": "no_markdown_table", "table_present": False},
    ]


@pytest.mark.parametrize("n", [799, 1201, 1884])
def test_explicit_explainer_length_violation_is_not_a_pass(n):
    result = TASK.check(QUESTION, _report(n))
    assert result["assessment_status"] == "failed" and not result["passed"]
    assert result["requirements"][0]["issue"] in result["issues"]
    assert f"response contains {n}" in result["issues"][0]


@pytest.mark.parametrize("prompt", [
    "Write an 800\u20131,200-word technical explainer.",
    "Write an explainer of 800 to 1,200 words.",
    "Keep the article between 800 and 1,200 words.",
    "Answer in 800\u20141200 words.",
    "Length: 800-1200 words.",
])
def test_word_range_spellings_match_one_explicit_contract(prompt):
    result = TASK.check(prompt, _report(959))
    assert result["assessment_status"] == "passed"
    assert result["requirements"] == [{"kind": "word_range", "min_words": 800, "max_words": 1200, "observed": 959}]


def test_word_range_uses_article_counter_for_markup_and_compounds():
    result = TASK.check("Write in 2-2 words.", "# retrieval-augmented\n\nanswer.")
    assert result["assessment_status"] == "passed"
    assert result["requirements"][0]["observed"] == 2


@pytest.mark.parametrize("prompt", [
    "What changed when documents contained 800-1200 words?",
    "Write about the dataset with 800-1200 words per document.",
    "Review the study that used a single comparison block in separate bullets.",
    "Use a single bullet list for the answer.",
    "Summarize the following example:\n\n> Write an 800-1200 word explainer.",
    "Read the example:\n\n~~~md\nWrite an 800-1200 word explainer.\n~~~",
])
def test_descriptive_ranges_and_embedded_examples_are_unassessed(prompt):
    result = TASK.check(prompt, "The evidence supports a narrow conclusion.")
    assert result["assessment_status"] == "unassessed"
    assert result["requirements"] == result["issues"] == []
    assert result["passed"] is True  # backwards compat: no known violations, not a verified pass


def test_inverted_explicit_range_fails_as_invalid_instead_of_passing():
    result = TASK.check("Write in 1200-800 words.", _report(959))
    assert result["assessment_status"] == "failed" and not result["passed"]
    assert "invalid word range" in result["issues"][0]
    assert "issue" not in result["requirements"][0]  # not a salvageable length-only defect


@pytest.mark.parametrize("draft", [
    "## Comparison\n\n- Only one option.\n",
    "## Comparison\n\n- A.\n  - Nested note.\n",
    "## Comparison\n\n1. A.\n2. B.\n",
    "## Comparison\n\n- A.\n- B.\n\nNew discussion.\n\n- C.\n- D.\n",
    "## Comparison\n\nNo comparison supplied.\n\n## Test plan\n\n- Run A.\n- Run B.\n",
    "## Comparison\n\n~~~md\n- A.\n- B.\n~~~\n",
])
def test_requires_one_comparison_list_with_two_top_level_bullets(draft):
    result = TASK.check("Use a single comparison bullet block.", draft)
    assert result["assessment_status"] == "failed" and not result["passed"]
    assert result["requirements"][0]["kind"] == "single_comparison_bullet_block"


@pytest.mark.parametrize("prompt", [
    "Use a single bulleted comparison block.",
    "Put the comparison in a single bullet list.",
    "Use one bullet list comparing the alternatives.",
])
def test_recognizes_explicit_comparison_wording(prompt):
    result = TASK.check(prompt, "- DPR retrieves passages.\n- RAG generates answers.")
    assert result["assessment_status"] == "passed"
    assert [row["kind"] for row in result["requirements"]] == ["single_comparison_bullet_block"]


def test_no_table_rejects_an_actual_table_but_not_pipe_prose_or_code_examples():
    question = "Write a short explanation. No pipe tables."
    table = "Method | Outcome\n:--- | ---:\nDPR | Retrieved passages"
    result = TASK.check(question, table)
    assert result["assessment_status"] == "failed"
    assert result["requirements"][0]["table_present"]
    safe = f"Comparison uses A | B notation.\n\n~~~md\n{table}\n~~~\n"
    result = TASK.check(question, safe)
    assert result["assessment_status"] == "passed"
    assert result["requirements"][0]["table_present"] is False


def test_empty_or_existing_format_failure_is_never_an_affirmative_pass():
    assert TASK.check("Explain retrieval.", " ")["assessment_status"] == "failed"
    assert TASK.check("Find f(2).", "Result [KNOWLEDGE SYNTHESIS].")["assessment_status"] == "failed"
    assert TASK.check("Return the answer as a JSON array of integers.", "[2, 3]")["assessment_status"] == "passed"
    assert TASK.check("Return the answer as a JSON array of integers.", "[2, true]")["assessment_status"] == "failed"


@pytest.mark.parametrize('prompt', [
    "Write an 800-860 word English technical explainer.",
    "Write an 800\u2013860-word English technical explainer.",
    "Write an 800 \u2013 860  word  English  technical explainer.",
])
@pytest.mark.parametrize('count', [799, 800, 860, 861])
def test_english_adjectival_word_range_is_checked_exactly(prompt, count):
    result = TASK.check(prompt, " ".join(["evidence"] * count))
    assert result['assessment_status'] == ('passed' if 800 <= count <= 860 else 'failed')
    row, = result['requirements']
    assert (row['kind'], row['min_words'], row['max_words'], row['observed']) == ('word_range', 800, 860, count)


@pytest.mark.parametrize('prompt', [
    "Explain a study of 800-860 word English technical reports [1].",
    "Write about 800-860 words per English study document [1].",
    "Read the prompt example: `Write an 800-860 word English technical explainer.`",
    "Quoted request only:\n\n> Write an 800-860 word English technical explainer.",
])
def test_descriptive_adjectival_range_and_examples_are_not_tasks(prompt):
    assert TASK.check(prompt, 'Enough to answer the topic.')['requirements'] == []
