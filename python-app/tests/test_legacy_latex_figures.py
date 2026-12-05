"""Plain LaTeX export must retain a complete figure environment."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.crew_polish import to_latex


def test_plain_latex_export_with_a_figure_does_not_evaluate_its_environment_name():
    result = to_latex("# Measured results\n\n![Accuracy & latency](figure.png)\n", [], [])
    assert r"\begin{figure}" in result and r"\end{figure}" in result
    assert r"\caption{Accuracy \& latency}" in result
    assert r"\includegraphics[width=0.8\linewidth]{figure.png}" in result
