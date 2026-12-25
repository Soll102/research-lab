"""Synthetic Labs workspaces for isolation, review and revision tests."""
from dataclasses import dataclass
import json
from pathlib import Path

from research_fixtures import observation


REPEATED_CLAIM = "The sample was measured locally [1]."
WRONG_UNIT_CLAIM = "The latency was 12 seconds [1]."
CORRECT_UNIT_CLAIM = "The latency was 12 ms [1]."


@dataclass(frozen=True)
class SprintProject:
    base: Path
    project_id: str
    question: str
    draft: str
    claim: str
    unit: str
    value: str = "12"
    observation_id: str = "latency-1"


def _write_project(sample: SprintProject, note: str) -> None:
    # Refuse to reuse a populated workspace. The draft is a review target,
    # not an approved material or an input to the writing model.
    sample.base.mkdir()
    (sample.base / "data").mkdir()
    project = {
        "schema": 1,
        "project_id": sample.project_id,
        "question": sample.question,
        "mode": "paper_from_existing_results",
        "materials": [
            {"id": "idea", "role": "idea", "path": "idea.md"},
            {"id": "measurements", "role": "measurements", "path": "data/trials.jsonl"},
        ],
    }
    row = observation(id=sample.observation_id, dataset=sample.project_id, value=sample.value, unit=sample.unit)
    row.pop("binding")  # The importer binds the measured value to the actual source bytes.
    files = {
        "research_project.json": json.dumps(project),
        "idea.md": note + "\n",
        "data/trials.jsonl": json.dumps(row) + "\n",
        "draft.md": sample.draft,
    }
    for name, text in files.items():
        (sample.base / name).write_bytes(text.encode("utf-8"))


def make_sprint_projects(root: Path) -> tuple[SprintProject, SprintProject]:
    """Create two new sibling workspaces in an existing temporary directory.

    The same magnitude and observation ID deliberately have different units.
    The unit error in B would go undetected if A's measurement were reused.
    """
    orchard = SprintProject(
        base=root / "orchard", project_id="orchard",
        question="What latency was measured in the orchard sample?",
        draft=("# Orchard 🌱\n\n## Methods\n\n" + REPEATED_CLAIM +
               "\n\n## Limitations\n\n" + REPEATED_CLAIM + "\n"),
        claim=REPEATED_CLAIM, unit="s",
    )
    harbor = SprintProject(
        base=root / "harbor", project_id="harbor",
        question="What latency was measured in the harbor sample?",
        draft=f"# Harbor\n\n## Results\n\n{WRONG_UNIT_CLAIM}\n",
        claim=WRONG_UNIT_CLAIM, unit="ms",
    )
    _write_project(orchard, "The sample was measured locally. The latency was 12 seconds.")
    _write_project(harbor, CORRECT_UNIT_CLAIM)
    return orchard, harbor
