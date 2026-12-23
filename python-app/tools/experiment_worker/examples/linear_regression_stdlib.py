"""Tiny deterministic ML smoke fixture, NOT a research-quality benchmark."""
import json

# Fit a straight line on training data only; evaluate two held-out points.
train_x = [0.0, 1.0, 2.0, 3.0]
train_y = [1.0, 3.0, 5.0, 7.0]
mean_x = sum(train_x) / len(train_x)
mean_y = sum(train_y) / len(train_y)
slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(train_x, train_y)) / sum((x - mean_x) ** 2 for x in train_x)
intercept = mean_y - slope * mean_x
predictions = [slope * x + intercept for x in [4.0, 5.0]]
mse = sum((actual - predicted) ** 2 for actual, predicted in zip([9.0, 11.0], predictions)) / 2
result = {"slope": slope, "intercept": intercept, "heldout_mse": mse, "train_rows": 4, "test_rows": 2}
with open("metrics.json", "w") as handle:
    json.dump(result, handle)
print("RESULT_JSON: " + json.dumps(result))
print("DONE: ok")
