from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from research_fixtures import observation


def approved():
    from core.research_results import validate_registry,approve_registry
    r=validate_registry([observation()])
    a=approve_registry(r,['latency-1'],reviewer='Researcher',approved_at='2026-11-21T00:00:00Z',inventory_sha256='f'*64)
    return r,a


def test_exact_bound_table_replacement_and_protected_revisions():
    from core.manuscript_contract import replace_bound_tables
    table='| Metric | Value |\n|---|---|\n| latency (s) | 0.125 |'
    text=replace_bound_tables('## Results\n\n<!-- labs-table:t1 -->',{'t1':table})
    assert table in text
    rewritten=text.replace('0.125','9.99')
    assert replace_bound_tables(rewritten,{'t1':table})==text
    for bad in ['<!-- labs-table:unknown -->','<!-- labs-table:t1 -->\n<!-- labs-table:t1 -->','No table placeholder']:
        with pytest.raises(ValueError,match='table'):replace_bound_tables(bad,{'t1':table})


@pytest.mark.parametrize('kind,source,obs', [('empirical',[],['missing']),('published_synthesis',['missing'],[]),('invented',[],[])])
def test_unbound_contributions_are_rejected(kind,source,obs):
    from core.manuscript_contract import validate_contributions
    with pytest.raises(ValueError):validate_contributions([{'id':'c1','type':kind,'statement':'A bounded claim',
             'source_ids':source,'observation_ids':obs,'limitations':['Limited supplied scope']}],{'s1'},{'latency-1'})


def test_section_contract_uses_only_approved_observations_and_binds_venue():
    from core.manuscript_contract import validate_contributions,bind_sections,canonical_tables
    from core.venue_profiles import resolve_profile
    r,a=approved(); contributions=validate_contributions([{'id':'c1','type':'empirical',
        'statement':'Supplied latency result','source_ids':[],'observation_ids':['latency-1'],'limitations':['Collection unverified']}],set(),{'latency-1'})
    outline={'sections':[{'id':'results','title':'Results','contribution_ids':['c1'],'observation_ids':['latency-1'],
                          'table_ids':['results'],'source_ids':[],'figure_ids':[],'words':400}]}
    contract=bind_sections(outline,contributions,r,a,resolve_profile('generic'))
    assert contract['approval_sha256']==a['sha256'] and contract['venue_sha256']
    table=canonical_tables(r,a)['results']
    assert '0.125' in table and 'Synthetic CPU' in table and 'Full supplied decimal precision' in table
    outline['sections'][0]['observation_ids']=['unapproved']
    with pytest.raises(ValueError):bind_sections(outline,contributions,r,a,resolve_profile('generic'))


@pytest.mark.parametrize("unit", ["ms", "S", "s/step", "s²", "s^2", "samples", ""])
def test_reported_value_cannot_change_or_lose_its_unit(unit):
    from core.manuscript_contract import check_numeric_bindings
    registry, approval = approved()
    report = f"Latency was 0.125 {unit} [observation:latency-1]."
    check = check_numeric_bindings(report, registry, approval)
    assert not check["passed"] and check["unresolved"] == 1
    assert "unit_mismatch" in [x["code"] for x in check["issues"]]


def test_equal_values_with_different_units_bind_individually_and_in_order():
    from core.manuscript_contract import check_numeric_bindings
    from core.research_results import validate_registry
    registry = validate_registry([observation(), observation(id="latency-2", run_id="run-2", unit="ms")])
    def check(values):
        text = f"{values} [observation:latency-1] [observation:latency-2]."
        return check_numeric_bindings(text, registry, {"selected_ids": ["latency-1", "latency-2"]})
    assert check("0.125 s and 0.125 ms")["checked"] == 1
    assert not check("0.125 ms and 0.125 s")["passed"]
    assert not check("0.125 s")["passed"]
    assert check("0.125 s, 0.125 ms and 0.125 ms")["unresolved"] == 1


def test_only_identifiers_of_the_cited_measurement_are_exempt_from_numeric_checks():
    from core.manuscript_contract import check_numeric_bindings
    from core.research_results import validate_registry
    registry = validate_registry([observation(), observation(id="latency-2", run_id="run-2")])
    contract = {"selected_ids": ["latency-1", "latency-2"]}

    def check(subject):
        text = f"{subject} reported 0.125 s [observation:latency-1]."
        return check_numeric_bindings(text, registry, contract)

    assert check("In exp-1, run-1 (latency-1)")["checked"] == 1
    for label in ("run-2", "latency-2", "exp-3", "other-latency-1", "latency-1.5",
                  "latency-1 and 7 samples", "latency-1 at 9 ms"):
        assert check(label)["unresolved"] == 1, label


