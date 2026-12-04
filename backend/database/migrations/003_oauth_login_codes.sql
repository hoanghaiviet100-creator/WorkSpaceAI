BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS oauth_login_codes (
    digest BLOB PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    remember INTEGER NOT NULL DEFAULT 1,
    expires INTEGER NOT NULL
);
INSERT OR IGNORE INTO workspace_migrations VALUES(3);
COMMIT;
