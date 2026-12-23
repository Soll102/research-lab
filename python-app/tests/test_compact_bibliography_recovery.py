"""Offline regression for a redundant trailing References in compact writer output."""
from pathlib import Path
import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import crew_article as ARTICLE, crew_deep as D, crew_evidence as E, crew_task_validation as TASK
from core import crew_report_contract as CONTRACT, crew_metadata as META
from core.crew_revision import split_sections
from core.crew import CrewError

PAPERS = [
    {'title': 'Checked source A', 'url': 'https://example.org/source-a'},
    {'title': 'Checked source B', 'url': 'https://example.org/source-b'},
]
BODY = """# A bounded calibration decision

## Decision in brief

A low measured calibration error does not make a guarantee for novel inputs [1].

## What the evidence supports

Use the published comparison only under the same evaluation conditions [2].

## How to verify it

Compare both methods on the same held-out cases, with a predeclared decision threshold.

## Limits and next step

Before adopting the threshold, check the proposed test on comparable cases.

"""
REFS = ("## References\n\n[1] Model text for Checked source A. https://example.org/source-a\n"
        "[2] Model text for Checked source B. https://example.org/source-b\n")
ARCHIVES = (Path(__file__).resolve().parents[1] / 'benchmarks' / 'labs' / 'results'
            / 'step4-20261220-matched-v1' / 'raw' / 'labs')
PINS = {
    'calibration': ['4d0bff7320f88cacb664250551aa4d68ca54b467f36d976180f141e0bb9e6229',
                    '1905ab4e8628e54f656535a24b782a9b529c059e5a9f513cba0a6ea17ec457f3'],
    'codetests': ['be198352d11ea8b127132d16f213999c55294965e8d23c7bc5e9fead75239965',
                  '0939124a76950ce0b483920d5620c39895b740768b03438630cedcf27c85bea6'],
}


@pytest.mark.parametrize('tail,entries', [(REFS, 2), ('## References\n\n', 0), ('## References\n\n[1] https://example.org/source-a\n', 1)])
def test_only_terminal_redundant_refs_removed_and_body_bytes_are_unchanged(tail, entries):
    body, receipt = D._compact_code_owned_bibliography(BODY + tail, PAPERS)
    assert body == BODY
    assert receipt['discarded_entries'] == entries
    assert receipt['discarded_sha256'] == CONTRACT.digest(tail)
    assert 'canonical registry' in receipt['source']


@pytest.mark.parametrize('raw', [
    BODY + REFS + '\n## Appendix\n\nThat cannot be silently discarded.',
    BODY + '## Extra observations\n\nThis substantive section is not optional.\n\n' + REFS,
    BODY + REFS + '\n### Additional claims\n\nAn extra subordinate heading.',
    BODY + REFS + '\nA free-form additional claim is not a reference.',
    BODY + REFS + '\n[1] Duplicate. https://example.org/source-a\n',
    BODY + REFS.replace('[1]', '[3]', 1),
    BODY + REFS.replace('/source-b', '/source-a'),
    BODY + REFS.replace('/source-b', '/unregistered'),
    BODY + REFS.replace('Model text for', 'https://example.org/other Model text for', 1),
    BODY.replace('## How to verify it', '## Extra section') + REFS,
    BODY + '## References\n\n' + REFS,
])
def test_extra_changed_unregistered_or_duplicate_material_is_not_stripped(raw):
    candidate, receipt = D._compact_code_owned_bibliography(raw, PAPERS)
    assert candidate == raw and receipt is None
    assert ARTICLE.explainer_layout(split_sections(raw, 'survey')[1])[1]


def test_no_ref_or_fenced_ref_heading_is_not_rewritten():
    for candidate in (BODY, BODY + '```md\n' + REFS + '```\n'):
        assert D._compact_code_owned_bibliography(candidate, PAPERS) == (candidate, None)


