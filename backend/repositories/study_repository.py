"""Workspace-scoped SQLite & in-memory persistence for F2 Study sets and Q06 practice sessions."""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from threading import RLock
from typing import Any, Literal, Protocol
from uuid import uuid4

from backend.core.f2_practice_schemas import QuizSubmission
from backend.core.f2_study_schemas import FlashcardDeck, QuizSet
from backend.core.f2_validation_schemas import StudyValidationResult


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _future_iso(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


class StudyJobConflictError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class StudyJobData:
    job_id: str
    workspace_id: str
    learner_id: str
    kind: Literal["quiz", "flashcards"]
    title: str | None
    config: dict[str, Any]
    request_payload_hash: str
    idempotency_key: str
    source_ids: tuple[str, ...]
    source_snapshot_digest: str
    status: Literal["PENDING", "PROCESSING", "DONE", "FAILED"] = "PENDING"
    set_id: str | None = None
    attempt_token: str | None = None
    lease_expires_at: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)


@dataclass
class StudySessionData:
    session_id: str
    set_id: str
    workspace_id: str
    learner_id: str
    kind: Literal["quiz", "flashcards"]
    practice_mode: Literal["verified_practice", "verified_subset", "unverified_draft"]
    is_verified: bool
    resource: QuizSet | FlashcardDeck
    resource_digest: str
    source_snapshot_digest: str
    current_index: int = 0
    revealed: bool = False
    submission: QuizSubmission | None = None
    last_result: dict[str, Any] | None = None
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)


@dataclass
class StudySetData:
    set_id: str
    workspace_id: str
    learner_id: str
    title: str
    kind: Literal["quiz", "flashcards"]
    status: Literal["READY", "PARTIAL", "REVIEW_REQUIRED", "ERROR"]
    engine: str
    offline_extractive: bool
    config: dict[str, Any]
    source_ids: tuple[str, ...]
    source_snapshot_digest: str
    resource: QuizSet | FlashcardDeck
    validation: StudyValidationResult
    generation_issues: tuple[dict[str, Any], ...] = ()
    source_issues: tuple[dict[str, Any], ...] = ()
    mastered_ids: set[str] = field(default_factory=set)
    last_score_percent: float | None = None
    last_result: dict[str, Any] | None = None
    active_session_id: str | None = None
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)


class StudyStoreProtocol(Protocol):
    def save_set(self, record: StudySetData) -> None: ...
    def get_set(self, set_id: str, workspace_id: str) -> StudySetData | None: ...
    def list_sets(self, workspace_id: str) -> list[StudySetData]: ...
    def delete_set(self, set_id: str, workspace_id: str) -> bool: ...
    def save_session(self, state: StudySessionData) -> None: ...
    def get_session(self, session_id: str, workspace_id: str, learner_id: str) -> StudySessionData | None: ...
    def get_job_by_idempotency_key(
        self, workspace_id: str, learner_id: str, idempotency_key: str,
    ) -> StudyJobData | None: ...
    def enqueue_or_get_job(self, job: StudyJobData) -> tuple[StudyJobData, bool]: ...
    def get_job(self, job_id: str, workspace_id: str, learner_id: str) -> StudyJobData | None: ...
    def list_jobs(self, workspace_id: str, learner_id: str) -> list[StudyJobData]: ...
    def claim_job(self, job_id: str, *, lease_seconds: int) -> StudyJobData | None: ...
    def renew_job_lease(self, job_id: str, attempt_token: str, *, lease_seconds: int) -> bool: ...
    def complete_job_and_save_set(
        self, job_id: str, attempt_token: str, record: StudySetData,
    ) -> bool: ...
    def fail_job(
        self, job_id: str, attempt_token: str, *, error_code: str, error_message: str,
    ) -> bool: ...
    def reclaim_and_find_pending_jobs(self, *, now_iso: str | None = None) -> list[StudyJobData]: ...


