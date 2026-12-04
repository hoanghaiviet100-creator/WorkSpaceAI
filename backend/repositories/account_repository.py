"""Account catalog and expiring sessions for a single SQLite deployment."""
from contextlib import closing, contextmanager
import base64
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
import json
from pathlib import Path
import secrets
import sqlite3
import time
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from backend.core.config import settings


def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(sha256(settings.oauth_token_secret.encode("utf-8")).digest())
    return Fernet(key)


def _encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii") if value else ""


def _decrypt_secret(value: str | None) -> str:
    if not value:
        return ""
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken:
        return ""


@contextmanager
def catalog():
    with closing(sqlite3.connect(settings.sqlite_db_path, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        migrated = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_migrations'").fetchone()
        migrations_dir = Path(__file__).resolve().parents[1] / "database/migrations"
        if not migrated:
            db.executescript((migrations_dir / "001_owned_workspaces.sql").read_text(encoding="utf-8"))
        version = db.execute("SELECT max(version) FROM workspace_migrations").fetchone()[0]
        for target, name in ((2, "002_oauth_accounts.sql"), (3, "003_oauth_login_codes.sql"),
                             (4, "004_account_security.sql"), (5, "005_ai_quota.sql")):
            if version == target - 1:
                db.executescript((migrations_dir / name).read_text(encoding="utf-8"))
                version = target
        if version != 5:
            raise RuntimeError("Unsupported workspace catalog version.")
        yield db


def password_hash(password, salt):
    return pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


class AccountLinkError(Exception):
    """Raised when an OAuth sign-in cannot be safely attached to an existing account."""


AUTH_TOKEN_TTL = {"verify_email": 15 * 60, "reset_password": 15 * 60}


def register(email, name, password, email_verified=False, is_admin=False):
    salt = secrets.token_bytes(16)
    digest = password_hash(password, salt)
    user_id = str(uuid4())
    with catalog() as db:
        db.execute("INSERT INTO accounts(id,email,name,salt,password_hash,email_verified,is_admin) VALUES(?,?,?,?,?,?,?)",
                   (user_id, email, name, salt, digest, 1 if email_verified else 0, 1 if is_admin else 0))
    return user_id


def account_by_email(email):
    with catalog() as db:
        return db.execute("SELECT id,email,name,is_admin,email_verified FROM accounts WHERE email=?",
                          (email,)).fetchone()


def verify_password(account_id, password) -> bool:
    with catalog() as db:
        row = db.execute("SELECT salt,password_hash FROM accounts WHERE id=?", (account_id,)).fetchone()
    check = password_hash(password, row["salt"] if row else bytes(16))
    return bool(row) and compare_digest(check, row["password_hash"])


def revoke_all_sessions(account_id, keep_token=None):
    keep = sha256(keep_token.encode()).digest() if keep_token else b""
    with catalog() as db:
        db.execute("DELETE FROM sessions WHERE account_id=? AND digest<>?", (account_id, keep))


def set_password(account_id, new_password):
    """Replace the password and sign the account out everywhere."""
    salt = secrets.token_bytes(16)
    digest = password_hash(new_password, salt)
    with catalog() as db:
        db.execute("UPDATE accounts SET salt=?, password_hash=? WHERE id=?", (salt, digest, account_id))
        db.execute("DELETE FROM sessions WHERE account_id=?", (account_id,))
        db.execute("DELETE FROM auth_tokens WHERE account_id=? AND purpose='reset_password'", (account_id,))


def mark_email_verified(account_id):
    with catalog() as db:
        db.execute("UPDATE accounts SET email_verified=1 WHERE id=?", (account_id,))


def create_auth_token(account_id, purpose) -> str:
    """Single-use emailed token. Only its SHA-256 digest is stored; older tokens for the purpose are voided."""
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with catalog() as db:
        db.execute("DELETE FROM auth_tokens WHERE expires<=?", (now,))
        db.execute("DELETE FROM auth_tokens WHERE account_id=? AND purpose=?", (account_id, purpose))
        db.execute("INSERT INTO auth_tokens(digest,account_id,purpose,expires) VALUES(?,?,?,?)",
                   (sha256(token.encode()).digest(), account_id, purpose, now + AUTH_TOKEN_TTL[purpose]))
    return token


def consume_auth_token(token, purpose) -> str | None:
    digest = sha256(token.encode()).digest()
    with catalog() as db:
        row = db.execute("SELECT account_id FROM auth_tokens WHERE digest=? AND purpose=? AND expires>?",
                         (digest, purpose, int(time.time()))).fetchone()
        if not row or db.execute("DELETE FROM auth_tokens WHERE digest=?", (digest,)).rowcount != 1:
            return None
        return row["account_id"]


def set_preferred_provider(account_id, provider: str):
    with catalog() as db:
        db.execute("UPDATE accounts SET preferred_provider=? WHERE id=?", (provider, account_id))


def set_admin(email, is_admin) -> bool:
    with catalog() as db:
        return db.execute("UPDATE accounts SET is_admin=? WHERE email=?", (1 if is_admin else 0, email)).rowcount == 1


def list_admins():
    with catalog() as db:
        return [row["email"] for row in db.execute("SELECT email FROM accounts WHERE is_admin=1 ORDER BY email")]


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
        return db.execute("""SELECT a.id,a.name,a.email,a.is_admin,a.email_verified,a.preferred_provider FROM accounts a JOIN sessions s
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


LOGIN_CODE_TTL_SECONDS = 60


def create_login_code(account_id: str, remember: bool) -> str:
    """One-time, short-lived code handed to the browser instead of the session token."""
    code = secrets.token_urlsafe(32)
    now = int(time.time())
    with catalog() as db:
        db.execute("DELETE FROM oauth_login_codes WHERE expires<=?", (now,))
        db.execute("INSERT INTO oauth_login_codes(digest, account_id, remember, expires) VALUES(?,?,?,?)",
                   (sha256(code.encode()).digest(), account_id, 1 if remember else 0, now + LOGIN_CODE_TTL_SECONDS))
    return code


def redeem_login_code(code: str) -> str | None:
    """Exchange a login code for a session token. Single use; None if unknown or expired."""
    digest = sha256(code.encode()).digest()
    now = int(time.time())
    with catalog() as db:
        row = db.execute("SELECT account_id, remember FROM oauth_login_codes WHERE digest=? AND expires>?",
                         (digest, now)).fetchone()
        if not row or db.execute("DELETE FROM oauth_login_codes WHERE digest=?", (digest,)).rowcount != 1:
            return None
        account_id, remember = row["account_id"], bool(row["remember"])
    return issue_session(account_id, remember)


def create_oauth_state(provider: str, remember: bool = True, redirect_to: str = "/",
                       code_verifier: str = "", nonce: str = "") -> str:
    state = secrets.token_urlsafe(32)
    now = int(time.time())
    with catalog() as db:
        db.execute("DELETE FROM oauth_states WHERE expires<=?", (now,))
        db.execute(
            "INSERT INTO oauth_states(state, provider, remember, redirect_to, expires, code_verifier, nonce) "
            "VALUES(?,?,?,?,?,?,?)",
            (state, provider, 1 if remember else 0, redirect_to, now + 600, code_verifier, nonce),
        )
    return state


def consume_oauth_state(state: str, provider: str) -> dict | None:
    now = int(time.time())
    with catalog() as db:
        db.execute("DELETE FROM oauth_states WHERE expires<=?", (now,))
        row = db.execute(
            "SELECT state, provider, remember, redirect_to, expires, code_verifier, nonce FROM oauth_states WHERE state=? AND provider=?",
            (state, provider),
        ).fetchone()
        if not row:
            return None
        db.execute("DELETE FROM oauth_states WHERE state=?", (state,))
        return dict(row)


def find_or_create_oauth_account(provider: str, provider_user_id: str, email: str, name: str,
                                 email_verified: bool = False) -> str:
    norm_email = email.strip().lower()
    display_name = (name or norm_email.split("@")[0] or provider.title()).strip()[:100]
    with catalog() as db:
        row = db.execute(
            "SELECT account_id FROM oauth_identities WHERE provider=? AND provider_user_id=?",
            (provider, provider_user_id),
        ).fetchone()
        if row:
            return row["account_id"]

        existing = db.execute("SELECT id,email_verified FROM accounts WHERE email=?", (norm_email,)).fetchone()
        if existing:
            # Only attach to an existing account when the provider vouches for the address;
            # otherwise anyone could claim a victim's email at a lax provider.
            if not email_verified:
                raise AccountLinkError(
                    "An account with this email already exists. Sign in with your password instead."
                )
            account_id = existing["id"]
            if not existing["email_verified"]:
                # The password may have been set by someone who never owned this inbox
                # (pre-registration takeover): invalidate it and every session.
                db.execute("UPDATE accounts SET salt=?, password_hash=?, email_verified=1 WHERE id=?",
                           (secrets.token_bytes(16), secrets.token_bytes(32), account_id))
                db.execute("DELETE FROM sessions WHERE account_id=?", (account_id,))
                db.execute("DELETE FROM auth_tokens WHERE account_id=?", (account_id,))
        else:
            account_id = str(uuid4())
            salt = secrets.token_bytes(16)
            random_hash = secrets.token_bytes(32)
            db.execute(
                "INSERT INTO accounts(id,email,name,salt,password_hash,email_verified) VALUES(?,?,?,?,?,?)",
                (account_id, norm_email, display_name, salt, random_hash, 1 if email_verified else 0),
            )
        db.execute(
            "INSERT OR IGNORE INTO oauth_identities(provider, provider_user_id, account_id, email) VALUES(?,?,?,?)",
            (provider, provider_user_id, account_id, norm_email),
        )
        return account_id


def save_oauth_token(
    account_id: str,
    provider: str,
    access_token: str,
    refresh_token: str | None,
    scope: str,
    expires_at: int,
    sender_email: str,
) -> None:
    now = int(time.time())
    enc_access = _encrypt_secret(access_token)
    with catalog() as db:
        existing = db.execute(
            "SELECT refresh_token FROM oauth_tokens WHERE account_id=? AND provider=?",
            (account_id, provider),
        ).fetchone()
        if refresh_token:
            enc_refresh = _encrypt_secret(refresh_token)
        elif existing and existing["refresh_token"]:
            enc_refresh = existing["refresh_token"]
        else:
            enc_refresh = ""
        db.execute(
            """INSERT INTO oauth_tokens(account_id, provider, access_token, refresh_token, scope, expires_at, sender_email, updated_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(account_id, provider) DO UPDATE SET
                   access_token=excluded.access_token,
                   refresh_token=excluded.refresh_token,
                   scope=excluded.scope,
                   expires_at=excluded.expires_at,
                   sender_email=excluded.sender_email,
                   updated_at=excluded.updated_at""",
            (account_id, provider, enc_access, enc_refresh, scope or "", int(expires_at or 0), sender_email or "", now),
        )


def get_oauth_token(account_id: str, provider: str) -> dict | None:
    with catalog() as db:
        row = db.execute(
            """SELECT account_id, provider, access_token, refresh_token, scope, expires_at, sender_email, updated_at
               FROM oauth_tokens WHERE account_id=? AND provider=?""",
            (account_id, provider),
        ).fetchone()
        if not row:
            return None
        return {
            "account_id": row["account_id"],
            "provider": row["provider"],
            "access_token": _decrypt_secret(row["access_token"]),
            "refresh_token": _decrypt_secret(row["refresh_token"]),
            "scope": row["scope"] or "",
            "expires_at": int(row["expires_at"] or 0),
            "sender_email": row["sender_email"] or "",
            "updated_at": int(row["updated_at"] or 0),
        }


def user_has_gmail_send(account_id: str) -> bool:
    tok = get_oauth_token(account_id, "google")
    if not tok:
        return False
    if "gmail.send" not in tok["scope"]:
        return False
    return bool(tok["refresh_token"] or (tok["access_token"] and tok["expires_at"] > int(time.time()) + 30))


def user_auth_providers(account_id: str) -> list[str]:
    with catalog() as db:
        rows = db.execute(
            "SELECT DISTINCT provider FROM oauth_identities WHERE account_id=? ORDER BY provider",
            (account_id,),
        ).fetchall()
        return [row["provider"] for row in rows]