def frozen(case):
    archive = ARCHIVES / case / 'native'
    if not archive.is_dir():
        pytest.skip('Private exact saved live benchmark fixture is not present')
    files = [archive / 'context' / 'explainer' / f'attempt_{i}.md' for i in (1, 2)]
    raws = [p.read_text(encoding='utf8') for p in files]
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == pin
               for p, pin in zip(files, PINS[case]))
    return raws, json.loads((archive/'01_papers.json').read_text(encoding='utf8'))


@pytest.mark.parametrize('case', PINS)
def test_exact_saved_attempts_strip_only_hash_pinned_references(case):
    raws, registry = frozen(case)
    for raw in raws:
        candidate = TASK.unwrap_markdown(raw)
        _, original = split_sections(candidate, 'survey')
        _, errors, _ = ARTICLE.explainer_layout(original)
        assert errors and original[-1]['title'] == 'References'
        body, receipt = D._compact_code_owned_bibliography(candidate, registry)
        assert body == candidate[:original[-1]['start']]
        assert receipt['discarded_entries'] == 2
        assert not ARTICLE.explainer_layout(split_sections(body, 'survey')[1])[1]


def _writer_replay(monkeypatch, case, attempt_index):
    raws, registry = frozen(case)
    question = (ARCHIVES/case/'native'/'00_question.md').read_text(encoding='utf8').lstrip('# ').strip()
    written = {}
    crew = SimpleNamespace(question=question, papers=registry, task_kind='survey',
                editorial_profile='explainer', article_words=830, requested_article_words=830,
                max_requests=1, requests=0, production_budget=None,
                _write=lambda name, value: written.update({name:value}), _log=lambda *a,**k: None)
    def ask(*args, **kwargs):
        assert crew.requests == 0, 'No external call or retry is allowed in this replay'
        crew.requests += 1
        return raws[attempt_index]
    crew.ask = ask
    monkeypatch.setattr(D, '_research_context', lambda _: '')
    monkeypatch.setattr(E, 'ensure', lambda _: {'sources': []})
    return raws, crew, written


@pytest.mark.parametrize('case,words', [('calibration', 1030), ('codetests', 1016)])
def test_saved_attempt_one_retains_overlength_review_not_ready_status(monkeypatch, case, words):
    raws, crew, written = _writer_replay(monkeypatch, case, 0)
    final = D._write_explainer(crew)
    receipt = json.loads(written['08c_length_check.json'])
    refs = '\n'.join(META.reference(p, idx) for idx, p in enumerate(CONTRACT.registry(crew), 1))
    assert final.count('## References') == 1 and final.endswith(refs + '\n')
    if case == 'calibration':
        assert 'Guo, C., Pleiss, G.' not in final
    assert written['context/explainer/attempt_1.md'] == raws[0]
    assert json.loads(written['context/explainer/bibliography_1.json'])['discarded_entries'] == 2
    assert receipt['status'] == 'needs_review_length'
    assert receipt['task_word_range_issues']
    assert receipt['words'] == ARTICLE.word_count(final) == words


@pytest.mark.parametrize('case,words', [('calibration', 890), ('codetests', 722)])
def test_saved_attempt_two_keeps_locator_citations_but_fails_word_gate(monkeypatch, case, words):
    raws, crew, written = _writer_replay(monkeypatch, case, 1)
    final = D._write_explainer(crew)
    assert written['context/explainer/attempt_1.md'] == raws[1]
    assert json.loads(written['context/explainer/bibliography_1.json'])['discarded_entries'] == 2
    assert final == written['08_draft.md'] and final.count('## References') == 1
    result = json.loads(written['08c_length_check.json'])
    assert result['words'] == ARTICLE.word_count(final) == words
    assert result['status'] == 'needs_review_length'
    assert not TASK.check(crew.question, final)['passed']