class InMemoryStudyRepository:
    """Thread-safe in-memory study store for isolated unit tests."""

    def __init__(self) -> None:
        self._lock = RLock()
        self.sets: dict[str, StudySetData] = {}
        self.sessions: dict[str, StudySessionData] = {}
        self.jobs: dict[str, StudyJobData] = {}

    def save_set(self, record: StudySetData) -> None:
        with self._lock:
            self.sets[record.set_id] = record

    def get_set(self, set_id: str, workspace_id: str) -> StudySetData | None:
        with self._lock:
            rec = self.sets.get(set_id)
            if rec is None or rec.workspace_id != workspace_id:
                return None
            return rec

    def list_sets(self, workspace_id: str) -> list[StudySetData]:
        with self._lock:
            rows = [r for r in self.sets.values() if r.workspace_id == workspace_id]
            return sorted(rows, key=lambda r: r.updated_at, reverse=True)

    def delete_set(self, set_id: str, workspace_id: str) -> bool:
        with self._lock:
            rec = self.sets.get(set_id)
            if rec is None or rec.workspace_id != workspace_id:
                return False
            del self.sets[set_id]
            stale = [
                sid
                for sid, st in self.sessions.items()
                if st.set_id == set_id and st.workspace_id == workspace_id
            ]
            for sid in stale:
                del self.sessions[sid]
            return True

    def save_session(self, state: StudySessionData) -> None:
        with self._lock:
            self.sessions[state.session_id] = state

    def get_session(self, session_id: str, workspace_id: str, learner_id: str) -> StudySessionData | None:
        with self._lock:
            st = self.sessions.get(session_id)
            if st is None or st.workspace_id != workspace_id or st.learner_id != learner_id:
                return None
            return st

    def get_job_by_idempotency_key(
        self, workspace_id: str, learner_id: str, idempotency_key: str,
    ) -> StudyJobData | None:
        with self._lock:
            for job in self.jobs.values():
                if (
                    job.workspace_id == workspace_id
                    and job.learner_id == learner_id
                    and job.idempotency_key == idempotency_key
                ):
                    return replace(job)
            return None

    def enqueue_or_get_job(self, job: StudyJobData) -> tuple[StudyJobData, bool]:
        with self._lock:
            for existing in self.jobs.values():
                if (
                    existing.workspace_id == job.workspace_id
                    and existing.learner_id == job.learner_id
                    and existing.idempotency_key == job.idempotency_key
                ):
                    if existing.request_payload_hash != job.request_payload_hash:
                        raise StudyJobConflictError(
                            "IDEMPOTENCY_CONFLICT",
                            "Idempotency-Key đã được dùng cho yêu cầu có cấu hình khác.",
                        )
                    return replace(existing), False
            for existing in self.jobs.values():
                if (
                    existing.workspace_id == job.workspace_id
                    and existing.learner_id == job.learner_id
                    and existing.kind == job.kind
                    and existing.source_snapshot_digest == job.source_snapshot_digest
                    and existing.request_payload_hash == job.request_payload_hash
                    and existing.status in ("PENDING", "PROCESSING")
                ):
                    return replace(existing), False
            stored = replace(job)
            self.jobs[stored.job_id] = stored
            return replace(stored), True

    def get_job(self, job_id: str, workspace_id: str, learner_id: str) -> StudyJobData | None:
        with self._lock:
            job = self.jobs.get(job_id)
            if job is None or job.workspace_id != workspace_id or job.learner_id != learner_id:
                return None
            return replace(job)

    def list_jobs(self, workspace_id: str, learner_id: str) -> list[StudyJobData]:
        with self._lock:
            rows = [
                replace(j)
                for j in self.jobs.values()
                if j.workspace_id == workspace_id and j.learner_id == learner_id
            ]
            return sorted(rows, key=lambda j: j.created_at, reverse=True)

    def claim_job(self, job_id: str, *, lease_seconds: int) -> StudyJobData | None:
        with self._lock:
            job = self.jobs.get(job_id)
            if job is None or job.status != "PENDING":
                return None
            job.status = "PROCESSING"
            job.attempt_token = str(uuid4())
            job.lease_expires_at = _future_iso(lease_seconds)
            job.updated_at = _now_iso()
            return replace(job)

    def renew_job_lease(self, job_id: str, attempt_token: str, *, lease_seconds: int) -> bool:
        with self._lock:
            job = self.jobs.get(job_id)
            if job is None or job.status != "PROCESSING" or job.attempt_token != attempt_token:
                return False
            job.lease_expires_at = _future_iso(lease_seconds)
            job.updated_at = _now_iso()
            return True

    def complete_job_and_save_set(
        self, job_id: str, attempt_token: str, record: StudySetData,
    ) -> bool:
        with self._lock:
            job = self.jobs.get(job_id)
            if job is None or job.status != "PROCESSING" or job.attempt_token != attempt_token:
                return False
            job.status = "DONE"
            job.set_id = record.set_id
            job.lease_expires_at = None
            job.error_code = None
            job.error_message = None
            job.updated_at = _now_iso()
            self.sets[record.set_id] = record
            return True

    def fail_job(
        self, job_id: str, attempt_token: str, *, error_code: str, error_message: str,
    ) -> bool:
        with self._lock:
            job = self.jobs.get(job_id)
            if job is None or job.status != "PROCESSING" or job.attempt_token != attempt_token:
                return False
            job.status = "FAILED"
            job.error_code = error_code
            job.error_message = error_message
            job.lease_expires_at = None
            job.updated_at = _now_iso()
            return True

    def reclaim_and_find_pending_jobs(self, *, now_iso: str | None = None) -> list[StudyJobData]:
        now_dt = datetime.fromisoformat(now_iso) if now_iso else datetime.now(timezone.utc)
        now_str = now_dt.isoformat()
        with self._lock:
            for job in self.jobs.values():
                if (
                    job.status == "PROCESSING"
                    and job.lease_expires_at
                    and datetime.fromisoformat(job.lease_expires_at) <= now_dt
                ):
                    job.status = "PENDING"
                    job.attempt_token = None
                    job.lease_expires_at = None
                    job.updated_at = now_str
            pending = [replace(j) for j in self.jobs.values() if j.status == "PENDING"]
            return sorted(pending, key=lambda j: j.created_at)