def test_identifier_suffix_cannot_supply_the_value_of_a_measurement():
    from core.manuscript_contract import check_numeric_bindings
    from core.research_results import validate_registry
    registry = validate_registry([observation(value="1")])
    for label in ("latency-1", "run-1", "exp-1", "unrelated-1"):
        result = check_numeric_bindings(f"{label} s [observation:latency-1].",
                                        registry, {"selected_ids": ["latency-1"]})
        assert not result["passed"], label
        assert result["issues"][0]["code"] == "numeric_mismatch"


def test_signed_values_and_plain_numbers_are_not_masked_as_identifiers():
    from core.manuscript_contract import check_numeric_bindings
    from core.research_results import validate_registry
    registry = validate_registry([observation(value="-1", run_id="42")])
    contract = {"selected_ids": ["latency-1"]}
    text = "-1 s [observation:latency-1]."
    assert check_numeric_bindings(text, registry, contract)["checked"] == 1
    assert check_numeric_bindings("42 samples at " + text, registry, contract)["unresolved"] == 1


def test_trial_marker_is_not_a_number_or_support_for_a_measurement():
    from core.manuscript_contract import check_numeric_bindings
    registry, approval = approved()
    assert not check_numeric_bindings("Scope is limited [trial:0].", registry, approval)["detected"]
    assert check_numeric_bindings("Latency was 0.125 s [trial:0].", registry, approval)["unresolved"] == 1


@pytest.mark.parametrize("marker", ["[Trial:0]", "[TRIAL:0]", "[tRiAl:0]"])
def test_trial_marker_case_does_not_hide_nearby_numbers(marker):
    from core.manuscript_contract import check_numeric_bindings
    registry, approval = approved()
    assert check_numeric_bindings(f"Limited scope {marker}.", registry, approval)["detected"] == 0
    assert check_numeric_bindings(f"Latency was 42 ms {marker}.", registry, approval)["unresolved"] == 1


@pytest.mark.parametrize("marker", ["[trial:1]", "[Trial:2]", "[trial:00]", "[trial:0](link)"])
def test_unbound_trial_numbers_are_not_hidden(marker):
    from core.manuscript_contract import check_numeric_bindings
    from core.research_results import validate_registry
    rows = [observation(), observation(id="latency-2", run_id="run-2"),
            observation(id="latency-3", run_id="run-3", dataset="another")]
    registry = validate_registry(rows)
    contract = {"selected_ids": ["latency-1", "latency-2"]}
    assert check_numeric_bindings(f"Limited scope {marker}.", registry, contract)["unresolved"] == 1
    contract["selected_ids"].append("latency-3")
    assert check_numeric_bindings("Limited scope [Trial:1].", registry, contract)["detected"] == 0


@pytest.mark.parametrize("space", ["\u202f", "\u00a0", "\u2009"])
def test_typeset_spacing_keeps_numeric_checks_strict(space):
    from core.manuscript_contract import check_numeric_bindings
    registry, approval = approved()

    def check(value):
        return check_numeric_bindings(f"Latency was {value} [observation:latency-1].", registry, approval)

    assert check(f"0.125{space}s")["checked"] == 1
    for suffix in ("ms", "squared", "s/step", "\ns"):
        assert not check(f"0.125{space}{suffix}")["passed"]
    assert not check(f"0.12{space}s")["passed"]
    assert check(f"0.125{space}s with batch size 4")["unresolved"] == 1


@pytest.mark.parametrize("unit,expanded", [("s", "seconds"), ("ms", "milliseconds"), ("us", "microseconds")])
def test_single_abstract_preserves_exact_decimal_citation_and_duration_scale(unit, expanded):
    from core.crew_results import render_duration_abstract
    binding = f"0.125 {unit} [observation:latency-1]"
    slots = {"{{measurement:latency-1}}": binding}
    draft = f"## Abstract\nThe measurement was 0.125\u202f{expanded} [observation:latency-1]."
    assert render_duration_abstract(draft, slots).endswith(binding + ".")
    for wrong in ("10.125", "+0.125", "−0.125", "0.1250", "1,0.125"):
        with pytest.raises(ValueError):
            render_duration_abstract(draft.replace("0.125", wrong), slots)
    for wrong in ("minutes", "Seconds", "ms" if unit != "ms" else "s"):
        with pytest.raises(ValueError):
            render_duration_abstract(draft.replace(expanded, wrong), slots)
    with pytest.raises(ValueError):
        render_duration_abstract(draft.replace("latency-1", "latency-2"), slots)


