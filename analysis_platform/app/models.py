from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class ParsedProject:
    name: str
    repo_url: str
    branch: str | None = None


@dataclass(slots=True)
class SnapshotAnalysis:
    pythonic: dict[str, int]
    refactorable_pythonic: dict[str, int]
    ml_smells: dict[str, int]
    python_specific_smells: dict[str, int]
    control_metrics: dict[str, int | float]
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        pythonic_total = sum(self.pythonic.values())
        refactorable_total = sum(self.refactorable_pythonic.values())
        ml_total = sum(self.ml_smells.values())
        dpy_total = sum(self.python_specific_smells.values())
        return {
            "pythonic": self.pythonic,
            "refactorable_pythonic": self.refactorable_pythonic,
            "ml_smells": self.ml_smells,
            "python_specific_smells": self.python_specific_smells,
            "control_metrics": self.control_metrics,
            "summary": {
                "pythonic_total": pythonic_total,
                "refactorable_total": refactorable_total,
                "ml_smell_total": ml_total,
                "python_specific_total": dpy_total,
            },
            "metadata": self.metadata,
        }
