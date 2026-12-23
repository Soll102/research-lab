"""Launch the source desktop with the optional benchmark tools registered."""
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.labs.comparison import compare_runs
from benchmarks.labs.pipeline_bench_ui import PipelineBenchmarkPanel
from benchmarks.research import quality


class BenchmarkTools:
    create_panel = PipelineBenchmarkPanel
    quality_reader = quality
    compare = staticmethod(compare_runs)


if __name__ == "__main__":
    from app import main
    main(benchmark_tools=BenchmarkTools())