def test_duration_abstract_distinguishes_claimed_records_from_proposed_trials():
    from core.crew_results import render_duration_abstract
    slots = {"{{measurement:latency-1}}": "0.125 s [observation:latency-1]"}
    root = "## Abstract\nThe reported duration was {{measurement:latency-1}}. "
    for claim in ("Two latency records exist.", "The study examined several independent trials.",
                  "Multiple measurements were reported."):
        with pytest.raises(ValueError, match="Only one reported observation"):
            render_duration_abstract(root + claim, slots)
    for proposal in ("Multiple trials are needed.", "A future study could compare two experiments.",
                     "No evidence indicates that two trials were reported."):
        assert proposal in render_duration_abstract(root + proposal, slots)


def test_single_duration_token_keeps_precision_and_never_offers_subtraction():
    from core import crew_results as results, manuscript_contract as M, research_results as R
    row = observation(value="12.00", unit="ms")
    evidence = {"imported_observations": [row], "difference_sentence": None,
                "observation_markers": {"latency-1": "[observation:latency-1]"}}
    slots = results.duration_slots(evidence, "Results")
    assert slots == {"{{measurement:latency-1}}": "12.00 ms [observation:latency-1]"}
    assert slots == results.duration_slots(evidence, "Abstract")
    assert not results.duration_slots({**evidence, "observation_markers": {}}, "Results")
    assert not results.duration_slots({**evidence, "difference_sentence": "stale"}, "Results")
    assert "{{difference}}" not in results.duration_instructions(slots)
    abstract = results.duration_instructions(slots, "Abstract")
    assert "150-220-word paragraph" in abstract
    assert "using the token once" in abstract and "{{measurement:latency-1}}" in abstract
    assert "Elsewhere" not in abstract and "{{difference}}" not in abstract
    assert "150-220" not in results.duration_instructions(slots, "Results")
    with pytest.raises(ValueError):
        results.render_duration_slots("{{difference}}", slots)
    with pytest.raises(ValueError):
        results.render_duration_slots("{{measurement:other}}", slots)
    prose = results.render_duration_slots("Latency was {{measurement:latency-1}}.", slots)
    registry = R.validate_registry([row])
    contract = {"selected_ids": [row["id"]]}
    assert M.check_numeric_bindings(prose, registry, contract)["checked"] == 1
    assert not M.check_numeric_bindings(prose.replace(" ms ", " s "), registry, contract)["passed"]


@pytest.mark.parametrize("change", [
    {"trial_status": "failed"}, {"aggregation": "mean"}, {"value": None}, {"value": "nan"},
    {"unit": "ms/s"}, {"id": "bad--id"}, {"value": "1e4"},
])
def test_single_duration_token_requires_an_eligible_measurement(change):
    from core import crew_results as results
    row = observation(**change)
    packet = {"imported_observations": [row], "difference_sentence": None,
              "observation_markers": {row["id"]: f"[observation:{row['id']}]"}}
    assert not results.duration_slots(packet, "Results")


def test_section_tokens_render_only_approved_pair_before_numeric_validation():
    from core import crew_results as results, research_results as R, manuscript_contract as M
    rows = [observation(), observation(id="latency-2", run_id="run-2", value="0.100")]
    evidence = {"imported_observations": rows, "difference_sentence": R.difference_sentence(rows)}
    slots = results.duration_slots(evidence, "4. Results and Discussion")
    assert "{{difference}}" in results.duration_instructions(slots)
    assert "{{difference}}" not in results.duration_instructions(results.duration_slots(evidence, "Abstract"))
    same = "{{measurement:latency-1}} [observation:latency-1]"
    assert results.render_duration_slots(same, slots) == "0.125 s [observation:latency-1]"
    other = "{{measurement:latency-1}} [observation:latency-2]"
    assert results.render_duration_slots(other, slots).endswith("[observation:latency-1] [observation:latency-2]")
    report = results.render_duration_slots(
        "Reported {{measurement:latency-1}} and {{measurement:latency-2}}.\n\n{{difference}}", slots)
    assert report.endswith(evidence["difference_sentence"])
    assert report.count("[observation:") == 4 and "{{" not in report
    checks = M.check_numeric_bindings(report, R.validate_registry(rows), {"selected_ids": [r["id"] for r in rows]})
    assert checks["checked"] == 3 and not checks["unresolved"]
    with pytest.raises(ValueError):
        results.render_duration_slots("{{measurement:other}}", slots)
    with pytest.raises(ValueError):
        results.render_duration_slots("{{difference}}", results.duration_slots(evidence, "Abstract"))
    assert not results.duration_slots({**evidence, "imported_observations": rows[:1]}, "Results")
    assert not results.duration_slots({**evidence, "difference_sentence": "Unverified"}, "Results")


