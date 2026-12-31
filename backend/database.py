from __future__ import annotations

import base64
import hashlib
import os
import re
import sqlite3
import threading
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Optional, Protocol

from backend.config import DB_PATH, ensure_directories, is_cloud_mode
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


class _StorageBackend(Protocol):
    backend_name: str

    def storage_label(self) -> str: ...
    def is_persistent(self) -> bool: ...
    def kv_get(self, key: str) -> Optional[str]: ...
    def kv_set(self, key: str, value_json: str, updated_at: str) -> None: ...
    def kv_delete(self, key: str) -> None: ...
    def qa_list(self) -> list[dict[str, Any]]: ...
    def qa_upsert(self, doc: dict[str, Any]) -> None: ...
    def qa_delete(self, qa_id: str) -> bool: ...
    def jobs_list(self) -> list[str]: ...
    def job_get(self, job_id: str) -> Optional[str]: ...
    def job_upsert(self, job_id: str, data_json: str, status: str, created_at: str, updated_at: str) -> None: ...
    def job_delete(self, job_id: str) -> bool: ...


class _SQLiteStore:
    backend_name = "sqlite"

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def storage_label(self) -> str:
        if is_cloud_mode() and str(self.db_path).startswith("/tmp"):
            return "Temporary Container SQLite (/tmp — resets on Render Free restart)"
        return f"Local SQLite ({self.db_path.name})"

    def is_persistent(self) -> bool:
        return not (is_cloud_mode() and str(self.db_path).startswith("/tmp"))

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

    def kv_get(self, key: str) -> Optional[str]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value_json FROM kv_store WHERE key = ?", (key,)).fetchone()
        return row["value_json"] if row else None

    def kv_set(self, key: str, value_json: str, updated_at: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_store (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, value_json, updated_at),
            )

    def kv_delete(self, key: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM kv_store WHERE key = ?", (key,))

    def qa_list(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, question_pattern, answer, category, created_at, updated_at "
                "FROM qa_bank ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def qa_upsert(self, doc: dict[str, Any]) -> None:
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
                    doc["id"],
                    doc["question_pattern"],
                    doc["answer"],
                    doc["category"],
                    doc["created_at"],
                    doc["updated_at"],
                ),
            )

    def qa_delete(self, qa_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM qa_bank WHERE id = ?", (qa_id,))
            return cur.rowcount > 0

    def jobs_list(self) -> list[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT data_json FROM jobs ORDER BY created_at DESC").fetchall()
        return [row["data_json"] for row in rows]

    def job_get(self, job_id: str) -> Optional[str]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT data_json FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return row["data_json"] if row else None

    def job_upsert(self, job_id: str, data_json: str, status: str, created_at: str, updated_at: str) -> None:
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
                (job_id, data_json, status, created_at, updated_at),
            )

    def job_delete(self, job_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return cur.rowcount > 0


class _PostgresStore:
    backend_name = "postgres"

    def __init__(self, dsn: str) -> None:
        import psycopg

        self._psycopg = psycopg
        normalized = dsn.strip()
        if normalized.startswith("postgres://"):
            normalized = "postgresql://" + normalized[len("postgres://") :]
        if "sslmode=" not in normalized and "localhost" not in normalized and "127.0.0.1" not in normalized:
            sep = "&" if "?" in normalized else "?"
            normalized = f"{normalized}{sep}sslmode=require"
        self.dsn = normalized
        self._lock = threading.Lock()
        self._conn: Any = None
        self._init_schema()

    def storage_label(self) -> str:
        return "PostgreSQL / Supabase (Permanent Cloud DB)"

    def is_persistent(self) -> bool:
        return True

    def _get_conn(self) -> Any:
        if self._conn is not None and not self._conn.closed:
            try:
                self._conn.execute("SELECT 1")
                return self._conn
            except Exception:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
        self._conn = self._psycopg.connect(self.dsn, autocommit=True, connect_timeout=10)
        return self._conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kv_store (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS qa_bank (
                    id TEXT PRIMARY KEY,
                    question_pattern TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    category TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    data_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def kv_get(self, key: str) -> Optional[str]:
        with self._lock:
            row = self._get_conn().execute(
                "SELECT value_json FROM kv_store WHERE key = %s", (key,)
            ).fetchone()
        return row[0] if row else None

    def kv_set(self, key: str, value_json: str, updated_at: str) -> None:
        with self._lock:
            self._get_conn().execute(
                """
                INSERT INTO kv_store (key, value_json, updated_at)
                VALUES (%s, %s, %s)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, value_json, updated_at),
            )

    def kv_delete(self, key: str) -> None:
        with self._lock:
            self._get_conn().execute("DELETE FROM kv_store WHERE key = %s", (key,))

    def qa_list(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._get_conn().execute(
                "SELECT id, question_pattern, answer, category, created_at, updated_at "
                "FROM qa_bank ORDER BY updated_at DESC"
            ).fetchall()
        return [
            {
                "id": r[0],
                "question_pattern": r[1],
                "answer": r[2],
                "category": r[3],
                "created_at": r[4],
                "updated_at": r[5],
            }
            for r in rows
        ]

    def qa_upsert(self, doc: dict[str, Any]) -> None:
        with self._lock:
            self._get_conn().execute(
                """
                INSERT INTO qa_bank (id, question_pattern, answer, category, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT(id) DO UPDATE SET
                    question_pattern = excluded.question_pattern,
                    answer = excluded.answer,
                    category = excluded.category,
                    updated_at = excluded.updated_at
                """,
                (
                    doc["id"],
                    doc["question_pattern"],
                    doc["answer"],
                    doc["category"],
                    doc["created_at"],
                    doc["updated_at"],
                ),
            )

    def qa_delete(self, qa_id: str) -> bool:
        with self._lock:
            cur = self._get_conn().execute("DELETE FROM qa_bank WHERE id = %s", (qa_id,))
            return (cur.rowcount or 0) > 0

    def jobs_list(self) -> list[str]:
        with self._lock:
            rows = self._get_conn().execute("SELECT data_json FROM jobs ORDER BY created_at DESC").fetchall()
        return [r[0] for r in rows]

    def job_get(self, job_id: str) -> Optional[str]:
        with self._lock:
            row = self._get_conn().execute("SELECT data_json FROM jobs WHERE id = %s", (job_id,)).fetchone()
        return row[0] if row else None

    def job_upsert(self, job_id: str, data_json: str, status: str, created_at: str, updated_at: str) -> None:
        with self._lock:
            self._get_conn().execute(
                """
                INSERT INTO jobs (id, data_json, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT(id) DO UPDATE SET
                    data_json = excluded.data_json,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (job_id, data_json, status, created_at, updated_at),
            )

    def job_delete(self, job_id: str) -> bool:
        with self._lock:
            cur = self._get_conn().execute("DELETE FROM jobs WHERE id = %s", (job_id,))
            return (cur.rowcount or 0) > 0


class _MongoStore:
    backend_name = "mongodb"

    def __init__(self, uri: str, db_name: str = "autoapply") -> None:
        from pymongo import DESCENDING, MongoClient

        self.client: Any = MongoClient(uri, serverSelectionTimeoutMS=10000)
        self.db = self.client[db_name]
        self._kv = self.db["kv_store"]
        self._qa = self.db["qa_bank"]
        self._jobs = self.db["jobs"]
        self._qa.create_index([("updated_at", DESCENDING)])
        self._jobs.create_index([("created_at", DESCENDING)])

    def storage_label(self) -> str:
        return "MongoDB Atlas (Permanent Cloud DB)"

    def is_persistent(self) -> bool:
        return True

    def kv_get(self, key: str) -> Optional[str]:
        doc = self._kv.find_one({"_id": key})
        return doc.get("value_json") if doc else None

    def kv_set(self, key: str, value_json: str, updated_at: str) -> None:
        self._kv.update_one(
            {"_id": key},
            {"$set": {"value_json": value_json, "updated_at": updated_at}},
            upsert=True,
        )

    def kv_delete(self, key: str) -> None:
        self._kv.delete_one({"_id": key})

    def qa_list(self) -> list[dict[str, Any]]:
        docs = self._qa.find({}, {"_id": 0}).sort("updated_at", -1)
        return [
            {
                "id": d["id"],
                "question_pattern": d["question_pattern"],
                "answer": d["answer"],
                "category": d["category"],
                "created_at": d["created_at"],
                "updated_at": d["updated_at"],
            }
            for d in docs
        ]

    def qa_upsert(self, doc: dict[str, Any]) -> None:
        self._qa.update_one(
            {"_id": doc["id"]},
            {"$set": dict(doc)},
            upsert=True,
        )

    def qa_delete(self, qa_id: str) -> bool:
        res = self._qa.delete_one({"_id": qa_id})
        return res.deleted_count > 0

    def jobs_list(self) -> list[str]:
        docs = self._jobs.find({}, {"_id": 0, "data_json": 1}).sort("created_at", -1)
        return [d["data_json"] for d in docs if "data_json" in d]

    def job_get(self, job_id: str) -> Optional[str]:
        doc = self._jobs.find_one({"_id": job_id}, {"_id": 0, "data_json": 1})
        return doc.get("data_json") if doc else None

    def job_upsert(self, job_id: str, data_json: str, status: str, created_at: str, updated_at: str) -> None:
        self._jobs.update_one(
            {"_id": job_id},
            {
                "$set": {
                    "data_json": data_json,
                    "status": status,
                    "created_at": created_at,
                    "updated_at": updated_at,
                }
            },
            upsert=True,
        )

    def job_delete(self, job_id: str) -> bool:
        res = self._jobs.delete_one({"_id": job_id})
        return res.deleted_count > 0


class Database:
    def __init__(self, db_path: Optional[Path] = None, store: Optional[_StorageBackend] = None) -> None:
        ensure_directories()
        if store is not None:
            self._store: _StorageBackend = store
        elif db_path is not None:
            self._store = _SQLiteStore(db_path)
        else:
            mongo_uri = (os.environ.get("MONGODB_URI") or os.environ.get("MONGO_URI") or "").strip()
            pg_url = (os.environ.get("DATABASE_URL") or os.environ.get("SUPABASE_DB_URL") or "").strip()
            if mongo_uri:
                mongo_db = os.environ.get("MONGODB_DB", "autoapply").strip() or "autoapply"
                self._store = _MongoStore(mongo_uri, db_name=mongo_db)
            elif pg_url:
                self._store = _PostgresStore(pg_url)
            else:
                self._store = _SQLiteStore(DB_PATH)

    def storage_info(self) -> dict[str, Any]:
        return {
            "backend": self._store.backend_name,
            "persistent": self._store.is_persistent(),
            "label": self._store.storage_label(),
        }

    def get_kv(self, key: str) -> Optional[str]:
        return self._store.kv_get(key)

    def set_kv(self, key: str, value: str) -> None:
        self._store.kv_set(key, value, utc_now_iso())

    def get_profile(self) -> MasterProfile:
        raw = self._store.kv_get("master_profile")
        if not raw:
            prof = MasterProfile()
        else:
            prof = MasterProfile.model_validate_json(raw)
        prof.has_master_pdf = bool(self._store.kv_get("master_resume_pdf"))
        return prof

    def save_profile(self, profile: MasterProfile) -> MasterProfile:
        profile.updated_at = utc_now_iso()
        profile.has_master_pdf = bool(self._store.kv_get("master_resume_pdf"))
        self._store.kv_set("master_profile", profile.model_dump_json(), profile.updated_at)
        return profile

    def get_settings(self) -> AppSettings:
        raw = self._store.kv_get("app_settings")
        if not raw:
            return AppSettings()
        return AppSettings.model_validate_json(raw)

    def save_settings(self, settings: AppSettings) -> AppSettings:
        self._store.kv_set("app_settings", settings.model_dump_json(), utc_now_iso())
        return settings

    def save_tailored_artifact(self, job_id: str, tailored_json: str) -> None:
        self._store.kv_set(f"tailored:{job_id}", tailored_json, utc_now_iso())

    def get_tailored_artifact(self, job_id: str) -> Optional[str]:
        return self._store.kv_get(f"tailored:{job_id}")

    def save_screenshot_bytes(self, filename: str, png_bytes: bytes) -> None:
        encoded = base64.b64encode(png_bytes).decode("ascii")
        self._store.kv_set(f"shot:{filename}", encoded, utc_now_iso())

    def get_screenshot_bytes(self, filename: str) -> Optional[bytes]:
        raw = self._store.kv_get(f"shot:{filename}")
        if not raw:
            return None
        try:
            return base64.b64decode(raw)
        except Exception:
            return None

    def save_master_resume_pdf(self, pdf_bytes: bytes, filename: str = "master_resume.pdf") -> None:
        encoded = base64.b64encode(pdf_bytes).decode("ascii")
        now = utc_now_iso()
        self._store.kv_set("master_resume_pdf", encoded, now)
        self._store.kv_set("master_resume_pdf_name", filename, now)

    def get_master_resume_pdf(self) -> Optional[bytes]:
        raw = self._store.kv_get("master_resume_pdf")
        if not raw:
            return None
        try:
            return base64.b64decode(raw)
        except Exception:
            return None

    def get_master_resume_pdf_name(self) -> str:
        return self._store.kv_get("master_resume_pdf_name") or "master_resume.pdf"

    def save_job_resume_pdf(self, job_id: str, pdf_bytes: bytes) -> None:
        encoded = base64.b64encode(pdf_bytes).decode("ascii")
        self._store.kv_set(f"job_pdf:{job_id}", encoded, utc_now_iso())

    def get_job_resume_pdf(self, job_id: str) -> Optional[bytes]:
        raw = self._store.kv_get(f"job_pdf:{job_id}")
        if not raw:
            return None
        try:
            return base64.b64decode(raw)
        except Exception:
            return None

    def save_job_resume_tex(self, job_id: str, tex_source: str) -> None:
        self._store.kv_set(f"job_tex:{job_id}", tex_source, utc_now_iso())

    def get_job_resume_tex(self, job_id: str) -> Optional[str]:
        return self._store.kv_get(f"job_tex:{job_id}")

    @staticmethod
    def _tex_hash(tex_source: str) -> str:
        return hashlib.sha256(tex_source.encode("utf-8")).hexdigest()[:24]

    def save_compiled_tex_pdf(self, tex_source: str, pdf_bytes: bytes) -> None:
        if not tex_source or not pdf_bytes:
            return
        encoded = base64.b64encode(pdf_bytes).decode("ascii")
        self._store.kv_set(f"texpdf:{self._tex_hash(tex_source)}", encoded, utc_now_iso())

    def get_compiled_tex_pdf(self, tex_source: str) -> Optional[bytes]:
        if not tex_source:
            return None
        raw = self._store.kv_get(f"texpdf:{self._tex_hash(tex_source)}")
        if not raw:
            return None
        try:
            return base64.b64decode(raw)
        except Exception:
            return None

    def list_qa(self) -> list[QAEntry]:
        return [QAEntry(**row) for row in self._store.qa_list()]

    def upsert_qa(self, entry: QAEntry) -> QAEntry:
        norm_new = normalize_question(entry.question_pattern)
        existing = self.list_qa()
        for item in existing:
            if item.id == entry.id or normalize_question(item.question_pattern) == norm_new:
                entry.id = item.id
                entry.created_at = item.created_at
                break
        entry.updated_at = utc_now_iso()
        doc = {
            "id": entry.id,
            "question_pattern": entry.question_pattern.strip(),
            "answer": entry.answer.strip(),
            "category": entry.category,
            "created_at": entry.created_at,
            "updated_at": entry.updated_at,
        }
        self._store.qa_upsert(doc)
        entry.question_pattern = doc["question_pattern"]
        entry.answer = doc["answer"]
        return entry

    def delete_qa(self, qa_id: str) -> bool:
        return self._store.qa_delete(qa_id)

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
        return [JobRecord.model_validate_json(raw) for raw in self._store.jobs_list()]

    def get_job(self, job_id: str) -> Optional[JobRecord]:
        raw = self._store.job_get(job_id)
        if not raw:
            return None
        return JobRecord.model_validate_json(raw)

    def save_job(self, job: JobRecord) -> JobRecord:
        job.updated_at = utc_now_iso()
        self._store.job_upsert(
            job.id,
            job.model_dump_json(),
            job.status.value,
            job.created_at,
            job.updated_at,
        )
        return job

    def delete_job(self, job_id: str) -> bool:
        self._store.kv_delete(f"tailored:{job_id}")
        self._store.kv_delete(f"job_pdf:{job_id}")
        self._store.kv_delete(f"job_tex:{job_id}")
        return self._store.job_delete(job_id)

    def reset_stuck_jobs_on_startup(self) -> None:
        """Convert transient in-progress states from an interrupted run to FAILED."""
        active = {"SCRAPING", "TAILORING", "FILLING"}
        for job in self.list_jobs():
            if job.status.value in active:
                job.status = job.status.FAILED
                job.error_message = "Run interrupted when server stopped. Click Re-run to continue."
                self.save_job(job)
