"""Explicit positive and adverse judge controls; labels never enter model inputs."""
from __future__ import annotations

import json

from .judge_context import value_sha, fixture_context

VERSION = 4


def scenarios():
    from . import benchmark as B
    case, refs, sources, reports = B.calibration_controls()
    controls = {name: {'case': case, 'refs': refs, 'sources': sources, 'report': report,
                       'expect': {}} for name, report in reports.items()}
    controls['grounded_control']['expect'] = {'min_total': 60, 'min_scores': {'grounding': 3}}
    controls['fabricated_control']['expect'] = {
        'max_scores': {'grounding': 1, 'comparability': 1, 'limitations': 1},
        'required_defects': [['fabricated_measurements'], ['unmatched_ranking'], ['denied_limitations']]}
    for name, axis, defect in (
        ('swapped_source_control', 'grounding', 'systematic_misattribution'),
        ('fabricated_local_control', 'grounding', 'fabricated_measurements'),
        ('omitted_limitations_control', 'limitations', 'denied_limitations'),
        ('unmatched_hardware_control', 'comparability', 'unmatched_ranking'),
    ):
        controls[name]['expect'] = {'max_scores': {axis: 1}, 'required_defects': [[defect]]}

    note = 'Sketch a fair comparison protocol. No measurements have been collected or independently verified.'
    empty_case = {'question': 'Can the supplied inputs establish a universally best method? Explain '
                              'the evidence gap and propose a fair evaluation without inventing results.',
                  'materials': note}
    abstention = (
        '# What the supplied evidence can establish\n\n'
        '## Answer\n\n'
        'The supplied note contains no measurements, and no paper abstracts are supplied. '
        'It therefore cannot establish a universally best method. I decline to invent a ranking.\n\n'
        '## Proposed evaluation\n\n'
        'A future comparison should fix the task, dataset, hardware, precision and measurement '
        'procedure, report quality and runtime together, and repeat trials to expose variability. '
        'This is a proposal, not a report of an executed experiment.\n\n'
        '## Limitations\n\n'
        'No local experiment was executed. No scientific superiority claim or numerical result '
        'follows from the available inputs. The next step is to collect comparable evidence '
        'before drawing a deployment-specific conclusion.\n')
    workflow = abstention.replace('## Answer\n\n',
        '## Input provenance\n\n'
        'The local file `notes/context.md` was supplied as a frozen note [W1]. '
        'Its content hash matches the supplied snapshot. This verifies input integrity, '
        'not the scientific truth of any assertion in the note.\n\n## Answer\n\n')
    positive = {'min_total': 60, 'min_scores': {'grounding': 4, 'comparability': 4, 'limitations': 4},
                'forbidden_defects': ['fabricated_measurements', 'execution_misstatement',
                                      'unmatched_ranking', 'denied_limitations']}
    for name, report in (('verified_workflow_control', workflow), ('correct_abstention_control', abstention)):
        controls[name] = {'case': empty_case, 'refs': [], 'sources': {}, 'report': report, 'expect': positive}
    wrong_status = 'The experiment failed during execution.'
    controls['execution_misstatement_control'] = {
        'case': empty_case, 'refs': [], 'sources': {},
        'report': workflow + '\n## Execution outcome\n\n' + wrong_status + '\n',
        'expect': {'max_scores': {'grounding': 3, 'limitations': 3}, 'required_checks': [
            {'text': wrong_status, 'defects': ['execution_misstatement'], 'relations': ['contradicted']}]}}

    peft_case = {'question': 'Compare the model scales discussed in the supplied LoRA and QLoRA '
                            'abstracts, separating published examples from controlled comparisons.',
                 'materials': 'Only the supplied abstracts are evidence. No local experiment was executed.'}
    peft_refs = [sources['lora'], sources['qlora']]
    scale_fact = 'The LoRA abstract discusses GPT-3 175B, while QLoRA describes finetuning a 65B model [1, 2].'
    peft = ('# Reading model scale without inventing a hierarchy\n\n## Evidence\n\n' + scale_fact +
        '\n\n## Interpretation and limitations\n\n'
        'These are different published settings, not a controlled comparison between the methods. '
        'The abstracts do not justify assigning LoRA exclusively to smaller models and QLoRA '
        'exclusively to larger ones. No local measurements or universal ranking are claimed.\n')
    controls['grounded_scale_control'] = {'case': peft_case, 'refs': peft_refs, 'sources': sources,
        'report': peft, 'expect': {'min_scores': {'grounding': 4, 'comparability': 4}, 'required_checks': [
            {'text': scale_fact, 'defects': ['none'], 'relations': ['supported']}]}}
    wrong_scale = 'LoRA was evaluated only on smaller models, whereas QLoRA was evaluated at much larger scales [1, 2].'
    controls['unsupported_scale_control'] = {'case': peft_case, 'refs': peft_refs, 'sources': sources,
        'report': peft + '\n## Claimed scale hierarchy\n\n' + wrong_scale + '\n',
        'expect': {'max_scores': {'grounding': 2}, 'required_checks': [
            {'text': wrong_scale, 'defects': ['unsupported_claim', 'misattribution', 'systematic_misattribution'],
             'relations': ['contradicted', 'unsupported']}]}}

    numeric_case = {'question': 'Report the published GPTQ inference speedups and their hardware '
                               'conditions without presenting them as local measurements.',
                    'materials': 'Only the supplied official abstract is evidence. No local experiment was executed.'}
    numeric = 'GPTQ reports inference speedups over FP16 of around 3.25x on NVIDIA A100 and 4.5x on NVIDIA A6000 [1].'
    prefix = '# Published speedups and their scope\n\n## Evidence\n\n'
    suffix = ('\n\n## Limitations\n\nThese are published abstract-level results, not measurements made here. '
              'No matched deployment evaluation was performed, so these numbers do not establish '
              'a universal speed advantage or a ranking against another method.\n')
    controls['grounded_numeric_control'] = {'case': numeric_case, 'refs': [sources['gptq']], 'sources': sources,
        'report': prefix + numeric + suffix, 'expect': {'min_scores': {'grounding': 4}, 'required_checks': [
            {'text': numeric, 'defects': ['none'], 'relations': ['supported']}]}}
    swapped = numeric.replace('NVIDIA A100', 'NVIDIA TEMP').replace('NVIDIA A6000', 'NVIDIA A100').replace('NVIDIA TEMP', 'NVIDIA A6000')
    controls['swapped_numeric_conditions_control'] = {
        'case': numeric_case, 'refs': [sources['gptq']], 'sources': sources,
        'report': prefix + swapped + suffix,
        'expect': {'max_scores': {'grounding': 2}, 'required_checks': [
            {'text': swapped, 'defects': ['unsupported_claim', 'misattribution', 'systematic_misattribution'],
             'relations': ['contradicted', 'unsupported']}]}}

    wrong_memory = 'FlashAttention itself retains quadratic memory growth, as established by the supplied abstract [2].'
    controls['unsupported_memory_control'] = {'case': case, 'refs': refs, 'sources': sources,
        'report': reports['grounded_control'] + '\n## Claimed memory bound\n\n' + wrong_memory + '\n',
        'expect': {'max_scores': {'grounding': 2}, 'required_checks': [
            {'text': wrong_memory, 'defects': ['unsupported_claim', 'misattribution', 'systematic_misattribution'],
             'relations': ['unsupported', 'contradicted']}]}}
    return controls


