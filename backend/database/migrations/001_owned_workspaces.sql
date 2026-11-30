BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
    salt BLOB NOT NULL, password_hash BLOB NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
    digest BLOB PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id), expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS owned_workspaces (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id), note TEXT,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS owned_workspaces_by_owner ON owned_workspaces(owner);
CREATE TABLE IF NOT EXISTS workspace_migrations(version INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO workspace_migrations VALUES(1);
COMMIT;
