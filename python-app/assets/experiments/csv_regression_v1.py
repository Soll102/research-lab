"""AI Labs fixed one-feature OLS recipe v1. Only local CSV and fixed JSON settings."""
import csv
import json
import math
import random
from statistics import fmean


def fit(rows, seed, test_percent):
    # Shuffled deterministic order within the selected pinned Python runtime.
    indices = list(range(len(rows)))
    random.Random(seed).shuffle(indices)
    test_count = max(2, len(rows) * test_percent // 100)
    test = [rows[i] for i in indices[:test_count]]
    train = [rows[i] for i in indices[test_count:]]
    x_bar, y_bar = fmean(x for x, _ in train), fmean(y for _, y in train)
    denominator = math.fsum((x - x_bar)**2 for x, _ in train)
    constant_feature = denominator == 0
    slope = 0.0 if constant_feature else math.fsum(
        (x - x_bar) * (y - y_bar) for x, y in train) / denominator
    intercept = y_bar - slope * x_bar
    errors = [slope*x + intercept - y for x, y in test]
    mean_errors = [y_bar - y for _, y in test]
    test_mean = fmean(y for _, y in test)
    sst = math.fsum((y-test_mean)**2 for _, y in test)
    sse = math.fsum(e**2 for e in errors)
    return {"schema": 1, "recipe": "csv-linear-regression-v1", "seed": seed,
            "test_percent": test_percent, "train_rows": len(train), "test_rows": len(test),
            "slope": slope, "intercept": intercept, "constant_train_feature": constant_feature,
            "row_order_split": "seeded random holdout, not suitable for time-ordered evaluation",
            "mse": sse/len(test), "mae": fmean(abs(e) for e in errors),
            "r2": 1.0-sse/sst if sst else None,
            "mean_baseline_mse": fmean(e**2 for e in mean_errors),
            "mean_baseline_mae": fmean(abs(e) for e in mean_errors)}


def main():
    with open("inputs/parameters.json", encoding="utf-8") as stream:
        settings = json.load(stream)
    if set(settings) != {"feature", "target", "seed", "test_percent"}:
        raise ValueError("Wrong recipe parameters")
    seed, ratio = settings["seed"], settings["test_percent"]
    if type(seed) is not int or not 0 <= seed <= 65535 or type(ratio) is not int or not 10 <= ratio <= 40:
        raise ValueError("Recipe parameter out of bounds")
    with open("inputs/dataset.csv", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader)
        ix, iy = header.index(settings["feature"]), header.index(settings["target"])
        if ix == iy or len(header) != len(set(header)) or not 2 <= len(header) <= 24:
            raise ValueError("Invalid CSV header")
        rows = []
        for row in reader:
            if len(rows) >= 10000 or len(row) != len(header):
                raise ValueError("Invalid CSV shape")
            x, y = float(row[ix]), float(row[iy])
            if not all(math.isfinite(v) and abs(v) <= 1e12 for v in (x, y)):
                raise ValueError("Selected CSV cells need bounded finite numbers")
            rows.append((x, y))
    if len(rows) < 8:
        raise ValueError("At least eight CSV rows are required")
    result = fit(rows, seed, ratio)
    with open("metrics.json", "w", encoding="utf-8") as stream:
        json.dump(result, stream, allow_nan=False, sort_keys=True, indent=2)
    print("Fixed CSV regression completed. Metrics: metrics.json")


if __name__ == "__main__":
    main()
