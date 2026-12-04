BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS oauth_identities (
    provider TEXT NOT NULL,
    provider_user_id TEXT NOT NULL,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    email TEXT NOT NULL,
    PRIMARY KEY (provider, provider_user_id)
);
CREATE INDEX IF NOT EXISTS oauth_identities_by_account ON oauth_identities(account_id);
CREATE TABLE IF NOT EXISTS oauth_tokens (
    account_id TEXT NOT NULL REFERENCES accounts(id),
    provider TEXT NOT NULL,
    access_token TEXT NOT NULL,
    refresh_token TEXT,
    scope TEXT NOT NULL DEFAULT '',
    expires_at INTEGER NOT NULL DEFAULT 0,
    sender_email TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, provider)
);
CREATE TABLE IF NOT EXISTS oauth_states (
    state TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    remember INTEGER NOT NULL DEFAULT 1,
    redirect_to TEXT NOT NULL DEFAULT '/',
    expires INTEGER NOT NULL
);
INSERT OR IGNORE INTO workspace_migrations VALUES(2);
COMMIT;
