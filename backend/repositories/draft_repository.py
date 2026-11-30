"""SQLite storage shared by F3 workers. Each read returns a detached draft."""
from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID

from backend.algorithms.email_state_machine import FSMStateError
from backend.core.config import settings
from backend.core.schemas import EmailDraftPayload, EmailDraftRecord

Draft = EmailDraftRecord | EmailDraftPayload


class DraftRepository:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = db_path or settings.sqlite_db_path

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS f3_email_drafts (
                    id TEXT PRIMARY KEY, workspace_id TEXT, revision INTEGER NOT NULL,
                    payload TEXT NOT NULL
                )
            """)
            yield conn

    def save(self, draft: Draft) -> Draft:
        record = isinstance(draft, EmailDraftRecord)
        key = str(draft.id if record else draft.draft_id)
        previous = draft.revision
        updated = draft.model_copy(update={"revision": previous + 1})
        with self._connection() as conn:
            if previous == 0:
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO f3_email_drafts VALUES (?, ?, ?, ?)",
                    (key, str(draft.workspace_id) if record else None, 1, updated.model_dump_json()),
                )
            else:
                cursor = conn.execute(
                    "UPDATE f3_email_drafts SET payload=?, revision=? WHERE id=? AND revision=?",
                    (updated.model_dump_json(), updated.revision, key, previous),
                )
            if cursor.rowcount != 1:
                raise FSMStateError("This draft changed. Review its current version again.")
        draft.revision = updated.revision
        return draft

    @staticmethod
    def _decode(row) -> Draft:
        model = EmailDraftPayload if row[0] is None else EmailDraftRecord
        return model.model_validate_json(row[1])

    def get(self, draft_id: UUID | str) -> Draft | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT workspace_id, payload FROM f3_email_drafts WHERE id=?", (str(draft_id),)
            ).fetchone()
        return self._decode(row) if row else None

    def list_by_workspace(self, workspace_id: UUID | str) -> list[Draft]:
        with self._connection() as conn:
            rows = conn.execute("SELECT workspace_id, payload FROM f3_email_drafts WHERE workspace_id=?",
                                (str(workspace_id),)).fetchall()
        return [self._decode(row) for row in rows]

    def list_all(self) -> list[Draft]:
        with self._connection() as conn:
            return [self._decode(row) for row in conn.execute("SELECT workspace_id, payload FROM f3_email_drafts")]

    def delete(self, draft_id: UUID | str) -> bool:
        with self._connection() as conn:
            return conn.execute("DELETE FROM f3_email_drafts WHERE id=?", (str(draft_id),)).rowcount == 1

    def clear(self) -> None:
        with self._connection() as conn:
            conn.execute("DELETE FROM f3_email_drafts")


draft_repository = DraftRepository()
