"""Versioned retrieval snapshots backed by each workspace's SQLite file."""
from collections import OrderedDict
from contextlib import closing, contextmanager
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
            db.execute("""CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY, metadata TEXT NOT NULL, chunks BLOB NOT NULL, original BLOB NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS library_revision (
                id INTEGER PRIMARY KEY CHECK (id = 1), value INTEGER NOT NULL
            )""")
            yield db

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
