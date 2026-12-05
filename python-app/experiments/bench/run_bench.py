"""Redirect the retired weighted self-score runner to frozen LabsPaperBench."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def main():
    print("The weighted self-score harness has been retired. Use frozen benchmark cases and matched baselines.")
    print("Offline: python benchmarks/labs/benchmark.py validate")
    print("Live:    python benchmarks/labs/benchmark.py run --track pipeline --variant labs --output PATH")
    print("Compare: python benchmarks/labs/benchmark.py compare LABS_PATH BASELINE_PATH --output PATH")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
