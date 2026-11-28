"""Multiple choice -> reasoning model (DeepSeek chat)."""
import json

from openai import OpenAI

from .base import SolveResult, Solver
from ..llm_client import chat

_SYSTEM = (
    "You answer multiple-choice questions. Reply with strict JSON: "
    '{"choice_index": <int>, "confidence": <float 0-1>, "reasoning": "<short>"}. '
    "choice_index is 0-based into the given choices list."
)


class MultipleChoiceSolver(Solver):
    strategy_name = "reasoning_model"

    def __init__(self, client: OpenAI):
        self.client = client

    def solve(self, question: dict) -> SolveResult:
        user = json.dumps({"prompt": question["prompt"], "choices": question["choices"]})
        raw = chat(self.client, _SYSTEM, user, response_format={"type": "json_object"})
        parsed = json.loads(raw)
        idx = parsed["choice_index"]
        return SolveResult(
            proposed_answer=question["choices"][idx],
            answer_source="model",
            confidence=float(parsed.get("confidence", 0.5)),
            strategy=self.strategy_name,
            model_tool="deepseek-chat",
            meta={"choice_index": idx, "reasoning": parsed.get("reasoning", "")},
        )


class NaiveGuessSolver(Solver):
    """No reasoning, no API call — always guesses the first remaining choice.

    Only for exercising the browser-interaction pipeline (submit -> wait for
    feedback -> read result -> retry with narrowed choices) without an LLM
    key. Never mistake this for a real strategy; it's logged with its own
    distinct strategy_name so it can't be confused with MultipleChoiceSolver
    output in the data."""
    strategy_name = "naive_guess_no_llm"

    def solve(self, question: dict) -> SolveResult:
        guess = question["choices"][0]
        return SolveResult(
            proposed_answer=guess,
            answer_source="deterministic",
            confidence=None,
            strategy=self.strategy_name,
            model_tool="none",
            meta={"note": "plumbing test only, no reasoning involved"},
        )
