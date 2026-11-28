"""Solver interface — every strategy returns the same shape.

This is the seam the Data Science analysis reads from: answer_source lets
you tell a platform-revealed answer apart from a model-generated one, and
confidence is what you correlate against Result in the notebook.
"""
from dataclasses import dataclass
from typing import Any


@dataclass
class SolveResult:
    proposed_answer: str
    answer_source: str       # "platform" | "model" | "deterministic"
    confidence: float | None
    strategy: str
    model_tool: str
    meta: dict[str, Any]


class Solver:
    strategy_name: str = "base"

    def solve(self, question: dict) -> SolveResult:
        raise NotImplementedError