def _decode_resource(kind: str, raw_json: str) -> QuizSet | FlashcardDeck:
    if kind == "quiz":
        return QuizSet.model_validate_json(raw_json)
    return FlashcardDeck.model_validate_json(raw_json)


class SQLiteStudyRepository:
    """Durable per-workspace SQLite store at `workspace_directory(workspace_id) / study.sqlite`."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with closing(sqlite3.connect(self.db_path, timeout=20, check_same_thread=False)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=5000")
            try:
                db.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:
                pass
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS study_sets (
                    set_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    learner_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK (kind IN ('quiz', 'flashcards')),
                    status TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    offline_extractive INTEGER NOT NULL DEFAULT 0,
                    config_json TEXT NOT NULL,
                    source_ids_json TEXT NOT NULL,
                    source_snapshot_digest TEXT NOT NULL,
                    resource_json TEXT NOT NULL,
                    validation_json TEXT NOT NULL,
                    generation_issues_json TEXT NOT NULL,
                    source_issues_json TEXT NOT NULL,
                    mastered_ids_json TEXT NOT NULL,
                    last_score_percent REAL,
                    last_result_json TEXT,
                    active_session_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS study_set_items (
                    item_id TEXT PRIMARY KEY,
                    set_id TEXT NOT NULL REFERENCES study_sets(set_id) ON DELETE CASCADE,
                    position INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    options_json TEXT,
                    correct_option_id TEXT,
                    answer_text TEXT NOT NULL,
                    explanation TEXT NOT NULL,
                    support_status TEXT NOT NULL,
                    support_code TEXT,
                    source_refs_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS study_practice_sessions (
                    session_id TEXT PRIMARY KEY,
                    set_id TEXT NOT NULL REFERENCES study_sets(set_id) ON DELETE CASCADE,
                    workspace_id TEXT NOT NULL,
                    learner_id TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK (kind IN ('quiz', 'flashcards')),
                    practice_mode TEXT NOT NULL,
                    is_verified INTEGER NOT NULL DEFAULT 0,
                    resource_json TEXT NOT NULL,
                    resource_digest TEXT NOT NULL,
                    source_snapshot_digest TEXT NOT NULL,
                    current_index INTEGER NOT NULL DEFAULT 0,
                    revealed INTEGER NOT NULL DEFAULT 0,
                    submission_json TEXT,
                    last_result_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS study_jobs (
                    job_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    learner_id TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK (kind IN ('quiz', 'flashcards')),
                    title TEXT,
                    config_json TEXT NOT NULL,
                    request_payload_hash TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    source_ids_json TEXT NOT NULL,
                    source_snapshot_digest TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('PENDING', 'PROCESSING', 'DONE', 'FAILED')),
                    set_id TEXT,
                    attempt_token TEXT,
                    lease_expires_at TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_study_jobs_idempotency
                    ON study_jobs(workspace_id, learner_id, idempotency_key);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_study_jobs_active_dedup
                    ON study_jobs(workspace_id, learner_id, kind, source_snapshot_digest, request_payload_hash)
                    WHERE status IN ('PENDING', 'PROCESSING');
                """
            )

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(self.db_path, timeout=20, check_same_thread=False)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=5000")
            yield db

    @contextmanager
    def _write_tx(self):
        with closing(
            sqlite3.connect(self.db_path, timeout=20, check_same_thread=False, isolation_level=None)
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def save_set(self, record: StudySetData) -> None:
        with self._write_tx() as db:
            self._upsert_set_on_db(db, record)

    @staticmethod
    def _upsert_set_on_db(db: sqlite3.Connection, record: StudySetData) -> None:
        item_receipts = {it.item_id: it for it in record.validation.items}
        db.execute(
            """
            INSERT INTO study_sets (
                set_id, workspace_id, learner_id, title, kind, status, engine,
                offline_extractive, config_json, source_ids_json, source_snapshot_digest,
                resource_json, validation_json, generation_issues_json, source_issues_json,
                mastered_ids_json, last_score_percent, last_result_json, active_session_id,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(set_id) DO UPDATE SET
                title = excluded.title,
                status = excluded.status,
                mastered_ids_json = excluded.mastered_ids_json,
                last_score_percent = excluded.last_score_percent,
                last_result_json = excluded.last_result_json,
                active_session_id = excluded.active_session_id,
                updated_at = excluded.updated_at
            """,
            (
                record.set_id,
                record.workspace_id,
                record.learner_id,
                record.title,
                record.kind,
                record.status,
                record.engine,
                1 if record.offline_extractive else 0,
                json.dumps(record.config, ensure_ascii=False),
                json.dumps(list(record.source_ids), ensure_ascii=False),
                record.source_snapshot_digest,
                record.resource.model_dump_json(),
                record.validation.model_dump_json(),
                json.dumps(list(record.generation_issues), ensure_ascii=False),
                json.dumps(list(record.source_issues), ensure_ascii=False),
                json.dumps(sorted(record.mastered_ids), ensure_ascii=False),
                record.last_score_percent,
                json.dumps(record.last_result, ensure_ascii=False)
                if record.last_result is not None
                else None,
                record.active_session_id,
                record.created_at,
                record.updated_at,
            ),
        )
        db.execute("DELETE FROM study_set_items WHERE set_id=?", (record.set_id,))
        if isinstance(record.resource, QuizSet):
            for pos, q in enumerate(record.resource.questions):
                vr = item_receipts.get(q.question_id)
                db.execute(
                    """
                    INSERT INTO study_set_items (
                        item_id, set_id, position, kind, prompt, options_json,
                        correct_option_id, answer_text, explanation, support_status,
                        support_code, source_refs_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        q.question_id,
                        record.set_id,
                        pos,
                        "quiz",
                        q.question,
                        json.dumps([o.model_dump(mode="json") for o in q.options], ensure_ascii=False),
                        q.correct_option_id,
                        "",
                        q.explanation,
                        vr.support_status if vr else "REVIEW_REQUIRED",
                        vr.issues[0].code if (vr and vr.issues) else None,
                        json.dumps([r.model_dump(mode="json") for r in q.source_refs], ensure_ascii=False),
                    ),
                )
        else:
            for pos, c in enumerate(record.resource.cards):
                vr = item_receipts.get(c.card_id)
                db.execute(
                    """
                    INSERT INTO study_set_items (
                        item_id, set_id, position, kind, prompt, options_json,
                        correct_option_id, answer_text, explanation, support_status,
                        support_code, source_refs_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        c.card_id,
                        record.set_id,
                        pos,
                        "flashcards",
                        c.front,
                        None,
                        None,
                        c.back,
                        "",
                        vr.support_status if vr else "REVIEW_REQUIRED",
                        vr.issues[0].code if (vr and vr.issues) else None,
                        json.dumps([r.model_dump(mode="json") for r in c.source_refs], ensure_ascii=False),
                    ),
                )

    @staticmethod
    def _decode_set_row(row: sqlite3.Row) -> StudySetData:
        kind = str(row["kind"])
        return StudySetData(
            set_id=str(row["set_id"]),
            workspace_id=str(row["workspace_id"]),
            learner_id=str(row["learner_id"]),
            title=str(row["title"]),
            kind="quiz" if kind == "quiz" else "flashcards",
            status=str(row["status"]),  # type: ignore[arg-type]
            engine=str(row["engine"]),
            offline_extractive=bool(row["offline_extractive"]),
            config=json.loads(row["config_json"]),
            source_ids=tuple(json.loads(row["source_ids_json"])),
            source_snapshot_digest=str(row["source_snapshot_digest"]),
            resource=_decode_resource(kind, str(row["resource_json"])),
            validation=StudyValidationResult.model_validate_json(str(row["validation_json"])),
            generation_issues=tuple(json.loads(row["generation_issues_json"])),
            source_issues=tuple(json.loads(row["source_issues_json"])),
            mastered_ids=set(json.loads(row["mastered_ids_json"])),
            last_score_percent=float(row["last_score_percent"])
            if row["last_score_percent"] is not None
            else None,
            last_result=json.loads(row["last_result_json"])
            if row["last_result_json"]
            else None,
            active_session_id=str(row["active_session_id"])
            if row["active_session_id"] is not None
            else None,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def get_set(self, set_id: str, workspace_id: str) -> StudySetData | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM study_sets WHERE set_id=? AND workspace_id=?",
                (set_id, workspace_id),
            ).fetchone()
        return self._decode_set_row(row) if row is not None else None

    def list_sets(self, workspace_id: str) -> list[StudySetData]:
        with self._connection() as db:
            rows = db.execute(
                "SELECT * FROM study_sets WHERE workspace_id=? ORDER BY updated_at DESC, rowid DESC",
                (workspace_id,),
            ).fetchall()
        return [self._decode_set_row(r) for r in rows]

    def delete_set(self, set_id: str, workspace_id: str) -> bool:
        with self._connection() as db:
            cur = db.execute(
                "DELETE FROM study_sets WHERE set_id=? AND workspace_id=?",
                (set_id, workspace_id),
            )
            return cur.rowcount == 1

    def save_session(self, state: StudySessionData) -> None:
        with self._connection() as db:
            db.execute(
                """
                INSERT INTO study_practice_sessions (
                    session_id, set_id, workspace_id, learner_id, kind, practice_mode,
                    is_verified, resource_json, resource_digest, source_snapshot_digest,
                    current_index, revealed, submission_json, last_result_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    current_index = excluded.current_index,
                    revealed = excluded.revealed,
                    submission_json = excluded.submission_json,
                    last_result_json = excluded.last_result_json,
                    updated_at = excluded.updated_at
                """,
                (
                    state.session_id,
                    state.set_id,
                    state.workspace_id,
                    state.learner_id,
                    state.kind,
                    state.practice_mode,
                    1 if state.is_verified else 0,
                    state.resource.model_dump_json(),
                    state.resource_digest,
                    state.source_snapshot_digest,
                    state.current_index,
                    1 if state.revealed else 0,
                    state.submission.model_dump_json()
                    if state.submission is not None
                    else None,
                    json.dumps(state.last_result, ensure_ascii=False)
                    if state.last_result is not None
                    else None,
                    state.created_at,
                    state.updated_at,
                ),
            )

    def get_session(self, session_id: str, workspace_id: str, learner_id: str) -> StudySessionData | None:
        with self._connection() as db:
            row = db.execute(
                """
                SELECT * FROM study_practice_sessions
                WHERE session_id=? AND workspace_id=? AND learner_id=?
                """,
                (session_id, workspace_id, learner_id),
            ).fetchone()
        if row is None:
            return None
        kind = str(row["kind"])
        return StudySessionData(
            session_id=str(row["session_id"]),
            set_id=str(row["set_id"]),
            workspace_id=str(row["workspace_id"]),
            learner_id=str(row["learner_id"]),
            kind="quiz" if kind == "quiz" else "flashcards",
            practice_mode=str(row["practice_mode"]),  # type: ignore[arg-type]
            is_verified=bool(row["is_verified"]),
            resource=_decode_resource(kind, str(row["resource_json"])),
            resource_digest=str(row["resource_digest"]),
            source_snapshot_digest=str(row["source_snapshot_digest"]),
            current_index=int(row["current_index"]),
            revealed=bool(row["revealed"]),
            submission=QuizSubmission.model_validate_json(str(row["submission_json"]))
            if row["submission_json"]
            else None,
            last_result=json.loads(row["last_result_json"])
            if row["last_result_json"]
            else None,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _decode_job_row(row: sqlite3.Row) -> StudyJobData:
        kind = str(row["kind"])
        return StudyJobData(
            job_id=str(row["job_id"]),
            workspace_id=str(row["workspace_id"]),
            learner_id=str(row["learner_id"]),
            kind="quiz" if kind == "quiz" else "flashcards",
            title=str(row["title"]) if row["title"] is not None else None,
            config=json.loads(row["config_json"]),
            request_payload_hash=str(row["request_payload_hash"]),
            idempotency_key=str(row["idempotency_key"]),
            source_ids=tuple(json.loads(row["source_ids_json"])),
            source_snapshot_digest=str(row["source_snapshot_digest"]),
            status=str(row["status"]),  # type: ignore[arg-type]
            set_id=str(row["set_id"]) if row["set_id"] is not None else None,
            attempt_token=str(row["attempt_token"]) if row["attempt_token"] is not None else None,
            lease_expires_at=str(row["lease_expires_at"]) if row["lease_expires_at"] is not None else None,
            error_code=str(row["error_code"]) if row["error_code"] is not None else None,
            error_message=str(row["error_message"]) if row["error_message"] is not None else None,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def get_job_by_idempotency_key(
        self, workspace_id: str, learner_id: str, idempotency_key: str,
    ) -> StudyJobData | None:
        with self._connection() as db:
            row = db.execute(
                """
                SELECT * FROM study_jobs
                WHERE workspace_id=? AND learner_id=? AND idempotency_key=?
                """,
                (workspace_id, learner_id, idempotency_key),
            ).fetchone()
        return self._decode_job_row(row) if row is not None else None

    def enqueue_or_get_job(self, job: StudyJobData) -> tuple[StudyJobData, bool]:
        with self._write_tx() as db:
            by_key = db.execute(
                """
                SELECT * FROM study_jobs
                WHERE workspace_id=? AND learner_id=? AND idempotency_key=?
                """,
                (job.workspace_id, job.learner_id, job.idempotency_key),
            ).fetchone()
            if by_key is not None:
                existing = self._decode_job_row(by_key)
                if existing.request_payload_hash != job.request_payload_hash:
                    raise StudyJobConflictError(
                        "IDEMPOTENCY_CONFLICT",
                        "Idempotency-Key đã được dùng cho yêu cầu có cấu hình khác.",
                    )
                return existing, False

            active = db.execute(
                """
                SELECT * FROM study_jobs
                WHERE workspace_id=? AND learner_id=? AND kind=?
                  AND source_snapshot_digest=? AND request_payload_hash=?
                  AND status IN ('PENDING', 'PROCESSING')
                """,
                (
                    job.workspace_id,
                    job.learner_id,
                    job.kind,
                    job.source_snapshot_digest,
                    job.request_payload_hash,
                ),
            ).fetchone()
            if active is not None:
                return self._decode_job_row(active), False

            db.execute(
                """
                INSERT INTO study_jobs (
                    job_id, workspace_id, learner_id, kind, title, config_json,
                    request_payload_hash, idempotency_key, source_ids_json,
                    source_snapshot_digest, status, set_id, attempt_token,
                    lease_expires_at, error_code, error_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.job_id,
                    job.workspace_id,
                    job.learner_id,
                    job.kind,
                    job.title,
                    json.dumps(job.config, ensure_ascii=False),
                    job.request_payload_hash,
                    job.idempotency_key,
                    json.dumps(list(job.source_ids), ensure_ascii=False),
                    job.source_snapshot_digest,
                    job.status,
                    job.set_id,
                    job.attempt_token,
                    job.lease_expires_at,
                    job.error_code,
                    job.error_message,
                    job.created_at,
                    job.updated_at,
                ),
            )
            return replace(job), True

    def get_job(self, job_id: str, workspace_id: str, learner_id: str) -> StudyJobData | None:
        with self._connection() as db:
            row = db.execute(
                """
                SELECT * FROM study_jobs
                WHERE job_id=? AND workspace_id=? AND learner_id=?
                """,
                (job_id, workspace_id, learner_id),
            ).fetchone()
        return self._decode_job_row(row) if row is not None else None

    def list_jobs(self, workspace_id: str, learner_id: str) -> list[StudyJobData]:
        with self._connection() as db:
            rows = db.execute(
                """
                SELECT * FROM study_jobs
                WHERE workspace_id=? AND learner_id=?
                ORDER BY created_at DESC, rowid DESC
                """,
                (workspace_id, learner_id),
            ).fetchall()
        return [self._decode_job_row(r) for r in rows]

    def claim_job(self, job_id: str, *, lease_seconds: int) -> StudyJobData | None:
        token = str(uuid4())
        now_str = _now_iso()
        lease_str = _future_iso(lease_seconds)
        with self._write_tx() as db:
            cur = db.execute(
                """
                UPDATE study_jobs
                SET status='PROCESSING', attempt_token=?, lease_expires_at=?, updated_at=?
                WHERE job_id=? AND status='PENDING'
                """,
                (token, lease_str, now_str, job_id),
            )
            if cur.rowcount != 1:
                return None
            row = db.execute("SELECT * FROM study_jobs WHERE job_id=?", (job_id,)).fetchone()
            return self._decode_job_row(row) if row is not None else None

    def renew_job_lease(self, job_id: str, attempt_token: str, *, lease_seconds: int) -> bool:
        with self._write_tx() as db:
            cur = db.execute(
                """
                UPDATE study_jobs
                SET lease_expires_at=?, updated_at=?
                WHERE job_id=? AND status='PROCESSING' AND attempt_token=?
                """,
                (_future_iso(lease_seconds), _now_iso(), job_id, attempt_token),
            )
            return cur.rowcount == 1

    def complete_job_and_save_set(
        self, job_id: str, attempt_token: str, record: StudySetData,
    ) -> bool:
        with self._write_tx() as db:
            cur = db.execute(
                """
                UPDATE study_jobs
                SET status='DONE', set_id=?, error_code=NULL, error_message=NULL,
                    lease_expires_at=NULL, updated_at=?
                WHERE job_id=? AND status='PROCESSING' AND attempt_token=?
                """,
                (record.set_id, _now_iso(), job_id, attempt_token),
            )
            if cur.rowcount != 1:
                return False
            self._upsert_set_on_db(db, record)
            return True

    def fail_job(
        self, job_id: str, attempt_token: str, *, error_code: str, error_message: str,
    ) -> bool:
        with self._write_tx() as db:
            cur = db.execute(
                """
                UPDATE study_jobs
                SET status='FAILED', error_code=?, error_message=?,
                    lease_expires_at=NULL, updated_at=?
                WHERE job_id=? AND status='PROCESSING' AND attempt_token=?
                """,
                (error_code, error_message, _now_iso(), job_id, attempt_token),
            )
            return cur.rowcount == 1

    def reclaim_and_find_pending_jobs(self, *, now_iso: str | None = None) -> list[StudyJobData]:
        now_dt = datetime.fromisoformat(now_iso) if now_iso else datetime.now(timezone.utc)
        now_str = now_dt.isoformat()
        with self._write_tx() as db:
            processing_rows = db.execute(
                "SELECT job_id, lease_expires_at FROM study_jobs WHERE status='PROCESSING' AND lease_expires_at IS NOT NULL"
            ).fetchall()
            for r in processing_rows:
                if datetime.fromisoformat(str(r["lease_expires_at"])) <= now_dt:
                    db.execute(
                        """
                        UPDATE study_jobs
                        SET status='PENDING', attempt_token=NULL, lease_expires_at=NULL, updated_at=?
                        WHERE job_id=? AND status='PROCESSING' AND lease_expires_at=?
                        """,
                        (now_str, str(r["job_id"]), str(r["lease_expires_at"])),
                    )
            pending_rows = db.execute(
                "SELECT * FROM study_jobs WHERE status='PENDING' ORDER BY created_at ASC, rowid ASC"
            ).fetchall()
        return [self._decode_job_row(r) for r in pending_rows]
