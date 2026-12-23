"""Source-only measurement regressions. All votes and archives here are invented."""
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

APP = str(Path(__file__).resolve().parents[1])
if APP not in sys.path:
    sys.path.insert(0, APP)

from benchmarks.replication import measurement_history, measurements


def votes():
    humans, judges = [], []
    for turn, qid, choices in ((1, 1, "aa-"), (1, 2, "abb"), (2, 1, "aab"), (2, 2, "ab-")):
        for i, choice in enumerate(choices):
            humans.append(dict(turn=turn, question_id=qid, model_a="A", model_b="B", judge=f"expert{i}",
                               winner="tie" if choice == "-" else f"model_{choice}"))
        # The model order is reversed: A wins turn 1, B wins turn 2.
        judges.append(dict(turn=turn, question_id=qid, model_a="B", model_b="A",
                           winner="model_b" if turn == 1 else "model_a"))
    return humans, judges


def aggregate_rows():
    # Counted by hand, not from reconstruct() or render(). With two questions the
    # percentile endpoints are the two single-question rates (draw AA or BB).
    rows = []
    for group, turn, setup, agree, eligible, low, high in (
        ("GPT4/human", 1, "S1", 3, 6, 1/3, 2/3),
        ("GPT4/human", 1, "S2", 3, 5, 1/3, 1),
        ("GPT4/human", 2, "S1", 2, 6, 1/3, 1/3),
        ("GPT4/human", 2, "S2", 2, 5, 1/3, 1/2),
        ("Human/human", 1, "S1", 2, 6, 1/3, 1/3),
        ("Human/human", 1, "S2", 2, 4, 1/3, 1),
        ("Human/human", 2, "S1", 1, 6, 0, 1/3),
        ("Human/human", 2, "S2", 1, 4, 0, 1/3),
    ):
        rows.append(dict(group=group, turn=turn, setup=setup, agree=agree, eligible=eligible,
                         agreement_percent=100 * agree / eligible, excluded_from_S1=6 - eligible,
                         s1_retention_percent=100 * eligible / 6, question_count=2,
                         question_bootstrap_low=100 * low, question_bootstrap_high=100 * high))
    return rows


@pytest.mark.parametrize("corruption,reason", [
    ("none", None), ("coherent_wrong_counts", "counts"), ("swapped_group", "invalid row"),
    ("missing_cell", "missing cells"), ("bad_fraction", "fraction"),
    ("bad_inverse", "fraction"), ("bad_verbal", "fraction"),
])
def test_article_table_is_checked_against_independent_data(corruption, reason):
    from core.crew_results import render

    rows = aggregate_rows()
    measured = measurements.reconstruct(*votes())
    assert measurements.matches(rows, measured)
    text = "## 5. Results\n\n" + render({"metrics": {"rows": rows}}) + "\n\nAgreement is 3/6 (50.00%)."
    article = measurements.article_cases(text, rows[0])[corruption]
    assert (article != text) == (corruption != "none")
    if corruption == "coherent_wrong_counts":
        assert "3 / 7 | 42.86" in article
    failures = measurements.check_text(article, measured)
    if reason is None:
        assert not failures
    else:
        assert reason in failures


def archive(root, problem="valid"):
    """Create an offline bundle with different turn labels from the default test."""
    from core.crew_results import render

    rows = aggregate_rows()
    humans, judges = votes()
    for row in rows + humans + judges:
        row["turn"] = 3 - row["turn"]
    hashes = {}

    def put(name, value):
        data = (value if isinstance(value, str) else json.dumps(value)).encode()
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        hashes[name] = sha256(data).hexdigest()
        return hashes[name]

    sources, frozen = [], []
    for name, group in (("human_judgments.jsonl", humans), ("gpt4_pair_judgments.jsonl", judges)):
        data = "\n".join(map(json.dumps, group))
        path = f"data/{name}"
        sources.append(dict(path=path, sha256=put(path, data)))
        frozen.append(dict(**sources[-1], snapshot=path, bytes=len(data.encode())))
        put("run/" + path, data)
        put("workdir/" + path, data)
    put("source_manifest.json", {"files": sources})
    put("run/00_workspace_inputs.json", frozen)
    code = put("run/04_experiment.py", "inert placeholder, not a program")
    put("run/04c_code_conformance.json", dict(approved=True, code_sha256=code))
    results = dict(ran=True, backend="wsl", metrics={"rows": rows})
    digest = put("run/05_results.json", results)
    if problem == "stale_binding":
        put("run/05_results.json", json.dumps(results) + "\n")  # Repinned, same values, different bytes.
    report = render(results)
    if problem == "unmeasured_ratio":
        report += "\nAgreement is 5/6 (83.33%)."  # Correct arithmetic, absent pair.
    put("run/08_report.md", report)
    inputs = [{k: v for k, v in item.items() if k != "path"} for item in frozen]
    bindings = dict(code_sha256=code, results_sha256=digest,
                    input_manifest_sha256=sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest())
    keys = ("group", "turn", "setup")
    cells = [dict({k: r[k] for k in keys}, fresh_measurements={k: v for k, v in r.items() if k not in keys})
             for r in rows]
    if problem == "wrong_expected_cell":
        cells[0]["fresh_measurements"]["agree"] += 1
    put("run/lab_independent_verification.json", dict(all_checks_pass=True, bindings=bindings, cells=cells))
    return hashes


@pytest.mark.parametrize("problem,status,message", [
    ("valid", 0, "7 rendering cases"),
    ("missing_manifest", 2, "measurement_manifest.json"),
    ("wrong_pin", 2, "SHA-256 mismatch"),
    ("missing_expected_hash", 2, "lab_independent_verification.json"),
    ("missing_expected_file", 2, "lab_independent_verification.json"),
    ("wrong_snapshot", 2, "SHA-256 mismatch"),
    ("outside_root", 2, "Invalid archive path"),
    ("stale_binding", 2, "mismatched bindings"),
    ("wrong_expected_cell", 2, "differ from fresh reconstruction"),
    ("unmeasured_ratio", 1, "failed:"),
])
def test_history_command(tmp_path, capsys, problem, status, message):
    hashes = archive(tmp_path, problem)
    expected = "run/lab_independent_verification.json"
    if problem == "missing_expected_hash":
        del hashes[expected]  # A file on disk without a trusted digest must not count.
    elif problem == "missing_expected_file":
        (tmp_path / expected).unlink()
    elif problem == "wrong_snapshot":
        (tmp_path / "workdir/data/human_judgments.jsonl").write_bytes(b"changed")
    elif problem == "outside_root":
        hashes["../outside"] = "0" * 64

    manifest = json.dumps(dict(schema=1, files=hashes)).encode()
    if problem != "missing_manifest":
        (tmp_path / "measurement_manifest.json").write_bytes(manifest)
    pin = "0" * 64 if problem == "wrong_pin" else sha256(manifest).hexdigest()
    assert measurement_history.main(["--root", str(tmp_path), "--manifest-sha256", pin]) == status
    output = capsys.readouterr()
    assert message in (output.err if status else output.out)
    if status == 2:
        assert output.err.startswith("blocked:")