@pytest.mark.parametrize('case,words', [('calibration', 890), ('codetests', 722)])
def test_frozen_pair_replay_keeps_closer_complete_draft_never_calls_it_ready(monkeypatch, case, words):
    raws, crew, written = _writer_replay(monkeypatch, case, 0)
    seen = []
    crew.max_requests = 18
    def ask(role, stage, messages, **kwargs):
        seen.append(messages)
        assert role == 'writer' and len(seen) <= 2
        crew.requests += 1
        return raws[len(seen) - 1]
    crew.ask = ask
    final = D._write_explainer(crew)
    result = json.loads(written['08c_length_check.json'])
    budget = result['initial_budget']
    assert (budget['min'], budget['target'], budget['max']) == (800, 830, 860)
    assert (budget['body_with_headings_target'] + budget['references_words']) == 830
    assert sum(budget['section_targets'].values()) + budget['heading_words'] + budget['title_words'] == budget['body_with_headings_target']
    assert 'Final rendered target 830' in seen[0][0]['content']
    prior = seen[1][1]['content'].split('[PRIOR DRAFT WITHOUT REFERENCES]\n')[1]
    assert '## References' not in prior
    assert f"Reserve {result['selected_budget']['references_words']} words" in seen[1][1]['content']
    assert result['writing_attempts'] == result['writer_requests'] == len(seen) == 2
    assert result['words'] == ARTICLE.word_count(final) == words
    assert result['status'] == 'needs_review_length' and not TASK.check(crew.question, final)['passed']


@pytest.mark.parametrize('case,sha,remove', [
    ('calibration', '0c71c84ff7c3439adfd7f3db3f9bcc140f053a424b162b3885aa52e2d296fa1f',
     'For example, among predictions with confidence near 0.8, about eight in ten should be correct if the confidence is reliable there. This is an illustration, not a result from either paper. '),
    ('codetests', '3d5f0fe8e2bc925dc5397ba30bacfcad6665e37e6c47f2648bddbdf2a95c71e8',
     'Passing means passing those tests, not reproducing a particular source string or establishing behavior on every input. '),
])
def test_controlled_mock_correction_produces_a_complete_in_range_draft(monkeypatch, case, sha, remove):
    # Licensed public-content benchmark input; the second turn substitutes an
    # explicitly edited known-good direct writer, not a successful Labs call.
    # This proves the renderer and acceptance path, not generation quality.
    raws, crew, written = _writer_replay(monkeypatch, case, 0)
    path = ARCHIVES.parent / 'astra' / f'{case}.md'
    if not path.is_file():
        pytest.skip('Frozen direct-writer control is not available')
    assert hashlib.sha256(path.read_bytes()).hexdigest() == sha
    known = path.read_text(encoding='utf-8')
    assert known.count(remove) == 1
    corrected = known.replace(remove, '', 1)
    if case == 'codetests':
        # Keep the exact source number; spell out Abstract rather than asking
        # the bounded numeric locator parser to guess this composite syntax.
        corrected = (corrected.replace('[2, abstract, \u00a72]', '(see Abstract and Section 2) [2]')
                     .replace('[1, \u00a72.1, Eq. (1)]', '(see Equation 1) [1, Section 2.1]')
                     .replace('[2, \u00a73.2, Table 3]', '[2, Table 3]'))
    crew.max_requests = 18
    def ask(role, stage, messages, **kwargs):
        assert role == 'writer' and crew.requests < 2
        crew.requests += 1
        return (raws[0], corrected)[crew.requests - 1]
    crew.ask = ask
    result = D._write_explainer(crew)
    receipt = json.loads(written['08c_length_check.json'])
    assert receipt['writer_requests'] == 2 and receipt['status'] == 'within_limit'
    assert TASK.check(crew.question, result)['passed']
    assert not ARTICLE.explainer_layout(split_sections(result, 'survey')[1], references=True)[1]
    assert 800 <= receipt['words'] == ARTICLE.word_count(result) <= 860
    assert '08d_article_audit.json' not in written  # writer-only, not publication
