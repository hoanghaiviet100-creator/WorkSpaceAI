"""A private retrieval snapshot per request, backed by each workspace's SQLite file."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3

from pydantic import TypeAdapter

from backend.core.schemas import DocumentChunk, DocumentMetadata
from backend.repositories.workspace_repository import WorkspaceRepository

chunks_json = TypeAdapter(list[DocumentChunk])


class Library:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "library.sqlite"

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=20, check_same_thread=False)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY, metadata TEXT NOT NULL, chunks BLOB NOT NULL, original BLOB NOT NULL
            )""")
            yield db

    def read_original(self, doc_id, limit):
        with self.connect() as db:
            row = db.execute("SELECT substr(original,1,?) FROM documents WHERE id=?", (limit, doc_id)).fetchone()
        if row is None:
            raise ValueError("Attachment is no longer in this workspace.")
        return row[0]

    @staticmethod
    def load(db):
        repo = WorkspaceRepository()
        for metadata, chunks in db.execute("SELECT metadata,chunks FROM documents ORDER BY rowid"):
            doc = DocumentMetadata.model_validate_json(metadata)
            repo.documents[doc.doc_id] = doc
            repo.chunks.extend(chunks_json.validate_json(chunks))
        repo._rebuild_index()
        return repo

    def snapshot(self):
        with self.connect() as db:
            return self.load(db)

    @contextmanager
    def edit(self):
        from backend.services.document_service import DocumentService

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            repo = self.load(db)
            before = {key: doc.model_dump_json() for key, doc in repo.documents.items()}
            uploads = {}
            yield DocumentService(repo, save_original=uploads.__setitem__)
            for key in before.keys() - repo.documents.keys():
                db.execute("DELETE FROM documents WHERE id=?", (key,))
            for key, doc in repo.documents.items():
                metadata = doc.model_dump_json()
                if before.get(key) == metadata:
                    continue
                chunks = chunks_json.dump_json([c for c in repo.chunks if c.doc_id == key])
                if key in uploads:
                    db.execute("INSERT INTO documents VALUES(?,?,?,?)", (key, metadata, chunks, uploads[key]))
                else:
                    db.execute("UPDATE documents SET metadata=?,chunks=? WHERE id=?", (metadata, chunks, key))
