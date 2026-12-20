"""Reviewed local profiles only; never implies job approval or runtime availability.

A profile is a reproducible image selection, not an execution permission.
The isolated runner still diagnoses the local image and requires exact per-job
approval. No mutable registry tags or model-controlled image input are exposed.
"""
from dataclasses import dataclass

@dataclass(frozen=True)
class ExperimentProfile:
    key: str
    label: str
    image_digest: str
    packages: tuple[tuple[str, str], ...]
    notes: str

STDLIB_IMAGE = 'sha256:e2e3f8075cfb9ee35a0d101b642df44438e253c1572faa42828d801e6694ae7a'
ML_CPU_IMAGE = 'sha256:e4f69e26359bf41295da52656c9242ee4c6d5a7c954fae13f093cd7f7ce68964'

EXPERIMENT_PROFILES = (
    ExperimentProfile('stdlib', 'Python standard library', STDLIB_IMAGE, (),
                      'Python 3.12.16; no third-party ML packages.'),
    ExperimentProfile('ml-cpu', 'CPU ML: NumPy / SciPy / sklearn / pandas', ML_CPU_IMAGE,
                      (('numpy','2.2.6'),('scipy','1.15.3'),('scikit-learn','1.6.1'),('pandas','2.2.3'),
                       ('joblib','1.5.1'),('threadpoolctl','3.6.0'),('python-dateutil','2.9.0.post0'),
                       ('six','1.17.0'),('pytz','2025.2'),('tzdata','2025.2')),
                      'CPython 3.12 Linux amd64; one BLAS/OpenMP thread. No GPU or matplotlib. '
                      'Fixed synthetic dependency smoke verified 2026-12-20, not a scientific benchmark.'),
)
