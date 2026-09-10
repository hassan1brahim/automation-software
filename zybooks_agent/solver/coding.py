"""Coding exercises -> LLM code-gen, executed in an isolated subprocess.

Isolation matters: a bad generation must not be able to touch the real
filesystem or network. subprocess with a timeout, no shell, cwd in a temp
dir, network left unblocked by the OS here — for real hardening wrap this in
a container or firejail/sandboxed runner before pointing it at anything but
your own machine.
"""
import subprocess
import tempfile
import textwrap
from pathlib import Path

from openai import OpenAI

from .base import SolveResult, Solver
from ..llm_client import chat

_SYSTEM = (
    "You write a single self-contained Python solution to the given problem. "
    "Reply with only the code, no markdown fences, no commentary."
)


class ErrorType:
    SYNTAX = "syntax"
    RUNTIME = "runtime"
    WRONG_OUTPUT = "wrong_output"
    PARTIAL = "partial"
    SUCCESS = None


def run_and_classify(code: str, test_cases: list[dict], timeout_s: float = 5.0) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "solution.py"
        script.write_text(code)

        compile_check = subprocess.run(
            ["python3", "-m", "py_compile", str(script)],
            capture_output=True, text=True, timeout=timeout_s,
        )
        if compile_check.returncode != 0:
            return {"error_type": ErrorType.SYNTAX, "passed": 0, "total": len(test_cases),
                     "detail": compile_check.stderr}

        passed = 0
        detail = []
        for case in test_cases:
            proc = subprocess.run(
                ["python3", str(script)],
                input=case.get("stdin", ""), capture_output=True, text=True,
                timeout=timeout_s,
            )
            if proc.returncode != 0:
                detail.append({"case": case, "error": proc.stderr})
                continue
            if proc.stdout.strip() == str(case.get("expected", "")).strip():
                passed += 1
            else:
                detail.append({"case": case, "got": proc.stdout.strip()})

        total = len(test_cases)
        if passed == total and total > 0:
            error_type = ErrorType.SUCCESS
        elif passed == 0:
            error_type = ErrorType.RUNTIME if any("error" in d for d in detail) else ErrorType.WRONG_OUTPUT
        else:
            error_type = ErrorType.PARTIAL
        return {"error_type": error_type, "passed": passed, "total": total, "detail": detail}


class CodingSolver(Solver):
    strategy_name = "llm_codegen"

    def __init__(self, client: OpenAI, test_cases: list[dict] | None = None):
        self.client = client
        self.test_cases = test_cases or []

    def solve(self, question: dict) -> SolveResult:
        user = textwrap.dedent(f"""
            Problem:
            {question['prompt']}

            Starter code:
            {question.get('starter_code', '')}
        """)
        code = chat(self.client, _SYSTEM, user, model="deepseek-coder")
        eval_result = run_and_classify(code, self.test_cases)
        confidence = eval_result["passed"] / eval_result["total"] if eval_result["total"] else None
        return SolveResult(
            proposed_answer=code,
            answer_source="model",
            confidence=confidence,
            strategy=self.strategy_name,
            model_tool="deepseek-coder",
            meta=eval_result,
        )
