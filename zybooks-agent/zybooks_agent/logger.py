"""SQLite logging — one row per attempt, matching the assignment's Field schema."""
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    chapter_code TEXT NOT NULL,
    question_type TEXT NOT NULL,
    question_text TEXT,
    strategy TEXT,
    model_tool TEXT,
    proposed_answer TEXT,
    result TEXT,                 -- correct | incorrect | error | unknown | pre_completed
    attempts INTEGER,
    response_time_ms INTEGER,
    confidence REAL,
    error_type TEXT,             -- extraction | reasoning | browser | api | null
    answer_source TEXT,          -- 'platform' (Show Answer) | 'model' | 'deterministic'
    raw_meta TEXT,               -- JSON blob for anything extra
    created_at REAL
);
"""


@dataclass
class Attempt:
    session_id: str
    chapter_code: str
    question_type: str
    question_text: str = ""
    strategy: str = ""
    model_tool: str = ""
    proposed_answer: str = ""
    result: str = "unknown"
    attempts: int = 1
    response_time_ms: int = 0
    confidence: float | None = None
    error_type: str | None = None
    answer_source: str = ""
    raw_meta: dict = field(default_factory=dict)


class AttemptLog:
    def __init__(self, db_path: str):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        with self._conn() as conn:
            conn.execute(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def record(self, attempt: Attempt) -> int:
        row = asdict(attempt)
        row["raw_meta"] = json.dumps(row["raw_meta"])
        row["created_at"] = time.time()
        with self._conn() as conn:
            cur = conn.execute(
                """INSERT INTO attempts
                   (session_id, chapter_code, question_type, question_text, strategy,
                    model_tool, proposed_answer, result, attempts, response_time_ms,
                    confidence, error_type, answer_source, raw_meta, created_at)
                   VALUES (:session_id, :chapter_code, :question_type, :question_text,
                           :strategy, :model_tool, :proposed_answer, :result, :attempts,
                           :response_time_ms, :confidence, :error_type, :answer_source,
                           :raw_meta, :created_at)""",
                row,
            )
            return cur.lastrowid

    def to_dataframe(self):
        import pandas as pd

        with self._conn() as conn:
            return pd.read_sql_query("SELECT * FROM attempts", conn)
