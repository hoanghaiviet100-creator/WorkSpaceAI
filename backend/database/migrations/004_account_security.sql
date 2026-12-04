BEGIN IMMEDIATE;
ALTER TABLE accounts ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0;
-- Accounts that existed before email verification was introduced are grandfathered in.
UPDATE accounts SET email_verified = 1;
CREATE TABLE IF NOT EXISTS auth_tokens (
    digest BLOB PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    purpose TEXT NOT NULL,
    expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_tokens_by_account ON auth_tokens(account_id, purpose);
ALTER TABLE oauth_states ADD COLUMN code_verifier TEXT NOT NULL DEFAULT '';
ALTER TABLE oauth_states ADD COLUMN nonce TEXT NOT NULL DEFAULT '';
INSERT OR IGNORE INTO workspace_migrations VALUES(4);
COMMIT;