def test_exact_subtraction_requires_both_ordered_operands_and_no_extra_claim():
    from core import research_results as R, manuscript_contract as M
    rows = [observation(), observation(id="latency-2", run_id="run-2", value="0.100")]
    registry = R.validate_registry(rows)
    both = {"selected_ids": ["latency-1", "latency-2"]}
    sentence = R.difference_sentence(rows)
    assert sentence.endswith("= 0.025 s.")
    assert R.difference_sentence(rows[::-1]).endswith("= -0.025 s.")
    assert M.check_numeric_bindings(sentence, registry, both)["checked"] == 1
    assert M.check_numeric_bindings(sentence + " Another value was 3 ms.", registry, both)["unresolved"] == 1
    assert not M.check_numeric_bindings(sentence, registry, {"selected_ids": ["latency-1"]})["passed"]
    for wrong in ("0.024 s.", "0.025 ms.", "0.025 s, showing 99% superiority.", "0.0250 s."):
        changed = sentence.replace("0.025 s.", wrong)
        assert not M.check_numeric_bindings(changed, registry, both)["passed"]


@pytest.mark.parametrize("changes", [
    {"trial_status": "failed"}, {"unit": "ms"}, {"metric": "time"}, {"run_id": "run-1"},
    {"aggregation": "mean"}, {"conditions": {}}, {"split": "train"}, {"experiment_id": "other"},
    {"dataset": "different"}, {"id": "latency-1"}, {"value": None},
])
def test_incompatible_records_cannot_supply_a_difference(changes):
    from core.research_results import difference_sentence
    other = observation(id="latency-2", run_id="run-2", value="0.100")
    assert difference_sentence([observation(), {**other, **changes}]) is None


def test_numeric_labels_tables_and_caption_findings_stay_scoped():
    from core.manuscript_contract import check_numeric_bindings
    r,a=approved(); contract={'selected_ids':a['selected_ids'],'tables':{},'figures':{}}
    result=check_numeric_bindings('Latency was 0.125 s [observation:latency-1].\n\nAnother result is 42 ms [1].',r,contract)
    assert result['checked']==1 and result['unresolved']>=1 and not result['exhaustive']
    wrong=check_numeric_bindings('Latency was 0.126 s [observation:latency-1].\n\n| Metric | Value |\n|---|---|\n| latency | 9 |\n\n![Observed 9 s](unknown.png)',r,contract)
    assert {'numeric_mismatch','unbound_numeric_table','unbound_figure'} <= {i['code'] for i in wrong['issues']}


@pytest.mark.parametrize("separator", [". Candidate", "; candidate", ", and candidate"])
def test_adjacent_observations_cannot_borrow_each_others_values(separator):
    from core.manuscript_contract import check_numeric_bindings
    from core.research_results import validate_registry
    registry = validate_registry([observation(), observation(id="latency-2", run_id="run-2", value="0.100")])
    contract = {"selected_ids": ["latency-1", "latency-2"]}
    def check(first, second):
        text = (f"Baseline took {first} s [observation:latency-1]{separator} "
                f"took {second} s [observation:latency-2].")
        return check_numeric_bindings(text, registry, contract)
    assert check("0.125", "0.100")["passed"]
    swapped = check("0.100", "0.125")
    assert not swapped["passed"]
    errors = [issue["code"] for issue in swapped["issues"] if issue["severity"] == "error"]
    assert errors == ["numeric_mismatch", "numeric_mismatch"]
    setup = "Latency was 0.125 s. Batch size was 1 [observation:latency-1]."
    assert not check_numeric_bindings(setup, registry, contract)["passed"]
    grouped = "The two latencies were 0.125 s and 0.100 s [observation:latency-1] [observation:latency-2]."
    assert check_numeric_bindings(grouped, registry, contract)["passed"]
