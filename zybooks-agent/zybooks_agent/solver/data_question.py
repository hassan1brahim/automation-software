"""Data/table questions -> pandas, not an LLM, when the question is computable.

Extraction gives us table_html; if the question asks for something a
dataframe operation answers directly (mean, max, count, filter) we compute
it exactly instead of asking a model to eyeball a table.
"""
import pandas as pd

from .base import SolveResult, Solver


class DataQuestionSolver(Solver):
    strategy_name = "pandas_compute"

    def solve(self, question: dict) -> SolveResult:
        tables = pd.read_html(question["table_html"])
        df = tables[0]
        op = question.get("operation", "describe")
        column = question.get("column")

        if op == "mean" and column:
            result = df[column].mean()
        elif op == "max" and column:
            result = df[column].max()
        elif op == "count":
            result = len(df)
        else:
            result = df.describe().to_dict()

        return SolveResult(
            proposed_answer=str(result),
            answer_source="deterministic",
            confidence=1.0,
            strategy=self.strategy_name,
            model_tool="pandas",
            meta={"operation": op, "column": column},
        )
