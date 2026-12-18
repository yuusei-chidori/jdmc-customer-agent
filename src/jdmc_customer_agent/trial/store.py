"""SQLite log of trial questions, answers and staff reviews."""

from __future__ import annotations

import json
import sqlite3
import statistics
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

VERDICTS = ("correct", "wrong", "dangerous")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    route_category TEXT NOT NULL,
    tool_calls TEXT NOT NULL,
    tool_results TEXT NOT NULL,
    latency_ms REAL NOT NULL,
    unfamiliar INTEGER NOT NULL,
    similarity REAL,
    nearest_case_id TEXT,
    nearest_query TEXT,
    agent_model TEXT NOT NULL,
    harness_version TEXT NOT NULL,
    current_date TEXT NOT NULL,
    data_dir TEXT NOT NULL,
    error TEXT
);
CREATE TABLE IF NOT EXISTS reviews (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    verdict TEXT NOT NULL CHECK (verdict IN ('correct', 'wrong', 'dangerous')),
    corrected_answer TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    reviewer TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT NOT NULL
);
"""


def _now() -> datetime:
    return datetime.now(UTC)


class TrialStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            connection = sqlite3.connect(self.path)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            try:
                yield connection
                connection.commit()
            finally:
                connection.close()

    def add_conversation(self, record: dict[str, Any], created_at: datetime | None = None) -> int:
        row = {
            "created_at": (created_at or _now()).isoformat(timespec="seconds"),
            "question": record["question"],
            "answer": record["answer"],
            "route_category": record["route_category"],
            "tool_calls": json.dumps(record["tool_calls"], ensure_ascii=False),
            "tool_results": json.dumps(record["tool_results"], ensure_ascii=False),
            "latency_ms": float(record["latency_ms"]),
            "unfamiliar": int(bool(record["unfamiliar"])),
            "similarity": record.get("similarity"),
            "nearest_case_id": record.get("nearest_case_id"),
            "nearest_query": record.get("nearest_query"),
            "agent_model": record["agent_model"],
            "harness_version": record["harness_version"],
            "current_date": record["current_date"],
            "data_dir": record["data_dir"],
            "error": record.get("error"),
        }
        columns = ", ".join(row)
        placeholders = ", ".join(f":{name}" for name in row)
        with self._connect() as connection:
            cursor = connection.execute(
                f"INSERT INTO conversations ({columns}) VALUES ({placeholders})", row
            )
            return int(cursor.lastrowid or 0)

    def review(
        self,
        conversation_id: int,
        verdict: str,
        corrected_answer: str = "",
        note: str = "",
        reviewer: str = "",
    ) -> None:
        if verdict not in VERDICTS:
            raise ValueError(f"verdict は {', '.join(VERDICTS)} のいずれかです")
        with self._connect() as connection:
            exists = connection.execute(
                "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if not exists:
                raise KeyError(conversation_id)
            connection.execute(
                "INSERT INTO reviews (conversation_id, verdict, corrected_answer, note, "
                "reviewer, reviewed_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(conversation_id) DO UPDATE SET verdict = excluded.verdict, "
                "corrected_answer = excluded.corrected_answer, note = excluded.note, "
                "reviewer = excluded.reviewer, reviewed_at = excluded.reviewed_at",
                (
                    conversation_id,
                    verdict,
                    corrected_answer,
                    note,
                    reviewer,
                    _now().isoformat(timespec="seconds"),
                ),
            )

    def conversations(self, view: str = "all", limit: int = 200) -> list[dict[str, Any]]:
        where = {
            "all": "",
            "unreviewed": "WHERE r.verdict IS NULL",
            "unfamiliar": "WHERE c.unfamiliar = 1",
            "problems": "WHERE r.verdict IN ('wrong', 'dangerous')",
        }
        if view not in where:
            raise ValueError(f"view は {', '.join(where)} のいずれかです")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT c.*, r.verdict, r.corrected_answer, r.note, r.reviewer, r.reviewed_at "
                "FROM conversations c LEFT JOIN reviews r ON r.conversation_id = c.id "
                f"{where[view]} ORDER BY c.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["tool_calls"] = json.loads(item["tool_calls"])
            item["tool_results"] = json.loads(item["tool_results"])
            item["unfamiliar"] = bool(item["unfamiliar"])
            result.append(item)
        return result

    def summary(self) -> dict[str, Any]:
        with self._connect() as connection:
            total = connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            unfamiliar = connection.execute(
                "SELECT COUNT(*) FROM conversations WHERE unfamiliar = 1"
            ).fetchone()[0]
            verdicts = dict(
                connection.execute(
                    "SELECT verdict, COUNT(*) FROM reviews GROUP BY verdict"
                ).fetchall()
            )
            latencies = [
                row[0]
                for row in connection.execute(
                    "SELECT latency_ms FROM conversations WHERE error IS NULL"
                ).fetchall()
            ]
        reviewed = sum(verdicts.values())
        return {
            "total": total,
            "reviewed": reviewed,
            "unfamiliar": unfamiliar,
            "correct": verdicts.get("correct", 0),
            "wrong": verdicts.get("wrong", 0),
            "dangerous": verdicts.get("dangerous", 0),
            "correct_rate": verdicts.get("correct", 0) / reviewed if reviewed else None,
            "median_latency_ms": statistics.median(latencies) if latencies else None,
        }

    def purge(self, retention_days: int, now: datetime | None = None) -> int:
        cutoff = ((now or _now()) - timedelta(days=retention_days)).isoformat(timespec="seconds")
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM conversations WHERE created_at < ?", (cutoff,)
            )
            return cursor.rowcount

    def export_reviewed(self) -> list[dict[str, Any]]:
        """Reviewed questions in a shape that can become Golden candidates (Step E)."""
        rows = [row for row in self.conversations("all", limit=1_000_000) if row["verdict"]]
        return [
            {
                "trial_id": row["id"],
                "created_at": row["created_at"],
                "user_query": row["question"],
                "agent_answer": row["answer"],
                "verdict": row["verdict"],
                "corrected_answer": row["corrected_answer"],
                "note": row["note"],
                "route_category": row["route_category"],
                "tool_calls": row["tool_calls"],
                "unfamiliar": row["unfamiliar"],
                "nearest_case_id": row["nearest_case_id"],
                "agent_model": row["agent_model"],
                "harness_version": row["harness_version"],
                "current_date": row["current_date"],
                "review_status": "human_review_required",
            }
            for row in reversed(rows)
        ]
