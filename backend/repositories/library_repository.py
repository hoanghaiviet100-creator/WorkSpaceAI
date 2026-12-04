"""Versioned retrieval snapshots backed by each workspace's SQLite file."""
from collections import OrderedDict
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
from threading import Lock

from pydantic import TypeAdapter

from backend.core.schemas import DocumentChunk, DocumentMetadata
from backend.providers.embedding_provider import embedding_provider
from backend.repositories.workspace_repository import WorkspaceRepository

chunks_json = TypeAdapter(list[DocumentChunk])
_snapshots: OrderedDict[Path, tuple[int, WorkspaceRepository]] = OrderedDict()
_snapshot_lock = Lock()
_snapshot_limit = 8


class Library:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory.resolve() / "library.sqlite"

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=20, check_same_thread=False)) as db, db:
            db.execute("PRAGMA busy_timeout=5000")
            try:
                db.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:
                pass
            db.execute("""CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY, metadata TEXT NOT NULL, chunks BLOB NOT NULL, original BLOB NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS library_revision (
                id INTEGER PRIMARY KEY CHECK (id = 1), value INTEGER NOT NULL
            )""")
            yield db

    @staticmethod
    def compute_metadata_digest(docs_by_id: dict[str, DocumentMetadata], doc_ids: tuple[str, ...]) -> str:
        rows = []
        for doc_id in sorted(doc_ids):
            doc = docs_by_id.get(doc_id)
            if doc is None:
                rows.append({"doc_id": doc_id, "missing": True})
            else:
                rows.append({
                    "doc_id": doc_id,
                    "version": doc.version_id,
                    "hash": doc.file_hash,
                })
        payload = json.dumps(rows, sort_keys=True, ensure_ascii=True).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @contextmanager
    def hold_source_fence(self, doc_ids: tuple[str, ...]):
        """
        Locks `library.sqlite` (`BEGIN IMMEDIATE`, blocking concurrent `Library.edit()`)
        while reading only lightweight `documents.metadata` JSON to verify source digests.
        Caller must acquire this lock BEFORE locking `study.sqlite` to preserve lock ordering.
        """
        with closing(
            sqlite3.connect(self.path, timeout=20, check_same_thread=False, isolation_level=None)
        ) as db:
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("BEGIN IMMEDIATE")
            try:
                docs_by_id: dict[str, DocumentMetadata] = {}
                unique_ids = tuple(sorted(set(doc_ids)))
                if unique_ids:
                    tbl = db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'"
                    ).fetchone()
                    if tbl is not None:
                        placeholders = ",".join("?" for _ in unique_ids)
                        for (raw_meta,) in db.execute(
                            f"SELECT metadata FROM documents WHERE id IN ({placeholders})",
                            unique_ids,
                        ):
                            doc = DocumentMetadata.model_validate_json(raw_meta)
                            docs_by_id[doc.doc_id] = doc
                all_present = all(doc_id in docs_by_id for doc_id in unique_ids)
                digest = self.compute_metadata_digest(docs_by_id, tuple(doc_ids))
                yield all_present, digest
            finally:
                if db.in_transaction:
                    db.execute("ROLLBACK")

    def read_original(self, doc_id, limit):
        with self.connect() as db:
            row = db.execute("SELECT substr(original,1,?) FROM documents WHERE id=?", (limit, doc_id)).fetchone()
        if row is None:
            raise ValueError("Attachment is no longer in this workspace.")
        return row[0]

    @staticmethod
    def load(db, *, for_retrieval=False):
        embed_fn = embedding_provider.get_embed_fn() if for_retrieval else None
        repo = WorkspaceRepository(embed_fn=embed_fn)
        for metadata, chunks in db.execute("SELECT metadata,chunks FROM documents ORDER BY rowid"):
            doc = DocumentMetadata.model_validate_json(metadata)
            repo.documents[doc.doc_id] = doc
            repo.chunks.extend(chunks_json.validate_json(chunks))
        repo._rebuild_index()
        return repo

    def snapshot(self):
        with self.connect() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT value FROM library_revision WHERE id=1").fetchone()
            revision = row[0] if row else 0
            with _snapshot_lock:
                cached = _snapshots.get(self.path)
                if cached and cached[0] == revision:
                    _snapshots.move_to_end(self.path)
                    return cached[1]
            repo = self.load(db, for_retrieval=True)

        with _snapshot_lock:
            cached = _snapshots.get(self.path)
            if cached and cached[0] == revision:
                return cached[1]
            if cached is None or cached[0] < revision:
                _snapshots[self.path] = (revision, repo)
                _snapshots.move_to_end(self.path)
                if len(_snapshots) > _snapshot_limit:
                    _snapshots.popitem(last=False)
        return repo

    @contextmanager
    def edit(self):
        from backend.services.document_service import DocumentService

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            repo = self.load(db)
            before = {key: doc.model_dump_json() for key, doc in repo.documents.items()}
            uploads = {}
            yield DocumentService(repo, save_original=uploads.__setitem__)
            removed = before.keys() - repo.documents.keys()
            changed = bool(removed)
            for key in removed:
                db.execute("DELETE FROM documents WHERE id=?", (key,))
            for key, doc in repo.documents.items():
                metadata = doc.model_dump_json()
                if before.get(key) == metadata:
                    continue
                changed = True
                chunks = chunks_json.dump_json([c for c in repo.chunks if c.doc_id == key])
                if key in uploads:
                    db.execute("INSERT INTO documents VALUES(?,?,?,?)", (key, metadata, chunks, uploads[key]))
                else:
                    db.execute("UPDATE documents SET metadata=?,chunks=? WHERE id=?", (metadata, chunks, key))
            if changed:
                db.execute("""INSERT INTO library_revision VALUES (1, 1)
                              ON CONFLICT(id) DO UPDATE SET value = value + 1""")
