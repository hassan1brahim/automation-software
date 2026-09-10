"""Matching -> reasoning model, with a non-LLM fallback purely for testing.

CONFIRMED this is a real semantic-matching task: match a term ("Parameters",
"Function", "Return") to the code fragment it describes. String similarity
(the old difflib approach) has no real signal here — "Parameters" isn't
textually close to `data=car_data, x="weight", y="mpg"` at all — so this
needs the LLM to actually be correct. The non-LLM fallback below exists only
to exercise the drag-and-drop pipeline end to end without a key; expect it
to be wrong on anything but accidental document-order matches.
"""
import json

from openai import OpenAI

from .base import SolveResult, Solver
from ..llm_client import chat

_SYSTEM = (
    "You match each definition to the term it best corresponds to. Reply with "
    'strict JSON: {"assignment": {"<definition text>": "<term text>", ...}}. '
    "Every definition must map to exactly one of the given terms, and every "
    "term must be used exactly once."
)


class MatchingSolver(Solver):
    strategy_name = "reasoning_model"

    def __init__(self, client: OpenAI):
        self.client = client

    def solve(self, question: dict) -> SolveResult:
        terms = [t["text"] for t in question["terms"]]
        definitions = [r["definition_text"] for r in question["rows"]]
        user = json.dumps({"terms": terms, "definitions": definitions})
        raw = chat(self.client, _SYSTEM, user, response_format={"type": "json_object"})
        parsed = json.loads(raw)
        assignment = parsed.get("assignment", {})  # {definition_text: term_text}
        return SolveResult(
            proposed_answer=json.dumps(assignment),
            answer_source="model",
            confidence=0.7,
            strategy=self.strategy_name,
            model_tool="deepseek-chat",
            meta={"assignment": assignment},
        )


class NaiveMatchingSolver(Solver):
    """No reasoning, no API call — pairs terms to definitions in document
    order. Only for exercising the drag mechanics without an LLM key;
    almost certainly semantically wrong, same role as mc.NaiveGuessSolver."""
    strategy_name = "naive_order_no_llm"

    def solve(self, question: dict) -> SolveResult:
        terms = [t["text"] for t in question["terms"]]
        definitions = [r["definition_text"] for r in question["rows"]]
        assignment = dict(zip(definitions, terms))
        return SolveResult(
            proposed_answer=json.dumps(assignment),
            answer_source="deterministic",
            confidence=None,
            strategy=self.strategy_name,
            model_tool="none",
            meta={"assignment": assignment, "note": "plumbing test only, no reasoning involved"},
        )