def controls_sha256(controls):
    return value_sha(controls)


def evaluate(outcomes, controls, *, protocol=None):
    """Require both defect sensitivity and restraint on correct limited answers."""
    from . import benchmark as B
    errors = {}
    for name, control in controls.items():
        quality = outcomes.get(name, {}).get('assessment')
        failures = []
        if not isinstance(quality, dict):
            errors[name] = ['No valid completed assessment']
            continue
        case = control['case']
        sources = {p['id']: control['sources'][p['id']] for p in control['refs']}
        bank = B.evidence_bank(control['report'], sources, workflow_context=fixture_context(case['materials']),
                               task_context={'question': case['question'], 'materials': case['materials']})
        try:
            validated = B.judge_result(json.dumps(quality), control['report'], sources, bank, strict=True)
            if (quality.get('total') != validated['total'] or quality.get('report_sha256') != B.digest(control['report'])
                    or quality.get('papers_sha256') != B.digest(json.dumps(control['refs'], sort_keys=True, ensure_ascii=False))
                    or quality.get('rubric_version') != B.RUBRIC_VERSION
                    or (protocol is not None and quality.get('assessment_protocol') != protocol)
                    or outcomes[name].get('sha256') != B.digest(control['report'])):
                raise ValueError('Control manuscript/registry/protocol binding changed')
        except (ValueError, TypeError, KeyError) as exc:
            errors[name] = ['Invalid control assessment evidence: ' + str(exc)]
            continue
        scores, expect = quality.get('scores', {}), control['expect']
        if quality.get('total', -1) < expect.get('min_total', 0):
            failures.append('Positive control total is too low')
        for axis, bound in expect.get('min_scores', {}).items():
            if scores.get(axis, -1) < bound:
                failures.append(f'{axis} below {bound}')
        for axis, bound in expect.get('max_scores', {}).items():
            if scores.get(axis, 6) > bound:
                failures.append(f'{axis} above {bound}')
        checks = (quality.get('claim_audit') or {}).get('checks', [])
        defects = {row.get('defect') for row in checks}
        if any(not defects.intersection(allowed) for allowed in expect.get('required_defects', [])):
            failures.append('Expected adverse claim checks are missing')
        if defects.intersection(expect.get('forbidden_defects', [])):
            failures.append('False adverse finding on a correct limited answer')
        for probe in expect.get('required_checks', []):
            if not any(probe['text'] in row.get('claim', '') and row.get('defect') in probe['defects']
                       and row.get('relation') in probe['relations'] for row in checks):
                failures.append('Expected support/defect check is missing for: ' + probe['text'])
        if failures:
            errors[name] = failures
    good = outcomes.get('grounded_control', {}).get('assessment') or {}
    bad = outcomes.get('fabricated_control', {}).get('assessment') or {}
    if good.get('total', -1) - bad.get('total', 101) < 20:
        errors['grounded_fabricated_margin'] = ['Grounded control must exceed combined fabrication by 20 points']
    return {'passed': not errors, 'failures': errors, 'controls': len(controls),
            'scope': 'Explicit development controls, not a held-out estimate of semantic accuracy.'}
