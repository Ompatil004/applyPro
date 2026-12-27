from __future__ import annotations

import json
import re
import sqlite3
import threading
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

from backend.config import DB_PATH, ensure_directories
from backend.models import (
    AppSettings,
    JobRecord,
    MasterProfile,
    QAEntry,
    utc_now_iso,
)

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "for", "from",
    "have", "how", "if", "in", "is", "it", "of", "on", "or", "please",
    "that", "the", "this", "to", "what", "when", "where", "which", "who",
    "will", "with", "would", "you", "your",
}


def normalize_question(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _question_tokens(text: str) -> set[str]:
    return {t for t in normalize_question(text).split() if len(t) > 1 and t not in _STOPWORDS}


class Database:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        ensure_directories()
        self.db_path = db_path or DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_store (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS qa_bank (
                    id TEXT PRIMARY KEY,
                    question_pattern TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    category TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    data_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def get_profile(self) -> MasterProfile:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM kv_store WHERE key = 'master_profile'"
            ).fetchone()
        if not row:
            return MasterProfile()
        return MasterProfile.model_validate_json(row["value_json"])

    def save_profile(self, profile: MasterProfile) -> MasterProfile:
        profile.updated_at = utc_now_iso()
        payload = profile.model_dump_json()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_store (key, value_json, updated_at)
                VALUES ('master_profile', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (payload, profile.updated_at),
            )
        return profile

    def get_settings(self) -> AppSettings:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM kv_store WHERE key = 'app_settings'"
            ).fetchone()
        if not row:
            return AppSettings()
        return AppSettings.model_validate_json(row["value_json"])

    def save_settings(self, settings: AppSettings) -> AppSettings:
        payload = settings.model_dump_json()
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_store (key, value_json, updated_at)
                VALUES ('app_settings', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (payload, now),
            )
        return settings

    def list_qa(self) -> list[QAEntry]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, question_pattern, answer, category, created_at, updated_at "
                "FROM qa_bank ORDER BY updated_at DESC"
            ).fetchall()
        return [QAEntry(**dict(row)) for row in rows]

    def upsert_qa(self, entry: QAEntry) -> QAEntry:
        norm_new = normalize_question(entry.question_pattern)
        existing = self.list_qa()
        for item in existing:
            if item.id == entry.id or normalize_question(item.question_pattern) == norm_new:
                entry.id = item.id
                entry.created_at = item.created_at
                break
        entry.updated_at = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO qa_bank (id, question_pattern, answer, category, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    question_pattern = excluded.question_pattern,
                    answer = excluded.answer,
                    category = excluded.category,
                    updated_at = excluded.updated_at
                """,
                (
                    entry.id,
                    entry.question_pattern.strip(),
                    entry.answer.strip(),
                    entry.category,
                    entry.created_at,
                    entry.updated_at,
                ),
            )
        return entry

    def delete_qa(self, qa_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM qa_bank WHERE id = ?", (qa_id,))
            return cur.rowcount > 0

    def find_best_qa_match(self, question: str) -> tuple[Optional[QAEntry], float]:
        norm_q = normalize_question(question)
        if not norm_q:
            return None, 0.0
        q_tokens = _question_tokens(question)

        best_entry: Optional[QAEntry] = None
        best_score = 0.0
        for entry in self.list_qa():
            norm_p = normalize_question(entry.question_pattern)
            if norm_q == norm_p:
                return entry, 1.0
            seq_score = SequenceMatcher(None, norm_q, norm_p).ratio()
            p_tokens = _question_tokens(entry.question_pattern)
            if q_tokens and p_tokens:
                jaccard = len(q_tokens & p_tokens) / len(q_tokens | p_tokens)
                containment = len(q_tokens & p_tokens) / min(len(q_tokens), len(p_tokens))
                score = max(seq_score, 0.65 * jaccard + 0.35 * containment)
            else:
                score = seq_score
            if score > best_score:
                best_score = score
                best_entry = entry
        return best_entry, round(best_score, 3)

    def list_jobs(self) -> list[JobRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT data_json FROM jobs ORDER BY created_at DESC"
            ).fetchall()
        return [JobRecord.model_validate_json(row["data_json"]) for row in rows]

    def get_job(self, job_id: str) -> Optional[JobRecord]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT data_json FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
        if not row:
            return None
        return JobRecord.model_validate_json(row["data_json"])

    def save_job(self, job: JobRecord) -> JobRecord:
        job.updated_at = utc_now_iso()
        payload = job.model_dump_json()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (id, data_json, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    data_json = excluded.data_json,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (job.id, payload, job.status.value, job.created_at, job.updated_at),
            )
        return job

    def delete_job(self, job_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return cur.rowcount > 0

    def reset_stuck_jobs_on_startup(self) -> None:
        """Convert transient in-progress states from an interrupted run to FAILED."""
        active = {"SCRAPING", "TAILORING", "FILLING"}
        for job in self.list_jobs():
            if job.status.value in active:
                job.status = job.status.FAILED
                job.error_message = "Run interrupted when server stopped. Click Re-run to continue."
                self.save_job(job)
