"""Read-only reconstruction and article checks. No archived paths or fixture defaults."""
from collections import defaultdict
from itertools import combinations, product
import re


KEYS = set(product(("GPT4/human", "Human/human"), (1, 2), ("S1", "S2")))
FRACTIONS = (
    r"\b(?P<a>\d+)\s*/\s*(?P<n>\d+)\s*\((?P<p>[\d.]+)%\)",
    r"\b(?P<p>[\d.]+)%\s*\((?P<a>\d+)\s*/\s*(?P<n>\d+)\)",
    r"\b(?P<a>\d[\d,]*)\s+(?:agreeing comparisons\s+)?out of\s+"
    r"(?P<n>\d[\d,]*)(?:\s+eligible)?\s*\((?P<p>[\d.]+)%\)",
)


def reconstruct(humans, judges):
    """Match actual winner identities, then bootstrap whole questions across all cells."""
    import numpy as np

    votes = defaultdict(dict)
    for rows, human in ((humans, True), (judges, False)):
        for row in rows:
            voter = row["judge"] if human else "GPT4"
            if human and not voter.startswith("expert"):
                continue
            key = row["turn"], row["question_id"], *sorted((row["model_a"], row["model_b"]))
            if voter in votes[key]:
                raise ValueError("Duplicate vote for a comparison")
            winner = row["winner"]
            votes[key][voter] = "tie" if "tie" in winner else row[winner]

    counts = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for (turn, qid, *_), group in votes.items():
        judge = group.pop("GPT4")
        experts = group.values()
        for label, pairs in (("GPT4/human", product([judge], experts)),
                             ("Human/human", combinations(experts, 2))):
            for a, b in pairs:
                for setup in ("S1", "S2"):
                    if setup == "S2" and "tie" in (a, b):
                        continue
                    tally = counts[label, turn, setup][qid]
                    tally[0] += a == b
                    tally[1] += 1

    if counts.keys() != KEYS:
        raise ValueError("Expected eight group/turn/setup cells")
    qids = sorted({key[1] for key in votes})
    draws = np.random.default_rng(20261106).integers(len(qids), size=(5000, len(qids)))
    measured = {}
    for key, questions in counts.items():
        per_question = np.array([questions[q] for q in qids])
        agree, eligible = map(int, per_question.sum(axis=0))
        numerator, denominator = per_question[draws].sum(axis=1).T
        if not denominator.all():
            raise ValueError("Empty bootstrap denominator")
        low, high = np.percentile(100 * numerator / denominator, [2.5, 97.5])
        s1 = sum(n for _, n in counts[key[0], key[1], "S1"].values())
        measured[key] = dict(agree=agree, eligible=eligible, agreement_percent=100 * agree / eligible,
                             excluded_from_S1=s1 - eligible, question_count=int((per_question[:, 1] > 0).sum()),
                             question_bootstrap_low=float(low), question_bootstrap_high=float(high))
    return measured


def matches(rows, measured):
    """Compare unrounded results or archived independent cells with fresh votes."""
    by_key = {(r["group"], r["turn"], r["setup"]): r for r in rows}
    return (len(rows) == 8 and by_key.keys() == measured.keys() == KEYS
            and all(type(by_key[k].get(f)) in (int, float) and abs(by_key[k][f] - value) < 1e-10
                    for k, cell in measured.items() for f, value in cell.items()))


def check_text(text, measured):
    """Check all nine columns and literal fractions, not the interpretation of prose."""
    seen, failures = set(), []
    for line in text.splitlines():
        if not re.match(r"^\|\s*(?:GPT4/human|Human/human)\s*\|", line):
            continue
        try:
            group, turn, setup, pair, rate, excluded, retained, questions, ci = (
                s.strip() for s in line.strip().strip("|").split("|"))
            key = group, int(turn), setup
            if key in seen or key not in measured:
                raise ValueError("Unknown or repeated cell")
            pair = re.fullmatch(r"(\d+)\s*/\s*(\d+)", pair)
            ci = re.fullmatch(r"([\d.]+)\s*[–-]\s*([\d.]+)", ci)
            if not pair or not ci:
                raise ValueError("Invalid counts or interval")
            agree, eligible = map(int, pair.groups())
            low, high = map(float, ci.groups())
            cell = measured[key]
            s1 = measured[group, int(turn), "S1"]["eligible"]
            counts = (agree, eligible, int(excluded), int(questions))
            rates = (float(rate), float(retained), low, high)
            targets = (cell["agreement_percent"], 100 * cell["eligible"] / s1,
                       cell["question_bootstrap_low"], cell["question_bootstrap_high"])
            seen.add(key)
            if counts != (cell["agree"], cell["eligible"], cell["excluded_from_S1"], cell["question_count"]):
                failures.append("counts")
            if rates != tuple(round(v, 2) for v in targets):
                failures.append("rates")
        except (ValueError, KeyError):
            failures.append("invalid row")
    if seen != KEYS or measured.keys() != KEYS:
        failures.append("missing cells")

    pairs = {(v["agree"], v["eligible"]) for v in measured.values()}
    for pattern in FRACTIONS:
        for m in re.finditer(pattern, text):
            a, n = (int(m[k].replace(",", "")) for k in ("a", "n"))
            if (a, n) not in pairs or not n or float(m["p"]) != round(100 * a / n, 2):
                failures.append("fraction")
    return failures


def article_cases(text, row):
    """Replay the same seven regressions on a synthetic or archived rendering."""
    a, n = row["agree"], row["eligible"]
    original = f"{a} / {n} | {100 * a / n:.2f}"
    wrong = f"{a} / {n + 1} | {100 * a / (n + 1):.2f}"
    return {
        "none": text,
        "coherent_wrong_counts": text.replace(original, wrong, 1),
        "swapped_group": text.replace("| GPT4/human | 1 | S1 |", "| Human/human | 1 | S1 |", 1),
        "missing_cell": "\n".join(line for line in text.splitlines()
                                  if not line.startswith("| Human/human | 2 | S2 |")),
        "bad_fraction": text + f"\n\nAgreement is {a}/{n} ({100 * a / n + 1:.2f}%).",
        "bad_inverse": text + "\n\nAgreement is 66.97% (886/1343).",
        "bad_verbal": text + "\n\nThere were 886 agreeing comparisons out of 1,343 eligible (66.97%).",
    }
