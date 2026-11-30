"""Account catalog and expiring sessions for a single SQLite deployment."""
from contextlib import closing, contextmanager
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
import json
from pathlib import Path
import secrets
import sqlite3
import time
from uuid import uuid4

from backend.core.config import settings


@contextmanager
def catalog():
    with closing(sqlite3.connect(settings.sqlite_db_path, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        migrated = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_migrations'").fetchone()
        if not migrated:
            migration = Path(__file__).resolve().parents[1] / "database/migrations/001_owned_workspaces.sql"
            db.executescript(migration.read_text(encoding="utf-8"))
        elif db.execute("SELECT max(version) FROM workspace_migrations").fetchone()[0] != 1:
            raise RuntimeError("Unsupported workspace catalog version.")
        yield db


def password_hash(password, salt):
    return pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def register(email, name, password):
    salt = secrets.token_bytes(16)
    digest = password_hash(password, salt)
    user_id = str(uuid4())
    with catalog() as db:
        db.execute("INSERT INTO accounts(id,email,name,salt,password_hash) VALUES(?,?,?,?,?)",
                   (user_id, email, name, salt, digest))
    return user_id


def authenticate(email, password):
    with catalog() as db:
        row = db.execute("SELECT id,salt,password_hash FROM accounts WHERE email=?", (email,)).fetchone()
    check = password_hash(password, row["salt"] if row else bytes(16))
    return row["id"] if row and compare_digest(check, row["password_hash"]) else None


def issue_session(user_id, remember):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with catalog() as db:
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        db.execute("INSERT INTO sessions VALUES(?,?,?)",
                   (sha256(token.encode()).digest(), user_id, now + (30 * 86400 if remember else 12 * 3600)))
    return token


def session_user(token):
    with catalog() as db:
        return db.execute("""SELECT a.id,a.name,a.is_admin FROM accounts a JOIN sessions s
                             ON a.id=s.account_id WHERE digest=? AND expires>?""",
                          (sha256(token.encode()).digest(), int(time.time()))).fetchone()


def revoke_session(token):
    with catalog() as db:
        db.execute("DELETE FROM sessions WHERE digest=?", (sha256(token.encode()).digest(),))


def workspace_directory(workspace_id):
    return Path(settings.sqlite_db_path).resolve().parent / "workspace-data" / workspace_id

def notebooks(owner):
    with catalog() as db:
        rows = db.execute("SELECT revision,note FROM owned_workspaces WHERE owner=? AND note IS NOT NULL", (owner,))
        return [{"revision": row["revision"], "note": json.loads(row["note"])} for row in rows]


def create_notebook(owner, key, note):
    with catalog() as db:
        db.execute("INSERT INTO owned_workspaces(id,owner,note) VALUES(?,?,?)", (key, owner, note))


def owns_notebook(owner, key):
    with catalog() as db:
        return db.execute("SELECT 1 FROM owned_workspaces WHERE id=? AND owner=? AND note IS NOT NULL",
                          (key, owner)).fetchone() is not None


def update_notebook(key, revision, note):
    with catalog() as db:
        return db.execute("UPDATE owned_workspaces SET note=?,revision=revision+1 WHERE id=? AND revision=? AND note IS NOT NULL",
                          (note, key, revision)).rowcount == 1


def notebook_state(key):
    with catalog() as db:
        row = db.execute("SELECT note FROM owned_workspaces WHERE id=? AND note IS NOT NULL", (key,)).fetchone()
        return json.loads(row[0]) if row else {}
