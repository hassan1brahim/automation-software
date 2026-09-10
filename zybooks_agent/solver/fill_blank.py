"""Fill-in-the-blank -> trigger the platform's own Show Answer reveal.

CONFIRMED structure: `.show-answer-button` reveals
`.zb-explanation.has-explanation.forfeit`, with the correct answer in
`.answers .forfeit-answer`. Per the assignment: the answer's *source* must
be recorded as the platform, not the model, since no reasoning was
involved.

The real reveal-click + fill + Check orchestration lives in run_session.py
(_solve_short_answer_in) since it needs live page timing (a possible
second confirm click, waiting for grading to update) that doesn't fit a
plain Solver.solve(question) call. This class exists for interface
consistency and direct use if only the reveal step is ever needed.
"""
from .base import SolveResult, Solver


class ShowAnswerSolver(Solver):
    strategy_name = "answer_reveal"

    def solve(self, question: dict) -> SolveResult:
        return SolveResult(
            proposed_answer=question.get("revealed_answer", ""),
            answer_source="platform",
            confidence=1.0,
            strategy=self.strategy_name,
            model_tool="zybooks_show_answer",
            meta={},
        )
